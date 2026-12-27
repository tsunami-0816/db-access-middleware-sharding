#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""L2：审计/限流/慢SQL/延迟注入兜底/流水线指标/影子校验结构测试（C06/C07/C11/C12/C19/C20）。"""
from __future__ import annotations

import concurrent.futures
import threading
import time
import uuid

import pytest
import requests

from common.assert_util import assert_error, assert_fields, assert_ok

QUERY = "SELECT id, order_no FROM t_order WHERE user_id = ? LIMIT 1"


def _burst(base_url: str, token: str, parallelism: int, wallet_id: int = 4001):
    barrier = threading.Barrier(parallelism)

    def one():
        barrier.wait(timeout=10)
        r = requests.post(
            base_url + "/api/sql/execute",
            headers={"Authorization": f"Bearer {token}"},
            json={"sql": QUERY, "params": [wallet_id]},
            timeout=40,
        )
        try:
            js = r.json()
        except Exception:  # noqa: BLE001
            js = {}
        return r.status_code, js.get("code")

    with concurrent.futures.ThreadPoolExecutor(max_workers=parallelism) as pool:
        return list(pool.map(lambda _: one(), range(parallelism)))


@pytest.mark.l2
@pytest.mark.p0
def test_audit_fields_and_digest_masking(read_bundle, admin_bundle):
    read_clients, operator = read_bundle
    admin_clients, _ = admin_bundle
    assert_ok(read_clients["sql"].execute(QUERY, [4001]))

    data = assert_ok(admin_clients["admin"].audit_logs(operator=operator, page=1, size=10))
    assert_fields(data, ["total", "page", "size", "items"])
    assert data["total"] >= 1 and data["items"], "审计未记录本轮执行"
    item = data["items"][0]
    assert_fields(item, ["traceId", "operator", "role", "sqlType", "sqlDigest", "hitShards",
                         "elapsedMs", "rowCount", "limited", "rateLimited", "degraded",
                         "status", "createdAt"])
    assert item["operator"] == operator
    assert item["role"] == "read"
    assert item["sqlType"] == "SELECT"
    assert item["status"] == "OK"
    assert item["rateLimited"] is False
    assert item["degraded"] is False
    assert "t_order_1" in item["hitShards"]
    assert item["traceId"] and len(item["traceId"]) >= 8
    assert "SELECT" in item["sqlDigest"]
    assert "4001" not in item["sqlDigest"], f"审计摘要未脱敏: {item['sqlDigest']}"


@pytest.mark.l2
@pytest.mark.p0
def test_rate_limit_zero_false_positive_then_429(make_client, admin_bundle, base_url):
    # 阈值内：10 并发 < 容量 20，应全部成功（0 误伤）
    low_clients, _low_op = make_client("read", "qa_rl_low")
    assert_ok(low_clients["sql"].execute(QUERY, [4001]))  # 预热 + 消耗1
    token_low = low_clients["http"].session.headers["Authorization"].split(" ", 1)[1]
    low_results = _burst(base_url, token_low, 10)
    assert all(status == 200 and code == "0" for status, code in low_results), low_results

    # 超阈值：用 admin 持续并发发「DDL 白名单拒绝」请求把桶打空（在进入 DB 前被拒，不压连接池），
    # 同时主线程发合法 SELECT，必现 429 且全程无 5xx
    high_clients, high_op = make_client("admin", "qa_rl_high")
    token_high = high_clients["http"].session.headers["Authorization"].split(" ", 1)[1]
    flood_statuses: list[int] = []
    stop = threading.Event()

    def flood_one():
        while not stop.is_set():
            try:
                r = requests.post(
                    base_url + "/api/sql/execute",
                    headers={"Authorization": f"Bearer {token_high}"},
                    json={"sql": "DROP TABLE t_order", "params": []},
                    timeout=15,
                )
                flood_statuses.append(r.status_code)
            except Exception:  # noqa: BLE001
                flood_statuses.append(0)

    with concurrent.futures.ThreadPoolExecutor(max_workers=25) as pool:
        futs = [pool.submit(flood_one) for _ in range(25)]
        time.sleep(0.25)
        valid_statuses: list[tuple[int, str]] = []
        for _ in range(6):
            r = requests.post(
                base_url + "/api/sql/execute",
                headers={"Authorization": f"Bearer {token_high}"},
                json={"sql": QUERY, "params": [4001]},
                timeout=20,
            )
            try:
                code = str(r.json().get("code"))
            except Exception:  # noqa: BLE001
                code = "NON_JSON"
            valid_statuses.append((r.status_code, code))
            if r.status_code == 429:
                break
            time.sleep(0.03)
        stop.set()
        for f in futs:
            f.result(timeout=20)

    assert any(s == 429 and c == "RATE_429" for s, c in valid_statuses), f"未触发限流: {valid_statuses}"
    assert all(s in (200, 429) for s, _ in valid_statuses), f"出现预期外状态: {valid_statuses}"
    assert all(s < 500 for s in flood_statuses), f"限流洪峰期间出现 5xx: {sorted(set(flood_statuses))}"

    admin_clients, _ = admin_bundle
    audit = assert_ok(admin_clients["admin"].audit_logs(operator=high_op, status="RATE_LIMITED", size=100))
    assert audit["total"] >= 1, "限流未写审计"
    assert audit["items"][0]["rateLimited"] is True
    assert audit["items"][0]["status"] == "RATE_LIMITED"


