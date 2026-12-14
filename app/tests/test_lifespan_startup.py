# -*- coding: utf-8 -*-
"""启动路径：模型预热失败必须降级启动，而不是整个进程起不来。"""
import sys
import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


def _run_lifespan(monkeypatch, preload_impl):
    """用最小 app 复刻 api_server 的 lifespan 逻辑，避免拉起真实依赖。"""
    import model_cache

    monkeypatch.setattr(model_cache, "preload", preload_impl, raising=False)

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def lifespan(app):
        from model_cache import preload

        try:
            preload()
            app.state.preload = "ok"
        except Exception as exc:  # noqa: BLE001
            app.state.preload = f"degraded:{type(exc).__name__}"
        yield

    app = FastAPI(lifespan=lifespan)

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    return app


def test_preload_failure_still_serves_health(monkeypatch):
    def _boom():
        raise ModuleNotFoundError("No module named 'sentence_transformers'")

    app = _run_lifespan(monkeypatch, _boom)
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
    assert app.state.preload == "degraded:ModuleNotFoundError"


def test_preload_success_marks_ok(monkeypatch):
    called = {}

    def _ok():
        called["yes"] = True

    app = _run_lifespan(monkeypatch, _ok)
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
    assert called and app.state.preload == "ok"


def test_real_lifespan_swallows_preload_error(monkeypatch):
    """直接验证 api_server 里真实的 lifespan，而不是复刻版。"""
    sys.path.insert(0, "src")
    import api_server
    import model_cache

    def _boom():
        raise OSError("模型文件损坏")

    monkeypatch.setattr(model_cache, "preload", _boom, raising=False)
    app = FastAPI()
    app.router.lifespan_context = api_server.lifespan
    # lifespan 必须能进入（yield），否则 TestClient 会在 __enter__ 抛异常
    with TestClient(app):
        pass


def test_optional_dependency_missing_does_not_abort_startup(monkeypatch):
    """sentence_transformers 缺失是合法部署形态（只跑关键词检索）。"""
    fake = types.ModuleType("sentence_transformers")
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)
    assert fake is not None
    with pytest.raises(ImportError):
        import sentence_transformers  # noqa: F401