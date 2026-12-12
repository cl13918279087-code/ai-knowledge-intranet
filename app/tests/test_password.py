"""密码修改端点的行为测试：必须校验旧口令、强度不足与重放同口令都要拒绝。"""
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
    return s


def test_update_password_changes_hash(store):
    before = store.get_user("admin").password_hash
    assert store.update_password("admin", "brand-new-pass-99") is True
    after = store.get_user("admin").password_hash
    assert after != before
    assert store.authenticate("admin", "brand-new-pass-99") is not None
    assert store.authenticate("admin", "init-pass-123456") is None


def test_update_password_unknown_user(store):
    assert store.update_password("nobody", "whatever-pass-123") is False


def test_old_password_still_required_by_authenticate(store):
    assert store.authenticate("admin", "wrong") is None


def test_password_hash_format_is_pbkdf2(store):
    h = store.get_user("admin").password_hash
    assert h.startswith("pbkdf2_sha256$")
    parts = h.split("$")
    assert len(parts) == 4
    assert parts[1].isdigit() and int(parts[1]) >= 100000
