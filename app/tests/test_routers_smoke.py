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
import routers.documents as _docs_module  # noqa: E402
import routers.system as system_router  # noqa: E402

# docs_client 会把 `_bg_vectorize` 换成空操作（正常用例不该真去向量化）。
# 要测它本身，得在夹具动手之前抓住真函数——这就是那一份。
_REAL_BG_VECTORIZE = _docs_module._bg_vectorize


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


# ---------- 文档管理 ----------
# 说明：这一组用真实 router + 真实 response_model，但把 Qdrant 与后台向量化换成桩。
# 上传类用例还额外验证「拒绝路径」，因为拒绝分支一旦写错，表现为"什么都收下"。


@pytest.fixture()
def docs_client(monkeypatch, tmp_path) -> TestClient:
    """带文档/生成/批量上传路由的客户端，数据目录指向临时目录。"""
    import config as cfg
    import routers.batch_upload as batch_router
    import routers.documents as docs_router
    import routers.generate as gen_router
    import security as sec
    import urllib.request
    from fastapi import FastAPI
    from security_policy import Principal

    for name, sub in (("DOCUMENTS_DIR", "documents"), ("UPLOAD_DIR", "uploads"), ("RUNTIME_DIR", "runtime")):
        target = tmp_path / sub
        target.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(cfg, name, target, raising=False)
        for module in (docs_router, batch_router, gen_router):
            if hasattr(module, name):
                monkeypatch.setattr(module, name, target, raising=False)

    fake_qdrant = FakeQdrant()
    import schemas

    monkeypatch.setattr(schemas, "get_qdrant_client", lambda: fake_qdrant, raising=False)
    monkeypatch.setattr(docs_router, "get_qdrant_client", lambda: fake_qdrant, raising=False)

    # 后台向量化会真的加载模型，必须换成空操作
    monkeypatch.setattr(docs_router, "_bg_vectorize", lambda *a, **k: None, raising=False)
    monkeypatch.setattr(docs_router, "_bg_vectorize_batch", lambda *a, **k: None, raising=False)
    monkeypatch.setattr(batch_router, "_process_job", lambda *a, **k: None, raising=False)

    def _no_network(*args, **kwargs):
        raise AssertionError("用例不应该发起真实网络请求；请把对应的外部调用替换为桩")

    monkeypatch.setattr(urllib.request, "urlopen", _no_network)

    app = FastAPI()
    for module in (docs_router, batch_router, gen_router):
        app.include_router(module.router)
    app.add_middleware(sec.SecurityMiddleware)
    monkeypatch.setattr(sec, "_bearer_token", lambda request: "test-token")
    monkeypatch.setattr(sec, "_principal_from_token", lambda token: Principal("tester", "admin"))
    return TestClient(app, raise_server_exceptions=False)


def test_docs_list_aggregates_chunks(docs_client, monkeypatch):
    import routers.documents as docs_router
    import schemas

    class ScrollClient:
        def scroll(self, **kwargs):
            hit = FakePoint()
            hit.id = "1"
            return [hit], None

    monkeypatch.setattr(docs_router, "get_qdrant_client", lambda: ScrollClient(), raising=False)
    body = _assert_ok(docs_client.get("/api/docs"), schemas.DocListResponse)
    assert body["total"] == 1
    assert body["docs"][0]["chunk_count"] == 1


def test_docs_paginated_list(docs_client, monkeypatch):
    import routers.documents as docs_router

    class ScrollClient:
        def scroll(self, **kwargs):
            hit = FakePoint()
            hit.id = "1"
            return [hit], None

    monkeypatch.setattr(docs_router, "get_qdrant_client", lambda: ScrollClient(), raising=False)
    body = _assert_ok(docs_client.get("/api/documents/list", params={"page": 1, "page_size": 20}))
    assert body["total"] == 1
    assert body["total_pages"] >= 1


def test_docs_upload_rejects_bad_extension(docs_client):
    response = docs_client.post(
        "/api/docs/upload", files={"file": ("安装包.exe", b"MZ...", "application/octet-stream")}
    )
    assert response.status_code == 400
    assert "不支持的文件类型" in response.text


def test_docs_upload_rejects_content_extension_mismatch(docs_client):
    """扩展名可伪造：.pdf 里塞纯文本必须被魔数校验拦下。"""
    response = docs_client.post(
        "/api/docs/upload", files={"file": ("假文档.pdf", b"just plain text", "application/pdf")}
    )
    assert response.status_code == 400
    assert "与扩展名" in response.text


def test_docs_upload_accepts_text_and_is_idempotent(docs_client):
    files = {"file": ("说明.txt", b"hello world", "text/plain")}
    first = _assert_ok(docs_client.post("/api/docs/upload", files=files))
    second = _assert_ok(docs_client.post("/api/docs/upload", files=files))
    assert first["doc_id"] == second["doc_id"], "同内容重复上传应命中幂等分支"
    assert first["status"] in {"processing", "success"}


def test_docs_upload_too_large_returns_413(docs_client, monkeypatch):
    import routers.documents as docs_router

    # 注意先把原函数抓出来，再替换：若在包装里回指模块属性会变成无限递归
    original = docs_router._read_upload_bounded

    async def _tiny(file, limit=1):
        return await original(file, 8)

    monkeypatch.setattr(docs_router, "_read_upload_bounded", _tiny, raising=False)
    response = docs_client.post(
        "/api/docs/upload", files={"file": ("大文件.txt", b"0123456789abcdef", "text/plain")}
    )
    assert response.status_code == 413, response.text


def test_docs_upload_status_unknown_returns_404(docs_client):
    assert docs_client.get("/api/docs/upload/status/does-not-exist").status_code == 404


def test_docs_download_rejects_traversal(docs_client):
    # 403 来自安全中间件的路径校验，400 来自路由内的显式拒绝：两者都算拦下
    assert docs_client.get("/api/docs/../etc/passwd/download").status_code in {400, 403, 404}
    assert docs_client.get("/api/docs/a.bin/download").status_code == 400


# ---------- 生成任务 ----------


def test_generate_voices(docs_client, monkeypatch):
    import routers.generate as gen_router

    class FakeRenderer:
        @staticmethod
        def list_voices(lang="zh-CN"):
            return [{"short_name": "zh-CN-XiaoxiaoNeural", "locale": lang}]

    monkeypatch.setattr(gen_router, "TTSRenderer", FakeRenderer, raising=False)
    body = _assert_ok(docs_client.get("/api/generate/voices"))
    assert body["voices"][0]["short_name"].startswith("zh-CN")


def test_generate_task_unknown_returns_404(docs_client):
    assert docs_client.get("/api/generate/task/nope").status_code == 404


def test_generate_ppt_returns_task_id(docs_client, monkeypatch):
    import routers.generate as gen_router

    monkeypatch.setattr(gen_router, "_run_ppt", lambda *a, **k: None, raising=False)
    response = docs_client.post("/api/generate/ppt", json={"topic": "测试主题"})
    assert response.status_code == 200, response.text
    assert response.json()["task_id"]


def test_generate_tts_returns_task_id(docs_client, monkeypatch):
    import routers.generate as gen_router

    monkeypatch.setattr(gen_router, "_run_tts", lambda *a, **k: None, raising=False)
    response = docs_client.post("/api/generate/tts", json={"text": "测试文本"})
    assert response.status_code == 200, response.text
    assert response.json()["task_id"]


# ---------- 批量上传 ----------


