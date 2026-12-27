#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""seed_orders.py — 均匀造数（T-04 / D-05 / C04）。

按 user_id % 4 均匀写 4 个分片（每片 total/4 条，±1），同时写入主库（m0: 0/1, m1: 2/3）与静态快照从库（s0: 0/1, s1: 2/3），
幂等（INSERT IGNORE，固定 id 区间 9_000_000*(shard+1)）。
用法：py -3.11 scripts/seed_orders.py --total 1000
"""
from __future__ import annotations

import argparse
import random
import sys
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
PORTS = {
    "m0": int(ENV.get("DBAM_DB_M0_PORT", "3311")),
    "m1": int(ENV.get("DBAM_DB_M1_PORT", "3312")),
    "s0": int(ENV.get("DBAM_DB_S0_PORT", "3313")),
    "s1": int(ENV.get("DBAM_DB_S1_PORT", "3314")),
}
HOLDER = {"m0": ("ds_a", (0, 1)), "s0": ("ds_a", (0, 1)), "m1": ("ds_b", (2, 3)), "s1": ("ds_b", (2, 3))}
STATUS = ["CREATED", "PAID", "SENT", "DONE"]


def conn(inst: str):
    db, _ = HOLDER[inst]
    return pymysql.connect(host=HOST, port=PORTS[inst], user=USER, password=PWD, database=db, charset="utf8mb4", autocommit=True)


def rows_for(shard: int, n: int, rnd: random.Random):
    orders, items = [], []
    t0 = datetime(2026, 12, 1, 0, 0, 0)
    for i in range(n):
        uid = shard + 4 * (100000 + i)
        oid = 9_000_000 * (shard + 1) + i + 1
        amount = round(rnd.uniform(10, 999), 2)
        status = STATUS[i % 4]
        created = t0 + timedelta(minutes=rnd.randint(0, 25 * 24 * 60))
        sku = f"SKU-{i % 10}"
        orders.append((oid, f"SEED-{shard}-{i:06d}", uid, amount, status, sku, 1 + i % 3, created))
        items.append((oid + 50_000_000, oid, uid, sku, 1 + i % 3, amount, created))
    return orders, items


def main() -> int:
    ap = argparse.ArgumentParser(description="dbam seed_orders 均匀造数")
    ap.add_argument("--total", type=int, default=1000, help="订单总数（4 片均分）")
    ap.add_argument("--seed", type=int, default=20261226, help="随机种子")
    args = ap.parse_args()
    rnd = random.Random(args.seed)
    per = args.total // 4
    rem = args.total % 4
    counts = [per + (1 if s < rem else 0) for s in range(4)]
    data = {s: rows_for(s, counts[s], rnd) for s in range(4)}
    for inst, (db, shards) in HOLDER.items():
        c = conn(inst)
        with c.cursor() as cur:
            for s in shards:
                orders, items = data[s]
                cur.executemany("INSERT IGNORE INTO t_order_{}(id, order_no, user_id, amount, status, sku, qty, created_at) "
                                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)".format(s), orders)
                cur.executemany("INSERT IGNORE INTO t_order_item_{}(id, order_id, user_id, sku, qty, price, created_at) "
                                "VALUES (%s,%s,%s,%s,%s,%s,%s)".format(s), items)
        c.close()
    print(f"[seed_orders] 目标 total={args.total}，每片目标 {counts}；已写入 4 实例（主库 + 静态快照从库）")
    print("下一步：py -3.11 scripts/shard_stats.py 查看 4 片实际行数与均匀度")
    return 0


if __name__ == "__main__":
    sys.exit(main())