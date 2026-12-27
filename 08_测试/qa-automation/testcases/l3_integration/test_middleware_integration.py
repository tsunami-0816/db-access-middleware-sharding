#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""L3：真实 MySQL / Redis / Kafka / 影子库 中间件集成断言（C01/C04/C07/C17/C19）。"""
from __future__ import annotations

import json
import time
import uuid

import pytest

from common.assert_util import assert_fields, assert_ok
from common.kafka_util import produce_events

SELECT_SQL = "SELECT id FROM t_order WHERE user_id = ? LIMIT 1"


@pytest.mark.l3
@pytest.mark.p0
def test_mysql_four_instances_tables_and_balanced_shards(db):
    for inst in ("m0", "m1", "s0", "s1"):
        assert db.scalar(inst, "SELECT 1", database="ds_b" if inst in ("m1", "s1") else "ds_a") == 1
    for inst, database, expected in (
        ("m0", "ds_a", {0, 1}),
        ("m1", "ds_b", {2, 3}),
        ("s0", "ds_a", {0, 1}),
        ("s1", "ds_b", {2, 3}),
    ):
        rows = db.query(inst, f"SHOW TABLES LIKE 't_order_%'", database=database)
        names = {r[0] for r in rows}
        for n in expected:
            assert f"t_order_{n}" in names, f"{inst}/{database} 缺 t_order_{n}: {names}"
            assert f"t_order_item_{n}" in names, f"{inst}/{database} 缺 t_order_item_{n}: {names}"
    shadow_tables = db.query("s1", "SHOW TABLES FROM shadow_db LIKE 't_order%'")
    assert len(shadow_tables) >= 8, f"shadow_db 表不足 8 张: {shadow_tables}"

    counts = db.shard_counts()
    assert len(counts) == 4 and all(v > 0 for v in counts.values()), counts
    mean = sum(counts.values()) / 4.0
    max_dev_pct = max(abs(v - mean) / mean * 100.0 for v in counts.values())
    assert max_dev_pct <= 5.0, f"分片均衡超 5%: counts={counts} dev={max_dev_pct:.2f}%"


@pytest.mark.l3
@pytest.mark.p0
def test_meta_shards_match_physical_db_counts(read_bundle, db):
    clients, _ = read_bundle
    data = assert_ok(clients["meta"].shards())
    api_counts = {int(t["shard"].split("_")[-1]): int(t["rows"]) for t in data["shards"]}
    db_counts = db.shard_counts()
    assert api_counts == db_counts, f"元数据分片行数与物理库不一致 api={api_counts} db={db_counts}"


@pytest.mark.l3
@pytest.mark.p0
def test_redis_token_bucket_key_and_ttl(read_bundle, redis_client):
    clients, operator = read_bundle
    assert_ok(clients["sql"].execute(SELECT_SQL, [4001]))
    key = f"rl:{operator}"
    assert redis_client.exists(key) == 1, f"Redis 未生成令牌桶 key={key}"
    ttl = redis_client.ttl(key)
    assert 0 < ttl <= 120, f"令牌桶 TTL 异常: {ttl}"
    raw = redis_client.hgetall(key)
    assert raw.get("tokens") is not None and raw.get("ts") is not None, raw


@pytest.mark.l3
@pytest.mark.p0
def test_unique_event_id_indexes_exist(db):
    for inst, database, shards in (("m0", "ds_a", (0, 1)), ("m1", "ds_b", (2, 3))):
        for n in shards:
            rows = db.query(
                inst,
                "SHOW INDEX FROM t_order_{} WHERE Non_unique = 0 AND Column_name = 'event_id'".format(n),
                database=database,
            )
            assert rows, f"t_order_{n} 缺 event_id 唯一索引"


@pytest.mark.l3
@pytest.mark.p0
def test_kafka_small_batch_dedup_dlq_and_metrics(make_client, db, project_root, evidence_dir):
    admin_clients, _ = make_client("admin", "qa_kafka_admin")
    before = assert_ok(admin_clients["admin"].pipeline_metrics())
    run_id = f"qa{uuid.uuid4().hex[:10]}"
    proc = produce_events(project_root, count=20, dup=2, bad=1, run_id=run_id, timeout=120)
    (evidence_dir / "pytest_l3_kafka_produce.log").write_text(
        (proc.stdout or "") + "\n--- STDERR ---\n" + (proc.stderr or ""), encoding="utf-8")
    assert proc.returncode == 0, f"produce_events 失败 rc={proc.returncode}: {proc.stdout} {proc.stderr[:300]}"

    deadline = time.time() + 75
    rows = 0
    metrics = {}
    while time.time() < deadline:
        rows = db.event_rows(run_id)
        metrics = assert_ok(admin_clients["admin"].pipeline_metrics())
        if rows == 20 and metrics["dlqCount"] >= int(before["dlqCount"]) + 1 and metrics["lag"] == 0:
            break
        time.sleep(1)
    assert rows == 20, f"幂等消费后应恰好20行（20正常+2重复），实际 {rows}"
    assert metrics["dlqCount"] >= int(before["dlqCount"]) + 1, f"坏事件未进DLQ before={before} after={metrics}"
    assert metrics["lag"] == 0, f"消费后 lag 未归零: {metrics}"
    (evidence_dir / "pytest_l3_kafka_result.json").write_text(
        json.dumps({"runId": run_id, "dbRows": rows, "before": before, "after": metrics},
                   ensure_ascii=False, indent=2), encoding="utf-8")


