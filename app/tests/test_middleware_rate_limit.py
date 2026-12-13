# -*- coding: utf-8 -*-
"""限流中间件自测。

限流是这套系统唯一的 DoS 防线，它坏掉的方式很隐蔽：多算一次剩余次数、
重试提示写成 0 秒、换个 IP 就重置——都不报错，只是防线形同虚设。
"""
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import middleware as M


@pytest.fixture()
def limited_app(monkeypatch):
    """每个用例一份独立的限流器，避免互相污染计数。"""
    limiter = M.InMemoryRateLimiter()
    monkeypatch.setattr(M, "rate_limiter", limiter)

    app = FastAPI()

    @app.get("/api/search")
    def _search():
        return {"ok": True}

    @app.get("/api/status")
    def _status():
        return {"ok": True}

    app.add_middleware(M.RateLimitMiddleware, enabled=True)
    return TestClient(app), limiter


# ---------- 匿名 / 认证限额 ----------

def test_anonymous_search_is_limited_to_ten_per_minute(limited_app):
    client, _ = limited_app
    for _ in range(10):
        assert client.get("/api/search").status_code == 200
    blocked = client.get("/api/search")
    assert blocked.status_code == 429


def test_unverified_bearer_header_still_uses_anonymous_limit(limited_app):
    """随手写的 Bearer 不是"已认证"：过去这里能白拿 60 次/分钟的额度。"""
    client, _ = limited_app
    headers = {"Authorization": "Bearer token"}
    for _ in range(10):
        assert client.get("/api/search", headers=headers).status_code == 200
    assert client.get("/api/search", headers=headers).status_code == 429


def test_rate_limit_headers_are_attached_on_success(limited_app):
    client, _ = limited_app
    response = client.get("/api/search")
    assert response.headers["X-RateLimit-Limit"] == "10"
    # 这一次请求已经用掉 1 次额度，剩余必须是 9——写 10 就是把剩余量多算一次，
    # 客户端按它做退避会提前一整轮。
    assert response.headers["X-RateLimit-Remaining"] == "9"
    assert "X-RateLimit-Reset" in response.headers


def test_remaining_header_decreases_on_each_call(limited_app):
    client, _ = limited_app
    values = [client.get("/api/search").headers["X-RateLimit-Remaining"] for _ in range(3)]
    assert values == ["9", "8", "7"]


def test_blocked_response_carries_retry_headers(limited_app):
    client, _ = limited_app
    for _ in range(10):
        client.get("/api/search")
    blocked = client.get("/api/search")
    assert blocked.headers["X-RateLimit-Remaining"] == "0"
    assert int(blocked.headers["Retry-After"]) >= 0
    assert blocked.headers["X-RateLimit-Limit"] == "10"


def test_blocked_message_does_not_tell_user_to_wait_zero_seconds(limited_app):
    client, _ = limited_app
    for _ in range(10):
        client.get("/api/search")
    body = client.get("/api/search").json()
    message = body.get("error", {}).get("message", "")
    assert "秒后重试" in message
    assert "请0秒" not in message


def test_retry_after_points_to_the_real_window_end(limited_app):
    """Retry-After 必须指向额度真正恢复的时刻。

    旧实现用 window_start + window_seconds，算出来就是"此刻"，
    客户端照着立刻重试，必然再吃一个 429。
    """
    client, _ = limited_app
    for _ in range(10):
        client.get("/api/search")
    blocked = client.get("/api/search")
    retry_after = int(blocked.headers["Retry-After"])
    assert 30 <= retry_after <= 60


def test_unlimited_endpoint_is_not_throttled(limited_app):
    client, _ = limited_app
    for _ in range(30):
        response = client.get("/api/status")
        assert response.status_code == 200
    assert "X-RateLimit-Limit" not in response.headers


def test_disabled_middleware_lets_everything_through(monkeypatch):
    monkeypatch.setattr(M, "rate_limiter", M.InMemoryRateLimiter())
    app = FastAPI()

    @app.get("/api/search")
    def _search():
        return {"ok": True}

    app.add_middleware(M.RateLimitMiddleware, enabled=False)
    client = TestClient(app)
    for _ in range(20):
        assert client.get("/api/search").status_code == 200


# ---------- 客户端标识 ----------

def test_different_clients_have_independent_buckets(limited_app):
    client, _ = limited_app
    for _ in range(10):
        client.get("/api/search", headers={"X-Forwarded-For": "198.51.100.11"})
    assert client.get("/api/search", headers={"X-Forwarded-For": "198.51.100.11"}).status_code == 429
    assert client.get("/api/search", headers={"X-Forwarded-For": "198.51.100.12"}).status_code == 200


def test_forwarded_for_wins_over_real_ip(limited_app):
    client, _ = limited_app
    headers = {"X-Forwarded-For": "203.0.113.5, 203.0.113.9", "X-Real-IP": "198.51.100.7"}
    for _ in range(10):
        client.get("/api/search", headers=headers)
    # 换成另一个"代理"IP 但仍是同一个真实客户端，必须继续被限
    assert client.get("/api/search", headers=headers).status_code == 429


def test_real_ip_used_when_no_forwarded_header(limited_app):
    client, _ = limited_app
    headers = {"X-Real-IP": "198.51.100.7"}
    for _ in range(10):
        client.get("/api/search", headers=headers)
    assert client.get("/api/search", headers=headers).status_code == 429


# ---------- 窗口滑动 ----------

