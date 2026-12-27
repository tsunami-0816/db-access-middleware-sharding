#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""L2：元数据与路由观测接口测试（C05/C13）。"""
from __future__ import annotations

import pytest

from common.assert_util import assert_error, assert_fields, assert_ok


@pytest.mark.l2
@pytest.mark.p0
def test_meta_tables_shards_routes(read_bundle):
    clients, _ = read_bundle
    tables = assert_ok(clients["meta"].tables())
    assert_fields(tables, ["logicTables", "auditTables"])
    logic_names = {t.get("name") for t in tables["logicTables"]}
    assert {"t_order", "t_order_item"}.issubset(logic_names), f"逻辑表不足: {logic_names}"
    assert {"t_sql_audit", "t_slow_sql", "t_dlq"}.issubset(set(tables["auditTables"]))
    for t in tables["logicTables"]:
        assert t.get("shardingColumn") == "user_id"
        assert len(t.get("actualNodes") or []) == 4

    shards = assert_ok(clients["meta"].shards())
    assert_fields(shards, ["shards"])
    assert len(shards["shards"]) == 4
    names = [s["shard"] for s in shards["shards"]]
    assert names == [f"{'ds_a' if i <= 1 else 'ds_b'}.t_order_{i}" for i in range(4)]
    assert all(int(s["rows"]) > 0 for s in shards["shards"])

    routes = assert_ok(clients["meta"].routes())
    assert_fields(routes, ["rules", "rwStats"])
    assert len(routes["rules"]) >= 3
    assert_fields(routes["rwStats"], ["readSlaveOk", "readMasterHint", "writeMaster", "readFallbackMaster"])
    for key, val in routes["rwStats"].items():
        assert isinstance(val, int) and val >= 0, f"rwStats.{key} 非非负整数: {val}"


@pytest.mark.l2
def test_meta_requires_auth(unauth_client):
    assert_error(unauth_client.get("/api/meta/shards"), 401, "AUTH_401_TOKEN_MISSING")


@pytest.mark.l2
def test_routes_shows_expected_sharding_rules(read_bundle):
    clients, _ = read_bundle
    data = assert_ok(clients["meta"].routes())
    blob = str(data["rules"])
    assert "t_order" in blob and "user_id" in blob
    assert "t_order_item" in blob, "绑定表路由规则应可观测"