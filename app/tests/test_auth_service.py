# -*- coding: utf-8 -*-
"""auth 服务的刷新寿命、改密换发令牌、配置开关读取。"""
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import auth as A
from errors import APIError, api_error_handler


@pytest.fixture
def store(monkeypatch):
    """每个用例一份干净的用户存储，不继承全局 admin。"""
    s = A.UserStore()
    monkeypatch.setattr(A, "user_store", s)
    monkeypatch.setenv("AIKB_ADMIN_PASSWORD", "AdminPassw0rd!x")
    s.initialize_default_users()
    return s


@pytest.fixture
def client(store):
    app = FastAPI()
    # 生产环境由 api_server 注册这个处理器；测试 app 也要有，
    # 否则 UnauthorizedError 会直接冒泡成未处理异常而不是 401。
    app.add_exception_handler(APIError, api_error_handler)
    app.include_router(A.create_auth_router())
    return TestClient(app)


def _token(store, username="admin", role=A.UserRole.ADMIN, iat=None):
    """签一个指定签发时间的令牌（用于构造"很久以前登录"的场景）。"""
    now = int(time.time())
    payload = {
        "sub": username,
        "role": role.value,
        "exp": now + 3600,                      # 仍然有效
        "iat": now if iat is None else int(iat),  # 但可能是很久以前签发的
        "ver": store.get_user(username).token_version,
        "token_type": "access",
    }
    import jwt

    return jwt.encode(payload, A.JWT_SECRET, algorithm=A.JWT_ALGORITHM)


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


# ---------- 刷新令牌的总寿命 ----------

def test_refresh_within_window_succeeds(store, client):
    tok = _token(store)
    r = client.post("/api/auth/refresh", headers=_auth(tok))
    assert r.status_code == 200
    assert r.json()["access_token"] != tok


def test_refresh_refused_after_total_lifetime(store, client):
    """旧实现每次刷新都无条件续 60 分钟，令牌可以永久有效。"""
    old_iat = int(time.time()) - (A.JWT_REFRESH_TOKEN_EXPIRE_DAYS * 86400) - 10
    tok = _token(store, iat=old_iat)
    r = client.post("/api/auth/refresh", headers=_auth(tok))
    assert r.status_code == 401
    assert "最长有效期" in r.json()["error"]["message"]


def test_refresh_just_inside_lifetime_still_works(store, client):
    """边界：刚进入有效期内一小时，必须还能刷新。"""
    iat = int(time.time()) - (A.JWT_REFRESH_TOKEN_EXPIRE_DAYS * 86400) + 3600
    tok = _token(store, iat=iat)
    assert client.post("/api/auth/refresh", headers=_auth(tok)).status_code == 200


# ---------- 改密后换发令牌 ----------

def test_change_password_returns_usable_new_token(client):
    """改密会递增 token_version，旧令牌当场失效；必须回一个新令牌。"""
    login = client.post("/api/auth/login",
                        json={"username": "admin", "password": "AdminPassw0rd!x"})
    old = login.json()["access_token"]

    r = client.post("/api/auth/change-password",
                    headers=_auth(old),
                    json={"old_password": "AdminPassw0rd!x",
                          "new_password": "BrandNewPassw0rd!y"})
    assert r.status_code == 200
    fresh = r.json()["access_token"]

    # 旧令牌已被吊销
    assert client.get("/api/auth/me", headers=_auth(old)).status_code == 401
    # 新令牌立刻可用，用户不需要重新登录
    me = client.get("/api/auth/me", headers=_auth(fresh))
    assert me.status_code == 200
    assert me.json()["username"] == "admin"


def test_change_password_rejects_wrong_old_password(client):
    tok = client.post("/api/auth/login",
                      json={"username": "admin", "password": "AdminPassw0rd!x"}).json()["access_token"]
    r = client.post("/api/auth/change-password",
                    headers=_auth(tok),
                    json={"old_password": "wrong", "new_password": "BrandNewPassw0rd!y"})
    assert r.status_code == 400
    assert "原口令" in r.json()["detail"]


