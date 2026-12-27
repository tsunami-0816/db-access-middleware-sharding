#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""L1：测试工具函数单测（纯逻辑，不依赖服务）。"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
import requests

from common.assert_util import assert_error, assert_fields, assert_ok, body_json
from common.request_util import ApiClient


def _resp(status: int, payload: dict) -> requests.Response:
    r = requests.Response()
    r.status_code = status
    r._content = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return r


@pytest.mark.l1
def test_api_client_auto_injects_authorization_header():
    """硬规则回归：token 必须写进 session.headers，不能只存属性。"""
    client = ApiClient("http://127.0.0.1:8099", token="tok-abc")
    assert client.session.headers.get("Authorization") == "Bearer tok-abc"
    assert "Authorization" not in ApiClient("http://127.0.0.1:8099").session.headers


@pytest.mark.l1
def test_assert_ok_accepts_200_and_201():
    data = assert_ok(_resp(200, {"code": "0", "data": {"x": 1}}))
    assert data == {"x": 1}
    data2 = assert_ok(_resp(201, {"code": "0", "data": {"x": 2}}))
    assert data2 == {"x": 2}
    with pytest.raises(AssertionError):
        assert_ok(_resp(200, {"code": "E", "data": None}))


@pytest.mark.l1
def test_assert_error_fields_and_non_json_detection():
    js = assert_error(_resp(403, {"code": "AUTH_403_ROLE_DENIED"}), 403, "AUTH_403_ROLE_DENIED")
    assert js["code"] == "AUTH_403_ROLE_DENIED"
    assert_fields({"a": 1, "b": None}, ["a", "b"])
    with pytest.raises(AssertionError):
        assert_fields({"a": 1}, ["a", "b"])
    bad = SimpleNamespace(status_code=200, text="not-json", json=lambda: (_ for _ in ()).throw(ValueError("bad")))
    with pytest.raises(AssertionError):
        body_json(bad)