"""公网入口收口的真实行为测试（鉴权 / 限流 / 健康检查仍开放）。"""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

import pytest
from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mcp_server.config import get_mcp_settings  # noqa: E402
from mcp_server.hardening import RateLimiter  # noqa: E402
from mcp_server.server import create_app  # noqa: E402

MCP_PATH = "/mcp"
HEADERS = {"accept": "application/json, text/event-stream",
           "content-type": "application/json"}
INIT_BODY = {
    "jsonrpc": "2.0", "id": 1, "method": "initialize",
    "params": {"protocolVersion": "2025-06-18", "capabilities": {},
               "clientInfo": {"name": "test", "version": "0"}},
}


@pytest.fixture(scope="module")
def base_settings():
    return replace(get_mcp_settings(), telemetry_enabled=False)


def _client(settings) -> TestClient:
    """必须用 with 进入：Streamable HTTP 的 session manager 在 lifespan 里启动。

    直接实例化 TestClient 会绕过 lifespan，MCP 请求就会以
    `Task group is not initialized` 失败——那是测试脚手架问题，不是入口收口问题。
    """
    return TestClient(create_app(settings))


def test_health_stays_open_even_with_token(base_settings):
    settings = replace(base_settings, auth_token="s3cret", rate_limit_per_minute=0)
    with _client(settings) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["service"] == "plugin-developer-mcp"


def test_token_required_when_configured(base_settings):
    settings = replace(base_settings, auth_token="s3cret", rate_limit_per_minute=0)
    bad = {**HEADERS, "authorization": "Bearer wrong"}
    good = {**HEADERS, "authorization": "Bearer s3cret"}
    with _client(settings) as client:
        assert client.post(MCP_PATH, json=INIT_BODY, headers=HEADERS).status_code == 401
        assert client.post(MCP_PATH, json=INIT_BODY, headers=bad).status_code == 401
        assert client.post(MCP_PATH, json=INIT_BODY, headers=good).status_code != 401


def test_no_token_configured_keeps_public_access(base_settings):
    settings = replace(base_settings, auth_token="", rate_limit_per_minute=0)
    with _client(settings) as client:
        assert client.post(MCP_PATH, json=INIT_BODY, headers=HEADERS).status_code != 401


def test_rate_limit_returns_429_with_retry_after(base_settings):
    settings = replace(base_settings, auth_token="", rate_limit_per_minute=2)
    with _client(settings) as client:
        codes = [
            client.post(MCP_PATH, json=INIT_BODY, headers=HEADERS).status_code
            for _ in range(3)
        ]
        limited = client.post(MCP_PATH, json=INIT_BODY, headers=HEADERS)
    assert codes[0] != 429 and codes[1] != 429
    assert codes[2] == 429
    assert limited.headers.get("retry-after")


def test_rate_limiter_window_is_fixed_and_per_key():
    limiter = RateLimiter(limit_per_minute=2, window_seconds=60)
    assert limiter.allow("1.1.1.1", now=0)[0] is True
    assert limiter.allow("1.1.1.1", now=1)[0] is True
    allowed, retry_after = limiter.allow("1.1.1.1", now=2)
    assert allowed is False and retry_after > 0
    # 另一个来源不受影响
    assert limiter.allow("2.2.2.2", now=2)[0] is True
    # 进入下一个窗口后恢复
    assert limiter.allow("1.1.1.1", now=61)[0] is True
