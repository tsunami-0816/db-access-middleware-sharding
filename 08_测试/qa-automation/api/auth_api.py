#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""认证/令牌接口封装。"""
from __future__ import annotations


class AuthApi:
    def __init__(self, client):
        self.client = client

    def issue(self, operator: str, role: str, secret: str, ttl_sec: int | None = None):
        body = {"operator": operator, "role": role, "secret": secret}
        if ttl_sec is not None:
            body["ttlSec"] = ttl_sec
        return self.client.post("/api/auth/token", json_body=body)