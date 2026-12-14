# -*- coding: utf-8 -*-
"""共享模型/客户端缓存的并发安全与配置一致性。"""
import sys
import threading
import types

import pytest

import model_cache


@pytest.fixture(autouse=True)
def reset_singletons():
    model_cache._model_instance = None
    model_cache._client_instance = None
    yield
    model_cache._model_instance = None
    model_cache._client_instance = None


def _install_fake_sentence_transformers(counter):
    mod = types.ModuleType("sentence_transformers")

    class SentenceTransformer:
        def __init__(self, path, device=None):
            counter.append((path, device))
            # 让并发线程真的撞在加载窗口里
            import time
            time.sleep(0.05)

    mod.SentenceTransformer = SentenceTransformer
    return mod


def _install_fake_qdrant_client(seen):
    mod = types.ModuleType("qdrant_client")

    class QdrantClient:
        def __init__(self, **kwargs):
            seen.append(kwargs)

    mod.QdrantClient = QdrantClient
    return mod


# ---------- embedding 模型 ----------

def test_model_is_loaded_once_and_reused(monkeypatch):
    calls = []
    monkeypatch.setitem(sys.modules, "sentence_transformers",
                        _install_fake_sentence_transformers(calls))
    a = model_cache.get_embedding_model()
    b = model_cache.get_embedding_model()
    assert a is b
    assert len(calls) == 1
    assert calls[0][1] == "cpu"


def test_concurrent_first_requests_load_model_once(monkeypatch):
    """并发首次请求过去会把模型加载两遍：内存翻倍，容器直接 OOM。"""
    calls = []
    monkeypatch.setitem(sys.modules, "sentence_transformers",
                        _install_fake_sentence_transformers(calls))

    results = []
    barrier = threading.Barrier(4)

    def worker():
        barrier.wait()
        results.append(model_cache.get_embedding_model())

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(calls) == 1
    assert all(r is results[0] for r in results)


def test_model_path_comes_from_env(monkeypatch):
    calls = []
    monkeypatch.setattr(model_cache, "EMBEDDING_MODEL_PATH", "/models/custom")
    monkeypatch.setitem(sys.modules, "sentence_transformers",
                        _install_fake_sentence_transformers(calls))
    model_cache.get_embedding_model()
    assert calls == [("/models/custom", "cpu")]


# ---------- qdrant 客户端 ----------

def test_qdrant_client_uses_configured_url(monkeypatch):
    """只有这里硬编码 localhost:6333，其余路径都读 QDRANT_URL。"""
    seen = []
    monkeypatch.setitem(sys.modules, "qdrant_client", _install_fake_qdrant_client(seen))
    import config
    monkeypatch.setattr(config, "QDRANT_URL", "http://qdrant.example.net:6333")

    model_cache.get_qdrant_client()
    assert seen == [{"url": "http://qdrant.example.net:6333"}]


def test_qdrant_client_is_singleton(monkeypatch):
    seen = []
    monkeypatch.setitem(sys.modules, "qdrant_client", _install_fake_qdrant_client(seen))
    a = model_cache.get_qdrant_client()
    b = model_cache.get_qdrant_client()
    assert a is b
    assert len(seen) == 1


def test_concurrent_client_creation_is_serialized(monkeypatch):
    seen = []

    mod = types.ModuleType("qdrant_client")

    class QdrantClient:
        def __init__(self, **kwargs):
            seen.append(kwargs)
            import time
            time.sleep(0.05)

    mod.QdrantClient = QdrantClient
    monkeypatch.setitem(sys.modules, "qdrant_client", mod)

    results = []
    barrier = threading.Barrier(3)

    def worker():
        barrier.wait()
        results.append(model_cache.get_qdrant_client())

    threads = [threading.Thread(target=worker) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(seen) == 1
    assert all(r is results[0] for r in results)


# ---------- 预热 ----------

def test_preload_touches_both_singletons(monkeypatch):
    calls = []
    monkeypatch.setitem(sys.modules, "sentence_transformers",
                        _install_fake_sentence_transformers(calls))
    seen = []
    monkeypatch.setitem(sys.modules, "qdrant_client", _install_fake_qdrant_client(seen))

    model_cache.preload()
    assert model_cache._model_instance is not None
    assert model_cache._client_instance is not None