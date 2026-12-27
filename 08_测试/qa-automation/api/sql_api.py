#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""SQL 执行接口封装。"""
from __future__ import annotations


class SqlApi:
    def __init__(self, client):
        self.client = client

    def execute(self, sql: str, params: list | None = None, dialect: str | None = None,
                max_rows: int | None = None, timeout_ms: int | None = None):
        body = {"sql": sql, "params": params or []}
        if dialect:
            body["dialect"] = dialect
        if max_rows is not None:
            body["maxRows"] = max_rows
        if timeout_ms is not None:
            body["timeoutMs"] = timeout_ms
        return self.client.post("/api/sql/execute", json_body=body)