@pytest.mark.l2
@pytest.mark.p0
def test_read_timeout_injection_falls_back_to_master(read_bundle, admin_bundle):
    read_clients, operator = read_bundle
    admin_clients, _ = admin_bundle
    try:
        inject = assert_ok(admin_clients["admin"].inject(read_delay_ms=1000, read_timeout_ms=1000, ttl_sec=30))
        assert inject["readDelayMs"] == 1000 and inject["readTimeoutMs"] == 1000
        data = assert_ok(read_clients["sql"].execute(QUERY, [4001], timeout_ms=800))
        assert data["degraded"] is True, f"超时未触发兜底: {data}"
        assert data["rowCount"] >= 1 and data["rateLimited"] is False
    finally:
        assert_ok(admin_clients["admin"].inject(read_delay_ms=0, read_timeout_ms=0))
    after = assert_ok(read_clients["sql"].execute(QUERY, [4001], timeout_ms=3000))
    assert after["degraded"] is False, f"清除注入后仍降级: {after}"

    audit = assert_ok(admin_clients["admin"].audit_logs(operator=operator, size=20))
    assert any(i["degraded"] is True for i in audit["items"]), "降级标记未写审计"


@pytest.mark.l2
@pytest.mark.p0
def test_slow_sql_recorded_with_shard_and_pool_wait(read_bundle, admin_bundle):
    read_clients, operator = read_bundle
    admin_clients, _ = admin_bundle
    try:
        assert_ok(admin_clients["admin"].inject(read_delay_ms=250, ttl_sec=30))
        data = assert_ok(read_clients["sql"].execute(QUERY, [4001], timeout_ms=5000))
        assert data["elapsedMs"] >= 230, f"注入延迟未生效 elapsed={data['elapsedMs']}ms"
        assert data["degraded"] is False
    finally:
        assert_ok(admin_clients["admin"].inject(read_delay_ms=0, read_timeout_ms=0))

    slow = assert_ok(admin_clients["admin"].slow_sql(minMs=100, page=1, size=100))
    assert slow["total"] >= 1
    item = next((i for i in slow["items"] if i.get("operator") == operator), None)
    assert item is not None, f"慢SQL未记录本轮 operator={operator}"
    assert_fields(item, ["traceId", "operator", "sqlDigest", "sqlType", "hitShards",
                         "elapsedMs", "poolWaitMs", "rowCount", "createdAt"])
    assert item["elapsedMs"] >= 200
    assert "t_order_1" in (item["hitShards"] or "")
    assert isinstance(item["poolWaitMs"], int) and item["poolWaitMs"] >= 0


@pytest.mark.l2
def test_pipeline_metrics_and_shadow_verify_shape(admin_bundle):
    admin_clients, _ = admin_bundle
    m = assert_ok(admin_clients["admin"].pipeline_metrics())
    assert_fields(m, ["consumeRate", "lag", "failureRate", "dlqCount", "batchSize", "backpressure"])
    assert isinstance(m["lag"], int) and m["lag"] >= 0
    assert m["batchSize"] in (50, 200)
    assert isinstance(m["backpressure"], bool)

    s = assert_ok(admin_clients["admin"].shadow_verify())
    assert_fields(s, ["tables", "diffRows", "checksumEqual", "maxDelayMs", "perTable"])
    assert s["tables"] == 4 and len(s["perTable"]) == 4
    assert isinstance(s["checksumEqual"], bool)
    assert isinstance(s["diffRows"], int) and s["diffRows"] >= 0
    assert isinstance(s["maxDelayMs"], int) and s["maxDelayMs"] >= 0
    for row in s["perTable"]:
        assert_fields(row, ["table", "masterRows", "shadowRows", "equal"])


@pytest.mark.l2
def test_non_admin_cannot_read_admin_observability(write_bundle):
    clients, _ = write_bundle
    for resp in (
        clients["admin"].audit_logs(size=1),
        clients["admin"].slow_sql(minMs=0, size=1),
        clients["admin"].pipeline_metrics(),
        clients["admin"].shadow_verify(),
    ):
        assert_error(resp, 403, "AUTH_403_ROLE_DENIED")