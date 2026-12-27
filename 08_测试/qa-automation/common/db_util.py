#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""直连项目 MySQL 四实例的只读断言助手（L3/L4 用）。"""
from __future__ import annotations

import pymysql


class DbHelper:
    HOLDERS = {
        "m0": ("ds_a", (0, 1), "DBAM_DB_M0_PORT", 3311),
        "m1": ("ds_b", (2, 3), "DBAM_DB_M1_PORT", 3312),
        "s0": ("ds_a", (0, 1), "DBAM_DB_S0_PORT", 3313),
        "s1": ("shadow_db", (0, 1), "DBAM_DB_S1_PORT", 3314),
    }

    def __init__(self, env: dict):
        self.host = env.get("DBAM_DB_HOST", "127.0.0.1")
        self.user = "dbam"
        self.password = env.get("DBAM_DB_PASSWORD", "dbam_pass_2026")
        self.ports = {
            "m0": int(env.get("DBAM_DB_M0_PORT", 3311)),
            "m1": int(env.get("DBAM_DB_M1_PORT", 3312)),
            "s0": int(env.get("DBAM_DB_S0_PORT", 3313)),
            "s1": int(env.get("DBAM_DB_S1_PORT", 3314)),
        }

    def connect(self, inst: str, database: str | None = None, port: int | None = None):
        default_db = self.HOLDERS.get(inst, ("ds_a", (), "", 3311))[0]
        return pymysql.connect(
            host=self.host,
            port=port if port is not None else self.ports[inst],
            user=self.user,
            password=self.password,
            database=database if database is not None else default_db,
            charset="utf8mb4",
            autocommit=True,
        )

    def query(self, inst: str, sql: str, params=(), database: str | None = None):
        conn = self.connect(inst, database=database)
        try:
            with conn.cursor() as cur:
                cur.execute(sql, params if params else None)
                return cur.fetchall()
        finally:
            conn.close()

    def execute(self, inst: str, sql: str, params=(), database: str | None = None) -> int:
        """执行测试夹具用 SQL（仅用于构造/清理测试自己的隔离数据）。"""
        conn = self.connect(inst, database=database)
        try:
            with conn.cursor() as cur:
                return cur.execute(sql, params if params else None)
        finally:
            conn.close()

    def scalar(self, inst: str, sql: str, params=(), database: str | None = None):
        rows = self.query(inst, sql, params, database)
        return rows[0][0] if rows else None

    def shard_counts(self) -> dict[int, int]:
        """返回主库 4 张物理分表的行数：t_order_0..3。"""
        out: dict[int, int] = {}
        for inst, db, shards in (("m0", "ds_a", (0, 1)), ("m1", "ds_b", (2, 3))):
            for n in shards:
                out[n] = int(self.scalar(inst, f"SELECT COUNT(*) FROM t_order_{n}", database=db))
        return out

    def total_orders(self) -> int:
        return sum(self.shard_counts().values())

    def event_rows(self, run_id: str) -> int:
        total = 0
        for inst, db, shards in (("m0", "ds_a", (0, 1)), ("m1", "ds_b", (2, 3))):
            for n in shards:
                total += int(self.scalar(
                    inst,
                    f"SELECT COUNT(*) FROM t_order_{n} WHERE event_id LIKE %s",
                    (f"evt-{run_id}-%",),
                    database=db,
                ))
        return total

    def shadow_row(self, order_no: str, user_id: int) -> dict | None:
        n = user_id % 4
        rows = self.query(
            "s1",
            f"SELECT order_no,user_id,status,sync_time,TIMESTAMPDIFF(MICROSECOND, created_at, sync_time) AS delay_us "
            f"FROM shadow_db.t_order_{n} WHERE order_no = %s AND user_id = %s",
            (order_no, user_id),
            database="shadow_db",
        )
        if not rows:
            return None
        return {
            "orderNo": rows[0][0],
            "userId": rows[0][1],
            "status": rows[0][2],
            "syncTime": str(rows[0][3]),
            "delayUs": int(rows[0][4]) if rows[0][4] is not None else None,
        }