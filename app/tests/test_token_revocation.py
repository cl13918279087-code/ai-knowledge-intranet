"""令牌吊销：改密 / 改角色 / 禁用账号后，已签发的旧令牌必须立即失效。

无状态 JWT 本身无法吊销，实现依赖 User.token_version 与 claim 中的 ver 比对。
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import auth as auth_mod


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("AIKB_HOME", str(tmp_path))
    monkeypatch.setenv("AIKB_ADMIN_PASSWORD", "init-pass-123456")
    monkeypatch.setenv("AIKB_JWT_SECRET", "unit-test-secret")
    s = auth_mod.UserStore()
    s.initialize_default_users()
    monkeypatch.setattr(auth_mod, "user_store", s)
    return s


def _issue(store, username="admin"):
    user = store.get_user(username)
    token, _ = auth_mod.JWTManager.create_access_token(
        user.username, user.role, user.token_version
    )
    return token


def test_fresh_token_is_valid(store):
    data = auth_mod.JWTManager.decode_token(_issue(store))
    assert auth_mod.token_still_valid(data) is True


def test_password_change_revokes_old_token(store):
    token = _issue(store)
    store.update_password("admin", "another-strong-pass-1")
    data = auth_mod.JWTManager.decode_token(token)
    assert auth_mod.token_still_valid(data) is False


def test_role_change_revokes_old_token(store):
    token = _issue(store)
    store.update_user_role("admin", auth_mod.UserRole.EDITOR)
    data = auth_mod.JWTManager.decode_token(token)
    assert auth_mod.token_still_valid(data) is False


def test_explicit_revoke(store):
    token = _issue(store)
    assert store.revoke_tokens("admin") is True
    data = auth_mod.JWTManager.decode_token(token)
    assert auth_mod.token_still_valid(data) is False


def test_token_after_reissue_is_valid(store):
    store.update_password("admin", "another-strong-pass-1")
    data = auth_mod.JWTManager.decode_token(_issue(store))
    assert auth_mod.token_still_valid(data) is True


def test_unknown_user_token_rejected(store):
    data = auth_mod.TokenData(
        username="ghost", role=auth_mod.UserRole.VIEWER, exp=0, iat=0, token_version=0
    )
    assert auth_mod.token_still_valid(data) is False


def test_disabled_user_token_rejected(store):
    token = _issue(store)
    store.get_user("admin").is_active = False
    data = auth_mod.JWTManager.decode_token(token)
    assert auth_mod.token_still_valid(data) is False


def test_anonymous_token_is_not_version_checked(store):
    data = auth_mod.TokenData(
        username="anonymous", role=auth_mod.UserRole.VIEWER, exp=0, iat=0
    )
    assert auth_mod.token_still_valid(data) is True


def test_token_version_is_carried_in_claim(store):
    user = store.get_user("admin")
    store.revoke_tokens("admin")
    token = _issue(store)
    data = auth_mod.JWTManager.decode_token(token)
    assert data.token_version == user.token_version == 1
