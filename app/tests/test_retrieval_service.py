# -*- coding: utf-8 -*-
"""检索服务自测（BM25 索引、语义检索、上下文组装、RAG 容错）。

重点钉住三件事：
1. **零分文档不得进入上下文**——BM25 对完全没命中的查询给 0 分，
   如果照单全收 top_k，等于把无关段落塞进提示词，模型就会照着编。
2. **BM25 索引按主体可见范围隔离**，索引里的 id/payload 与正文一一对应。
3. 检索层不可用时必须报错或给出明确错误，不能返回空上下文冒充成功。
"""
import threading
import urllib.error

import numpy as np
import pytest

import acl
import services.retrieval as R


@pytest.fixture(autouse=True)
def _clean_caches():
    R._bm25_caches.clear()
    yield
    R._bm25_caches.clear()


def _principal(role="viewer"):
    return acl.Principal(username="u1", role=role, auth_method="jwt")


def _key(role="viewer"):
    """缓存键由 acl 策略决定（viewer 的 clearance 是 internal 而非 public），
    测试里不要硬编码，否则 acl 调整后这批用例会静默变成"索引为空"。"""
    return R._cache_key(_principal(role))


def _fake_cache(key, docs, ids, payloads, scores):
    ev = threading.Event()
    ev.set()

    class _Idx:
        def get_scores(self, tokens):
            return np.array(scores, dtype=float)

    cache = {
        "index": _Idx(),
        "docs": docs,
        "tokenized": [R._tokenize(d) for d in docs],
        "ids": ids,
        "payloads": payloads,
        "init_done": ev,
    }
    R._bm25_caches[key] = cache
    return cache


# ---------- filter_noisy_lines ----------

def test_filter_noisy_lines_drops_control_chars():
    assert R.filter_noisy_lines("正常\x00文本\x07") == "正常文本"


def test_filter_noisy_lines_drops_pure_number_rows():
    """PDF 表格残片：整行只有数字/逗号/点，是坐标或统计残渣。"""
    out = R.filter_noisy_lines("正式内容\n1,234.56  789.01\n后续内容")
    assert out == "正式内容\n后续内容"


def test_filter_noisy_lines_drops_short_digit_rows_without_chinese():
    out = R.filter_noisy_lines("正文段落\n12 34\n另一个正文段落")
    assert "12 34" not in out
    assert "正文段落" in out


def test_filter_noisy_lines_keeps_short_chinese_lines():
    """短的中文行是正常标题/条目，不能因为"短"就丢。"""
    out = R.filter_noisy_lines("第一章 总则\n适用范围")
    assert out == "第一章 总则\n适用范围"


def test_filter_noisy_lines_keeps_english_line_with_words():
    """英文行里字母足够多就是正文，不是表格残片。"""
    out = R.filter_noisy_lines("Page 3 of 12\nChapter overview")
    assert "Page 3 of 12" in out


def test_filter_noisy_lines_drops_blank_lines_entirely():
    """空行一律丢弃，因此不会留下连续空行。"""
    out = R.filter_noisy_lines("A\n\n\n\n\nB")
    assert out == "A\nB"


# ---------- bm25_search ----------

def test_bm25_returns_empty_when_index_missing():
    ev = threading.Event()
    ev.set()
    R._bm25_caches[_key()] = {
        "index": None, "docs": [], "tokenized": [], "ids": [], "payloads": [],
        "init_done": ev,
    }
    assert R.bm25_search("任意查询", principal=_principal()) == []


def test_bm25_excludes_documents_without_token_overlap():
    """与查询毫无词重合的文档必须丢掉：它们和问题无关，塞进上下文只会诱发幻觉。"""
    _fake_cache(
        _key(),
        docs=["无关的内容甲", "知识库检索原理", "无关的内容乙"],
        ids=["p0", "p1", "p2"],
        payloads=[{"source": "a"}, {"source": "b"}, {"source": "c"}],
        scores=[0.0, 3.5, 0.0],
    )
    hits = R.bm25_search("知识库检索", top_k=5, principal=_principal())
    assert [h["id"] for h in hits] == ["p1"]
    assert hits[0]["payload"]["source"] == "b"


def test_bm25_orders_by_score_and_respects_top_k():
    _fake_cache(
        _key(),
        docs=["知识库检索说明", "知识库介绍", "知识库检索与知识库问答"],
        ids=["p0", "p1", "p2"],
        payloads=[{"source": "s0"}, {"source": "s1"}, {"source": "s2"}],
        scores=[1.0, 5.0, 3.0],
    )
    hits = R.bm25_search("知识库检索", top_k=2, principal=_principal())
    assert [h["id"] for h in hits] == ["p1", "p2"]


