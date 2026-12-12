"""
AI知识库 RAG检索模块 - 单元测试
针对 rag_retriever.py 的测试用例

注意：
- ollama/RAG 生成相关测试通过 API 层（test_api_server.py）进行
- 本文件只测试纯函数：rrf_fusion、semantic_search、bm25_search、build_context
- sentence_transformers 在 semantic_search() 内部导入，需 patch 其原模块路径
"""
import pytest
import sys
import os
from unittest.mock import Mock, patch, MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import rag_retriever
import numpy as np


class TestRRFFusion:
    """RRF融合函数测试"""

    def test_rrf_fusion_normal(self, sample_hit, sample_bm25_hit):
        """TC-RRF-001：正常RRF融合（向量+BM25混合）"""
        # dense: Mock 对象 (hit.id)
        # sparse: dict (hit["id"])
        dense_hits = [sample_hit]
        sparse_hits = [sample_bm25_hit]

        result = rag_retriever.rrf_fusion(dense_hits, sparse_hits, k=60)

        assert isinstance(result, list)
        assert len(result) == 1
        doc_id, score = result[0]
        assert doc_id == "doc_001"
        expected = 1 / (60 + 0 + 1) + 1 / (60 + 0 + 1)
        assert abs(score - expected) < 0.001

    def test_rrf_fusion_empty_lists(self):
        """TC-RRF-002：空列表融合"""
        result = rag_retriever.rrf_fusion([], [], k=60)
        assert result == []

    def test_rrf_fusion_dense_only(self, sample_hit):
        """TC-RRF-003：仅Dense结果"""
        dense_hits = [sample_hit]
        result = rag_retriever.rrf_fusion(dense_hits, [], k=60)

        assert len(result) == 1
        assert result[0][0] == "doc_001"

    def test_rrf_fusion_sparse_only(self, sample_bm25_hit):
        """TC-RRF-004：仅Sparse结果"""
        sparse_hits = [sample_bm25_hit]
        result = rag_retriever.rrf_fusion([], sparse_hits, k=60)

        assert len(result) == 1
        assert result[0][0] == "doc_001"

    def test_rrf_fusion_different_docs(self, sample_bm25_hit):
        """TC-RRF-005：不同文档融合，验证排序"""
        # dense_hits: Mock 对象（使用 .id）
        hit1 = Mock(id="doc_001", score=0.9)
        hit2 = Mock(id="doc_002", score=0.85)
        # sparse_hits: dict 对象（使用 ["id"]）
        sparse_hit1 = {"id": "doc_001", "score": 5.0, "text": "文本A"}
        sparse_hit2 = {"id": "doc_003", "score": 3.0, "text": "文本B"}

        dense_hits = [hit1, hit2]
        sparse_hits = [sparse_hit1, sparse_hit2]

        result = rag_retriever.rrf_fusion(dense_hits, sparse_hits, k=60)

        # 三个文档都出现
        assert len(result) == 3
        # 验证 doc_001 在首位（同时出现在两个列表，得分最高）
        assert result[0][0] == "doc_001"
        # 验证排序（得分降序）
        scores = [r[1] for r in result]
        assert scores == sorted(scores, reverse=True)

    def test_rrf_fusion_doc_appears_both_lists_scores_highest(self):
        """TC-RRF-006：同一文档同时出现在dense和sparse列表，得分最高"""
        hit1 = Mock(id="doc_001", score=0.9)
        hit2 = Mock(id="doc_002", score=0.85)
        hit3 = Mock(id="doc_003", score=0.8)  # noqa: F841

        # sparse 全用 dict 格式
        sparse_hit1 = {"id": "doc_001", "score": 5.0, "text": "内容A"}
        sparse_hit2 = {"id": "doc_003", "score": 3.0, "text": "内容B"}

        dense_hits = [hit1, hit2]
        sparse_hits = [sparse_hit1, sparse_hit2]

        result = rag_retriever.rrf_fusion(dense_hits, sparse_hits, k=60)

        # doc_001 出现在两个列表，RRF 得分为两份 RRF score 之和，应排第一
        assert result[0][0] == "doc_001"
        # doc_002 仅在 dense，doc_003 在两边都有但 dense 排名更靠前
        scores = [r[1] for r in result]
        assert scores == sorted(scores, reverse=True)


