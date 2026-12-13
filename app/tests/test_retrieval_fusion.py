# -*- coding: utf-8 -*-
"""混合检索融合自测。

核心断言只有一句：**关键词召回的那一半必须真的进入结果**。
RRF 写错的典型症状是不报错、接口 200，但混合检索等价于纯向量检索，
关键词命中的文档全部消失——用户只会觉得"搜不到"。
"""
import services.retrieval as R


class _Hit:
    def __init__(self, point_id, score=0.8, payload=None):
        self.id = point_id
        self.score = score
        self.payload = payload or {"source": "矢量文档.pdf", "text": "向量正文"}


# ---------- RRF ----------

def test_rrf_fusion_dense_only_preserves_order():
    fused = R.rrf_fusion([_Hit("p1"), _Hit("p2"), _Hit("p3")], [], k=60)
    assert [h.id for h in fused] == ["p1", "p2", "p3"]


def test_rrf_fusion_merges_doc_hit_by_both_channels():
    k = 60
    fused = R.rrf_fusion([_Hit("p1"), _Hit("p2")], [{"id": "p2", "score": 5.0}], k=k)
    ids = [getattr(h, "id", None) if not isinstance(h, dict) else h["id"] for h in fused]
    assert ids == ["p2", "p1"]  # 两路都命中的必须排到前面
    assert len(fused) == 2  # 同一个文档不能出现两次


def test_rrf_fusion_keeps_keyword_only_documents():
    fused = R.rrf_fusion([_Hit("p1")], [{"id": "p9", "score": 3.0, "text": "关键词命中"}], k=60)
    ids = [getattr(h, "id", None) if not isinstance(h, dict) else h["id"] for h in fused]
    assert "p9" in ids, "BM25 独有的结果被整条丢掉了：混合检索退化成纯向量检索"


def test_rrf_fusion_empty_lists():
    assert R.rrf_fusion([], [], k=60) == []


def test_rrf_fusion_matches_ids_of_different_types():
    """Qdrant 的 id 可能是整数，BM25 侧是字符串；类型不一致就永远合并不上。"""
    fused = R.rrf_fusion([_Hit(7)], [{"id": "7", "score": 1.0}], k=60)
    assert len(fused) == 1


# ---------- BM25 ----------

def _fake_cache(texts, ids=None, payloads=None):
    from rank_bm25 import BM25Okapi

    tokenized = [R._tokenize(t) for t in texts]
    return {
        "index": BM25Okapi(tokenized) if tokenized else None,
        "docs": texts,
        "tokenized": tokenized,
        "ids": ids or [f"pt{i}" for i in range(len(texts))],
        "payloads": payloads or [{"source": f"doc{i}.pdf", "text": t} for i, t in enumerate(texts)],
        "init_done": __import__("threading").Event(),
    }


def test_bm25_search_returns_point_id_and_payload(monkeypatch):
    texts = ["向量数据库在知识库中的检索原理", "完全无关的一句话"]
    cache = _fake_cache(texts)
    monkeypatch.setattr(R, "_init_bm25", lambda principal=None: cache, raising=False)

    hits = R.bm25_search("知识库检索", top_k=2)

    assert hits
    # id 必须是 Qdrant 的真实 point id，不是数组下标字符串——否则融合阶段
    # 永远对不上向量结果，关键词那一路等于白算。
    assert {h["id"] for h in hits} <= set(cache["ids"])
    for hit in hits:
        index = cache["ids"].index(hit["id"])
        assert hit["payload"] is cache["payloads"][index]
        assert hit["payload"]["source"] == f"doc{index}.pdf"


def test_bm25_search_with_empty_index_returns_empty(monkeypatch):
    cache = _fake_cache([])
    cache["index"] = None
    monkeypatch.setattr(R, "_init_bm25", lambda principal=None: cache, raising=False)
    assert R.bm25_search("任意") == []


def test_hybrid_search_contains_both_channels(monkeypatch):
    monkeypatch.setattr(R, "semantic_search", lambda q, top_k=5: [_Hit("p1")], raising=False)
    monkeypatch.setattr(
        R, "bm25_search",
        lambda q, top_k=50, principal=None: [
            {"id": "kw1", "score": 4.0, "text": "关键词命中", "payload": {"source": "kw.pdf", "text": "关键词命中"}}
        ],
        raising=False,
    )

    fused = R.hybrid_search("查询")
    ids = [getattr(h, "id", None) if not isinstance(h, dict) else h["id"] for h in fused]
    assert "p1" in ids and "kw1" in ids


# ---------- 上下文组装 ----------

def test_build_context_bm25_mode_keeps_real_source_title(monkeypatch):
    monkeypatch.setattr(
        R, "bm25_search",
        lambda q, top_k=5, principal=None: _bm25_hits(),
        raising=False,
    )
    info = R.build_context("查询", mode="bm25")
    assert "报表.pdf" in info["context"]
    assert "未知" not in info["context"]


def _bm25_hits():
    return [
        {
            "id": "kw1",
            "score": 4.0,
            "text": "季度经营分析正文",
            "payload": {"source": "报表.pdf", "text": "季度经营分析正文", "chunk_id": 3},
        }
    ]


def test_build_context_semantic_mode_uses_vector_hits(monkeypatch):
    monkeypatch.setattr(R, "semantic_search", lambda q, top_k=5: [_Hit("p1")], raising=False)
    info = R.build_context("查询", mode="semantic")
    assert "矢量文档.pdf" in info["context"]
    assert info["mode"] == "semantic"
    assert info["result_count"] == 1