def test_batch_jobs_empty_list(docs_client):
    body = _assert_ok(docs_client.get("/api/docs/upload/jobs"))
    assert "jobs" in body


def test_batch_job_detail_unknown_returns_404(docs_client):
    assert docs_client.get("/api/docs/upload/jobs/nope").status_code == 404
    assert docs_client.delete("/api/docs/upload/jobs/nope").status_code == 404


# ---------- 流式接口与溯源 ----------
# SSE 端点最容易"结构上就错"：生成器签名、event 名、payload 拼接。这里至少钉住
# 状态码、媒体类型与事件序列，避免整只接口在真实环境下静默失效。


def _fake_stream(tokens=("答", "案")):
    async def _gen(*args, **kwargs):
        for tok in tokens:
            yield {"response": tok, "done": False}
        yield {"response": "", "done": True}

    return _gen


def test_qa_stream_emits_sources_tokens_done(client, monkeypatch):
    monkeypatch.setattr(search_router, "ollama_generate_stream", _fake_stream(), raising=False)
    with client.stream("POST", "/api/qa/stream", json={"query": "人工智能"}) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        body = "".join(response.iter_text())
    assert "event: sources" in body
    assert "event: token" in body
    assert "event: done" in body


def test_qa_without_sources_says_not_found(client, monkeypatch):
    """/api/qa 也必须守"无来源即明说找不到"——它是另一条生成入口。"""
    import routers.search as search_router
    from answer_policy import NO_SOURCE_ANSWER

    monkeypatch.setattr(search_router, "hybrid_search", lambda *a, **k: [], raising=False)

    def _boom(*a, **k):
        raise AssertionError("无来源时不应调用生成模型")

    monkeypatch.setattr(search_router, "ollama_generate", _boom, raising=False)
    body = client.post("/api/qa", json={"query": "库里没有的问题"}).json()
    assert body["answer"] == NO_SOURCE_ANSWER
    assert body["sources"] == []
    assert body["metadata"]["answer_status"] == "no_source"


def test_qa_stream_without_sources_says_not_found(client, monkeypatch):
    import routers.search as search_router
    from answer_policy import NO_SOURCE_ANSWER

    monkeypatch.setattr(search_router, "hybrid_search", lambda *a, **k: [], raising=False)

    def _boom(*a, **k):
        raise AssertionError("无来源时不应启动流式生成")

    monkeypatch.setattr(search_router, "ollama_generate_stream", _boom, raising=False)
    with client.stream("POST", "/api/qa/stream", json={"query": "库里没有的问题"}) as response:
        body = "".join(response.iter_text())
    assert NO_SOURCE_ANSWER in body
    assert '"answer_status": "no_source"' in body.replace("'", '"')


def test_answer_policy_answer_and_flag_are_single_source():
    """文案只有一处：改答复必须改 answer_policy，不能各路由各写一份。"""
    import answer_policy

    assert answer_policy.is_no_source_answer(answer_policy.NO_SOURCE_ANSWER)
    assert not answer_policy.is_no_source_answer("一段正常的回答")
    assert answer_policy.NO_SOURCE_FLAG == "no_source"


def test_chat_stream_emits_events(client, monkeypatch):
    monkeypatch.setattr(chat_router, "ollama_generate_stream", _fake_stream(), raising=False)
    with client.stream("POST", "/api/chat/stream", json={"query": "人工智能"}) as response:
        assert response.status_code == 200
        body = "".join(response.iter_text())
    assert "event:" in body


def test_trace_route_returns_schema(client):
    """回归：本端点曾用 doc_id/excerpt 构造 SourceTrace（字段名不存在），
    对任何请求都 500。函数级回归在 test_retrieval_normalize.py，这里钉住路由级。
    """
    import schemas

    body = _assert_ok(client.post("/api/trace", json={"query": "人工智能"}), schemas.SourceTraceResponse)
    assert body["total_traces"] == len(body["traces"]) >= 1
    assert body["traces"][0]["text_excerpt"], "溯源结果必须带原文片段"


def test_trace_bm25_mode_returns_schema(client):
    import schemas

    _assert_ok(client.post("/api/trace", json={"query": "人工智能", "mode": "bm25"}), schemas.SourceTraceResponse)


def test_root_is_public_and_redirects(client):
    """回归：`GET /` 曾永远 403。

    PUBLIC_PREFIXES 里写着 ("GET", "/")，但 `is_public()` 遍历前缀时跳过 p == "/"
    （避免空前缀放行一切），而 PUBLIC_ENDPOINTS 里又没有登记 "/"，于是裸域名访问
    得到 403 「ENDPOINT_NOT_MAPPED」，而不是重定向到前端。
    """
    from security_policy import is_public, resolve_policy

    assert is_public("GET", "/") is True
    assert resolve_policy("GET", "/") is None  # 公开端点不走角色规则
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"].startswith("/app")


# ---------- 批量上传状态机 ----------
# 这里直接调后台处理函数而不是走 HTTP，因为要断言的正是"后台线程写完状态之后
# job 的最终状态"。走 HTTP 只能看到 pending。


def _job_for(names_contents):
    from schemas import FileStatus, UploadJob

    return UploadJob(
        job_id="job-1",
        total_files=len(names_contents),
        status="pending",
        files=[FileStatus(filename=n, file_size=len(c)) for n, c in names_contents],
        created_at=0.0,
        updated_at=0.0,
    )


def test_batch_marks_failed_when_vectorize_fails(docs_client, monkeypatch):
    """回归：向量化失败曾被标成 success。

    `_bg_vectorize_batch` 自己 try/except 吞掉异常并写 `_upload_status`，
    `_process_single_file` 以前无条件写 success —— 磁盘上有文件、检索里没有，
    而前端显示上传成功。现在必须回读状态。
    """
    import routers.batch_upload as batch_router
    import routers.documents as docs_router

    def _failing_batch(dest_doc, filename, doc_id=None):
        with docs_router._upload_status_lock:
            docs_router._upload_status[doc_id or filename] = {
                "status": "failed",
                "chunks": 0,
                "error": "模型未加载",
            }

    monkeypatch.setattr(docs_router, "_bg_vectorize_batch", _failing_batch, raising=False)

    job = _job_for([("说明.txt", b"hello")])
    batch_router._process_batch(job, [("说明.txt", b"hello")])

    assert job.files[0].upload_status == "failed"
    assert job.files[0].vectorize_status == "failed"
    assert "模型未加载" in (job.files[0].error_message or "")
    assert job.status == "partial_fail"


def test_batch_marks_success_when_vectorize_succeeds(docs_client, monkeypatch):
    import routers.batch_upload as batch_router
    import routers.documents as docs_router

    def _ok_batch(dest_doc, filename, doc_id=None):
        with docs_router._upload_status_lock:
            docs_router._upload_status[doc_id or filename] = {
                "status": "success",
                "chunks": 3,
                "error": "",
            }

    monkeypatch.setattr(docs_router, "_bg_vectorize_batch", _ok_batch, raising=False)

    job = _job_for([("说明.txt", b"hello")])
    batch_router._process_batch(job, [("说明.txt", b"hello")])

    assert job.files[0].upload_status == "success"
    assert job.status == "completed"