@pytest.mark.l3
@pytest.mark.p0
def test_shadow_new_write_synced_within_1s_and_deleted(write_bundle, db, evidence_dir):
    clients, _ = write_bundle
    suffix = uuid.uuid4().hex[:8]
    row_id = 5_500_000_000_000 + int(suffix, 16) % 1_000_000_000
    order_no = f"QA-SHADOW-{suffix}"
    user_id = 4_000_022  # shard 2 -> shadow_db.t_order_2
    try:
        assert_ok(clients["sql"].execute(
            "INSERT INTO t_order (id, order_no, event_id, user_id, amount, status, sku, qty) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [row_id, order_no, f"evt-shadow-{suffix}", user_id, "66.60", "CREATED", "SKU-SH", 1]))
        row = db.shadow_row(order_no, user_id)
        assert row is not None, "新写订单未同步到 shadow_db"
        assert row["status"] == "CREATED"
        assert row["delayUs"] is not None and row["delayUs"] <= 1_000_000, f"影子同步延迟>1s: {row}"
        (evidence_dir / "shadow_new_write_result.json").write_text(
            json.dumps({"orderNo": order_no, "userId": user_id, "shadowRow": row,
                        "threshold": "delay<=1s"}, ensure_ascii=False, indent=2), encoding="utf-8")
    finally:
        assert_ok(clients["sql"].execute(
            "DELETE FROM t_order WHERE user_id = ? AND id = ?", [user_id, row_id]))
    assert db.shadow_row(order_no, user_id) is None, "删除后 shadow_db 仍残留该行"


@pytest.mark.l3
@pytest.mark.p0
def test_dlq_replay_valid_event_roundtrip(admin_bundle, db, evidence_dir):
    """死信有效事件重放闭环：PENDING→REPLAYED→原事件落库→remainingPending 减少。

    P0 用例必须独立于历史数据：先把库里已有的其他 PENDING 死信临时挂起为 QA_HOLD，
    仅保留本用例插入的合法夹具，确保 replay(max_items=1) 命中的必是本夹具；
    finally 清理夹具并把临时挂起的记录恢复为 PENDING（不改历史数据）。
    """
    admin_clients, _ = admin_bundle
    db.execute("m1", "DELETE FROM t_dlq WHERE status = 'PENDING' AND event_id LIKE 'bad-qa%'", database="db_audit")
    pending_before = int(db.scalar("m1", "SELECT COUNT(*) FROM t_dlq WHERE status = 'PENDING'", database="db_audit"))
    db.execute("m1", "UPDATE t_dlq SET status = 'QA_HOLD' WHERE status = 'PENDING'", database="db_audit")

    suffix = uuid.uuid4().hex[:10]
    event_id = f"evt-replay-{suffix}"
    order_no = f"QA-REPLAY-{suffix}"
    user_id = 4_000_038  # shard 2
    payload = json.dumps({
        "eventId": event_id, "userId": user_id, "orderNo": order_no, "amount": 19.90,
        "status": "PAID", "sku": "SKU-REPLAY", "qty": 1, "createdAt": "2026-12-27T12:00:00",
    }, ensure_ascii=False, separators=(",", ":"))
    db.execute(
        "m1",
        "INSERT INTO t_dlq(topic, partition_no, offset_no, event_id, payload, error_msg, retry_count, status) "
        "VALUES ('order_events.DLT', -1, -1, %s, %s, 'qa synthetic valid replay fixture', 0, 'PENDING')",
        (event_id, payload), database="db_audit",
    )
    before = int(db.scalar("m1", "SELECT COUNT(*) FROM t_dlq WHERE status = 'PENDING'", database="db_audit"))
    assert before == 1, f"重放夹具隔离后应仅1条PENDING，实际 {before}"

    try:
        data = assert_ok(admin_clients["admin"].dlq_replay(max_items=1))
        assert_fields(data, ["replayed", "failed", "remainingPending"])
        assert data["replayed"] == 1 and data["failed"] == 0, data
        assert data["remainingPending"] == 0, data

        deadline = time.time() + 25
        landed = 0
        while time.time() < deadline:
            landed = 0
            for inst, dbname, shards in (("m0", "ds_a", (0, 1)), ("m1", "ds_b", (2, 3))):
                for n in shards:
                    landed += int(db.scalar(
                        inst, f"SELECT COUNT(*) FROM t_order_{n} WHERE event_id = %s", (event_id,),
                        database=dbname))
            if landed == 1:
                break
            time.sleep(1)
        assert landed == 1, f"重放后原事件未落库（期望1行）: landed={landed}"
        status = db.scalar("m1", "SELECT status FROM t_dlq WHERE event_id = %s", (event_id,), database="db_audit")
        assert status == "REPLAYED", status
        (evidence_dir / "dlq_replay_result.json").write_text(
            json.dumps({"eventId": event_id, "orderNo": order_no, "beforePending": before,
                        "historicalPendingParked": pending_before,
                        "response": data, "landedRows": landed, "dlqStatus": status},
                       ensure_ascii=False, indent=2), encoding="utf-8")
    finally:
        for inst, dbname, shards in (("m0", "ds_a", (0, 1)), ("m1", "ds_b", (2, 3))):
            for n in shards:
                db.execute(inst, f"DELETE FROM t_order_{n} WHERE event_id = %s", (event_id,), database=dbname)
        db.execute("m1", "DELETE FROM t_dlq WHERE event_id = %s", (event_id,), database="db_audit")
        db.execute("m1", "UPDATE t_dlq SET status = 'PENDING' WHERE status = 'QA_HOLD'", database="db_audit")