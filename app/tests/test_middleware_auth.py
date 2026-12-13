# -*- coding: utf-8 -*-
"""限流中间件的"认证状态"必须经过校验。

真 bug #32：旧 `_check_authenticated` 只看 header 是否存在——
`Authorization: Bearer <随便写>`、甚至客户端自己加一个 `X-User-Id`，
就算"已认证"，匿名用户凭空拿到 10–20 倍配额，限流形同虚设。
"""
import os
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import auth
import middleware as M
import security
from auth import JWTManager, UserRole


@pytest.fixture
def app_client(monkeypatch):
    """匿名 2 / 认证 5，窗口 60s 的独立限流器。"""
    limiter = M.InMemoryRateLimiter()
    monkeypatch.setattr(M, "rate_limiter", limiter)
    monkeypatch.setattr(M, "RATE_LIMITS", {
        "/api/search": M.RateLimitConfig(
            anonymous_limit=2, authenticated_limit=5,
            window_seconds=60, key_prefix="rl_search",
        )
    })

    app = FastAPI()

    @app.get("/api/search")
    def search():
        return {"ok": True}

    @app.get("/healthz")
    def health():
        return {"ok": True}

    app.add_middleware(M.RateLimitMiddleware, enabled=True)
    return TestClient(app), limiter


@pytest.fixture
def real_token(monkeypatch):
    monkeypatch.setattr(auth.user_store, "is_token_current", lambda username, ver: True)
    token, _ = JWTManager.create_access_token("u1", UserRole.VIEWER, 0)
    return token


def test_real_jwt_gets_authenticated_quota(app_client, real_token):
    client, _ = app_client
    headers = {"Authorization": f"Bearer {real_token}"}
    for _ in range(5):
        assert client.get("/api/search", headers=headers).status_code == 200
    assert client.get("/api/search", headers=headers).status_code == 429


def test_garbage_bearer_does_not_buy_extra_quota(app_client):
    """随手写一个 Bearer 不能变成"已认证"。"""
    client, _ = app_client
    headers = {"Authorization": "Bearer not-a-real-token"}
    for _ in range(2):
        assert client.get("/api/search", headers=headers).status_code == 200
    assert client.get("/api/search", headers=headers).status_code == 429


def test_self_asserted_user_header_does_not_buy_extra_quota(app_client):
    """X-User-Id / X-User-Role 由客户端控制，不能拿来放大配额。"""
    client, _ = app_client
    headers = {"X-User-Id": "admin", "X-User-Role": "admin"}
    for _ in range(2):
        assert client.get("/api/search", headers=headers).status_code == 200
    assert client.get("/api/search", headers=headers).status_code == 429


def test_expired_token_is_treated_as_anonymous(app_client, monkeypatch):
    client, _ = app_client
    monkeypatch.setattr(auth, "JWT_ACCESS_TOKEN_EXPIRE_MINUTES", -1)
    monkeypatch.setattr(auth.user_store, "is_token_current", lambda username, ver: True)
    token, _ = JWTManager.create_access_token("u1", UserRole.VIEWER, 0)
    headers = {"Authorization": f"Bearer {token}"}
    for _ in range(2):
        assert client.get("/api/search", headers=headers).status_code == 200
    assert client.get("/api/search", headers=headers).status_code == 429


def test_revoked_token_version_is_treated_as_anonymous(app_client, monkeypatch):
    """令牌版本对不上（改密/降权后）不能继续享受认证配额。"""
    client, _ = app_client
    monkeypatch.setattr(auth.user_store, "is_token_current", lambda username, ver: False)
    token, _ = JWTManager.create_access_token("u1", UserRole.VIEWER, 0)
    headers = {"Authorization": f"Bearer {token}"}
    for _ in range(2):
        assert client.get("/api/search", headers=headers).status_code == 200
    assert client.get("/api/search", headers=headers).status_code == 429


def test_cookie_token_also_counts_as_authenticated(app_client, real_token):
    """浏览器端用 cookie 带令牌，同样要按已认证计额。"""
    client, _ = app_client
    client.cookies.set("aikb_token", real_token)
    for _ in range(5):
        assert client.get("/api/search").status_code == 200
    assert client.get("/api/search").status_code == 429


# ---------- 中间件其它分支 ----------

def test_unlimited_path_passes_through_without_headers(app_client):
    client, _ = app_client
    response = client.get("/healthz")
    assert response.status_code == 200
    assert "X-RateLimit-Limit" not in response.headers


