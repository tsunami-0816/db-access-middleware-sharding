#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""L2：认证与令牌接口测试。"""
from __future__ import annotations

import uuid

import pytest

from common.assert_util import assert_error, assert_fields, assert_ok


@pytest.mark.l2
@pytest.mark.p0
def test_issue_token_for_three_roles(unauth_client, secret):
    for role in ("read", "write", "admin"):
        op = f"qa_auth_{role}_{uuid.uuid4().hex[:8]}"
        resp = unauth_client.post("/api/auth/token", json_body={"operator": op, "role": role, "secret": secret})
        data = assert_ok(resp)
        assert_fields(data, ["token", "operator", "role", "expiresAt"])
        assert data["operator"] == op
        assert data["role"] == role
        assert isinstance(data["token"], str) and data["token"].startswith("v1.")


@pytest.mark.l2
def test_wrong_secret_rejected(unauth_client):
    resp = unauth_client.post("/api/auth/token", json_body={
        "operator": f"qa_wrong_{uuid.uuid4().hex[:8]}", "role": "read", "secret": "wrong-secret"})
    assert_error(resp, 401, "AUTH_401_TOKEN_INVALID")


@pytest.mark.l2
def test_issue_token_bad_role_or_operator_rejected(unauth_client, secret):
    r1 = unauth_client.post("/api/auth/token", json_body={"operator": "qa_bad_role", "role": "root", "secret": secret})
    assert_error(r1, 400, "SQL_400_BAD_REQUEST")
    r2 = unauth_client.post("/api/auth/token", json_body={"operator": "", "role": "read", "secret": secret})
    assert_error(r2, 400, "SQL_400_BAD_REQUEST")


@pytest.mark.l2
@pytest.mark.p0
def test_missing_and_invalid_token_rejected(unauth_client):
    r1 = unauth_client.get("/api/meta/tables")
    assert_error(r1, 401, "AUTH_401_TOKEN_MISSING")
    r2 = unauth_client.get("/api/meta/tables", headers={"Authorization": "Bearer not-a-valid-token"})
    assert_error(r2, 401, "AUTH_401_TOKEN_INVALID")