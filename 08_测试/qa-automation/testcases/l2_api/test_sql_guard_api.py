#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""L2：SQL 执行、路由、读写回环与白名单守卫测试（C02/C03/C05/C08/C09）。"""
from __future__ import annotations

import uuid

import pytest

from common.assert_util import assert_error, assert_fields, assert_ok


@pytest.mark.l2
@pytest.mark.p0
def test_single_shard_select_fields_and_routing(read_bundle):
    clients, _ = read_bundle
    data = assert_ok(clients["sql"].execute(
        "SELECT id, order_no, user_id, amount FROM t_order WHERE user_id = ? LIMIT 5", [4001]))
    assert_fields(data, ["traceId", "columns", "rows", "rowCount", "elapsedMs",
                         "hitShards", "limited", "rateLimited", "degraded"])
    assert data["hitShards"] == ["ds_a.t_order_1"], f"user_id=4001 应单命中第1片: {data['hitShards']}"
    assert data["rowCount"] >= 1 and len(data["rows"]) == data["rowCount"]
    assert isinstance(data["elapsedMs"], int) and data["elapsedMs"] >= 0
    assert data["rateLimited"] is False
    assert data["columns"][:2] == ["id", "order_no"]


@pytest.mark.l2
@pytest.mark.p0
def test_cross_shard_count_hits_four_shards(read_bundle):
    clients, _ = read_bundle
    data = assert_ok(clients["sql"].execute("SELECT COUNT(*) AS c FROM t_order", []))
    assert len(data["hitShards"]) == 4, f"全表聚合应命中4片: {data['hitShards']}"
    assert set(data["hitShards"]) == {
        "ds_a.t_order_0", "ds_a.t_order_1", "ds_b.t_order_2", "ds_b.t_order_3"}
    count = int(data["rows"][0][0])
    assert count >= 1000
    assert data["rowCount"] == 1


@pytest.mark.l2
@pytest.mark.p0
def test_binding_join_routes_single_shard(read_bundle):
    clients, _ = read_bundle
    sql = ("SELECT o.order_no, i.sku FROM t_order o JOIN t_order_item i "
           "ON o.id = i.order_id AND o.user_id = i.user_id WHERE o.user_id = ? LIMIT 5")
    data = assert_ok(clients["sql"].execute(sql, [4000]))
    assert len(data["hitShards"]) == 1, f"绑定表联查应只命中1片: {data['hitShards']}"
    assert data["rowCount"] == 1
    assert len(data["rows"][0]) == 2


@pytest.mark.l2
def test_oracle_dialect_execute_end_to_end(read_bundle):
    clients, _ = read_bundle
    sql = "SELECT NVL(amount, 0) AS amt FROM t_order WHERE user_id = ? AND ROWNUM <= 5"
    data = assert_ok(clients["sql"].execute(sql, [4001], dialect="oracle"))
    assert data["rowCount"] >= 1
    assert len(data["hitShards"]) == 1


@pytest.mark.l2
@pytest.mark.p0
def test_write_insert_readback_update_delete(write_bundle):
    clients, _ = write_bundle
    suffix = uuid.uuid4().hex[:10]
    row_id = 8_800_000_000_000 + int(suffix[:8], 16) % 1_000_000_000
    order_no = f"QA-L2-{suffix}"
    user_id = 4_000_042  # shard 2 -> ds_b.t_order_2
    insert_sql = ("INSERT INTO t_order (id, order_no, event_id, user_id, amount, status, sku, qty) "
                  "VALUES (?, ?, ?, ?, ?, ?, ?, ?)")
    read_sql = ("/* HINT: master */ SELECT id, order_no, status, user_id FROM t_order "
                "WHERE user_id = ? AND id = ? LIMIT 5")
    update_sql = "UPDATE t_order SET status = ? WHERE user_id = ? AND id = ?"
    delete_sql = "DELETE FROM t_order WHERE user_id = ? AND id = ?"

    try:
        ins = assert_ok(clients["sql"].execute(
            insert_sql, [row_id, order_no, f"evt-qa-{suffix}", user_id, "88.50", "CREATED", "SKU-QA", 2]))
        assert ins["rowCount"] == 1 and ins["hitShards"] == ["ds_b.t_order_2"]

        got = assert_ok(clients["sql"].execute(read_sql, [user_id, row_id]))
        assert got["rowCount"] == 1
        assert got["rows"][0][1] == order_no and got["rows"][0][2] == "CREATED"

        upd = assert_ok(clients["sql"].execute(update_sql, ["PAID", user_id, row_id]))
        assert upd["rowCount"] == 1
        got2 = assert_ok(clients["sql"].execute(read_sql, [user_id, row_id]))
        assert got2["rows"][0][2] == "PAID"
    finally:
        # 兜底清理，避免测试数据残留（DELETE 必须带 WHERE）
        try:
            clients["sql"].execute(delete_sql, [user_id, row_id])
        except Exception:  # noqa: BLE001
            pass

    gone = assert_ok(clients["sql"].execute(read_sql, [user_id, row_id]))
    assert gone["rowCount"] == 0


@pytest.mark.l2
@pytest.mark.p0
@pytest.mark.parametrize(
    "sql,role,expected_status,expected_code",
    [
        ("DROP TABLE t_order", "admin", 403, "SQL_403_DDL"),
        ("DELETE FROM t_order", "admin", 403, "SQL_403_DELETE_NO_WHERE"),
        ("UPDATE t_order SET status = 'X'", "admin", 403, "SQL_403_UPDATE_NO_WHERE"),
        ("SELECT * FROM t_order WHERE user_id = 4001", "admin", 403, "SQL_403_ROW_LIMIT"),
        ("SELECT id FROM t_sql_audit WHERE id = 1 LIMIT 1", "admin", 403, "SQL_403_TABLE_NOT_ALLOWED"),
        ("SELECT id FROM t_order WHERE user_id = 4001 LIMIT 1; DROP TABLE t_order", "admin", 400,
         "SQL_400_MULTI_STATEMENT"),
        ("SELEC FROM t_order", "admin", 400, "SQL_400_PARSE_ERROR"),
    ],
)
def test_guard_white_list_rejections(make_client, sql, role, expected_status, expected_code):
    clients, _ = make_client(role, "qa_guard")
    resp = clients["sql"].execute(sql, [])
    assert_error(resp, expected_status, expected_code)


@pytest.mark.l2
def test_max_rows_over_500_rejected_and_zero_rejected(read_bundle):
    clients, _ = read_bundle
    r1 = clients["sql"].execute("SELECT id FROM t_order WHERE user_id = 4001 LIMIT 1", [], max_rows=501)
    assert_error(r1, 403, "SQL_403_ROW_LIMIT")
    r2 = clients["sql"].execute("SELECT id FROM t_order WHERE user_id = 4001 LIMIT 1", [], max_rows=0)
    assert_error(r2, 400, "SQL_400_BAD_REQUEST")


@pytest.mark.l2
def test_missing_sql_body_rejected(read_bundle):
    clients, _ = read_bundle
    resp = clients["http"].post("/api/sql/execute", json_body={"params": []})
    assert_error(resp, 400, "SQL_400_BAD_REQUEST")