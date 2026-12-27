#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""统一响应断言工具：code=="0"、HTTP 200/201、业务字段存在性、错误码断言。"""
from __future__ import annotations

from typing import Iterable


def body_json(resp) -> dict:
    try:
        data = resp.json()
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(f"响应不是合法 JSON: HTTP {resp.status_code} {resp.text[:300]}") from exc
    if not isinstance(data, dict):
        raise AssertionError(f"响应 JSON 顶层不是对象: {type(data).__name__}")
    return data


def assert_ok(resp, expected_status: tuple[int, ...] = (200, 201)) -> dict:
    """断言业务成功并返回 data（兼容 POST 200/201）。"""
    if resp.status_code not in expected_status:
        raise AssertionError(f"期望 HTTP {expected_status}，实际 {resp.status_code}: {resp.text[:400]}")
    js = body_json(resp)
    if js.get("code") != "0":
        raise AssertionError(f"期望业务 code=0，实际 {js.get('code')}: {resp.text[:400]}")
    return js.get("data") if isinstance(js.get("data"), dict) else js.get("data")


def assert_error(resp, expected_status: int, expected_code: str) -> dict:
    """断言失败响应：HTTP 状态 + 业务错误码。"""
    if resp.status_code != expected_status:
        raise AssertionError(f"期望 HTTP {expected_status}，实际 {resp.status_code}: {resp.text[:400]}")
    js = body_json(resp)
    if js.get("code") != expected_code:
        raise AssertionError(f"期望错误码 {expected_code}，实际 {js.get('code')}: {resp.text[:400]}")
    return js


def assert_fields(obj: dict, fields: Iterable[str]) -> None:
    missing = [f for f in fields if f not in obj]
    if missing:
        raise AssertionError(f"响应缺少字段 {missing}，实际 keys={list(obj.keys())}")