def test_batch_doc_id_is_content_derived_and_matches_single_upload(docs_client, monkeypatch):
    """批量与单文件必须用同一个 doc_id 约定，否则同文件两条路径各记一份状态。"""
    import routers.batch_upload as batch_router
    import routers.documents as docs_router

    monkeypatch.setattr(docs_router, "_bg_vectorize_batch", lambda *a, **k: None, raising=False)

    job = _job_for([("说明.txt", b"hello world")])
    batch_router._process_batch(job, [("说明.txt", b"hello world")])

    expected = f"{__import__('hashlib').sha256(b'hello world').hexdigest()[:32]}.txt"
    assert job.files[0].doc_id == expected
    # 单文件上传同一内容应命中同一条状态（幂等）
    assert docs_router._upload_status.get(expected) is not None


def test_batch_skips_remaining_files_after_cancel(docs_client):
    import routers.batch_upload as batch_router

    job = _job_for([("a.txt", b"1"), ("b.txt", b"2"), ("c.txt", b"3")])
    job.status = "cancelled"
    batch_router._process_batch(job, [("a.txt", b"1"), ("b.txt", b"2"), ("c.txt", b"3")])

    assert all(f.upload_status == "skipped" for f in job.files)
    assert job.status == "cancelled"


def test_batch_upload_rejects_too_many_files(docs_client, monkeypatch):
    import routers.batch_upload as batch_router

    monkeypatch.setattr(batch_router, "MAX_FILES_PER_BATCH", 1, raising=False)
    response = docs_client.post(
        "/api/docs/upload/batch",
        files=[("files", ("a.txt", b"1", "text/plain")), ("files", ("b.txt", b"2", "text/plain"))],
    )
    assert response.status_code == 400
    assert "最多上传" in response.text


def test_batch_upload_reports_rejected_files(docs_client, monkeypatch):
    import routers.batch_upload as batch_router

    monkeypatch.setattr(batch_router, "_process_batch", lambda *a, **k: None, raising=False)
    response = docs_client.post(
        "/api/docs/upload/batch",
        files=[
            ("files", ("说明.txt", b"hello", "text/plain")),
            ("files", ("坏文件.exe", b"MZ", "application/octet-stream")),
        ],
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total_files"] == 1
    assert any("exe" in name for name in body["rejected_files"])


def test_batch_upload_all_rejected_returns_400(docs_client):
    response = docs_client.post(
        "/api/docs/upload/batch", files=[("files", ("a.exe", b"MZ", "application/octet-stream"))]
    )
    assert response.status_code == 400
    assert "没有可上传的文件" in response.text


def test_batch_job_cancel_completed_returns_400(docs_client):
    import routers.batch_upload as batch_router

    job = _job_for([("a.txt", b"1")])
    job.status = "completed"
    batch_router._jobs[job.job_id] = job
    try:
        assert docs_client.delete(f"/api/docs/upload/jobs/{job.job_id}").status_code == 400
    finally:
        batch_router._jobs.pop(job.job_id, None)


def test_batch_job_cancel_and_detail(docs_client):
    import routers.batch_upload as batch_router
    import schemas

    job = _job_for([("a.txt", b"1")])
    batch_router._jobs[job.job_id] = job
    try:
        body = _assert_ok(docs_client.delete(f"/api/docs/upload/jobs/{job.job_id}"))
        assert body["status"] == "cancelled"
        detail = _assert_ok(
            docs_client.get(f"/api/docs/upload/jobs/{job.job_id}"), schemas.JobDetailResponse
        )
        assert detail["job_id"] == job.job_id
    finally:
        batch_router._jobs.pop(job.job_id, None)


# ---------- 生成任务状态机 ----------
# 后台任务最怕"永远 running"：用户轮询到死也拿不到结论。每个分支都必须落到
# ok 或 error，并且 error 要能说清原因。


def _task_state(task_id):
    # task_* 由 schemas 统一导出，不单独 import 子模块
    from schemas import task_get

    return task_get(task_id)


def test_run_ppt_without_input_sets_error(docs_client):
    import routers.generate as gen_router
    from schemas import PPTGenerateRequest

    task_id = "t-ppt-empty"
    gen_router.task_put(task_id, "ppt")
    gen_router._run_ppt(task_id, PPTGenerateRequest(topic="空任务"))

    state = _task_state(task_id)
    assert state["status"] == "error"
    assert "query 或 llm_text" in state["message"]


def test_run_ppt_records_generator_failure(docs_client, monkeypatch):
    import routers.generate as gen_router
    import content_gen.ppt_generator as ppt_mod
    from schemas import PPTGenerateRequest

    def _boom(**kwargs):
        raise RuntimeError("磁盘写入失败")

    monkeypatch.setattr(ppt_mod, "generate_pptx", _boom, raising=False)

    task_id = "t-ppt-fail"
    gen_router.task_put(task_id, "ppt")
    gen_router._run_ppt(task_id, PPTGenerateRequest(topic="主题", llm_text="要点"))

    state = _task_state(task_id)
    assert state["status"] == "error"
    assert "磁盘写入失败" in state["message"]


def test_run_ppt_success_sets_ok_with_filename(docs_client, monkeypatch):
    import routers.generate as gen_router
    import content_gen.ppt_generator as ppt_mod
    from schemas import PPTGenerateRequest

    monkeypatch.setattr(ppt_mod, "generate_pptx", lambda **kw: "/tmp/out/演示.pptx", raising=False)

    task_id = "t-ppt-ok"
    gen_router.task_put(task_id, "ppt")
    gen_router._run_ppt(task_id, PPTGenerateRequest(topic="主题", llm_text="要点"))

    state = _task_state(task_id)
    assert state["status"] == "ok"
    assert state["result"]["filename"] == "演示.pptx"


def test_run_tts_without_text_sets_error(docs_client):
    import routers.generate as gen_router
    from schemas import TTSGenerateRequest

    task_id = "t-tts-empty"
    gen_router.task_put(task_id, "tts")
    gen_router._run_tts(task_id, TTSGenerateRequest())

    state = _task_state(task_id)
    assert state["status"] == "error"
    assert "text 或 query" in state["message"]


def test_run_tts_records_renderer_failure(docs_client, monkeypatch):
    import routers.generate as gen_router
    import content_gen.tts_generator as tts_mod
    from schemas import TTSGenerateRequest

    class _BrokenRenderer:
        def __init__(self, voice=None):
            pass

        def synthesize(self, *args, **kwargs):
            raise RuntimeError("音色不可用")

    monkeypatch.setattr(tts_mod, "TTSRenderer", _BrokenRenderer, raising=False)

    task_id = "t-tts-fail"
    gen_router.task_put(task_id, "tts")
    gen_router._run_tts(task_id, TTSGenerateRequest(text="你好"))

    state = _task_state(task_id)
    assert state["status"] == "error"
    assert "音色不可用" in state["message"]


def test_run_infographic_without_input_sets_error(docs_client):
    import routers.generate as gen_router
    from schemas import InfographicGenerateRequest

    task_id = "t-info-empty"
    gen_router.task_put(task_id, "infographic")
    gen_router._run_infographic(task_id, InfographicGenerateRequest(topic="空任务"))

    state = _task_state(task_id)
    assert state["status"] == "error"


# ---------- 上传分类钳制与状态持久化 ----------
# 分类是权限边界：上传者声明"绝密"，但他只有"内部"权限时，文件必须按"内部"
# 存并留痕，而不是照单全收。这条只能靠测试钉住，因为没有任何界面会报错。


def test_grant_classification_clamps_to_role_ceiling():
    import routers.documents as docs_router
    from security_policy import ROLE_UPLOAD_CEILING, CLASSIFICATION_LEVEL, Principal

    # admin 可以上传到最高密级，editor 只能到 confidential，viewer 只能 public
    admin = Principal("admin-user", "admin")
    assert docs_router._grant_classification("restricted", admin, "doc-1") == "restricted"

    editor = Principal("editor-user", "editor")
    editor_ceiling = ROLE_UPLOAD_CEILING["editor"]
    assert CLASSIFICATION_LEVEL[editor_ceiling] < CLASSIFICATION_LEVEL["restricted"]
    assert docs_router._grant_classification("restricted", editor, "doc-2") == editor_ceiling

    viewer = Principal("viewer-user", "viewer")
    assert docs_router._grant_classification("restricted", viewer, "doc-3") == ROLE_UPLOAD_CEILING["viewer"]


def test_grant_classification_without_principal_falls_back_to_internal():
    import routers.documents as docs_router

    assert docs_router._grant_classification("confidential", None, "doc-3") == "internal"


def test_upload_passes_clamped_classification_and_owner(docs_client, monkeypatch):
    """上传的成功路径要验证传给后台的分类是钳制后的值，owner 是当前用户。"""
    import routers.documents as docs_router

    captured = {}

    def _spy(file_path, doc_id, original_name, classification="internal", owner=None):
        captured.update(
            doc_id=doc_id,
            classification=classification,
            owner=owner,
            original_name=original_name,
        )

    monkeypatch.setattr(docs_router, "_bg_vectorize", _spy, raising=False)

    # 把当前用户降为 editor：它只能上传到 confidential，声明 restricted 必须被降级
    import security as sec
    from security_policy import Principal

    monkeypatch.setattr(
        sec, "_principal_from_token", lambda token: Principal("tester", "editor"), raising=False
    )

    response = docs_client.post(
        "/api/docs/upload",
        files={"file": ("说明.txt", b"hello world", "text/plain")},
        params={"classification": "restricted"},
    )
    assert response.status_code == 200, response.text
    assert captured["owner"] == "tester"
    assert captured["original_name"] == "说明.txt"
    assert captured["classification"] == "confidential", "editor 声明 restricted 必须被钳制"


def test_upload_status_persistence_keeps_only_terminal_states(docs_client, tmp_path):
    """重启恢复只认终态：processing 若被恢复，文件会永远卡在"处理中"。"""
    import json as _json

    import routers.documents as docs_router

    status_file = tmp_path / "upload_status.json"
    status_file.write_text(
        _json.dumps(
            {
                "a.txt": {"status": "success", "chunks": 3, "error": ""},
                "b.txt": {"status": "processing", "chunks": 0, "error": ""},
                "c.txt": {"status": "failed", "chunks": 0, "error": "模型未加载"},
            }
        ),
        encoding="utf-8",
    )
    docs_router._upload_status_file = status_file
    restored = docs_router._load_upload_status()

    assert set(restored) == {"a.txt", "c.txt"}
    assert restored["c.txt"]["error"] == "模型未加载"


# ---------- 对话三种模式 ----------
# chat_mode 决定要不要检索、引用哪些来源、带不带历史。三种模式走的是同一段代码
# 的三个分支，出错方式很安静：检索了却把来源丢掉（用户看不到出处），或纯聊天
# 却混进知识库内容（答非所问且泄漏文档标题）。


def _chat(client, **payload):
    body = {"query": "什么是向量检索"}
    body.update(payload)
    return client.post("/api/chat", json=body)


def test_chat_pure_chat_has_no_sources(client, monkeypatch):
    import routers.chat as chat_router

    def _boom(*a, **k):
        raise AssertionError("pure_chat 不应触发检索")

    monkeypatch.setattr(chat_router, "hybrid_search", _boom, raising=False)
    response = _chat(client, chat_mode="pure_chat")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["sources"] == []
    assert body["answer"] == "桩生成的答案"


def test_chat_knowledge_only_returns_deduped_sources(client, monkeypatch):
    """同一文档命中多个 chunk 时，来源列表按标题去重，不能刷屏。"""
    import routers.chat as chat_router

    def _two_chunks_same_doc(*a, **k):
        return [
            {"id": "c1", "score": 0.9, "payload": FakePoint().payload, "vector_score": 0.9},
            {"id": "c2", "score": 0.8, "payload": FakePoint().payload, "vector_score": 0.8},
        ]

    monkeypatch.setattr(chat_router, "hybrid_search", _two_chunks_same_doc, raising=False)
    response = _chat(client, chat_mode="knowledge_only")
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["sources"]) == 1
    assert body["sources"][0]["doc_title"] == "测试文档"
    assert body["metadata"]["knowledge_sources"] == 1


