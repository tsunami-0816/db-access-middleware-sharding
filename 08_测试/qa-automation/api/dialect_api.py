#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""跨库方言转换接口封装。"""
from __future__ import annotations


class DialectApi:
    def __init__(self, client):
        self.client = client

    def translate(self, sql: str):
        return self.client.post("/api/dialect/translate", json_body={"sql": sql})