def test_disabled_middleware_never_limits(monkeypatch):
    limiter = M.InMemoryRateLimiter()
    monkeypatch.setattr(M, "rate_limiter", limiter)
    app = FastAPI()

    @app.get("/api/search")
    def search():
        return {"ok": True}

    app.add_middleware(M.RateLimitMiddleware, enabled=False)
    client = TestClient(app)
    for _ in range(20):
        assert client.get("/api/search").status_code == 200


def test_429_body_carries_real_retry_after(app_client):
    client, _ = app_client
    for _ in range(2):
        client.get("/api/search")
    blocked = client.get("/api/search")
    assert blocked.status_code == 429
    body = blocked.json()["error"]
    assert body["code"] == "RATE_LIMITED"
    assert body["details"]["retry_after"] >= 1
    assert int(blocked.headers["Retry-After"]) >= 1
    assert blocked.headers["X-RateLimit-Remaining"] == "0"


def test_authenticated_limit_is_reported_in_headers(app_client, real_token):
    client, _ = app_client
    response = client.get("/api/search", headers={"Authorization": f"Bearer {real_token}"})
    assert response.headers["X-RateLimit-Limit"] == "5"
    assert response.headers["X-RateLimit-Remaining"] == "4"


# ---------- 标识符提取 ----------

class _Req:
    def __init__(self, headers=None, client=None, cookies=None):
        self.headers = headers or {}
        self.client = client
        self.cookies = cookies or {}


class _Peer:
    host = "203.0.113.77"


def test_identifier_prefers_first_forwarded_ip():
    req = _Req({"x-forwarded-for": " 198.51.100.7 , 203.0.113.78 "}, _Peer())
    assert M.get_client_identifier(req) == "198.51.100.7"


def test_identifier_falls_back_to_real_ip_then_peer():
    assert M.get_client_identifier(_Req({"x-real-ip": "203.0.113.5"}, _Peer())) == "203.0.113.5"
    assert M.get_client_identifier(_Req({}, _Peer())) == "203.0.113.77"
    assert M.get_client_identifier(_Req({}, None)) == "unknown"


# ---------- 过期清理 ----------

def test_cleanup_drops_stale_and_empty_entries(monkeypatch):
    limiter = M.InMemoryRateLimiter()
    now = time.time()
    limiter._store["old"].add_request(now - 7200)
    limiter._store["fresh"].add_request(now)
    limiter._store["empty"]
    limiter._cleanup_expired()
    assert list(limiter._store) == ["fresh"]


# ---------- 辅助函数 ----------

def test_rate_limit_checker_unknown_endpoint_allows(app_client):
    checker = M.RateLimitChecker("/api/not-limited")
    allowed, remaining, reset = __import__("asyncio").run(
        checker(_Req({}, _Peer()), False)
    )
    assert (allowed, remaining, reset) == (True, -1, 0)


def test_rate_limit_checker_uses_endpoint_config(app_client):
    import asyncio

    checker = M.RateLimitChecker("/api/search")
    results = [asyncio.run(checker(_Req({"x-real-ip": "203.0.113.9"}, _Peer()), False))
               for _ in range(3)]
    assert [r[0] for r in results] == [True, True, False]


def test_get_rate_limit_headers_unknown_endpoint_is_empty():
    assert M.get_rate_limit_headers("/api/nope", 1, 2) == {}


def test_get_rate_limit_headers_reflects_limit_kind(app_client):
    anon = M.get_rate_limit_headers("/api/search", 0, 123)
    authed = M.get_rate_limit_headers("/api/search", 0, 123, is_authenticated=True)
    assert anon["X-RateLimit-Limit"] == "2"
    assert authed["X-RateLimit-Limit"] == "5"


def test_check_rate_limit_sync_allows_then_blocks(app_client):
    id_ = f"198.51.100.{os.getpid() % 200 + 1}"
    assert M.check_rate_limit_sync(id_, "/api/search")[0] is True
    assert M.check_rate_limit_sync(id_, "/api/search")[0] is True
    assert M.check_rate_limit_sync(id_, "/api/search")[0] is False
    assert M.check_rate_limit_sync(id_, "/api/nope") == (True, -1, 0)


# ---------- security.verified_principal ----------

def test_verified_principal_returns_none_without_token():
    assert security.verified_principal(_Req({})) is None
    assert security.verified_principal(_Req({"authorization": "Bearer   "})) is None


def test_verified_principal_rejects_broken_token():
    assert security.verified_principal(_Req({"authorization": "Bearer abc.def.ghi"})) is None