def test_chat_semantic_mode_maps_hits(client, monkeypatch):
    import routers.chat as chat_router

    monkeypatch.setattr(chat_router, "semantic_search", lambda *a, **k: [FakePoint()], raising=False)
    body = _chat(client, chat_mode="knowledge_only", mode="semantic").json()
    assert body["sources"][0]["doc_title"] == "测试文档"


def test_chat_bm25_mode_fetches_payload_from_qdrant(client, monkeypatch):
    """bm25 只回 id+score，payload 得回查 Qdrant；这条路径以前没有任何测试。"""
    import routers.chat as chat_router

    monkeypatch.setattr(
        chat_router, "bm25_search", lambda *a, **k: [{"id": "doc_001", "score": 1.0}], raising=False
    )
    body = _chat(client, chat_mode="knowledge_only", mode="bm25").json()
    assert body["sources"][0]["doc_title"] == "测试文档"
    assert body["sources"][0]["relevance_score"] == 1.0


def test_chat_with_history_replays_previous_messages(client):
    import routers.chat as chat_router

    chat_router._append_message("sess_hist", "user", "上一轮问题")
    chat_router._append_message("sess_hist", "assistant", "上一轮回答")
    body = _chat(client, chat_mode="with_history", session_id="sess_hist", top_k_history=5).json()

    assert body["session_id"] == "sess_hist"
    assert [m["content"] for m in body["history_used"]] == ["上一轮问题", "上一轮回答"]
    assert body["metadata"]["history_turns"] == 1


