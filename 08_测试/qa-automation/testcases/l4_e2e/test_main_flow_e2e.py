#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""L4：完整后端 + MySQL/Redis/Kafka 栈端到端主链路（写→强制主读→更新→跨片计数→审计→清理）。"""
from __future__ import annotations

import time
import uuid

import pytest

from common.assert_util import assert_ok

COUNT_SQL = "/* HINT: master */ SELECT COUNT(*) AS c FROM t_order"
MASTER_READ = ("/* HINT: master */ SELECT id, order_no, status, user_id FROM t_order "
               "WHERE user_id = ? AND id = ? LIMIT 5")


@pytest.mark.l4
@pytest.mark.p0
def test_end_to_end_order_lifecycle_with_audit_and_shadow(make_client, admin_bundle, db, evidence_dir):
    write_clients, write_op = make_client("write", "qa_e2e_write")
    read_clients, _ = make_client("read", "qa_e2e_read")
    admin_clients, _ = admin_bundle

    # 1) 健康与元数据基线
    health = assert_ok(read_clients["http"].get("/api/health"))
    assert health["status"] == "UP"
    meta = assert_ok(read_clients["meta"].shards())
    assert len(meta["shards"]) == 4

    # 2) 写入前跨片总数
    before = int(assert_ok(read_clients["sql"].execute(COUNT_SQL, []))["rows"][0][0])

    suffix = uuid.uuid4().hex[:8]
    row_id = 4_400_000_000_000 + int(suffix, 16) % 1_000_000_000
    order_no = f"QA-E2E-{suffix}"
    user_id = 4_000_030  # shard 2
    try:
        # 3) 写（主路由）→ 4) HINT 强制主读回
        ins = assert_ok(write_clients["sql"].execute(
            "INSERT INTO t_order (id, order_no, event_id, user_id, amount, status, sku, qty) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [row_id, order_no, f"evt-e2e-{suffix}", user_id, "188.80", "CREATED", "SKU-E2E", 2]))
        assert ins["rowCount"] == 1 and ins["hitShards"] == ["ds_b.t_order_2"]

        got = assert_ok(read_clients["sql"].execute(MASTER_READ, [user_id, row_id]))
        assert got["rowCount"] == 1 and got["rows"][0][1] == order_no
        assert got["rows"][0][2] == "CREATED"

        # 5) 跨片聚合 +1（从库为静态快照，写后一致性用 HINT master 聚合主库验证）
        mid = before
        deadline = time.time() + 8
        while time.time() < deadline:
            mid = int(assert_ok(read_clients["sql"].execute(COUNT_SQL, []))["rows"][0][0])
            if mid == before + 1:
                break
            time.sleep(0.2)
        assert mid == before + 1, f"跨片计数未 +1（8s内主从复制未追上）: before={before} mid={mid}"

        # 6) 更新 → 强制主读回新状态
        upd = assert_ok(write_clients["sql"].execute(
            "UPDATE t_order SET status = ? WHERE user_id = ? AND id = ?", ["PAID", user_id, row_id]))
        assert upd["rowCount"] == 1
        got2 = assert_ok(read_clients["sql"].execute(MASTER_READ, [user_id, row_id]))
        assert got2["rows"][0][2] == "PAID"

        # 7) 影子库同步行存在
        shadow = db.shadow_row(order_no, user_id)
        assert shadow is not None and shadow["status"] == "PAID"

        # 8) 审计可追溯本次写/读
        audit = assert_ok(admin_clients["admin"].audit_logs(operator=write_op, size=20))
        assert audit["total"] >= 2
        types = {item["sqlType"] for item in audit["items"]}
        assert {"INSERT", "UPDATE"}.issubset(types), types
        assert all(item["status"] == "OK" for item in audit["items"] if item["sqlType"] in ("INSERT", "UPDATE"))
    finally:
        # 清理（同样必须带 WHERE，并同步影子库删除）
        assert_ok(write_clients["sql"].execute(
            "DELETE FROM t_order WHERE user_id = ? AND id = ?", [user_id, row_id]))

    # 9) 清理后跨片计数恢复、主库与影子库均不可见
    after = mid
    deadline = time.time() + 8
    while time.time() < deadline:
        after = int(assert_ok(read_clients["sql"].execute(COUNT_SQL, []))["rows"][0][0])
        if after == before:
            break
        time.sleep(0.2)
    assert after == before, f"清理后跨片计数未恢复（8s内主从复制未追上）: before={before} after={after}"
    assert assert_ok(read_clients["sql"].execute(MASTER_READ, [user_id, row_id]))["rowCount"] == 0
    assert db.shadow_row(order_no, user_id) is None

    # 10) 流水线指标与审计观测面仍健康
    metrics = assert_ok(admin_clients["admin"].pipeline_metrics())
    assert "consumeRate" in metrics and "dlqCount" in metrics
    evidence_dir.mkdir(parents=True, exist_ok=True)
    (evidence_dir / "e2e_lifecycle_result.json").write_text(
        __import__("json").dumps({
            "orderNo": order_no, "rowId": row_id, "userId": user_id,
            "countBefore": before, "countMid": mid, "countAfter": after,
            "writeOperator": write_op, "auditTotal": audit["total"],
        }, ensure_ascii=False, indent=2), encoding="utf-8")