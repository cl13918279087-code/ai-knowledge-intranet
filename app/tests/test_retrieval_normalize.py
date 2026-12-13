"""检索结果归一的回归测试。

这组测试盯的是一类已被真实触发的缺陷：`results` 列表在 BM25 路径下装 dict、
在向量路径下装 Qdrant 的 `ScoredPoint`，下游用 `hasattr(item, "payload")` 猜类型。
猜错的后果分别是 500（`dict` 没有 `.payload`）和静默清空上下文
（`getattr(dict, "text", "")` 恒为空串）。
"""
from __future__ import annotations

import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

from hit_normalizer import normalize_hits  # noqa: E402


class FakeScoredPoint:
    """模仿 qdrant_client 的 ScoredPoint：属性访问，不是下标访问。"""

    def __init__(self, id, score, payload):
        self.id = id
        self.score = score
        self.payload = payload


def test_dict_hits_pass_through():
    hits = normalize_hits([{"id": "a", "score": 0.5, "payload": {"text": "你好"}}])
    assert hits == [{"id": "a", "score": 0.5, "payload": {"text": "你好"}, "vector_score": 0.0}]


def test_object_hits_are_converted():
    hits = normalize_hits([FakeScoredPoint("b", 0.75, {"text": "向量命中"})])
    assert hits[0]["id"] == "b"
    assert hits[0]["score"] == 0.75
    assert hits[0]["payload"]["text"] == "向量命中"


def test_mixed_list_is_the_实际场景():
    """真实故障就发生在混合列表上：两种类型必须产出同一种结构。"""
    hits = normalize_hits([
        {"id": "d1", "score": 0.2, "payload": {"text": "bm25 命中"}},
        FakeScoredPoint("v1", 0.9, {"text": "向量命中"}),
    ])
    assert [h["id"] for h in hits] == ["d1", "v1"]
    assert all(isinstance(h["payload"], dict) for h in hits)
    assert [h["payload"]["text"] for h in hits] == ["bm25 命中", "向量命中"]


def test_missing_payload_becomes_empty_dict():
    """payload 为 None 时不能把 None 传下去，否则下游 .get 会炸。"""
    hits = normalize_hits([FakeScoredPoint("x", 0.1, None), {"id": "y"}])
    assert hits[0]["payload"] == {}
    assert hits[1]["payload"] == {}


def test_scores_are_coerced_to_float():
    hits = normalize_hits([{"id": "z", "score": "0.42", "payload": {}, "vector_score": None}])
    assert hits[0]["score"] == 0.42
    assert hits[0]["vector_score"] == 0.0


def test_empty_and_none_input():
    assert normalize_hits([]) == []
    assert normalize_hits(None) == []


def test_vector_score_preferred_for_display():
    """展示用的分数优先取 vector_score，缺失时回落到 score。"""
    hits = normalize_hits([{"id": "s", "score": 0.3, "vector_score": 0.88, "payload": {}}])
    assert (hits[0]["vector_score"] or hits[0]["score"]) == 0.88


def test_trace_endpoint_builds_schema_兼容的响应(monkeypatch):
    """/api/trace 的真实缺陷回归。

    原实现用 doc_id/excerpt/mode 去构造 SourceTrace，而 schema 里根本没有这三个
    字段——只要走到溯源逻辑就必然抛 TypeError 变成 500。类型检查扩到路由层后
    才暴露，说明这个分支此前没有任何运行覆盖。
    """
    import asyncio

    import routers.search as search_router
    from schemas import TraceRequest

    monkeypatch.setattr(
        search_router,
        "semantic_search",
        lambda q, k: [FakeScoredPoint("v1", 0.9, {
            "text": "部署流程分三步执行",
            "source": "运维手册.pdf",
            "chunk_id": 3,
        })],
    )

    resp = asyncio.run(search_router.trace_source(TraceRequest(query="部署", mode="semantic")))

    assert resp.total_traces == 1
    assert resp.traces[0].id == "v1"
    assert resp.traces[0].doc_title == "运维手册.pdf"
    assert resp.traces[0].chunk_id == 3
    assert resp.traces[0].text_excerpt.startswith("部署流程")
    assert resp.traces[0].score == 0.9
