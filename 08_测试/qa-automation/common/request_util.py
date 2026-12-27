#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""统一 HTTP 客户端：自动带 Bearer token、统一超时、返回 requests.Response。"""
from __future__ import annotations

from typing import Any

import requests


class ApiClient:
    """项目 API 客户端。

    硬规则：构造函数收到 token 后立即写入 session.headers["Authorization"]，不能只存实例属性。
    """

    def __init__(self, base_url: str, token: str | None = None, timeout: int = 20):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({"Accept": "application/json"})
        self.token = token
        if token:
            self.session.headers["Authorization"] = f"Bearer {token}"

    def request(self, method: str, path: str, *, json_body: Any = None, params: dict | None = None,
                headers: dict | None = None, timeout: int | None = None):
        url = path if path.startswith("http") else self.base_url + path
        return self.session.request(
            method.upper(),
            url,
            json=json_body,
            params=params,
            headers=headers,
            timeout=self.timeout if timeout is None else timeout,
        )

    def get(self, path: str, **kwargs):
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs):
        return self.request("POST", path, **kwargs)