class TestSemanticSearch:
    """语义检索函数测试

    注意：sentence_transformers.SentenceTransformer 在 semantic_search() 函数
    内部导入（from sentence_transformers import SentenceTransformer），
    因此 patch 目标为 "sentence_transformers.SentenceTransformer"。
    QdrantClient 在模块顶部导入（from qdrant_client import QdrantClient），
    patch 目标为 "rag_retriever.QdrantClient"。
    """

    @patch("sentence_transformers.SentenceTransformer")
    @patch("rag_retriever.QdrantClient")
    def test_semantic_search_normal(self, mock_qdrant_cls, mock_st_cls, sample_hit):
        """TC-RET-001：正常语义检索"""
        mock_model = MagicMock()
        mock_model.encode.return_value = np.array([0.1] * 768)
        mock_st_cls.return_value = mock_model

        mock_client = MagicMock()
        mock_client.query_points.return_value = MagicMock(points=[sample_hit])
        mock_qdrant_cls.return_value = mock_client

        result = rag_retriever.semantic_search("测试查询", top_k=5)

        assert len(result) == 1
        assert result[0].id == "doc_001"
        mock_client.query_points.assert_called_once()

    @patch("sentence_transformers.SentenceTransformer")
    @patch("rag_retriever.QdrantClient")
    def test_semantic_search_topk_boundary(self, mock_qdrant_cls, mock_st_cls):
        """TC-RET-005：top_k=0 边界值"""
        mock_model = MagicMock()
        mock_model.encode.return_value = np.array([0.1] * 768)
        mock_st_cls.return_value = mock_model

        mock_client = MagicMock()
        mock_client.query_points.return_value = MagicMock(points=[])
        mock_qdrant_cls.return_value = mock_client

        result = rag_retriever.semantic_search("测试", top_k=0)
        assert isinstance(result, list)

    @patch("sentence_transformers.SentenceTransformer")
    @patch("rag_retriever.QdrantClient")
    def test_semantic_search_special_chars(self, mock_qdrant_cls, mock_st_cls):
        """TC-RET-003：特殊字符查询不崩溃"""
        mock_model = MagicMock()
        mock_model.encode.return_value = np.array([0.1] * 768)
        mock_st_cls.return_value = mock_model

        mock_client = MagicMock()
        mock_client.query_points.return_value = MagicMock(points=[])
        mock_qdrant_cls.return_value = mock_client

        result = rag_retriever.semantic_search("!@#$%^&*()", top_k=5)
        assert isinstance(result, list)

    @patch("rag_retriever.QdrantClient")
    def test_semantic_search_qdrant_unavailable(self, mock_qdrant_cls):
        """TC-RET-006：Qdrant服务不可用"""
        mock_qdrant_cls.side_effect = ConnectionError("Qdrant unavailable")

        with pytest.raises(ConnectionError):
            rag_retriever.semantic_search("测试")

    @patch("sentence_transformers.SentenceTransformer")
    @patch("rag_retriever.QdrantClient")
    def test_semantic_search_collection_not_found(self, mock_qdrant_cls, mock_st_cls):
        """TC-RET-007：Collection不存在"""
        mock_model = MagicMock()
        mock_model.encode.return_value = np.array([0.1] * 768)
        mock_st_cls.return_value = mock_model

        mock_client = MagicMock()
        mock_client.query_points.side_effect = Exception("Collection not found")
        mock_qdrant_cls.return_value = mock_client

        with pytest.raises(Exception) as exc_info:
            rag_retriever.semantic_search("测试")
        assert "Collection" in str(exc_info.value) or "not found" in str(exc_info.value)


class TestBM25Search:
    """BM25检索函数测试（验证 rrf_fusion 对 BM25 格式 dict 的支持）"""

    def test_bm25_fusion_ranking(self):
        """TC-BM25-001：BM25检索结果参与RRF排序"""
        sparse_hits = [
            {"id": "doc_a", "score": 5.0, "text": "人工智能技术"},
            {"id": "doc_b", "score": 3.0, "text": "机器学习"},
            {"id": "doc_c", "score": 1.0, "text": "深度学习"},
        ]
        result = rag_retriever.rrf_fusion([], sparse_hits, k=60)

        assert len(result) == 3
        assert result[0][0] == "doc_a"
        assert result[1][0] == "doc_b"
        assert result[2][0] == "doc_c"
        scores = [r[1] for r in result]
        assert scores == sorted(scores, reverse=True)


