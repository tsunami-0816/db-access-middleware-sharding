# -*- coding: utf-8 -*-
"""init_db.py · db-access-middleware-sharding (D-02 / D-18)

幂等建库建表：4 个 MySQL 实例 → ds_a / ds_b 分片表 + db_audit 审计表 + shadow_db 影子库。
用法：
  py -3.11 scripts/init_db.py                 # 只建库建表（幂等）
  py -3.11 scripts/init_db.py --seed both     # 建表 + 向 4 实例灌同一份静态种子快照（m0→s0 同批、m1→s1 同批；非实时复制）
  py -3.11 scripts/init_db.py --check         # 只统计各实例表数量并打印
说明：从库（s0/s1）数据来自 --seed both 的静态快照，不是真实 binlog 复制（基线诚实边界）。
"""
from __future__ import annotations

import argparse
import os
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
ROOT_PWD = ENV.get("DBAM_DB_ROOT_PASSWORD", "dbam_root_2026")
USER = "dbam"
PWD = ENV.get("DBAM_DB_PASSWORD", "dbam_pass_2026")
INSTANCES = {
    "m0": int(ENV.get("DBAM_DB_M0_PORT", "3311")),
    "m1": int(ENV.get("DBAM_DB_M1_PORT", "3312")),
    "s0": int(ENV.get("DBAM_DB_S0_PORT", "3313")),
    "s1": int(ENV.get("DBAM_DB_S1_PORT", "3314")),
}

ORDER_COLS = """  id BIGINT NOT NULL COMMENT '雪花主键',
  order_no VARCHAR(40) NOT NULL,
  event_id VARCHAR(64) NULL COMMENT 'M5 幂等键（Kafka 事件）',
  user_id BIGINT NOT NULL COMMENT '分片键 user_id % 4',
  amount DECIMAL(12,2) NOT NULL,
  status VARCHAR(16) NOT NULL DEFAULT 'CREATED',
  sku VARCHAR(64) NULL,
  qty INT NULL,
  remark VARCHAR(255) NULL,
  shadow TINYINT(1) NOT NULL DEFAULT 0 COMMENT '影子规则标记列（!SHADOW 用）',
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_order_no (order_no),
  UNIQUE KEY uk_event_id (event_id)"""


def order_ddl(n: int, shadow: bool = False) -> str:
    extra = ",\n  sync_time DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)" if shadow else ""
    return f"CREATE TABLE IF NOT EXISTS t_order_{n} (\n{ORDER_COLS}{extra}\n) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci"


def order_item_ddl(n: int, shadow: bool = False) -> str:
    extra = ",\n  sync_time DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)" if shadow else ""
    return (
        f"CREATE TABLE IF NOT EXISTS t_order_item_{n} (\n"
        "  id BIGINT NOT NULL,\n  order_id BIGINT NOT NULL,\n  user_id BIGINT NOT NULL COMMENT '分片键（绑定表同键）',\n"
        "  sku VARCHAR(64) NOT NULL,\n  qty INT NOT NULL,\n  price DECIMAL(12,2) NOT NULL,\n"
        f"  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3){extra},\n"
        "  PRIMARY KEY (id),\n  KEY idx_order_id (order_id)\n"
        ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
    )


