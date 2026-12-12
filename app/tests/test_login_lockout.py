"""登录失败锁定（整改第 28 项）。

要点：连续失败达阈值后临时锁定；锁定期间不再验密；成功登录清零计数；
不存在的用户名也计数，避免"只有真实账号会被锁"变成枚举信号。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR / "src"))

os.environ.setdefault("AIKB_AUTH_MODE", "strict")
os.environ.setdefault("AIKB_ADMIN_PASSWORD", "Admin-Passw0rd-For-Test")
os.environ.setdefault("AIKB_JWT_SECRET", "test-secret-for-lockout-0123456789")

import auth as auth_mod  # noqa: E402


@pytest.fixture()
def store(monkeypatch):
    monkeypatch.setattr(auth_mod.UserStore, "LOGIN_MAX_FAILURES", 3)
    monkeypatch.setattr(auth_mod.UserStore, "LOGIN_LOCK_SECONDS", 60)
    s = auth_mod.UserStore()
    s.initialize_default_users()
    return s


def _fail(store, username, times):
    for _ in range(times):
        store.record_failure(username)


def test_lockout_after_threshold(store):
    assert store.lock_remaining("admin") == 0
    _fail(store, "admin", 3)
    assert store.lock_remaining("admin") > 0


def test_below_threshold_not_locked(store):
    _fail(store, "admin", 2)
    assert store.lock_remaining("admin") == 0


def test_lock_expires_after_window(store):
    _fail(store, "admin", 3)
    state = store._login_failures["admin"]
    state[1] = 0.0  # 手动把锁定截止时间拨到过去
    assert store.lock_remaining("admin") == 0


def test_success_resets_counter(store):
    _fail(store, "admin", 2)
    store.record_success("admin")
    assert "admin" not in store._login_failures
    _fail(store, "admin", 2)
    assert store.lock_remaining("admin") == 0


def test_unknown_user_is_counted_too(store):
    """未注册用户名同样计数，否则攻击者可以从"是否会被锁"判断账号存在性。"""
    ret = store.record_failure("nobody")
    assert ret == 2
    _fail(store, "nobody", 2)
    assert store.lock_remaining("nobody") > 0


def test_record_failure_reports_remaining(store):
    assert store.record_failure("admin") == 2
    assert store.record_failure("admin") == 1
    assert store.record_failure("admin") == 0


def test_lock_error_carries_retry_after():
    from errors import AccountLockedError, ErrorCode

    err = AccountLockedError(42)
    assert err.code is ErrorCode.ACCOUNT_LOCKED
    assert err.status_code == 429
    assert err.details["retry_after_seconds"] == 42


def test_login_endpoint_locks(monkeypatch):
    """端到端：连续错密码后返回 429 + Retry-After。"""
    from fastapi import FastAPI
    from starlette.testclient import TestClient

    from errors import APIError, api_error_handler

    monkeypatch.setattr(auth_mod.UserStore, "LOGIN_MAX_FAILURES", 3)
    monkeypatch.setattr(auth_mod.UserStore, "LOGIN_LOCK_SECONDS", 60)
    auth_mod.user_store = auth_mod.UserStore()
    auth_mod.user_store.initialize_default_users()

    app = FastAPI()
    app.add_exception_handler(APIError, api_error_handler)
    app.include_router(auth_mod.create_auth_router())
    client = TestClient(app)

    bad = {"username": "admin", "password": "wrong-password"}
    for _ in range(2):
        assert client.post("/api/auth/login", json=bad).status_code == 401
    resp = client.post("/api/auth/login", json=bad)
    assert resp.status_code == 429
    assert "Retry-After" in resp.headers
    assert resp.json()["error"]["code"] == "ACCOUNT_LOCKED"

    # 即便密码正确，锁定期间也不放行
    good = {"username": "admin", "password": "Admin-Passw0rd-For-Test"}
    assert client.post("/api/auth/login", json=good).status_code == 429