def test_change_password_rejects_short_and_same(client):
    tok = client.post("/api/auth/login",
                      json={"username": "admin", "password": "AdminPassw0rd!x"}).json()["access_token"]
    short = client.post("/api/auth/change-password", headers=_auth(tok),
                        json={"old_password": "AdminPassw0rd!x", "new_password": "short"})
    assert short.status_code == 400 and "12" in short.json()["detail"]

    same = client.post("/api/auth/change-password", headers=_auth(tok),
                       json={"old_password": "AdminPassw0rd!x",
                             "new_password": "AdminPassw0rd!x"})
    assert same.status_code == 400 and "不能与原口令相同" in same.json()["detail"]


# ---------- 配置开关 ----------

def test_allow_register_reads_aikb_prefix(monkeypatch):
    monkeypatch.delenv("AUTH_ALLOW_REGISTER", raising=False)
    monkeypatch.setenv("AIKB_ALLOW_REGISTER", "true")
    assert A._resolve_allow_register() is True


def test_allow_register_legacy_name_still_honoured(monkeypatch):
    monkeypatch.delenv("AIKB_ALLOW_REGISTER", raising=False)
    monkeypatch.setenv("AUTH_ALLOW_REGISTER", "true")
    assert A._resolve_allow_register() is True


def test_allow_register_defaults_to_false(monkeypatch):
    monkeypatch.delenv("AIKB_ALLOW_REGISTER", raising=False)
    monkeypatch.delenv("AUTH_ALLOW_REGISTER", raising=False)
    assert A._resolve_allow_register() is False


def test_allow_register_ignores_junk(monkeypatch):
    monkeypatch.setenv("AIKB_ALLOW_REGISTER", "  TRUE  ")
    assert A._resolve_allow_register() is True
    monkeypatch.setenv("AIKB_ALLOW_REGISTER", "yes")
    assert A._resolve_allow_register() is False


def test_anonymous_role_from_env(monkeypatch):
    monkeypatch.setenv("AIKB_ANONYMOUS_ROLE", "editor")
    assert A._resolve_anonymous_role() is A.UserRole.EDITOR


def test_anonymous_role_invalid_falls_back_to_viewer(monkeypatch):
    monkeypatch.setenv("AIKB_ANONYMOUS_ROLE", "superuser")
    assert A._resolve_anonymous_role() is A.UserRole.VIEWER


def test_anonymous_role_unset_is_viewer(monkeypatch):
    monkeypatch.delenv("AIKB_ANONYMOUS_ROLE", raising=False)
    assert A._resolve_anonymous_role() is A.UserRole.VIEWER


# ---------- 注册端点跟随开关 ----------

def test_register_disabled_returns_message(store, client, monkeypatch):
    monkeypatch.setattr(A.AuthConfig, "ALLOW_REGISTER", False)
    r = client.post("/api/auth/register", json={"username": "newbie", "password": "123456"})
    assert r.json()["success"] is False
    assert "已关闭" in r.json()["message"]


def test_register_enabled_forces_viewer_role(store, client, monkeypatch):
    monkeypatch.setattr(A.AuthConfig, "ALLOW_REGISTER", True)
    r = client.post("/api/auth/register",
                    json={"username": "newbie", "password": "123456", "role": "admin"})
    body = r.json()
    assert body["success"] is True
    assert body["role"] == "viewer"           # 不允许自助注册成 admin
    assert body["permissions"]["can_delete"] is False


def test_register_rejects_short_username_and_password(store, client, monkeypatch):
    monkeypatch.setattr(A.AuthConfig, "ALLOW_REGISTER", True)
    assert client.post("/api/auth/register",
                       json={"username": "ab", "password": "123456"}).json()["message"] == "用户名至少需要3个字符"
    assert client.post("/api/auth/register",
                       json={"username": "abc", "password": "12345"}).json()["message"] == "密码至少需要6个字符"


def test_register_duplicate_rejected(store, client, monkeypatch):
    monkeypatch.setattr(A.AuthConfig, "ALLOW_REGISTER", True)
    payload = {"username": "dup", "password": "123456"}
    assert client.post("/api/auth/register", json=payload).json()["success"] is True
    assert client.post("/api/auth/register", json=payload).json()["message"] == "用户名已存在"