def test_bm25_keeps_hits_when_idf_collapses_to_zero():
    """rank_bm25 在小语料上 idf 会退化为 0（词只出现在 1/2 条文档里），
    此时真正命中的文档分数也是 0——按"分数>0"过滤会把正确结果一起丢掉，
    所以判定必须看词是否重合。"""
    _fake_cache(
        _key(),
        docs=["知识库检索原理", "完全无关的一句"],
        ids=["p0", "p1"],
        payloads=[{"source": "a"}, {"source": "b"}],
        scores=[0.0, 0.0],
    )
    hits = R.bm25_search("知识库检索", top_k=2, principal=_principal())
    assert [h["id"] for h in hits] == ["p0"]


def test_bm25_returns_real_point_ids_and_matching_payloads():
    _fake_cache(
        _key(),
        docs=["知识库正文 A", "知识库正文 B"],
        ids=["uuid-a", "uuid-b"],
        payloads=[{"source": "制度A.docx"}, {"source": "制度B.docx"}],
        scores=[2.0, 1.0],
    )
    hits = R.bm25_search("知识库", top_k=2, principal=_principal())
    assert [h["id"] for h in hits] == ["uuid-a", "uuid-b"]
    assert [h["payload"]["source"] for h in hits] == ["制度A.docx", "制度B.docx"]


# ---------- _build_index ----------

class _Rec:
    def __init__(self, id_, payload):
        self.id = id_
        self.payload = payload


class _FakeClient:
    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def scroll(self, collection_name, limit=None, offset=None, scroll_filter=None,
               with_payload=True, with_vectors=False):
        self.calls.append({"collection": collection_name, "offset": offset,
                           "filter": scroll_filter})
        idx = 0 if offset is None else offset
        page = self.pages[idx]
        next_offset = None if idx + 1 >= len(self.pages) else idx + 1
        return page, next_offset


def test_build_index_pages_through_all_chunks(monkeypatch):
    pages = [
        [_Rec("p1", {"text": "第一块内容", "source": "a.docx"})],
        [_Rec("p2", {"text": "第二块内容", "source": "b.docx"})],
    ]
    client = _FakeClient(pages)
    monkeypatch.setattr(R, "QdrantClient", lambda url=None: client)
    monkeypatch.setattr(acl, "search_allowed", lambda principal=None: True)
    monkeypatch.setattr(acl, "to_qdrant_filter", lambda principal=None: {"must": []})

    cache = R._build_index(_key(), _principal())

    assert [c["offset"] for c in client.calls] == [None, 1]
    assert cache["ids"] == ["p1", "p2"]
    assert cache["docs"] == ["第一块内容", "第二块内容"]
    assert cache["payloads"][1]["source"] == "b.docx"
    assert cache["index"] is not None


def test_build_index_skips_empty_text_and_stops_on_empty_page(monkeypatch):
    pages = [
        [_Rec("p1", {"text": ""}), _Rec("p2", {"text": "有正文"})],
        [],
    ]
    client = _FakeClient(pages)
    monkeypatch.setattr(R, "QdrantClient", lambda url=None: client)
    monkeypatch.setattr(acl, "search_allowed", lambda principal=None: True)
    monkeypatch.setattr(acl, "to_qdrant_filter", lambda principal=None: {"must": []})

    cache = R._build_index(_key(), _principal())
    assert cache["ids"] == ["p2"]
    assert client.calls[-1]["offset"] == 1


def test_build_index_returns_cached_after_first_build(monkeypatch):
    client = _FakeClient([[_Rec("p1", {"text": "内容"})]])
    monkeypatch.setattr(R, "QdrantClient", lambda url=None: client)
    monkeypatch.setattr(acl, "search_allowed", lambda principal=None: True)
    monkeypatch.setattr(acl, "to_qdrant_filter", lambda principal=None: {"must": []})

    R._build_index(_key(), _principal())
    R._build_index(_key(), _principal())
    assert len(client.calls) == 1


def test_build_index_denies_when_no_principal(monkeypatch):
    monkeypatch.setattr(acl, "search_allowed", lambda principal=None: False)
    cache = R._build_index("deny", None)
    assert cache["index"] is None
    assert cache["init_done"].is_set()


def test_build_index_raises_when_filter_unavailable(monkeypatch):
    monkeypatch.setattr(acl, "search_allowed", lambda principal=None: True)
    monkeypatch.setattr(acl, "to_qdrant_filter", lambda principal=None: None)
    with pytest.raises(RuntimeError):
        R._build_index(_key(), _principal())


# ---------- semantic_search ----------

class _QR:
    def __init__(self, points):
        self.points = points


def test_semantic_search_applies_acl_filter(monkeypatch):
    captured = {}

    class _Model:
        def encode(self, q):
            return np.array([0.1, 0.2])

    class _Client:
        def query_points(self, **kwargs):
            captured.update(kwargs)
            return _QR(["hit1", "hit2"])

    monkeypatch.setattr(R, "get_embedding_model", lambda: _Model())
    monkeypatch.setattr(R, "get_qdrant_client", lambda: _Client())
    monkeypatch.setattr(acl, "search_allowed", lambda principal=None: True)
    monkeypatch.setattr(acl, "to_qdrant_filter", lambda principal=None: {"must": ["acl"]})

    hits = R.semantic_search("查询", top_k=3)
    assert hits == ["hit1", "hit2"]
    assert captured["query_filter"] == {"must": ["acl"]}
    assert captured["limit"] == 3
    assert captured["with_payload"] is True