AUDIT_DDL = [
    """CREATE TABLE IF NOT EXISTS t_sql_audit (
  id BIGINT NOT NULL AUTO_INCREMENT,
  trace_id VARCHAR(40) NOT NULL,
  operator VARCHAR(64) NOT NULL,
  role VARCHAR(16) NOT NULL,
  sql_type VARCHAR(16) NOT NULL,
  sql_digest VARCHAR(512) NOT NULL,
  hit_shards VARCHAR(128) NULL,
  elapsed_ms INT NOT NULL DEFAULT 0,
  row_count INT NOT NULL DEFAULT 0,
  limited TINYINT(1) NOT NULL DEFAULT 0,
  rate_limited TINYINT(1) NOT NULL DEFAULT 0,
  degraded TINYINT(1) NOT NULL DEFAULT 0,
  status VARCHAR(16) NOT NULL,
  error_code VARCHAR(64) NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id), KEY idx_operator_time (operator, created_at), KEY idx_created_at (created_at), KEY idx_trace (trace_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS t_slow_sql (
  id BIGINT NOT NULL AUTO_INCREMENT,
  trace_id VARCHAR(40) NOT NULL,
  operator VARCHAR(64) NULL,
  sql_digest VARCHAR(512) NOT NULL,
  sql_type VARCHAR(16) NULL,
  hit_shards VARCHAR(128) NULL,
  elapsed_ms INT NOT NULL,
  pool_wait_ms INT NOT NULL DEFAULT 0,
  row_count INT NOT NULL DEFAULT 0,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id), KEY idx_created_at (created_at), KEY idx_elapsed (elapsed_ms)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS t_dlq (
  id BIGINT NOT NULL AUTO_INCREMENT,
  topic VARCHAR(64) NOT NULL,
  partition_no INT NULL,
  offset_no BIGINT NULL,
  event_id VARCHAR(64) NULL,
  payload TEXT NULL,
  error_msg VARCHAR(512) NULL,
  retry_count INT NOT NULL DEFAULT 0,
  status VARCHAR(16) NOT NULL DEFAULT 'PENDING',
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  replayed_at DATETIME(3) NULL,
  PRIMARY KEY (id), KEY idx_status (status), KEY idx_event (event_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
]


def connect(port: int, user: str = "root", password: str | None = None, db: str | None = None):
    return pymysql.connect(host=HOST, port=port, user=user, password=ROOT_PWD if password is None else password,
                           database=db, charset="utf8mb4", autocommit=True)


def create_schema() -> int:
    total = 0
    # m0 / s0: ds_a 分片 0,1
    for name in ("m0", "s0"):
        conn = connect(INSTANCES[name])
        with conn.cursor() as cur:
            cur.execute("CREATE DATABASE IF NOT EXISTS ds_a CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci")
            cur.execute("GRANT ALL PRIVILEGES ON ds_a.* TO 'dbam'@'%'")
            cur.execute("GRANT ALL PRIVILEGES ON shadow_db.* TO 'dbam'@'%'")
            cur.execute("FLUSH PRIVILEGES")
            cur.execute("USE ds_a")
            for n in (0, 1):
                cur.execute(order_ddl(n))
                cur.execute(order_item_ddl(n))
                total += 2
        conn.close()
    # m1: ds_b 分片 2,3 + db_audit
    conn = connect(INSTANCES["m1"])
    with conn.cursor() as cur:
        cur.execute("CREATE DATABASE IF NOT EXISTS ds_b CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci")
        cur.execute("CREATE DATABASE IF NOT EXISTS db_audit CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci")
        for db in ("ds_b", "db_audit", "shadow_db"):
            cur.execute(f"GRANT ALL PRIVILEGES ON {db}.* TO 'dbam'@'%'")
        cur.execute("FLUSH PRIVILEGES")
        cur.execute("USE ds_b")
        for n in (2, 3):
            cur.execute(order_ddl(n))
            cur.execute(order_item_ddl(n))
            total += 2
        cur.execute("USE db_audit")
        for ddl in AUDIT_DDL:
            cur.execute(ddl)
            total += 1
    conn.close()
    # s1: ds_b 分片 2,3 + shadow_db
    conn = connect(INSTANCES["s1"])
    with conn.cursor() as cur:
        cur.execute("CREATE DATABASE IF NOT EXISTS ds_b CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci")
        cur.execute("CREATE DATABASE IF NOT EXISTS shadow_db CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci")
        for db in ("ds_b", "shadow_db"):
            cur.execute(f"GRANT ALL PRIVILEGES ON {db}.* TO 'dbam'@'%'")
        cur.execute("FLUSH PRIVILEGES")
        cur.execute("USE ds_b")
        for n in (2, 3):
            cur.execute(order_ddl(n))
            cur.execute(order_item_ddl(n))
            total += 2
        cur.execute("USE shadow_db")
        for n in range(4):
            cur.execute(order_ddl(n, shadow=True))
            cur.execute(order_item_ddl(n, shadow=True))
            total += 2
    conn.close()
    return total


def seed_rows(shard: int, per_shard: int = 250, base: int = 0):
    """确定性种子：user_id % 4 == shard；order/order_item 同 user_id。"""
    orders, items = [], []
    t0 = datetime(2026, 10, 1, 8, 0, 0)
    for i in range(base, base + per_shard):
        uid = shard + 4 * (1000 + i)          # uid % 4 == shard
        oid = 1_000_000 * (shard + 1) + i + 1
        amount = round(10 + (i * 37) % 500 + 0.5, 2)
        status = ("CREATED", "PAID", "SENT", "DONE")[i % 4]
        created = t0 + timedelta(hours=i * 3 % (24 * 60))
        orders.append((oid, f"NO-{shard}-{i:06d}", uid, amount, status, f"SKU-{i % 10}", 1 + i % 3, created))
        items.append((oid + 5_000_000, oid, uid, f"SKU-{i % 10}", 1 + i % 3, amount, created))
    return orders, items


SEED_ORDER_SQL = ("INSERT IGNORE INTO t_order_{n}(id, order_no, user_id, amount, status, sku, qty, created_at) "
                  "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)")
SEED_ITEM_SQL = ("INSERT IGNORE INTO t_order_item_{n}(id, order_id, user_id, sku, qty, price, created_at) "
                 "VALUES (%s,%s,%s,%s,%s,%s,%s)")


SHARDS = {"m0": (0, 1), "s0": (0, 1), "m1": (2, 3), "s1": (2, 3)}


def seed(pairs: list[tuple[str, str]], per_shard: int = 250) -> int:
    """pairs = [(实例, 库名)]；同一份数据同时写入主/从（静态快照）。每实例只写自己承载的分片。"""
    total = 0
    for inst, db in pairs:
        conn = connect(INSTANCES[inst], db=db)
        with conn.cursor() as cur:
            for shard in SHARDS[inst]:
                orders, items = seed_rows(shard, per_shard)
                cur.executemany(SEED_ORDER_SQL.format(n=shard), orders)
                cur.executemany(SEED_ITEM_SQL.format(n=shard), items)
                total += len(orders)
        conn.close()
    return total


def check() -> None:
    for name, port in INSTANCES.items():
        conn = connect(port)
        with conn.cursor() as cur:
            cur.execute("SELECT table_schema, COUNT(*) FROM information_schema.tables WHERE table_schema IN ('ds_a','ds_b','db_audit','shadow_db') GROUP BY table_schema")
            rows = cur.fetchall()
            cur.execute("SELECT 1")
        print(f"  {name}:{port} -> " + ", ".join(f"{s}.{c} 表" for s, c in rows))
        conn.close()


def main() -> int:
    ap = argparse.ArgumentParser(description="dbam init_db (幂等建库建表 + 静态快照灌数)")
    ap.add_argument("--seed", choices=["none", "both"], default="none", help="both = 4 实例灌同一份 1000 条种子")
    ap.add_argument("--per-shard", type=int, default=250)
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    if args.check:
        check()
        return 0
    created = create_schema()
    print(f"[init_db] 4 实例 12 张分片表 + 3 张审计表 + 8 张影子表 OK（本次执行 DDL {created} 条）")
    if args.seed == "both":
        n = seed([("m0", "ds_a"), ("s0", "ds_a"), ("m1", "ds_b"), ("s1", "ds_b")], args.per_shard)
        print(f"[init_db] --seed both：每个实例 {n} 行 t_order + {n} 行 t_order_item（静态快照，非实时复制）")
    check()
    return 0


if __name__ == "__main__":
    sys.exit(main())