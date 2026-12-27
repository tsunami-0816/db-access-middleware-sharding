#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""L2：读写分离 100 读 + 10 强制主 + 写主路由实测（C05）。"""
from __future__ import annotations

import json
import uuid

import pytest

from common.assert_util import assert_ok

SELECT_SQL = "SELECT id FROM t_order WHERE user_id = ? LIMIT 1"
HINT_SQL = "/* HINT: master */ SELECT id FROM t_order WHERE user_id = ? LIMIT 1"


@pytest.mark.l2
@pytest.mark.p0
def test_rw_routing_100_reads_10_hints_and_write(make_client, admin_bundle, evidence_dir):
    admin_clients, _ = admin_bundle
    before = assert_ok(admin_clients["meta"].routes())["rwStats"]

    # 100 次普通读：10 个独立 operator × 10 次，均在 token bucket 容量 20 内，无 429
    for i in range(10):
        clients, _ = make_client("read", f"qa_rw{i}")
        for _ in range(10):
            data = assert_ok(clients["sql"].execute(SELECT_SQL, [4001]))
            assert data["rowCount"] >= 1

    # 10 次 /* HINT: master */ 强制主路由读
    hint_clients, _ = make_client("read", "qa_rw_hint")
    for _ in range(10):
        data = assert_ok(hint_clients["sql"].execute(HINT_SQL, [4001]))
        assert data["rowCount"] >= 1

    # 写主路由样本：INSERT + 清理 DELETE
    write_clients, _ = make_client("write", "qa_rw_write")
    suffix = uuid.uuid4().hex[:8]
    row_id = 6_600_000_000_000 + int(suffix, 16) % 1_000_000_000
    user_id = 4_000_004
    try:
        assert_ok(write_clients["sql"].execute(
            "INSERT INTO t_order (id, order_no, event_id, user_id, amount, status, sku, qty) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [row_id, f"QA-RW-{suffix}", f"evt-rw-{suffix}", user_id, "9.90", "CREATED", "SKU-RW", 1]))
    finally:
        assert_ok(write_clients["sql"].execute(
            "DELETE FROM t_order WHERE user_id = ? AND id = ?", [user_id, row_id]))

    after = assert_ok(admin_clients["meta"].routes())["rwStats"]
    delta = {k: int(after[k]) - int(before.get(k, 0)) for k in after}
    assert delta["readSlaveOk"] >= 100, f"普通读落从库计数不足: {delta}"
    assert delta["readMasterHint"] >= 10, f"HINT 强制主计数不足: {delta}"
    assert delta["writeMaster"] >= 1, f"写主路由计数不足: {delta}"

    (evidence_dir / "rw_routing_samples.json").write_text(
        json.dumps({"before": before, "after": after, "delta": delta,
                    "samples": {"normalReads": 100, "hintReads": 10, "writes": 2}},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )