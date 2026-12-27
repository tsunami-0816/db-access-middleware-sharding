#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""slow_sql_opt.py — 3 条慢 SQL 的 EXPLAIN / 耗时 前后对比 + 补索引（T-23 / D-52 / C22）。

用法：
  py -3.11 scripts/slow_sql_opt.py --measure                 # 只测（优化前）
  py -3.11 scripts/slow_sql_opt.py --add-indexes --measure   # 补 3 个索引后再测（优化后）
  py -3.11 scripts/slow_sql_opt.py --add-indexes --measure --out 06_冒烟/evidence/slow_sql_opt.json
索引（4 片 × 各 1 份）：
  idx_created_at (created_at) / idx_status_amount (status, amount) / idx_created_user (created_at, user_id)
3 条慢 SQL（每片逐片跑）：
  S-1 created_at 范围：SELECT * FROM t_order WHERE created_at >= '2026-12-20 00:00:00' AND created_at < '2026-12-21 00:00:00'
  S-2 status + ORDER BY amount：SELECT id, order_no, amount FROM t_order WHERE status = 'PAID' ORDER BY amount DESC LIMIT 20
  S-3 created_at + GROUP BY user_id：SELECT user_id, SUM(amount) FROM t_order WHERE created_at >= '2026-12-01' GROUP BY user_id
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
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
PWD = ENV.get("DBAM_DB_PASSWORD", "dbam_pass_2026")
M0 = int(ENV.get("DBAM_DB_M0_PORT", "3311"))
M1 = int(ENV.get("DBAM_DB_M1_PORT", "3312"))
HOLDER = [(0, M0, "ds_a"), (1, M0, "ds_a"), (2, M1, "ds_b"), (3, M1, "ds_b")]

SLOW_SQLS = {
    "S-1": "SELECT * FROM t_order WHERE created_at >= '2026-12-20 00:00:00' AND created_at < '2026-12-21 00:00:00'",
    "S-2": "SELECT id, order_no, amount FROM t_order WHERE status = 'PAID' ORDER BY amount DESC LIMIT 20",
    "S-3": "SELECT user_id, SUM(amount) FROM t_order WHERE created_at >= '2026-12-01' GROUP BY user_id",
}
INDEXES = [
    ("idx_created_at", "(created_at)"),
    ("idx_status_amount", "(status, amount)"),
    ("idx_created_user", "(created_at, user_id)"),
]


def add_indexes():
    for shard, port, db in HOLDER:
        c = pymysql.connect(host=HOST, port=port, user="dbam", password=PWD, database=db, charset="utf8mb4", autocommit=True)
        try:
            with c.cursor() as cur:
                for name, cols in INDEXES:
                    try:
                        cur.execute(f"ALTER TABLE t_order_{shard} ADD INDEX {name} {cols}")
                        print(f"[slow_sql_opt] {db}.t_order_{shard} ADD INDEX {name} OK")
                    except Exception as ex:  # noqa: BLE001
                        if "Duplicate key name" in str(ex) or "1061" in str(ex):
                            print(f"[slow_sql_opt] {db}.t_order_{shard} {name} 已存在，跳过")
                        else:
                            print(f"[slow_sql_opt] {db}.t_order_{shard} {name} 失败: {ex}")
        finally:
            c.close()


def measure_one(c, table: str, sql: str, runs: int = 3):
    # 修复-Q015（第7步联调）：慢 SQL 文本按逻辑表 t_order 书写，直连 MySQL 需改写到物理分表 t_order_{n}
    phys_sql = re.sub(r"\bt_order\b", table, sql)
    with c.cursor() as cur:
        cur.execute("EXPLAIN " + phys_sql)
        cols = [d[0] for d in cur.description]
        row = dict(zip(cols, cur.fetchone()))
        times = []
        for _ in range(runs):
            t0 = time.perf_counter()
            cur.execute(phys_sql)
            cur.fetchall()
            times.append(round((time.perf_counter() - t0) * 1000, 1))
    return {"type": row.get("type"), "key": row.get("key"), "rows": row.get("rows"), "Extra": row.get("Extra"),
            "medianMs": round(statistics.median(times), 1), "runsMs": times}


def main() -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--add-indexes", action="store_true")
    ap.add_argument("--measure", action="store_true")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    if args.add_indexes:
        add_indexes()
    if not args.measure:
        return 0
    result = {}
    for key, sql in SLOW_SQLS.items():
        per_table = {}
        for shard, port, db in HOLDER:
            c = pymysql.connect(host=HOST, port=port, user="dbam", password=PWD, database=db, charset="utf8mb4")
            try:
                per_table[f"{db}.t_order_{shard}"] = measure_one(c, f"t_order_{shard}", sql)
            finally:
                c.close()
        medians = [v["medianMs"] for v in per_table.values()]
        result[key] = {"sql": sql, "tables": per_table, "avgMedianMs": round(statistics.mean(medians), 1)}
        print(f"\n[{key}] {sql}")
        for t, m in per_table.items():
            print(f"  {t:<20} type={m['type']:<6} key={str(m['key']):<18} rows={m['rows']:<8} medianMs={m['medianMs']:<8} Extra={m['Extra']}")
        print(f"  4 片平均中位耗时 = {result[key]['avgMedianMs']} ms")
    if args.out:
        outp = Path(args.out)
        if not outp.is_absolute():
            outp = ROOT / args.out
        outp.parent.mkdir(parents=True, exist_ok=True)
        outp.write_text(json.dumps({"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "result": result}, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n[slow_sql_opt] 已写 {outp}")
    return 0


if __name__ == "__main__":
    sys.exit(main())