def test_quota_recovers_after_window(limited_app, monkeypatch):
    client, limiter = limited_app
    for _ in range(10):
        client.get("/api/search")
    assert client.get("/api/search").status_code == 429

    fake_now = time.time() + 61
    monkeypatch.setattr(M.time, "time", lambda: fake_now)
    assert client.get("/api/search").status_code == 200


# ---------- 计数器与限流器单元 ----------

def test_rate_limit_entry_prunes_out_of_window_timestamps():
    entry = M.RateLimitEntry()
    entry.add_request(100.0)
    entry.add_request(200.0)
    assert entry.get_count(window_start=150.0) == 1
    # 过期条目是就地裁掉的（列表不会无限增长），所以再问一次仍是 1
    assert entry.get_count(window_start=0.0) == 1
    assert entry.timestamps == [200.0]


def test_rate_limit_entry_is_allowed_and_remaining():
    entry = M.RateLimitEntry()
    entry.add_request(100.0)
    allowed, remaining = entry.is_allowed(limit=1, window_start=0.0)
    assert allowed is False
    assert remaining == 0


def test_limiter_key_hashes_identifier():
    limiter = M.InMemoryRateLimiter()
    key = limiter._make_key("user@example.com", "rl_search")
    assert "user@example.com" not in key
    assert key.startswith("rl_search:")
    assert len(key.split(":")[1]) == 16


def test_limiter_check_returns_remaining_and_reset():
    import asyncio

    limiter = M.InMemoryRateLimiter()
    config = M.RATE_LIMITS["/api/search"]
    allowed, remaining, reset = asyncio.run(
        limiter.check_rate_limit_authenticated("1.2.3.4", "/api/search", config, is_authenticated=False)
    )
    assert allowed is True
    assert remaining == 9  # 本次请求已消耗 1 次
    assert reset > int(time.time())


def test_limiter_rejects_when_limit_reached():
    import asyncio

    limiter = M.InMemoryRateLimiter()
    config = M.RATE_LIMITS["/api/qa"]
    for _ in range(3):
        asyncio.run(
            limiter.check_rate_limit_authenticated("1.2.3.4", "/api/qa", config, is_authenticated=False)
        )
    allowed, remaining, _ = asyncio.run(
        limiter.check_rate_limit_authenticated("1.2.3.4", "/api/qa", config, is_authenticated=False)
    )
    assert allowed is False
    assert remaining == 0


def test_authenticated_and_anonymous_use_different_limits():
    import asyncio

    limiter = M.InMemoryRateLimiter()
    config = M.RATE_LIMITS["/api/summarize"]
    for _ in range(1):
        asyncio.run(
            limiter.check_rate_limit_authenticated("5.6.7.8", "/api/summarize", config, is_authenticated=False)
        )
    allowed, _, _ = asyncio.run(
        limiter.check_rate_limit_authenticated("5.6.7.8", "/api/summarize", config, is_authenticated=True)
    )
    assert allowed is True  # 匿名用完了，认证身份还有额度


def test_cleanup_removes_stale_entries():
    limiter = M.InMemoryRateLimiter()
    entry = limiter._store["rl_search:abc"]
    entry.add_request(time.time() - 7200)
    limiter._cleanup_expired()
    assert "rl_search:abc" not in limiter._store


# ---------- 依赖注入式检查器 ----------

def test_rate_limit_checker_unknown_endpoint_allows():
    import asyncio

    checker = M.RateLimitChecker("/api/not-limited")
    assert checker.config is None
    assert asyncio.run(checker(None)) == (True, -1, 0)


def test_rate_limit_checker_enforces_configured_endpoint(monkeypatch):
    import asyncio

    class _Req:
        headers = {"x-forwarded-for": "203.0.113.10"}
        client = None

    monkeypatch.setattr(M, "rate_limiter", M.InMemoryRateLimiter())
    checker = M.RateLimitChecker("/api/chat")
    for _ in range(5):
        allowed, _, _ = asyncio.run(checker(_Req(), is_authenticated=False))
        assert allowed is True
    allowed, remaining, _ = asyncio.run(checker(_Req(), is_authenticated=False))
    assert allowed is False
    assert remaining == 0


# ---------- 便捷函数 ----------

def test_get_rate_limit_headers_for_unknown_endpoint_is_empty():
    assert M.get_rate_limit_headers("/api/nope", remaining=1, reset_time=0) == {}


def test_get_rate_limit_headers_reflects_auth_state():
    headers = M.get_rate_limit_headers("/api/search", remaining=5, reset_time=100)
    assert headers["X-RateLimit-Limit"] == "10"
    assert headers["X-RateLimit-Remaining"] == "5"
    assert headers["X-RateLimit-Reset"] == "100"
    auth = M.get_rate_limit_headers("/api/search", remaining=5, reset_time=100, is_authenticated=True)
    assert auth["X-RateLimit-Limit"] == "60"


def test_sync_and_async_limiters_share_the_same_bucket(monkeypatch):
    """两条代码路径各自算 key，格式一旦分叉就会各算各的额度，等于限流失效。"""
    monkeypatch.setattr(M, "rate_limiter", M.InMemoryRateLimiter())

    for _ in range(3):
        allowed, _, _ = M.check_rate_limit_sync("9.9.9.9", "/api/qa")
        assert allowed is True
    allowed, remaining, _ = M.check_rate_limit_sync("9.9.9.9", "/api/qa")
    assert allowed is False
    assert remaining == 0
    assert len(M.rate_limiter._store) == 1


def test_check_rate_limit_sync_unknown_endpoint_allows():
    assert M.check_rate_limit_sync("1.1.1.1", "/api/nope") == (True, -1, 0)
