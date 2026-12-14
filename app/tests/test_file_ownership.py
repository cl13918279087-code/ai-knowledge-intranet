"""生成物归属：无主文件收紧为仅管理员，且不允许路径穿越。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from starlette.testclient import TestClient

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR / "src"))


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("AIKB_HOME", str(tmp_path))
    monkeypatch.setenv("AIKB_AUTH_MODE", "strict")
    # 目录常量是导入期算出来的，这里直接改路由模块上的值，
    # 避免每个用例各自重新导入整套模块（会与已注册的 app 打架）。
    from routers import system as system_router

    gen = tmp_path / "generated"
    tts = tmp_path / "tts"
    runtime = tmp_path / "runtime"
    for d in (gen, tts, runtime):
        d.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(system_router, "GENERATED_FILES_DIR", gen)
    monkeypatch.setattr(system_router, "TTS_OUTPUT_DIR", tts)
    monkeypatch.setattr(system_router, "RUNTIME_DIR", runtime)
    return tmp_path


def _client(monkeypatch, principal):
    """构造带安全中间件的 app，并把主体固定成指定身份。"""
    import security as sec
    from fastapi import FastAPI
    from routers import system as system_router

    app = FastAPI()
    app.include_router(system_router.router)
    app.add_middleware(sec.SecurityMiddleware)
    monkeypatch.setattr(sec, "_bearer_token", lambda request: "test-token")
    monkeypatch.setattr(sec, "_principal_from_token", lambda token: principal)
    return TestClient(app, raise_server_exceptions=False)


def test_parse_owner():
    from artifacts import parse_owner

    assert parse_owner("alice__report.pdf") == "alice"
    assert parse_owner("report.pdf") is None
    assert parse_owner("__weird.pdf") is None


def test_owned_name_is_idempotent_for_the_same_owner():
    """同一属主重复加前缀必须幂等（adopt 可能被调用两次）。"""
    from artifacts import owned_name

    once = owned_name("tts_120000.mp3", "alice")
    assert once == "alice__tts_120000.mp3"
    assert owned_name(once, "alice") == once


def test_owned_name_does_not_let_another_owner_inherit_a_file():
    """旧实现跨属主也原样返回，等于"谁先写前缀谁拥有"——换属主必须重挂。

    bob 拿到一个名为 alice__tts.mp3 的文件时，结果必须归属 bob，
    否则 bob 只是传个名字就能把文件挂到 alice 名下。
    """
    from artifacts import owned_name, parse_owner

    sneak = "alice__tts_120000.mp3"
    result = owned_name(sneak, "bob")
    assert parse_owner(result) == "bob"
    assert "alice__" not in result


def test_ownerless_file_is_admin_only(home, monkeypatch):
    from security_policy import Principal

    gen = home / "generated"
    gen.mkdir(parents=True, exist_ok=True)
    (gen / "legacy_report.pdf").write_bytes(b"pdf")

    viewer = Principal("alice", "viewer")
    client = _client(monkeypatch, viewer)
    resp = client.get("/api/files/legacy_report.pdf")
    assert resp.status_code == 403, resp.text


def test_other_users_file_is_rejected(home, monkeypatch):
    from security_policy import Principal

    gen = home / "generated"
    gen.mkdir(parents=True, exist_ok=True)
    (gen / "bob__report.pdf").write_bytes(b"pdf")

    client = _client(monkeypatch, Principal("alice", "editor"))
    assert client.get("/api/files/bob__report.pdf").status_code == 403


def test_own_file_is_served(home, monkeypatch):
    from security_policy import Principal

    gen = home / "generated"
    gen.mkdir(parents=True, exist_ok=True)
    (gen / "alice__report.pdf").write_bytes(b"pdf")

    client = _client(monkeypatch, Principal("alice", "viewer"))
    assert client.get("/api/files/alice__report.pdf").status_code == 200


def test_admin_can_read_ownerless(home, monkeypatch):
    from security_policy import Principal

    gen = home / "generated"
    gen.mkdir(parents=True, exist_ok=True)
    (gen / "legacy.pdf").write_bytes(b"pdf")

    client = _client(monkeypatch, Principal("root", "admin"))
    assert client.get("/api/files/legacy.pdf").status_code == 200


def test_download_rejects_traversal(home, monkeypatch):
    from security_policy import Principal

    (home / "generated").mkdir(parents=True, exist_ok=True)
    secret = home / "secret.txt"
    secret.write_text("top", encoding="utf-8")

    client = _client(monkeypatch, Principal("alice", "admin"))
    for raw in ("../secret.txt", "..%2Fsecret.txt", "%2e%2e%2fsecret.txt"):
        resp = client.get(f"/api/download/{raw}")
        assert resp.status_code in (400, 403, 404), f"{raw} -> {resp.status_code}"
        assert "top" not in resp.text


def test_download_requires_ownership(home, monkeypatch):
    from security_policy import Principal

    gen = home / "generated"
    gen.mkdir(parents=True, exist_ok=True)
    (gen / "bob__x.txt").write_text("data", encoding="utf-8")

    client = _client(monkeypatch, Principal("alice", "editor"))
    assert client.get("/api/download/bob__x.txt").status_code == 403
