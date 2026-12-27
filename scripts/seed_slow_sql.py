#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""seed_slow_sql.py — 慢 SQL 复现造数（T-23 / D-51）：把 4 片 t_order_n 各补到 target 行（默认 50,000）。

用法：
  py -3.11 scripts/seed_slow_sql.py --target 50000
说明：
  - 直连 2 个主库（m0: t_order_0/1，m1: t_order_2/3）批量 INSERT IGNORE（每批 2000 行）。
  - id 区间 20_000_000*(shard+1)+k+1，user_id % 4 == shard，created_at 覆盖 2026-11-01 ~ 2026-12-25，
    status 以 PAID 为主（S-2 慢查询可命中足够行），创建索引前无二级索引（S-1/S-2/S-3 全表扫）。
"""
from __future__ import annotations

import argparse
import random
import sys
import time
from datetime import datetime, timedelta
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
HOLDER = [(0, M0, "ds_a"), (1, M0, "ds_a"), (2, M1, "ds_b"), (3, M1, "ds_b")]
STATUS = ["PAID", "PAID", "PAID", "PAID", "PAID", "CREATED", "SENT", "DONE"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", type=int, default=50000)
    ap.add_argument("--batch", type=int, default=2000)
    args = ap.parse_args()
    t0 = time.time()
    rnd = random.Random(20261226)
    for shard, port, db in HOLDER:
        c = pymysql.connect(host=HOST, port=port, user=USER, password=PWD, database=db, charset="utf8mb4", autocommit=True)
        try:
            with c.cursor() as cur:
                # shard 来自模块顶部写死的 HOLDER 元组（0..3），非外部输入
                sql_cnt = f"SELECT COUNT(*) FROM t_order_{shard}"
                cur.execute(sql_cnt)
                have = int(cur.fetchone()[0])
                need = max(0, args.target - have)
                start_k = 1_000_000  # 与 init/seed_orders 的 id 区间不重叠
                done = 0
                base_dt = datetime(2026, 11, 1, 0, 0, 0)
                while done < need:
                    n = min(args.batch, need - done)
                    rows = []
                    for j in range(n):
                        k = start_k + done + j
                        uid = shard + 4 * (300000 + k)
                        oid = 20_000_000 * (shard + 1) + k + 1
                        created = base_dt + timedelta(minutes=rnd.randint(0, 54 * 24 * 60))
                        rows.append((oid, f"SLOW-{shard}-{k:07d}", uid, round(rnd.uniform(10, 999), 2),
                                     STATUS[rnd.randint(0, len(STATUS) - 1)], f"SKU-{rnd.randint(0, 9)}", 1, created))
                    cur.executemany(
                        f"INSERT IGNORE INTO t_order_{shard}(id, order_no, user_id, amount, status, sku, qty, created_at) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", rows)
                    done += n
                cur.execute(sql_cnt)
                final = int(cur.fetchone()[0])
                print(f"[seed_slow_sql] {db}.t_order_{shard}: {have} → {final}（新增 {done}）")
        finally:
            c.close()
    print(f"[seed_slow_sql] 完成，目标 {args.target} 行/片，耗时 {time.time() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())