#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""pytest 全局夹具：环境加载、令牌签发（每个用例独立 operator 防限流串扰）、真实中间件连接。"""
from __future__ import annotations

import sys
import uuid
from pathlib import Path

import pytest
import redis
import requests

QA_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = QA_ROOT.parents[1]
EVIDENCE_DIR = PROJECT_ROOT / "08_测试" / "evidence"
ENV_FILE = PROJECT_ROOT / "05_代码" / ".env"

if str(QA_ROOT) not in sys.path:
    sys.path.insert(0, str(QA_ROOT))

from api.admin_api import AdminApi  # noqa: E402
from api.auth_api import AuthApi  # noqa: E402
from api.dialect_api import DialectApi  # noqa: E402
from api.meta_api import MetaApi  # noqa: E402
from api.sql_api import SqlApi  # noqa: E402
from common.assert_util import assert_ok  # noqa: E402
from common.db_util import DbHelper  # noqa: E402
from common.request_util import ApiClient  # noqa: E402


def _load_env(path: Path) -> dict:
    env: dict[str, str] = {}
    if not path.exists():
        return env
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip().strip('"').strip("'")
    return env


@pytest.fixture(scope="session")
def env() -> dict:
    return _load_env(ENV_FILE)


@pytest.fixture(scope="session")
def base_url(env) -> str:
    return f"http://127.0.0.1:{env.get('BACKEND_PORT', '8099')}"


@pytest.fixture(scope="session")
def secret(env) -> str:
    return env["DBAM_TOKEN_SECRET"]


@pytest.fixture(scope="session")
def project_root() -> Path:
    return PROJECT_ROOT


@pytest.fixture(scope="session")
def evidence_dir() -> Path:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    return EVIDENCE_DIR


@pytest.fixture(scope="session", autouse=True)
def ensure_stack(base_url):
    try:
        r = requests.get(base_url + "/api/health", timeout=5)
    except Exception as exc:  # noqa: BLE001
        pytest.exit(f"后端未启动（{base_url}）: {exc}", returncode=3)
    if r.status_code != 200:
        pytest.exit(f"后端健康检查返回 HTTP {r.status_code}", returncode=3)
    js = r.json()
    if js.get("data", {}).get("status") != "UP":
        pytest.exit(f"后端健康状态非 UP: {r.text[:300]}", returncode=3)


@pytest.fixture
def unauth_client(base_url):
    return ApiClient(base_url)


@pytest.fixture
def token_factory(base_url, secret):
    """返回 (token, operator)；每次调用生成唯一 operator，避免 token bucket 互相干扰。"""

    def _issue(role: str = "read", prefix: str = "qa") -> tuple[str, str]:
        operator = f"{prefix}_{uuid.uuid4().hex[:12]}"
        r = requests.post(
            base_url + "/api/auth/token",
            json={"operator": operator, "role": role, "secret": secret},
            timeout=20,
        )
        data = assert_ok(r)
        token = data.get("token")
        assert token, f"签发令牌响应缺少 token: {r.text[:300]}"
        return token, operator

    return _issue


@pytest.fixture
def make_client(base_url, token_factory):
    """构造绑定唯一 operator 的 API 客户端集合。返回 (clients, operator)。"""

    def _make(role: str = "read", prefix: str = "qa"):
        token, operator = token_factory(role, prefix)
        client = ApiClient(base_url, token=token, timeout=30)
        clients = {
            "http": client,
            "auth": AuthApi(client),
            "sql": SqlApi(client),
            "meta": MetaApi(client),
            "dialect": DialectApi(client),
            "admin": AdminApi(client),
        }
        return clients, operator

    return _make


@pytest.fixture
def read_bundle(make_client):
    return make_client("read", "qa_read")


@pytest.fixture
def write_bundle(make_client):
    return make_client("write", "qa_write")


@pytest.fixture
def admin_bundle(make_client):
    return make_client("admin", "qa_admin")


@pytest.fixture
def db(env):
    return DbHelper(env)


@pytest.fixture
def redis_client(env):
    return redis.Redis(
        host=env.get("DBAM_REDIS_HOST", "127.0.0.1"),
        port=int(env.get("DBAM_REDIS_PORT", 6382)),
        decode_responses=True,
        socket_timeout=5,
    )