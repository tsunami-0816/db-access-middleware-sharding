#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""shard_stats.py — 4 片分布统计（T-04 / C04）：t_order / t_order_item 各片行数 + 占比 + 均匀度判定。

用法：py -3.11 scripts/shard_stats.py [--tolerance 0.05]
判定：每片行数与均值偏差 ≤ tolerance（默认 5%）→ rc=0，否则 rc=1。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pymysql

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / "05_代码" / ".env"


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


ENV = load_env()
HOST = ENV.get("DBAM_DB_HOST", "127.0.0.1")
USER = "dbam"
PWD = ENV.get("DBAM_DB_PASSWORD", "dbam_pass_2026")
M0 = int(ENV.get("DBAM_DB_M0_PORT", "3311"))
M1 = int(ENV.get("DBAM_DB_M1_PORT", "3312"))
SHARDS = [(0, M0, "ds_a"), (1, M0, "ds_a"), (2, M1, "ds_b"), (3, M1, "ds_b")]


ALLOWED_TABLES = frozenset(f"{lg}_{n}" for lg in ("t_order", "t_order_item") for n in range(4))


def count_table(port: int, db: str, table: str) -> int:
    # 表名只允许 4 片逻辑表固定白名单（t_order_0..3 / t_order_item_0..3），拒绝任何其它输入 → 不存在拼接注入面
    if table not in ALLOWED_TABLES:
        raise ValueError(f"table not allowed: {table}")
    c = pymysql.connect(host=HOST, port=port, user=USER, password=PWD, database=db, charset="utf8mb4")
    try:
        with c.cursor() as cur:
            sql = f"SELECT COUNT(*) FROM {table}"
            cur.execute(sql)
            return int(cur.fetchone()[0])
    finally:
        c.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tolerance", type=float, default=0.05)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    result = {}
    even = True
    for logical in ("t_order", "t_order_item"):
        rows = []
        for n, port, db in SHARDS:
            cnt = count_table(port, db, f"{logical}_{n}")
            rows.append({"shard": f"{db}.{logical}_{n}", "instance": "m0" if port == M0 else "m1", "port": port, "rows": cnt})
        total = sum(r["rows"] for r in rows) or 1
        mean = total / 4.0
        for r in rows:
            r["pct"] = round(r["rows"] * 100.0 / total, 1)
            r["dev"] = round((r["rows"] - mean) / mean, 4) if mean else 0.0
            if abs(r["dev"]) > args.tolerance:
                even = False
        result[logical] = {"total": total, "mean": round(mean, 1), "shards": rows}
        if not args.json:
            print(f"[{logical}] total={total} mean={mean:.1f}")
            for r in rows:
                print(f"  {r['shard']:<22} rows={r['rows']:<8} pct={r['pct']}% dev={r['dev']:+.2%}")
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("均匀度判定：" + ("PASS（每片偏差 ≤ %.0f%%）" % (args.tolerance * 100) if even else "FAIL（存在偏差 > %.0f%% 的分片）" % (args.tolerance * 100)))
    return 0 if even else 1


if __name__ == "__main__":
    sys.exit(main())