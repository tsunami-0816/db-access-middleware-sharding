#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""pipeline_drill.py — 管道演练：生产 → 消费 → 指标对账（T-21 / C16 / C20）。

用法：
  py -3.11 scripts/pipeline_drill.py --count 10000 --dup 100 --bad 5
  py -3.11 scripts/pipeline_drill.py --count 200 --dup 0 --bad 0 --total-timeout 120   # 小规模冒烟
流程：
  1) 取 admin token（POST /api/auth/token）
  2) 读演练前 /api/pipeline/metrics 基线（consumedTotal / insertedTotal / duplicateSkipped / dlqCount）
  3) 调 produce_events.py 生产 count + dup + bad 条
  4) 轮询 /api/pipeline/metrics 直到 consumed 增量 ≥ 计划条数 或超时
  5) 直连 MySQL 统计本次写入行数 insertedRows（t_order_0..3 里 event_id LIKE 'evt-<run>-%'）
  6) 打印汇总 JSON：{produced, consumed, inserted, duplicateSkipped, dlq, insertedRows, lost}；lost=0 → rc 0
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pymysql

PROJ = Path(__file__).resolve().parents[1]
ENV_FILE = PROJ / "05_代码" / ".env"
PRODUCE = Path(__file__).resolve().parent / "produce_events.py"


def load_env() -> dict:
    env = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def http(method: str, url: str, body: dict | None = None, token: str | None = None, timeout: int = 15):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as he:
        try:
            return he.code, json.loads(he.read().decode("utf-8", "replace"))
        except Exception:  # noqa: BLE001
            return he.code, {"code": "HTTP_" + str(he.code)}
    except Exception as ex:  # noqa: BLE001
        return 0, {"code": "NET_ERROR", "message": str(ex)}


def main() -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8099")
    ap.add_argument("--count", type=int, default=10000)
    ap.add_argument("--dup", type=int, default=100)
    ap.add_argument("--bad", type=int, default=5)
    ap.add_argument("--run-id", default="")
    ap.add_argument("--total-timeout", type=int, default=600)
    ap.add_argument("--poll-interval", type=float, default=2.0)
    args = ap.parse_args()
    env = load_env()
    base = args.base_url.rstrip("/")
    run_id = args.run_id or time.strftime("%m%d%H%M%S")

    code, r = http("POST", base + "/api/auth/token", {"operator": "drill", "role": "admin", "secret": env.get("DBAM_TOKEN_SECRET", "")})
    if code != 200:
        print("[drill] 取 token 失败:", r)
        return 1
    token = r["data"]["token"]

    _, m0 = http("GET", base + "/api/pipeline/metrics", token=token)
    b = m0.get("data") or {}
    b_consumed = int(b.get("consumedTotal", 0))
    b_inserted = int(b.get("insertedTotal", 0))
    b_dup = int(b.get("duplicateSkipped", 0))
    b_dlq = int(b.get("dlqCount", 0))

    planned = args.count + min(args.dup, args.count) + args.bad
    t0 = time.time()
    p = subprocess.run([sys.executable, str(PRODUCE), "--count", str(args.count), "--dup", str(args.dup),
                        "--bad", str(args.bad), "--run-id", run_id], capture_output=True, text=True, encoding="utf-8", errors="replace")
    print((p.stdout or "").strip())
    if p.returncode != 0:
        print((p.stderr or "").strip()[-500:])
        return 1

    consumed_delta = 0
    last = {}
    while time.time() - t0 < args.total_timeout:
        _, mm = http("GET", base + "/api/pipeline/metrics", token=token)
        last = mm.get("data") or {}
        consumed_delta = int(last.get("consumedTotal", 0)) - b_consumed
        if consumed_delta >= planned:
            break
        time.sleep(args.poll_interval)
    inserted_delta = int(last.get("insertedTotal", 0)) - b_inserted
    dup_delta = int(last.get("duplicateSkipped", 0)) - b_dup
    dlq_delta = int(last.get("dlqCount", 0)) - b_dlq

    # 直连 MySQL 数实际落库行数（Q-017 强化断言：行数 / 唯一 event_id / 重复行）
    inserted_rows = 0
    distinct_event_ids = 0
    db_query_ok = True
    try:
        host = env.get("DBAM_DB_HOST", "127.0.0.1")
        pwd = env.get("DBAM_DB_PASSWORD", "dbam_pass_2026")
        m0p = int(env.get("DBAM_DB_M0_PORT", "3311"))
        m1p = int(env.get("DBAM_DB_M1_PORT", "3312"))
        for port, db, shards in ((m0p, "ds_a", (0, 1)), (m1p, "ds_b", (2, 3))):
            c = pymysql.connect(host=host, port=port, user="dbam", password=pwd, database=db, charset="utf8mb4")
            try:
                with c.cursor() as cur:
                    for s in shards:  # s 来自上面写死的分片元组 (0,1)/(2,3)，非外部输入
                        sql_cnt = f"SELECT COUNT(*), COUNT(DISTINCT event_id) FROM t_order_{s} WHERE event_id LIKE %s"
                        cur.execute(sql_cnt, (f"evt-{run_id}-%",))
                        total_s, distinct_s = cur.fetchone()
                        inserted_rows += int(total_s)
                        distinct_event_ids += int(distinct_s)
            finally:
                c.close()
    except Exception as ex:  # noqa: BLE001
        db_query_ok = False
        print("[drill] 直连统计 insertedRows 失败:", ex)

    duplicate_rows = max(0, inserted_rows - distinct_event_ids)
    expected_duplicates = min(args.dup, args.count)
    summary = {
        "runId": run_id,
        "produced": planned,
        "consumed": consumed_delta,
        "inserted": inserted_delta,
        "duplicateSkipped": dup_delta,
        "dlq": dlq_delta,
        "insertedRows": inserted_rows,
        "distinctEventIds": distinct_event_ids,
        "duplicateRows": duplicate_rows,
        "expectedRows": args.count,
        "expectedDuplicates": expected_duplicates,
        "lost": max(0, planned - consumed_delta),
        "elapsedSec": round(time.time() - t0, 1),
        "metrics": last,
    }
    print(json.dumps(summary, ensure_ascii=False))
    ok = (
        db_query_ok
        and summary["lost"] == 0
        and consumed_delta >= planned
        and inserted_rows == args.count
        and distinct_event_ids == args.count
        and duplicate_rows == 0
        and inserted_delta == args.count
        and dlq_delta >= args.bad
    )
    print("[drill] " + ("PASS" if ok else "FAIL")
          + f"（produced={planned} consumed={consumed_delta} insertedRows={inserted_rows} "
            f"distinct={distinct_event_ids} duplicateRows={duplicate_rows} dupSkipped={dup_delta} "
            f"dlq={dlq_delta} lost={summary['lost']}）")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())