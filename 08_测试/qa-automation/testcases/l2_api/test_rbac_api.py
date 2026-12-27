#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""L2：RBAC 三维权限矩阵测试（C10：read/write/admin × 查询/写/审计/注入/管理接口）。"""
from __future__ import annotations

import uuid

import pytest

from common.assert_util import assert_error, assert_ok

SELECT_SQL = "SELECT id FROM t_order WHERE user_id = ? LIMIT 1"


def _insert_row(clients, tag: str, user_id: int):
    suffix = uuid.uuid4().hex[:8]
    row_id = 7_700_000_000_000 + int(suffix, 16) % 1_000_000_000
    order_no = f"QA-RBAC-{tag}-{suffix}"
    resp = clients["sql"].execute(
        "INSERT INTO t_order (id, order_no, event_id, user_id, amount, status, sku, qty) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [row_id, order_no, f"evt-rbac-{suffix}", user_id, "12.30", "CREATED", "SKU-RBAC", 1],
    )
    return row_id, suffix, resp


@pytest.mark.l2
@pytest.mark.p0
def test_rbac_matrix_access_control(make_client):
    read_clients, _ = make_client("read", "qa_rbac_read")
    write_clients, _ = make_client("write", "qa_rbac_write")
    admin_clients, _ = make_client("admin", "qa_rbac_admin")
    matrix: dict[str, bool] = {}

    # 查询：三角色均允许
    for role_name, clients in (("read", read_clients), ("write", write_clients), ("admin", admin_clients)):
        assert_ok(clients["sql"].execute(SELECT_SQL, [4001]))
        matrix[f"{role_name}:SELECT"] = True

    # 写：read 拒绝（INSERT/UPDATE/DELETE），write/admin 允许
    assert_error(read_clients["sql"].execute(
        "INSERT INTO t_order (id, order_no, user_id, amount, status) VALUES (1, 'X', 4001, 1, 'CREATED')", []),
        403, "AUTH_403_ROLE_DENIED")
    matrix["read:INSERT"] = True

    row_id, suffix, resp = _insert_row(write_clients, "W", 4_000_023)
    assert_ok(resp)
    matrix["write:INSERT"] = True
    try:
        assert_error(read_clients["sql"].execute(
            "UPDATE t_order SET status = ? WHERE user_id = ? AND id = ?", ["PAID", 4_000_023, row_id]),
            403, "AUTH_403_ROLE_DENIED")
        matrix["read:UPDATE"] = True
        upd = assert_ok(write_clients["sql"].execute(
            "UPDATE t_order SET status = ? WHERE user_id = ? AND id = ?", ["PAID", 4_000_023, row_id]))
        assert upd["rowCount"] == 1
        matrix["write:UPDATE"] = True
        assert_error(read_clients["sql"].execute(
            "DELETE FROM t_order WHERE user_id = ? AND id = ?", [4_000_023, row_id]),
            403, "AUTH_403_ROLE_DENIED")
        matrix["read:DELETE"] = True
        dele = assert_ok(write_clients["sql"].execute(
            "DELETE FROM t_order WHERE user_id = ? AND id = ?", [4_000_023, row_id]))
        assert dele["rowCount"] == 1
        matrix["write:DELETE"] = True
    finally:
        try:
            write_clients["sql"].execute("DELETE FROM t_order WHERE user_id = ? AND id = ?", [4_000_023, row_id])
        except Exception:  # noqa: BLE001
            pass

    a_id, _, a_resp = _insert_row(admin_clients, "A", 4_000_003)
    assert_ok(a_resp)
    matrix["admin:INSERT"] = True
    assert_ok(admin_clients["sql"].execute(
        "DELETE FROM t_order WHERE user_id = ? AND id = ?", [4_000_003, a_id]))
    matrix["admin:DELETE"] = True

    # 审计接口：仅 admin
    assert_error(read_clients["admin"].audit_logs(size=5), 403, "AUTH_403_ROLE_DENIED")
    matrix["read:AUDIT"] = True
    assert_error(write_clients["admin"].audit_logs(size=5), 403, "AUTH_403_ROLE_DENIED")
    matrix["write:AUDIT"] = True
    assert_ok(admin_clients["admin"].audit_logs(size=5))
    matrix["admin:AUDIT"] = True

    # 延迟注入：仅 admin
    assert_error(read_clients["admin"].inject(read_delay_ms=0, read_timeout_ms=0), 403, "AUTH_403_ROLE_DENIED")
    matrix["read:INJECT"] = True
    assert_error(write_clients["admin"].inject(read_delay_ms=0, read_timeout_ms=0), 403, "AUTH_403_ROLE_DENIED")
    matrix["write:INJECT"] = True
    assert_ok(admin_clients["admin"].inject(read_delay_ms=0, read_timeout_ms=0))
    matrix["admin:INJECT"] = True

    # 方言转换：读/写可用（不涉及写库）
    assert_ok(read_clients["dialect"].translate("SELECT NVL(amount, 0) FROM t_order WHERE user_id = 1"))
    matrix["read:DIALECT"] = True
    assert_ok(write_clients["dialect"].translate("SELECT NVL(amount, 0) FROM t_order WHERE user_id = 1"))
    matrix["write:DIALECT"] = True

    assert len(matrix) >= 18
    assert all(matrix.values())