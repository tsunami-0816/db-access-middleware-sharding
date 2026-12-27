#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""管理/审计/流水线观测接口封装。"""
from __future__ import annotations


class AdminApi:
    def __init__(self, client):
        self.client = client

    def audit_logs(self, **params):
        return self.client.get("/api/audit/logs", params={k: v for k, v in params.items() if v is not None})

    def slow_sql(self, **params):
        return self.client.get("/api/slow-sql", params={k: v for k, v in params.items() if v is not None})

    def pipeline_metrics(self):
        return self.client.get("/api/pipeline/metrics")

    def shadow_verify(self):
        return self.client.get("/api/shadow/verify")

    def inject(self, read_delay_ms: int | None = None, read_timeout_ms: int | None = None,
               ttl_sec: int | None = None):
        body = {}
        if read_delay_ms is not None:
            body["readDelayMs"] = read_delay_ms
        if read_timeout_ms is not None:
            body["readTimeoutMs"] = read_timeout_ms
        if ttl_sec is not None:
            body["ttlSec"] = ttl_sec
        return self.client.post("/api/admin/inject/delay", json_body=body)

    def dlq_replay(self, max_items: int = 1):
        return self.client.post("/api/pipeline/dlq/replay", json_body={"max": max_items})