def test_semantic_search_returns_empty_when_not_allowed(monkeypatch):
    class _Model:
        def encode(self, q):
            return np.array([0.1])

    monkeypatch.setattr(R, "get_embedding_model", lambda: _Model())
    monkeypatch.setattr(R, "get_qdrant_client", lambda: object())
    monkeypatch.setattr(acl, "search_allowed", lambda principal=None: False)
    assert R.semantic_search("查询") == []


def test_semantic_search_raises_when_filter_unavailable(monkeypatch):
    class _Model:
        def encode(self, q):
            return np.array([0.1])

    monkeypatch.setattr(R, "get_embedding_model", lambda: _Model())
    monkeypatch.setattr(R, "get_qdrant_client", lambda: object())
    monkeypatch.setattr(acl, "search_allowed", lambda principal=None: True)
    monkeypatch.setattr(acl, "to_qdrant_filter", lambda principal=None: None)
    with pytest.raises(RuntimeError):
        R.semantic_search("查询")


# ---------- build_sources / build_context ----------

def test_build_sources_merges_same_document():
    results = [
        {"id": "1", "score": 0.9, "payload": {"source": "制度.docx", "text": "第一段", "chunk_id": 1}},
        {"id": "2", "score": 0.8, "payload": {"source": "制度.docx", "text": "第二段", "chunk_id": 2}},
    ]
    sources = R.build_sources(results, max_chunks_per_doc=2)
    assert len(sources) == 1
    assert sources[0]["doc_title"] == "制度.docx"
    assert "第一段" in sources[0]["text"] and "第二段" in sources[0]["text"]


def test_build_sources_limits_chunks_per_doc():
    results = [
        {"id": str(i), "score": 0.5, "payload": {"source": "x", "text": f"段{i}"}} for i in range(5)
    ]
    sources = R.build_sources(results, max_chunks_per_doc=1)
    assert sources[0]["text"] == "段0"


def test_build_sources_falls_back_to_unknown_title():
    sources = R.build_sources([{"id": "1", "score": 0.5, "payload": {"text": "无来源"}}])
    assert sources[0]["doc_title"] == "未知"


def test_build_context_semantic_mode_uses_semantic_search(monkeypatch):
    called = {}

    def _semantic(query, top_k=5):
        called["top_k"] = top_k
        return [{"id": "1", "score": 0.9, "payload": {"source": "a.docx", "text": "内容"}}]

    monkeypatch.setattr(R, "semantic_search", _semantic)
    out = R.build_context("问题", top_k=4, mode="semantic")
    assert called["top_k"] == 4
    assert "a.docx" in out["context"]
    assert out["mode"] == "semantic"
    assert out["result_count"] == 1


def test_build_context_bm25_mode_wraps_hits(monkeypatch):
    monkeypatch.setattr(R, "bm25_search", lambda q, top_k=5, principal=None: [
        {"id": "p1", "score": 2.0, "text": "正文", "payload": {"source": "b.docx", "text": "正文"}}
    ])
    out = R.build_context("问题", mode="bm25")
    assert "b.docx" in out["context"]
    assert out["result_count"] == 1


# ---------- rag_generate / _ollama_call ----------

def test_rag_generate_without_llm_does_not_call_model(monkeypatch):
    def _boom(*a, **k):
        raise AssertionError("use_llm=False 时不得调用模型")

    monkeypatch.setattr(R, "_ollama_call", _boom)
    monkeypatch.setattr(R, "build_context", lambda q, **k: {
        "context": "", "sources": [], "mode": "hybrid", "result_count": 0
    })
    out = R.rag_generate("问题", use_llm=False)
    assert out["result_count"] == 0


def test_ollama_call_reports_unavailable_service(monkeypatch):
    def _fail(req, timeout=None):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr("urllib.request.urlopen", _fail)
    out = R._ollama_call("prompt", "问题", [])
    assert "error" in out
    assert "不可用" in out["answer"]


def test_ollama_call_falls_back_to_thinking(monkeypatch):
    import json as _json

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return _json.dumps({"thinking": "推理答案"}).encode("utf-8")

    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=None: _Resp())
    out = R._ollama_call("prompt", "问题", [])
    assert out["answer"] == "推理答案"


def test_make_hit_falls_back_to_unknown_payload():
    hit = R._make_hit({"id": "p1", "score": 1.0, "text": "正文"})
    assert hit.payload["source"] == "unknown"
    assert hit.payload["text"] == "正文"
