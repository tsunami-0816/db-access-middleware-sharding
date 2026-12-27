#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""L2：跨库方言 5 条可逆规则与不可安全转换拒绝测试（C14/C15）。"""
from __future__ import annotations

import pytest

from common.assert_util import assert_error, assert_fields, assert_ok


@pytest.mark.l2
@pytest.mark.p0
def test_dialect_five_rule_translations(read_bundle):
    clients, _ = read_bundle
    cases = [
        (
            "SELECT id FROM t_order WHERE user_id = 1 AND ROWNUM <= 10",
            "SELECT id FROM t_order WHERE user_id = 1 LIMIT 10",
            {"ROWNUM_TO_LIMIT"},
        ),
        (
            "SELECT NVL(amount, 0) FROM t_order WHERE user_id = 1",
            "SELECT IFNULL(amount, 0) FROM t_order WHERE user_id = 1",
            {"NVL_TO_IFNULL"},
        ),
        (
            "SELECT * FROM t_order WHERE created_at >= TO_DATE('2026-12-20', 'yyyy-mm-dd')",
            "SELECT * FROM t_order WHERE created_at >= DATE '2026-12-20'",
            {"DATE_PRECISION"},
        ),
        (
            "SELECT 'order-' || order_no FROM t_order WHERE user_id = 1",
            "SELECT CONCAT('order-', order_no) FROM t_order WHERE user_id = 1",
            {"CONCAT_PIPE"},
        ),
        (
            "SELECT id FROM t_order WHERE created_at < SYSDATE",
            "SELECT id FROM t_order WHERE created_at < NOW()",
            {"SYSDATE_TO_NOW"},
        ),
    ]
    for original, expected, expected_rules in cases:
        data = assert_ok(clients["dialect"].translate(original))
        assert_fields(data, ["original", "translated", "appliedRules", "unsupported", "reasons"])
        assert data["unsupported"] is False
        assert data["translated"] == expected, f"改写不符: {data['translated']}"
        assert expected_rules.issubset(set(data["appliedRules"])), data["appliedRules"]


@pytest.mark.l2
@pytest.mark.p0
@pytest.mark.parametrize(
    "sql,reason",
    [
        ("SELECT * FROM t_order START WITH id = 1 CONNECT BY PRIOR id = parent_id", "CONNECT_BY"),
        ("SELECT * FROM t_order PIVOT (SUM(amount) FOR status IN ('PAID','DONE'))", "PIVOT"),
        ("SELECT * FROM t_order a, t_order_item b WHERE a.id = b.order_id(+)", "OUTER_JOIN_PLUS"),
        ("SELECT id FROM t_order WHERE REGEXP_LIKE(order_no, '^NO')", "REGEXP_LIKE"),
    ],
)
def test_dialect_unsupported_rejected(read_bundle, sql, reason):
    clients, _ = read_bundle
    resp = clients["dialect"].translate(sql)
    assert resp.status_code == 200, f"不可转换属于业务拒绝，HTTP 应为200: {resp.status_code} {resp.text[:200]}"
    js = resp.json()
    assert js.get("code") == "SQL_400_DIALECT_UNSUPPORTED", js
    data = js.get("data") or {}
    assert data.get("unsupported") is True, js
    assert data.get("translated") is None, js
    assert reason in (data.get("reasons") or []), data


@pytest.mark.l2
def test_dialect_empty_sql_rejected(read_bundle):
    clients, _ = read_bundle
    assert_error(clients["dialect"].translate("   "), 400, "SQL_400_BAD_REQUEST")