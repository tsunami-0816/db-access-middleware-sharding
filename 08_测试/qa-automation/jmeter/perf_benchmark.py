#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""HTTP/JSON 性能压测（本机无 JMeter，按 SOP 如实降级为 Python 多线程自研压测）。

- 场景：single_shard / cross_shard_count / binding_join（均走真实 /api/sql/execute 全栈）
- 并发：默认 10,20,50；基线可用 --concurrency 10,20,50,100（每档持续 10s）
- 每次请求本地按 TokenService 同算法签发独立 operator 的只读令牌，避免单用户令牌桶
  人为限流干扰容量测量；限流 429 功能由 L2 用例单独实测覆盖。
- 输出：JSON（含 QPS / 成功请求 P50,P95,P99 / 错误率 / 限流次数 / 状态码分布）。
"""
from __future__ import annotations

import argparse
import base64
import concurrent.futures
import csv
import hashlib
import hmac
import json
import math
import threading
import time
import uuid
from pathlib import Path

import requests


SCENARIOS = {
    "single_shard": {
        "method": "POST",
        "path": "/api/sql/execute",
        "body": {"sql": "SELECT id, order_no, amount FROM t_order WHERE user_id = ? LIMIT 1",
                 "params": [4001]},
    },
    "cross_shard_count": {
        "method": "POST",
        "path": "/api/sql/execute",
        "body": {"sql": "SELECT COUNT(*) AS c FROM t_order", "params": []},
    },
    "binding_join": {
        "method": "POST",
        "path": "/api/sql/execute",
        "body": {"sql": "SELECT o.order_no, i.sku FROM t_order o JOIN t_order_item i "
                        "ON o.id = i.order_id AND o.user_id = i.user_id WHERE o.user_id = ? LIMIT 5",
                 "params": [4000]},
    },
}


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def local_token(secret: str, operator: str, role: str = "read", ttl: int = 3600) -> str:
    exp = int(time.time()) + ttl
    payload = f"{operator}|{role}|{exp}".encode("utf-8")
    p64 = _b64url(payload)
    sig = hmac.new(secret.encode("utf-8"), p64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"v1.{p64}.{sig}"


def percentile(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 2)
    rank = (len(sorted_vals) - 1) * p
    lo = math.floor(rank)
    hi = math.ceil(rank)
    if lo == hi:
        return round(sorted_vals[lo], 2)
    val = sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (rank - lo)
    return round(val, 2)


def stats(latencies: list[float]) -> dict:
    if not latencies:
        return {"count": 0, "p50": None, "p95": None, "p99": None, "max": None, "avg": None}
    s = sorted(latencies)
    return {
        "count": len(s),
        "p50": percentile(s, 0.50),
        "p95": percentile(s, 0.95),
        "p99": percentile(s, 0.99),
        "max": round(s[-1], 2),
        "avg": round(sum(s) / len(s), 2),
    }


def run_scenario(base_url: str, secret: str, scenario: str, concurrency: int,
                 duration_sec: float, timeout_sec: float) -> dict:
    cfg = SCENARIOS[scenario]
    barrier = threading.Barrier(concurrency)
    lock = threading.Lock()
    records: list[tuple[float, int, str]] = []
    deadline_holder: dict[str, float] = {}

    def worker(idx: int):
        session = requests.Session()
        session.headers.update({"Accept": "application/json"})
        barrier.wait(timeout=30)
        local_records: list[tuple[float, int, str]] = []
        start = time.perf_counter()
        deadline = start + duration_sec
        while time.perf_counter() < deadline:
            operator = f"perf_{scenario}_{concurrency}_{idx}_{uuid.uuid4().hex[:12]}"
            token = local_token(secret, operator)
            headers = {"Authorization": f"Bearer {token}"}
            t0 = time.perf_counter()
            status = 0
            code = "EXC"
            try:
                if cfg["method"] == "POST":
                    r = session.post(base_url + cfg["path"], json=cfg["body"], headers=headers,
                                     timeout=timeout_sec)
                else:
                    r = session.get(base_url + cfg["path"], params=cfg.get("params"), headers=headers,
                                    timeout=timeout_sec)
                status = r.status_code
                try:
                    code = str(r.json().get("code"))
                except Exception:  # noqa: BLE001
                    code = "NON_JSON"
            except Exception:  # noqa: BLE001
                status = 0
                code = "EXC"
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            local_records.append((elapsed_ms, status, code))
        session.close()
        with lock:
            records.extend(local_records)
        if idx == 0:
            deadline_holder["wall"] = time.perf_counter() - start

    t_all = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
        list(pool.map(worker, range(concurrency)))
    wall = time.perf_counter() - t_all

    total = len(records)
    success = [r for r in records if r[1] == 200 and r[2] == "0"]
    rate_limited = [r for r in records if r[1] == 429 or r[2] == "RATE_429"]
    other_errors = [r for r in records if not (r[1] == 200 and r[2] == "0") and r not in rate_limited]
    status_dist: dict[str, int] = {}
    for _, st, _ in records:
        status_dist[str(st)] = status_dist.get(str(st), 0) + 1

    result = {
        "scenario": scenario,
        "concurrency": concurrency,
        "duration_sec": round(wall, 2),
        "total": total,
        "success": len(success),
        "rateLimited": len(rate_limited),
        "otherErrors": len(other_errors),
        "qps_total": round(total / wall, 2) if wall > 0 else 0.0,
        "qps_success": round(len(success) / wall, 2) if wall > 0 else 0.0,
        "errorRate": round((len(rate_limited) + len(other_errors)) / total, 4) if total else 0.0,
        "statusDist": status_dist,
        "latencyMsSuccess": stats([r[0] for r in success]),
        "latencyMsAll": stats([r[0] for r in records]),
        "startedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8099")
    ap.add_argument("--secret", required=True)
    ap.add_argument("--concurrency", default="10,20,50")
    ap.add_argument("--duration", type=float, default=10.0)
    ap.add_argument("--scenarios", default="single_shard,cross_shard_count,binding_join")
    ap.add_argument("--timeout", type=float, default=30.0)
    ap.add_argument("--out", required=True)
    ap.add_argument("--csv", default="")
    args = ap.parse_args()

    levels = [int(x) for x in args.concurrency.split(",") if x.strip()]
    scenarios = [x.strip() for x in args.scenarios.split(",") if x.strip()]
    results = []
    for conc in levels:
        for sc in scenarios:
            print(f"[perf] conc={conc} scenario={sc} duration={args.duration}s ...", flush=True)
            r = run_scenario(args.base_url, args.secret, sc, conc, args.duration, args.timeout)
            print(f"[perf]   total={r['total']} success={r['success']} 429={r['rateLimited']} "
                  f"otherErr={r['otherErrors']} QPS={r['qps_success']} "
                  f"P95={r['latencyMsSuccess']['p95']}ms P99={r['latencyMsSuccess']['p99']}ms", flush=True)
            results.append(r)

    out = {"meta": {"baseUrl": args.base_url, "levels": levels, "scenarios": scenarios,
                    "durationSec": args.duration, "tool": "python-threading（本机未安装 JMeter，降级）",
                    "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S")},
           "results": results}
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.csv:
        fields = ["concurrency", "scenario", "duration_sec", "total", "success", "rateLimited",
                  "otherErrors", "qps_success", "errorRate", "p50", "p95", "p99", "max"]
        with open(args.csv, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            for r in results:
                lat = r["latencyMsSuccess"]
                w.writerow({
                    "concurrency": r["concurrency"], "scenario": r["scenario"],
                    "duration_sec": r["duration_sec"], "total": r["total"], "success": r["success"],
                    "rateLimited": r["rateLimited"], "otherErrors": r["otherErrors"],
                    "qps_success": r["qps_success"], "errorRate": r["errorRate"],
                    "p50": lat["p50"], "p95": lat["p95"], "p99": lat["p99"], "max": lat["max"],
                })
    return 0


if __name__ == "__main__":
    raise SystemExit(main())