def test_chat_knowledge_only_without_sources_says_not_found(client, monkeypatch):
    """无来源时必须明说找不到，而不是让模型自由发挥（ADR-009）。

    不做"拒答策略"，但"没有来源照答"就是在编——这条测试钉的是后者。
    """
    import routers.chat as chat_router
    from answer_policy import NO_SOURCE_ANSWER

    monkeypatch.setattr(chat_router, "hybrid_search", lambda *a, **k: [], raising=False)

    def _boom(*a, **k):
        raise AssertionError("无来源时不应调用生成模型")

    monkeypatch.setattr(chat_router, "ollama_generate", _boom, raising=False)
    response = client.post(
        "/api/chat", json={"query": "库里根本没有的问题", "chat_mode": "knowledge_only"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["answer"] == NO_SOURCE_ANSWER
    assert body["sources"] == []
    assert body["metadata"]["answer_status"] == "no_source"


def test_chat_stream_without_sources_says_not_found(client, monkeypatch):
    """流式入口必须守同一条口径：换个接口不能拿到无据回答。"""
    import routers.chat as chat_router
    from answer_policy import NO_SOURCE_ANSWER

    monkeypatch.setattr(chat_router, "hybrid_search", lambda *a, **k: [], raising=False)

    def _boom(*a, **k):
        raise AssertionError("无来源时不应启动流式生成")

    monkeypatch.setattr(chat_router, "ollama_generate_stream", _boom, raising=False)
    with client.stream(
        "POST", "/api/chat/stream", json={"query": "库里根本没有的问题", "chat_mode": "knowledge_only"}
    ) as response:
        assert response.status_code == 200
        body = "".join(response.iter_text())
    assert "event: session_id" in body
    assert NO_SOURCE_ANSWER in body
    assert '"answer_status": "no_source"' in body.replace("'", '"')


def test_chat_with_sources_is_marked_answered(client):
    """有来源时的元数据要能区分，前端才能决定是否显示引用区。"""
    body = _chat(client, chat_mode="knowledge_only").json()
    assert body["metadata"]["answer_status"] == "answered"


def test_chat_generates_session_id_when_absent(client):
    body = _chat(client, chat_mode="pure_chat").json()
    assert body["session_id"].startswith("sess_")


def test_chat_llm_failure_returns_500_with_reason(client, monkeypatch):
    import routers.chat as chat_router

    def _boom(*a, **k):
        raise RuntimeError("模型未响应")

    monkeypatch.setattr(chat_router, "ollama_generate", _boom, raising=False)
    response = _chat(client, chat_mode="pure_chat")
    assert response.status_code == 500
    assert "模型未响应" in response.text


# ---------- 多文档合成 ----------
# 合成有两个版本（流式 / 同步）共用同一段上下文构建与 prompt 分派。三个
# output_format 分支以前一条都没跑过；而 404 分支决定"搜不到文档时用户看到
# 什么"，如果它退化成 500 或空 200，前端会一直转圈。


def _sse_events(text: str) -> list[str]:
    return [line[7:] for line in text.splitlines() if line.startswith("event: ")]


def test_synthesize_stream_returns_404_when_no_docs(client, monkeypatch):
    import routers.synthesize as synth

    monkeypatch.setattr(synth, "_build_synth_context", lambda *a, **k: None, raising=False)
    response = client.post("/api/synthesize", json={"query": "不存在的主题"})
    assert response.status_code == 404
    assert "未找到" in response.text


def test_synthesize_sync_returns_404_when_no_docs(client, monkeypatch):
    import routers.synthesize as synth

    monkeypatch.setattr(synth, "_build_synth_context", lambda *a, **k: None, raising=False)
    response = client.post("/api/synthesize/sync", json={"query": "不存在的主题"})
    assert response.status_code == 404


@pytest.mark.parametrize("fmt", ["markdown", "text", "json"])
def test_synthesize_stream_emits_sources_then_done(client, monkeypatch, fmt):
    """三个 prompt 分支都要覆盖：sources 事件必须先出，前端才敢边收边渲染。"""
    import routers.synthesize as synth

    async def _fake_stream(*a, **k):
        yield {"response": "片段一"}
        yield {"response": "片段二"}
        yield {"done": True}

    monkeypatch.setattr(synth, "ollama_generate_stream", _fake_stream, raising=False)
    response = client.post("/api/synthesize", json={"query": "向量检索", "output_format": fmt})
    assert response.status_code == 200, response.text
    events = _sse_events(response.text)
    assert events[0] == "sources"
    assert "token" in events
    assert events[-1] == "done"


def test_synthesize_stream_reports_generation_error_but_still_closes(client, monkeypatch):
    """流已开、生成中途失败时不能再改 HTTP 状态码，只能发 error 事件并以 done 收尾。"""
    import routers.synthesize as synth

    async def _broken_stream(*a, **k):
        yield {"response": "开头"}
        raise RuntimeError("模型断开")

    monkeypatch.setattr(synth, "ollama_generate_stream", _broken_stream, raising=False)
    response = client.post("/api/synthesize", json={"query": "向量检索"})
    assert response.status_code == 200
    events = _sse_events(response.text)
    assert "error" in events
    assert events[-1] == "done"


def test_synthesize_sync_returns_sources_and_content(client):
    response = client.post("/api/synthesize/sync", json={"query": "向量检索"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["content"] == "桩生成的答案"
    assert body["total_docs_used"] == 1
    assert body["sources"][0]["doc_title"] == "测试文档"


def test_synthesize_sync_returns_500_with_reason(client, monkeypatch):
    import routers.synthesize as synth

    def _boom(*a, **k):
        raise RuntimeError("模型未响应")

    monkeypatch.setattr(synth, "ollama_generate", _boom, raising=False)
    response = client.post("/api/synthesize/sync", json={"query": "向量检索"})
    assert response.status_code == 500
    assert "模型未响应" in response.text


# ---------- 魔数嗅探 ----------
# 表格里少写一个签名，就等于那个扩展名可以被任意内容冒充；写成宽松判断（比如
# 只校验长度）则整个门禁失效。逐格式钉住，新增格式时漏登记会在这里变红。


@pytest.mark.parametrize(
    "ext,magic",
    [
        (".pdf", b"%PDF-1.7"),
        (".png", b"\x89PNG\r\n\x1a\n"),
        (".jpg", b"\xff\xd8\xff\xe0"),
        (".jpeg", b"\xff\xd8\xff\xe1"),
        (".gif", b"GIF89a"),
        (".webp", b"RIFF"),
        (".docx", b"PK\x03\x04"),
        (".xlsx", b"PK\x03\x04"),
        (".pptx", b"PK\x03\x04"),
        (".doc", b"\xd0\xcf\x11\xe0"),
    ],
)
def test_magic_matches_accepts_declared_signature(ext, magic):
    import routers.documents as docs_router

    assert docs_router._magic_matches(ext, magic) is True


@pytest.mark.parametrize("ext", [".pdf", ".png", ".docx", ".doc", ".webp"])
def test_magic_matches_rejects_executable_content(ext):
    """把 exe 改名成 .pdf 是这类门禁最典型的绕过手法。"""
    import routers.documents as docs_router

    assert docs_router._magic_matches(ext, b"MZ\x90\x00") is False


@pytest.mark.parametrize("ext", [".txt", ".md", ".xls"])
def test_magic_matches_passes_formats_without_signature(ext):
    """没有可靠魔数的格式必须放行，否则纯文本永远传不进来。"""
    import routers.documents as docs_router

    assert docs_router._magic_matches(ext, "任意内容".encode()) is True


# ---------- 生成任务的检索分支 ----------
# 只要 query 而不给 llm_text 时，后台会先检索再让 LLM 出 JSON。这里三个坑：
# 检索空结果必须报"未找到"而不是让 LLM 凭空编；LLM 输出必须能解析成 JSON，
# 解析不出来要明说是 LLM 的问题（否则用户只会看到"失败"两个字）。


def test_run_ppt_query_without_docs_reports_not_found(docs_client, monkeypatch):
    import routers.generate as gen_router
    from schemas import PPTGenerateRequest

    monkeypatch.setattr(gen_router, "_build_synth_context", lambda *a, **k: None, raising=False)
    task_id = "t-ppt-nodoc"
    gen_router.task_put(task_id, "ppt")
    gen_router._run_ppt(task_id, PPTGenerateRequest(topic="主题", query="没有文档的主题"))

    state = _task_state(task_id)
    assert state["status"] == "error"
    assert "未找到" in state["message"]


def test_run_ppt_rejects_non_json_llm_output(docs_client, monkeypatch):
    import routers.generate as gen_router
    import content_gen.ppt_generator as ppt_mod
    from schemas import PPTGenerateRequest

    monkeypatch.setattr(
        gen_router,
        "_build_synth_context",
        # 真实实现返回 (context_text, sources)，sources 是 (标题, chunk, 分数, 摘录) 四元组
        lambda *a, **k: ("参考资料正文", [("测试文档", 1, 0.9, "参考内容")]),
        raising=False,
    )
    monkeypatch.setattr(gen_router, "ollama_generate", lambda *a, **k: {"response": "抱歉，我无法完成"}, raising=False)
    # 解析失败就不该走到生成器；真走到了这里会抛 AssertionError 让用例失败
    monkeypatch.setattr(
        ppt_mod, "generate_pptx", lambda **kw: (_ for _ in ()).throw(AssertionError("不应调用生成器")), raising=False
    )

    task_id = "t-ppt-badjson"
    gen_router.task_put(task_id, "ppt")
    gen_router._run_ppt(task_id, PPTGenerateRequest(topic="主题", query="向量检索"))

    state = _task_state(task_id)
    assert state["status"] == "error"
    assert "LLM未返回有效JSON" in state["message"]


def test_run_ppt_query_with_valid_json_succeeds(docs_client, monkeypatch):
    import routers.generate as gen_router
    import content_gen.ppt_generator as ppt_mod
    from schemas import PPTGenerateRequest

    captured = {}

    def _fake_pptx(**kwargs):
        captured.update(kwargs)
        return "/tmp/out/检索生成.pptx"

    monkeypatch.setattr(
        gen_router,
        "_build_synth_context",
        # 真实实现返回 (context_text, sources)，sources 是 (标题, chunk, 分数, 摘录) 四元组
        lambda *a, **k: ("参考资料正文", [("测试文档", 1, 0.9, "参考内容")]),
        raising=False,
    )
    monkeypatch.setattr(
        gen_router,
        "ollama_generate",
        lambda *a, **k: {"response": '{"title":"检索生成","sections":[{"heading":"一","type":"content","body":["要点"]}]}'},
        raising=False,
    )
    monkeypatch.setattr(ppt_mod, "generate_pptx", _fake_pptx, raising=False)

    task_id = "t-ppt-json"
    gen_router.task_put(task_id, "ppt")
    gen_router._run_ppt(task_id, PPTGenerateRequest(topic="主题", query="向量检索"))

    state = _task_state(task_id)
    assert state["status"] == "ok"
    assert state["result"]["filename"] == "检索生成.pptx"
    assert captured["sources"], "检索来源必须传给生成器，否则 PPT 里没有出处"
    assert captured["sections"][0]["heading"] == "一"


def test_run_infographic_query_without_docs_reports_not_found(docs_client, monkeypatch):
    import routers.generate as gen_router
    from schemas import InfographicGenerateRequest

    monkeypatch.setattr(gen_router, "_build_synth_context", lambda *a, **k: None, raising=False)
    task_id = "t-info-nodoc"
    gen_router.task_put(task_id, "infographic")
    gen_router._run_infographic(task_id, InfographicGenerateRequest(topic="主题", query="没有文档的主题"))

    state = _task_state(task_id)
    assert state["status"] == "error"
    assert "未找到" in state["message"]


def test_run_tts_dialogue_without_script_reports_error(docs_client):
    import routers.generate as gen_router
    from schemas import TTSGenerateRequest

    task_id = "t-tts-dialogue"
    gen_router.task_put(task_id, "tts")
    gen_router._run_tts(task_id, TTSGenerateRequest(mode="dialogue"))

    state = _task_state(task_id)
    assert state["status"] == "error"
    assert "script" in state["message"]


# ---------- 后台向量化的状态机 ----------
# `_bg_vectorize` 的失败缝在上传路径上最贵：文件已落盘、界面显示"处理中"，
# 检索却永远搜不到。它有三条路——正常完成、异常、以及另一个线程已经做完
# 而自己该让路（让路判断写错就会重复向量化，同一份文档进库两次）。


def test_bg_vectorize_records_success(docs_client, monkeypatch, tmp_path):
    import routers.documents as docs_router

    monkeypatch.setattr(docs_router, "vectorize_document", lambda *a, **k: {"chunks": 7}, raising=False)
    monkeypatch.setattr(docs_router, "_save_upload_status", lambda: None, raising=False)
    src = tmp_path / "a.txt"
    src.write_text("内容", encoding="utf-8")

    _REAL_BG_VECTORIZE(str(src), "doc_success", "说明.txt")

    status = docs_router._upload_status["doc_success"]
    assert status["status"] == "success"
    assert status["chunks"] == 7


def test_bg_vectorize_records_failure_with_reason(docs_client, monkeypatch, tmp_path):
    """异常必须落成 failed 并带原因；只打日志不写状态，前端会一直轮询。"""
    import routers.documents as docs_router

    def _boom(*a, **k):
        raise RuntimeError("嵌入模型不可用")

    monkeypatch.setattr(docs_router, "vectorize_document", _boom, raising=False)
    monkeypatch.setattr(docs_router, "_save_upload_status", lambda: None, raising=False)
    src = tmp_path / "b.txt"
    src.write_text("内容", encoding="utf-8")

    _REAL_BG_VECTORIZE(str(src), "doc_fail", "说明.txt")

    status = docs_router._upload_status["doc_fail"]
    assert status["status"] == "failed"
    assert "嵌入模型不可用" in status["error"]


def test_bg_vectorize_skips_when_another_thread_finished(docs_client, monkeypatch, tmp_path):
    """并发上传同一文件时，后到者必须让路——否则同一文档被向量化两遍。"""
    import threading

    import routers.documents as docs_router

    calls = []
    monkeypatch.setattr(
        docs_router, "vectorize_document", lambda *a, **k: calls.append(1) or {"chunks": 1}, raising=False
    )
    monkeypatch.setattr(docs_router, "_save_upload_status", lambda: None, raising=False)

    docs_router._upload_status["doc_dup"] = {"status": "success", "chunks": 3, "error": ""}
    docs_router._vectorize_locks.pop("doc_dup", None)

    holder_ready = threading.Event()
    release_holder = threading.Event()

    def hold_lock():
        # 锁表是模块私有的 dict，没有公开的取锁函数，直接按模块自己的方式登记
        with docs_router._vectorize_locks_lock:
            lock = docs_router._vectorize_locks.setdefault("doc_dup", threading.Lock())
        lock.acquire()
        holder_ready.set()
        release_holder.wait(5)
        lock.release()

    holder = threading.Thread(target=hold_lock)
    holder.start()
    assert holder_ready.wait(5)

    release_holder.set()
    src = tmp_path / "c.txt"
    src.write_text("内容", encoding="utf-8")
    _REAL_BG_VECTORIZE(str(src), "doc_dup", "说明.txt")
    holder.join(5)

    assert calls == [], "已完成的任务不应再次向量化"


# ---------- 删除与下载 ----------


class ScrollableQdrant(FakeQdrant):
    """按 offset 分页返回的 Qdrant 桩：删除逻辑靠分页循环清空全部 chunk。"""

    def __init__(self, pages):
        self.pages = pages
        self.deleted: list = []
        self.offsets_seen: list = []

    def scroll(self, **kwargs):
        offset = kwargs.get("offset")
        self.offsets_seen.append(offset)
        index = 0 if offset is None else offset
        page = self.pages[index] if index < len(self.pages) else []
        next_offset = index + 1 if index + 1 < len(self.pages) else None
        return page, next_offset

    def delete(self, collection_name, points):
        self.deleted.extend(points)


def test_delete_document_removes_all_pages_and_files(docs_client, monkeypatch):
    import config as cfg
    import routers.documents as docs_router

    pages = [[FakePoint("1"), FakePoint("2")], [FakePoint("3")]]
    fake = ScrollableQdrant(pages)
    monkeypatch.setattr(docs_router, "get_qdrant_client", lambda: fake, raising=False)
    (cfg.UPLOAD_DIR / "doc_del__a.txt").write_text("x", encoding="utf-8")

    response = docs_client.delete("/api/docs/doc_del")
    assert response.status_code == 200, response.text
    assert response.json()["deleted_chunks"] == 3
    assert fake.deleted == ["1", "2", "3"]
    # 分页必须真的推进：漏传 offset 会一直拿第一页，在 while 里反复删同一批点
    # （大文档删除请求会卡死事件循环——这是修掉的真 bug）
    assert fake.offsets_seen == [None, 1]
    assert not (cfg.UPLOAD_DIR / "doc_del__a.txt").exists()


def test_delete_document_reports_qdrant_failure(docs_client, monkeypatch):
    import routers.documents as docs_router

    class BrokenQdrant(FakeQdrant):
        def scroll(self, **kwargs):
            raise RuntimeError("Qdrant 连接失败")

    monkeypatch.setattr(docs_router, "get_qdrant_client", lambda: BrokenQdrant(), raising=False)
    response = docs_client.delete("/api/docs/doc_x")
    assert response.status_code == 500
    assert "Qdrant 连接失败" in response.text


def test_download_doc_rejects_traversal_and_bad_ext(docs_client):
    assert docs_client.get("/api/docs/..%2Fetc%2Fpasswd/download").status_code in (400, 404)
    assert docs_client.get("/api/docs/evil.exe/download").status_code == 400


def test_download_doc_missing_file_is_404(docs_client):
    assert docs_client.get("/api/docs/nothere.txt/download").status_code == 404


def test_download_doc_serves_existing_file(docs_client):
    import config as cfg

    target = cfg.DOCUMENTS_DIR / "good.txt"
    target.write_text("正文", encoding="utf-8")
    response = docs_client.get("/api/docs/good.txt/download")
    assert response.status_code == 200
    assert response.content.decode("utf-8") == "正文"



# ---------- TTS 单条模式与信息图渲染 ----------


def test_run_tts_single_mode_succeeds(docs_client, monkeypatch, tmp_path):
    """单条模式的成功路径此前零覆盖——它其实一直是坏的（见下条用例）。"""
    import content_gen.tts_generator as tts_mod
    import routers.generate as gen_router
    from schemas import TTSGenerateRequest

    out = tmp_path / "audio"
    monkeypatch.setattr(gen_router, "TTS_OUTPUT_DIR", out, raising=False)

    written = {}

    class _Renderer:
        def __init__(self, voice=None):
            self.voice = voice

        def synthesize(self, text, path, srt_output_path=None):
            written["text"] = text
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_bytes(b"ID3")
            written["path"] = path
            if srt_output_path:
                Path(srt_output_path).write_text("1\n00:00:00,000 --> 00:00:01,000\n你好\n", encoding="utf-8")
                written["srt"] = srt_output_path

    monkeypatch.setattr(tts_mod, "TTSRenderer", _Renderer, raising=False)

    task_id = "t-tts-ok"
    gen_router.task_put(task_id, "tts")
    gen_router._run_tts(task_id, TTSGenerateRequest(text="你好世界", with_subtitle=True))

    state = _task_state(task_id)
    assert state["status"] == "ok", state
    assert written["text"] == "你好世界"
    result = state["result"]
    assert result["status"] == "ok"
    assert result["filename"].endswith(".mp3")
    # 归属前缀：落盘文件名必须带用户名，否则产生无主文件
    assert result["filename"] != "tts.mp3"
    assert Path(result["filepath"]).exists()
    assert result["subtitle_file"].endswith(".srt")
    assert "-->" in result["subtitle_vtt"]


def test_run_tts_single_mode_without_subtitle_omits_subtitle(docs_client, monkeypatch, tmp_path):
    import content_gen.tts_generator as tts_mod
    import routers.generate as gen_router
    from schemas import TTSGenerateRequest

    out = tmp_path / "audio2"
    monkeypatch.setattr(gen_router, "TTS_OUTPUT_DIR", out, raising=False)

    class _Renderer:
        def __init__(self, voice=None):
            pass

        def synthesize(self, text, path, srt_output_path=None):
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_bytes(b"ID3")

    monkeypatch.setattr(tts_mod, "TTSRenderer", _Renderer, raising=False)

    task_id = "t-tts-nosrt"
    gen_router.task_put(task_id, "tts")
    gen_router._run_tts(task_id, TTSGenerateRequest(text="只有音频"))

    state = _task_state(task_id)
    assert state["status"] == "ok", state
    assert "subtitle_file" not in state["result"]


def test_run_tts_single_mode_uses_retrieved_text(docs_client, monkeypatch, tmp_path):
    """query 模式必须把检索到的正文交给合成器，而不是把 query 本身念出来。"""
    import content_gen.tts_generator as tts_mod
    import routers.generate as gen_router
    from schemas import TTSGenerateRequest

    out = tmp_path / "audio3"
    monkeypatch.setattr(gen_router, "TTS_OUTPUT_DIR", out, raising=False)
    monkeypatch.setattr(
        gen_router, "_build_synth_context",
        lambda q, k, m: ("检索到的正文内容", [("文档", 1, 0.9, "片段")]), raising=False,
    )

    seen = {}

    class _Renderer:
        def __init__(self, voice=None):
            pass

        def synthesize(self, text, path, srt_output_path=None):
            seen["text"] = text
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_bytes(b"ID3")

    monkeypatch.setattr(tts_mod, "TTSRenderer", _Renderer, raising=False)

    task_id = "t-tts-query"
    gen_router.task_put(task_id, "tts")
    gen_router._run_tts(task_id, TTSGenerateRequest(query="什么是向量检索"))

    assert _task_state(task_id)["status"] == "ok"
    assert seen["text"] == "检索到的正文内容"


def test_run_infographic_llm_text_path_renders(docs_client, monkeypatch, tmp_path):
    import content_gen.infographic_generator as info_mod
    import routers.generate as gen_router
    from schemas import InfographicGenerateRequest

    captured = {}

    def _fake_generate(**kwargs):
        captured.update(kwargs)
        target = tmp_path / "info.png"
        target.write_bytes(b"\x89PNG\r\n\x1a\n")
        return str(target)

    monkeypatch.setattr(info_mod, "generate_infographic", _fake_generate, raising=False)

    task_id = "t-info-ok"
    gen_router.task_put(task_id, "infographic")
    gen_router._run_infographic(
        task_id, InfographicGenerateRequest(topic="主题", llm_text="一段现成文案")
    )

    state = _task_state(task_id)
    assert state["status"] == "ok", state
    # 生成物必须带归属前缀：无请求上下文时是 system，
    # 无前缀的文件会被当成"无主"，只有管理员能下载。
    assert state["result"]["filename"] == "system__info.png"
    assert captured["llm_text"] == "一段现成文案"
    assert captured["layout"] == "stats" or captured["layout"]


def test_run_infographic_rejects_non_json_llm_output(docs_client, monkeypatch):
    """解析失败不得生成文件——否则会得到一张内容为空的信息图。"""
    import content_gen.infographic_generator as info_mod
    import routers.generate as gen_router
    from schemas import InfographicGenerateRequest

    def _must_not_render(**kwargs):
        raise AssertionError("LLM 未返回有效 JSON 时不应调用渲染器")

    monkeypatch.setattr(info_mod, "generate_infographic", _must_not_render, raising=False)
    monkeypatch.setattr(
        gen_router, "_build_synth_context",
        lambda q, k, m: ("参考资料", [("文档", 1, 0.9, "片段")]), raising=False,
    )
    monkeypatch.setattr(
        gen_router, "ollama_generate", lambda *a, **k: {"response": "这不是 JSON"}, raising=False,
    )

    task_id = "t-info-bad"
    gen_router.task_put(task_id, "infographic")
    gen_router._run_infographic(
        task_id, InfographicGenerateRequest(topic="主题", query="查询")
    )

    state = _task_state(task_id)
    assert state["status"] == "error"
    assert "JSON" in state["message"]


# ---------- 系统状态与生成文件下载 ----------
# 这两个端点是"看起来无害"的典型：状态接口会把后端细节吐给前端，下载接口
# 按文件名找文件。前者错在把异常当成功、后者错在路径/属主判断写成字符串前缀。


@pytest.fixture()
def files_client(monkeypatch, tmp_path):
    """带 system 路由的客户端：生成目录、状态目录都指向临时目录，身份可切换。"""
    import config as cfg
    import security as sec
    import urllib.request
    from fastapi import FastAPI
    from security_policy import Principal

    roots = {
        "RUNTIME_DIR": tmp_path / "runtime",
        "GENERATED_FILES_DIR": tmp_path / "generated",
        "TTS_OUTPUT_DIR": tmp_path / "tts",
        "DOCUMENTS_DIR": tmp_path / "documents",
    }
    for name, path in roots.items():
        path.mkdir(parents=True, exist_ok=True)
        if hasattr(cfg, name):
            monkeypatch.setattr(cfg, name, path, raising=False)
        if hasattr(system_router, name):
            monkeypatch.setattr(system_router, name, path, raising=False)
    (roots["GENERATED_FILES_DIR"] / "infographics").mkdir(parents=True, exist_ok=True)
    if hasattr(system_router, "GENERATED_FILES_DIR"):
        monkeypatch.setattr(
            system_router, "GENERATED_FILES_DIR", roots["GENERATED_FILES_DIR"], raising=False
        )

    state = {"principal": Principal("tester", "admin")}
    monkeypatch.setattr(sec, "_bearer_token", lambda request: "test-token")
    monkeypatch.setattr(sec, "_principal_from_token", lambda token: state["principal"])
    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("用例不应该发起真实网络请求")),
    )

    app = FastAPI()
    app.include_router(system_router.router)
    app.add_middleware(sec.SecurityMiddleware)
    client = TestClient(app, raise_server_exceptions=False)
    client.roots = roots
    client.principal_state = state
    return client


def test_status_reports_healthy_services(files_client, monkeypatch):
    import ollama
    import schemas

    class _Info:
        points_count = 42

    class _Qdrant:
        def get_collection(self, name):
            return _Info()

    monkeypatch.setattr(system_router, "get_qdrant_client", lambda: _Qdrant(), raising=False)
    monkeypatch.setattr(schemas, "get_qdrant_client", lambda: _Qdrant(), raising=False)
    # 状态接口在函数体内 `from services.document import list_documents`，
    # 只改 routers 模块属性拦不住——必须打到来源模块上。
    import services.document as doc_svc

    monkeypatch.setattr(doc_svc, "list_documents", lambda: [{"id": 1}], raising=False)
    monkeypatch.setattr(ollama, "list", lambda: {"models": [{"name": "qwen2.5:7b"}]}, raising=False)

    response = files_client.get("/api/status")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["services"]["qdrant"]["status"] == "healthy"
    assert body["services"]["qdrant"]["points_count"] == 42
    assert body["services"]["qdrant"]["documents_count"] == 1
    assert body["services"]["ollama"]["status"] == "healthy"
    assert "qwen2.5:7b" in body["services"]["ollama"]["loaded_models"]
    assert body["config"]["collection"]
    assert body["version"]


def test_status_degrades_when_backends_unavailable(files_client, monkeypatch):
    """后端挂了必须是 error 状态，而不是整个接口 500——否则监控看不到原因。"""
    import ollama
    import schemas

    class _Broken:
        def get_collection(self, name):
            raise RuntimeError("Qdrant 未启动")

    monkeypatch.setattr(system_router, "get_qdrant_client", lambda: _Broken(), raising=False)
    monkeypatch.setattr(schemas, "get_qdrant_client", lambda: _Broken(), raising=False)
    import services.document as doc_svc

    monkeypatch.setattr(doc_svc, "list_documents", lambda: [], raising=False)
    monkeypatch.setattr(ollama, "list", lambda: (_ for _ in ()).throw(RuntimeError("Ollama 未启动")), raising=False)

    response = files_client.get("/api/status")
    assert response.status_code == 200
    body = response.json()
    assert body["services"]["qdrant"]["status"] == "error"
    assert "Qdrant 未启动" in body["services"]["qdrant"]["detail"]
    assert body["services"]["ollama"]["status"] == "error"


def test_modes_lists_all_supported_modes(client):
    body = _assert_ok(client.get("/api/modes"))
    assert [m["value"] for m in body["search_modes"]] == ["semantic", "bm25", "hybrid"]
    assert [m["value"] for m in body["chat_modes"]] == ["pure_chat", "knowledge_only", "with_history"]


def test_files_preview_rejects_traversal(files_client):
    assert files_client.get("/api/files/..%2F..%2Fetc%2Fpasswd").status_code == 403
    assert files_client.get("/api/files/%2Fetc%2Fpasswd").status_code == 403


def test_files_preview_missing_is_404(files_client):
    assert files_client.get("/api/files/nothing.png").status_code == 404


def test_files_preview_rejects_other_users_file(files_client):
    target = files_client.roots["GENERATED_FILES_DIR"] / "someone__secret.png"
    target.write_bytes(b"\x89PNG\r\n\x1a\n")
    from security_policy import Principal

    files_client.principal_state["principal"] = Principal("tester", "editor")
    assert files_client.get("/api/files/someone__secret.png").status_code == 403


def test_files_preview_serves_own_file(files_client):
    target = files_client.roots["GENERATED_FILES_DIR"] / "tester__mine.png"
    target.write_bytes(b"\x89PNG\r\n\x1a\n")
    response = files_client.get("/api/files/tester__mine.png")
    assert response.status_code == 200
    assert response.content.startswith(b"\x89PNG")


def test_download_file_rejects_bad_name_and_missing(files_client):
    # 纯 `..` 直接判非法名；带分隔符的穿越在 basename 之后退化成普通文件名，
    # 于是走到"文件不存在"，同样拿不到东西（不需要单独拦，但不能变成 200）。
    # 注意必须写成 %2E%2E：客户端会先把裸 `..` 规范化掉，根本到不了路由。
    assert files_client.get("/api/download/%2E%2E").status_code == 400
    assert files_client.get("/api/download/..%2F..%2Fetc%2Fpasswd").status_code == 404
    assert files_client.get("/api/download/nothere.mp3").status_code == 404


def test_download_file_enforces_owner(files_client):
    from security_policy import Principal

    tts = files_client.roots["TTS_OUTPUT_DIR"]
    (tts / "other__voice.mp3").write_bytes(b"ID3")
    files_client.principal_state["principal"] = Principal("tester", "editor")
    assert files_client.get("/api/download/other__voice.mp3").status_code == 403

    (tts / "tester__voice.mp3").write_bytes(b"ID3")
    assert files_client.get("/api/download/tester__voice.mp3").status_code == 200
