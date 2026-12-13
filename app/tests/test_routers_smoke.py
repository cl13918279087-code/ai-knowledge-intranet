"""路由层冒烟测试 —— 用真实路由 + 真实响应模型跑一遍主要端点。

为什么需要这一层：`/api/trace` 曾用 `doc_id/excerpt/mode` 构造 `SourceTrace`，
而 schema 里只有 `id/text_excerpt/score`，该端点必然 500，但全部测试是绿的——
因为没有任何测试真正过一遍路由与响应模型。mypy 是唯一发现它的手段，而 mypy
只覆盖 29 个模块、且不验证运行时字段。

这里的取舍：不追求业务正确性（那要靠 Qdrant 与模型），只钉住三件事：
1. 端点在被调用时不会抛未捕获异常（500 的典型来源）；
2. 返回值能被 FastAPI 用声明的 `response_model` 校验通过；
3. 响应里的关键字段名与 schema 一致。

外部依赖（Qdrant、ollama、向量模型）全部替换为轻量桩，因此这些用例可以在
CI 的三个平台、两个 Python 版本上跑，不需要服务端。
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import api_server  # noqa: E402,F401  —— 确认整套 app 可导入（含依赖缺失检查）
import routers.chat as chat_router  # noqa: E402
import routers.search as search_router  # noqa: E402
import routers.summarize as summarize_router  # noqa: E402
import routers.synthesize as synth_router  # noqa: E402
import routers.system as system_router  # noqa: E402


class FakePoint:
    """模拟 qdrant ScoredPoint：只有 id / score / payload 三个属性。"""

    def __init__(self, point_id: str = "doc_001", score: float = 0.9) -> None:
        self.id = point_id
        self.score = score
        self.payload = {
            "source": "测试文档",
            "text": "这是测试文档的内容，包含人工智能相关知识。",
            "chunk_id": 1,
            "total_chunks": 5,
        }


class FakeCollectionInfo:
    """模拟 qdrant CollectionInfo —— 字段严格按 qdrant-client 1.17 的模型定义。

    这里刻意不写 `vectors_count`：该字段在新版模型里已被移除，而旧测试的桩
    对象"多给"了它，于是代码里 `info.vectors_count` 在真实环境必然
    AttributeError，测试却一直绿。桩对象必须比真实对象更严格，不能更宽松。
    """

    status = "green"
    points_count = 100
    indexed_vectors_count = 100
    segments_count = 1


class FakeQdrant:
    def get_collection(self, *args: Any, **kwargs: Any) -> FakeCollectionInfo:
        return FakeCollectionInfo()

    def retrieve(self, *args: Any, **kwargs: Any) -> list[FakePoint]:
        return [FakePoint()]


@pytest.fixture()
def client(monkeypatch) -> TestClient:
    """把外部依赖换成桩，挂上真实的安全中间件，返回走真实路由的 TestClient。

    不用 api_server.app 全局实例：它已在导入期挂好中间件，各测试互相污染；
    这里现搭一个只含被测路由的 app，与 test_file_ownership.py 同一套做法。
    """
    fake_qdrant = FakeQdrant()

    for module in (search_router, chat_router, synth_router, summarize_router, system_router):
        if hasattr(module, "get_qdrant_client"):
            monkeypatch.setattr(module, "get_qdrant_client", lambda: fake_qdrant, raising=False)

    # 有些端点在函数体内 `from schemas import get_qdrant_client`，只改 routers 上的
    # 模块属性拦不住；还必须改 schemas 上的原引用，否则测试会去连真实 Qdrant。
    import schemas

    monkeypatch.setattr(schemas, "get_qdrant_client", lambda: fake_qdrant, raising=False)

    # 检索：向量路径返回带属性的命中，混合路径返回已归一化的 dict
    # 注意 summarize 也在列表里：漏掉它的那个版本在本地跑是绿的（本机恰好跑着
    # Ollama），到 CI 就直接 500 WinError 10061——用例不密闭时，本地“通过”毫无意义。
    for module in (search_router, chat_router, synth_router, summarize_router):
        if hasattr(module, "semantic_search"):
            monkeypatch.setattr(module, "semantic_search", lambda *a, **k: [FakePoint()], raising=False)
        if hasattr(module, "bm25_search"):
            monkeypatch.setattr(module, "bm25_search", lambda *a, **k: [{"id": "doc_001", "score": 1.0}], raising=False)
        if hasattr(module, "hybrid_search"):
            monkeypatch.setattr(
                module,
                "hybrid_search",
                lambda *a, **k: [
                    {
                        "id": "doc_001",
                        "score": 0.9,
                        "payload": FakePoint().payload,
                        "vector_score": 0.9,
                    }
                ],
                raising=False,
            )
        if hasattr(module, "ollama_generate"):
            monkeypatch.setattr(
                module, "ollama_generate", lambda *a, **k: {"response": "桩生成的答案"}, raising=False
            )

    # 同时封住 schemas 上的原引用：任何在函数体内 `from schemas import` 的路径
    # 都走它，光改 routers 模块属性拦不住真实 HTTP 调用。
    monkeypatch.setattr(
        schemas, "ollama_generate", lambda *a, **k: {"response": "桩生成的答案"}, raising=False
    )

    # 密闭性硬护栏：本文件所有用例都不应该碰网络。
    # 这一条是流血换来的：最早版本漏掉了 summarize 的桩，本地因为机器上真跑着
    # Ollama 所以全绿，到 CI（无 Ollama）就 500 WinError 10061。
    # 本地有服务就不报错、CI 才报错，是最难查的一类假绿。
    import urllib.request

    def _no_network(*args, **kwargs):
        raise AssertionError(
            "用例不应该发起真实网络请求；请把对应的外部调用替换为桩"
        )

    monkeypatch.setattr(urllib.request, "urlopen", _no_network)

    import security as sec
    from fastapi import FastAPI
    from security_policy import Principal

    app = FastAPI()
    for module in (search_router, chat_router, synth_router, summarize_router, system_router):
        app.include_router(module.router)
    app.add_middleware(sec.SecurityMiddleware)
    monkeypatch.setattr(sec, "_bearer_token", lambda request: "test-token")
    monkeypatch.setattr(
        sec, "_principal_from_token", lambda token: Principal("tester", "admin")
    )
    return TestClient(app, raise_server_exceptions=False)


def _assert_ok(response, model=None):
    assert response.status_code == 200, f"{response.status_code}: {response.text}"
    body = response.json()
    if model is not None:
        model.model_validate(body)
    return body


# ---------- 检索 ----------


def test_search_semantic_returns_schema(client):
    import schemas

    body = _assert_ok(client.post("/api/search", json={"query": "人工智能", "mode": "semantic"}), schemas.SearchResponse)
    assert body["sources"], "语义检索路径应带回来源"
    assert body["sources"][0]["doc_title"] == "测试文档"


def test_search_bm25_returns_schema(client):
    import schemas

    body = _assert_ok(client.post("/api/search", json={"query": "人工智能", "mode": "bm25"}), schemas.SearchResponse)
    assert body["mode"] == "bm25"


def test_search_hybrid_returns_schema(client):
    import schemas

    _assert_ok(client.post("/api/search", json={"query": "人工智能", "mode": "hybrid"}), schemas.SearchResponse)


def test_qa_returns_answer(client):
    import schemas

    body = _assert_ok(client.post("/api/qa", json={"query": "什么是RAG"}), schemas.SearchResponse)
    assert body["answer"] == "桩生成的答案"
    assert body["mode"] == "hybrid+rag"


# ---------- 摘要与合成 ----------


def test_summarize_from_text(client):
    import schemas

    body = _assert_ok(
        client.post("/api/summarize", json={"text": "一段待摘要的正文", "level": "short"}),
        schemas.SummarizeResponse,
    )
    assert body["level"] == "short"


def test_summarize_without_input_is_400(client):
    response = client.post("/api/summarize", json={})
    assert response.status_code == 400


def test_synthesize_sync_returns_schema(client):
    import schemas

    body = _assert_ok(
        client.post("/api/synthesize/sync", json={"query": "人工智能", "mode": "hybrid"}),
        schemas.SynthesizeResponse,
    )
    assert body["total_docs_used"] >= 1


# ---------- 对话 ----------


def test_chat_knowledge_only_keeps_context(client):
    """回归：向量路径曾用 getattr(dict.payload, ...) 取文本，恒为空串。

    结果不是报错而是"上下文被静默清空、仍返回 200"——比 500 更难发现。
    这里钉住来源确实被带进响应。
    """
    body = _assert_ok(
        client.post("/api/chat", json={"query": "人工智能", "chat_mode": "knowledge_only", "mode": "semantic"})
    )
    assert body.get("sources"), "知识库模式必须带回来源，否则上下文被静默清空"


# ---------- 系统信息 ----------


def test_health_reports_qdrant(client):
    body = _assert_ok(client.get("/api/health"))
    assert body["status"] == "healthy"
    assert body["points_count"] == 100


def test_modes_lists_three_each(client):
    body = _assert_ok(client.get("/api/modes"))
    assert len(body["search_modes"]) == 3
    assert len(body["chat_modes"]) == 3


def test_collection_info_works_with_current_qdrant_model(client):
    """回归：`info.vectors_count` 在 qdrant-client 1.17 的模型里不存在。

    旧测试的桩对象多给了这个字段，所以一直绿；真实环境该端点必然 500。
    """
    body = _assert_ok(client.get("/api/collection/info"))
    assert body["name"]
    assert body["points_count"] == 100
    assert "vectors_count" not in body, "已废弃字段不应再出现在响应里"


def test_status_endpoint_responds(client, monkeypatch):
    monkeypatch.setattr(
        "services.document.list_documents",
        lambda *a, **k: [{"doc_id": "doc_001", "title": "测试文档"}],
        raising=False,
    )
    body = _assert_ok(client.get("/api/status"))
    assert body["version"]
    assert "services" in body