class TestBuildContext:
    """上下文组装函数测试"""

    @patch.object(rag_retriever, "semantic_search")
    def test_build_context_normal(self, mock_semantic_search):
        """TC-CTX-001：正常上下文组装（使用不同 mock 实例避免去重）"""
        # 注意：使用 3 个不同的 MagicMock 实例，避免被去重
        hit1 = MagicMock()
        hit1.id = "doc_001"
        hit1.score = 0.95
        hit1.payload = {"source": "文档A", "text": "内容A", "chunk_id": 1, "total_chunks": 3}

        hit2 = MagicMock()
        hit2.id = "doc_002"
        hit2.score = 0.90
        hit2.payload = {"source": "文档B", "text": "内容B", "chunk_id": 1, "total_chunks": 2}

        hit3 = MagicMock()
        hit3.id = "doc_003"
        hit3.score = 0.85
        hit3.payload = {"source": "文档C", "text": "内容C", "chunk_id": 2, "total_chunks": 2}

        mock_semantic_search.return_value = [hit1, hit2, hit3]

        context, sources, metadata = rag_retriever.build_context("测试查询", top_k=3, mode="semantic")

        assert isinstance(context, str)
        assert len(context) > 0
        assert len(sources) == 3
        assert sources[0]["doc_title"] == "文档A"
        assert sources[1]["doc_title"] == "文档B"
        assert sources[2]["doc_title"] == "文档C"

    @patch.object(rag_retriever, "semantic_search")
    def test_build_context_long_text_truncation(self, mock_semantic_search):
        """TC-CTX-002：长文本自动截断到500字符"""
        hit = MagicMock()
        hit.id = "doc_001"
        hit.score = 0.95
        hit.payload = {
            "source": "测试",
            "text": "人工智能" * 200,  # 800字符
            "chunk_id": 1,
            "total_chunks": 1
        }
        mock_semantic_search.return_value = [hit]

        context, sources, metadata = rag_retriever.build_context("测试", top_k=1, mode="semantic")

        # 验证文本被截断到500字符
        assert len(sources[0]["text"]) <= 500
        assert metadata["mode"] == "semantic"

    @patch.object(rag_retriever, "semantic_search")
    def test_build_context_empty_results(self, mock_semantic_search):
        """TC-CTX-003：空检索结果"""
        mock_semantic_search.return_value = []

        context, sources, metadata = rag_retriever.build_context(
            "完全不相关的查询xyz123", top_k=5, mode="semantic"
        )

        assert context == ""
        assert sources == []

    @patch.object(rag_retriever, "semantic_search")
    def test_build_context_metadata_fields(self, mock_semantic_search):
        """TC-CTX-004：验证 metadata 包含必要字段"""
        hit = MagicMock()
        hit.id = "doc_001"
        hit.score = 0.95
        hit.payload = {"source": "测试", "text": "内容", "chunk_id": 1, "total_chunks": 1}
        mock_semantic_search.return_value = [hit]

        context, sources, metadata = rag_retriever.build_context("测试", top_k=3, mode="semantic")

        assert "mode" in metadata
        assert "total_results" in metadata
        assert "query" in metadata
        assert metadata["mode"] == "semantic"


class TestHybridSearch:
    """混合检索函数测试"""

    @patch.object(rag_retriever, "semantic_search")
    @patch.object(rag_retriever, "bm25_search")
    @patch.object(rag_retriever, "QdrantClient")
    def test_hybrid_search_returns_fused_results(
        self, mock_qdrant_cls, mock_bm25, mock_semantic
    ):
        """TC-HYB-001：混合检索返回RRF融合结果"""
        hit = MagicMock()
        hit.id = "doc_001"
        hit.score = 0.95
        hit.payload = {"source": "测试", "text": "内容", "chunk_id": 1, "total_chunks": 1}
        mock_semantic.return_value = [hit]

        mock_bm25.return_value = [
            {"id": "doc_001", "score": 4.5, "text": "测试文本"}
        ]

        mock_client = MagicMock()
        mock_qdrant_cls.return_value = mock_client

        result = rag_retriever.hybrid_search("测试查询", top_k=5, alpha=0.7)

        assert isinstance(result, list)
        doc_ids = [r["id"] for r in result]
        assert "doc_001" in doc_ids

    @patch.object(rag_retriever, "semantic_search")
    @patch.object(rag_retriever, "bm25_search")
    @patch.object(rag_retriever, "QdrantClient")
    def test_hybrid_search_with_zero_alpha(
        self, mock_qdrant_cls, mock_bm25, mock_semantic
    ):
        """TC-HYB-002：alpha=0 时使用仅 BM25 模式"""
        mock_semantic.return_value = []

        bm25_hit = MagicMock()
        bm25_hit.id = "doc_002"
        bm25_hit.score = 3.0
        bm25_hit.payload = {"source": "关键词文档", "text": "关键词内容", "chunk_id": 1, "total_chunks": 1}

        mock_bm25.return_value = [
            {"id": "doc_002", "score": 3.0, "text": "关键词内容"}
        ]

        mock_client = MagicMock()
        mock_client.retrieve.return_value = [MagicMock(
            id="doc_002",
            score=3.0,
            payload={"source": "关键词文档", "text": "关键词内容", "chunk_id": 1, "total_chunks": 1}
        )]
        mock_qdrant_cls.return_value = mock_client

        result = rag_retriever.hybrid_search("测试", top_k=5, alpha=0.0)

        assert isinstance(result, list)
        # BM25 结果应被包含
        doc_ids = [r["id"] for r in result]
        assert "doc_002" in doc_ids
