"""
AI知识库 API接口测试
针对 api_server.py 的测试用例
使用FastAPI TestClient + 正确的 mock patch路径

用 FastAPI TestClient + 正确的 mock patch 路径

注意：api_server.py 中这些依赖通过函数内局部导入，
因此 patch 路径应为它们的实际来源模块：
  - QdrantClient  → patch("qdrant_client.QdrantClient")
  - SentenceTransformer → patch("sentence_transformers.SentenceTransformer")
  - ollama       → patch("ollama")

【运行条件：需要 torch / sentence-transformers】
本文件在 CI 上无法执行（`requirements-ci.txt` 故意不含 torch 系重依赖），
所以 CI 里它会被 skip，不构成任何覆盖。路由层的 CI 覆盖在
`tests/test_routers_smoke.py`；本文件是本地装了全量依赖后的补充验证。

曾经的真实代价：本文件长期不在 CI 测试列表里、报错也无人看见，而它的 qdrant 桩
“多给”了一个真实模型里不存在的字段（`vectors_count`），于是一个必然 500 的
`/api/collection/info` 一直没人发现。桩对象必须比真实对象更严格，不能更宽松。
"""
import pytest

# 无 torch 环境直接 skip，避免收集阶段 ModuleNotFoundError 把整个会话打红
pytest.importorskip("sentence_transformers")

import sys
import os
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))


class MockHit:
    """模拟Qdrant检索命中对象"""
    _counter = 0

    def __init__(self, id="doc_001", score=0.95, payload=None):
        MockHit._counter += 1
        self.id = id
        self.score = score
        self.payload = payload or {
            "source": f"测试文档{MockHit._counter}",
            "text": f"这是测试文档{MockHit._counter}的内容，包含人工智能相关知识。",
            "chunk_id": 1,
            "total_chunks": 5
        }


# ---- 共享 patch 上下文管理器 ----

def _mock_qdrant_client(patch_fn=MagicMock):
    """返回配置好 mock 返回值的 QdrantClient patcher"""
    def patch_it():
        with patch("qdrant_client.QdrantClient") as mock_cls:
            mock_client = MagicMock()
            mock_client.query_points.return_value = MagicMock(
                points=[MockHit(), MockHit(), MockHit()]
            )
            mock_client.retrieve.return_value = [MagicMock(
                id="doc_001",
                score=0.95,
                payload={
                    "source": "测试文档",
                    "text": "这是测试文档的内容，包含人工智能相关知识。",
                    "chunk_id": 1,
                    "total_chunks": 5
                }
            )]
            mock_client.get_collection.return_value = MagicMock(
                points_count=100,
                status="green",
                indexed_vectors_count=100
            )
            mock_cls.return_value = mock_client
            yield mock_client
    return patch_it


@pytest.fixture
def mock_qdrant_success():
    """Mock Qdrant成功响应"""
    import rag_retriever as rr_module

    mock_client = MagicMock()
    mock_client.query_points.return_value = MagicMock(points=[MockHit()] * 3)
    mock_client.scroll.return_value = ([], None)  # BM25索引加载需要
    mock_client.get_collection.return_value = MagicMock(
        points_count=100, status="green", indexed_vectors_count=100
    )

    # patch qdrant_client.QdrantClient（用于 api_server/routers 中局部导入的 QdrantClient）
    with patch("qdrant_client.QdrantClient") as mock_cls:
        mock_cls.return_value = mock_client
        rr_module.QdrantClient = mock_cls.return_value
        yield mock_client


@pytest.fixture
def mock_embedding_model():
    """Mock SentenceTransformer（encode返回numpy数组）"""
    with patch("sentence_transformers.SentenceTransformer") as mock_cls:
        mock_model = MagicMock()
        # encode().tolist() 链式调用需要正确配置
        mock_model.encode.return_value = MagicMock(tolist=lambda: [0.1] * 768)
        mock_cls.return_value = mock_model
        yield mock_model


@pytest.fixture
def mock_ollama():
    """Mock Ollama LLM（patch api_server._ollama_generate，因为ollama在函数内局部导入）"""
    with patch("api_server._ollama_generate") as mock:
        mock.return_value = {"response": "这是Ollama生成的回答。"}
        yield mock


@pytest.fixture
def client(mock_qdrant_success, mock_embedding_model):
    """创建测试客户端"""
    from fastapi.testclient import TestClient
    import api_server
    import rag_retriever

    # 设置 embedding_model（yield 前 setup）
    api_server.embedding_model = mock_embedding_model

    # Patch rag_retriever.QdrantClient（import 绑定问题）
    with patch.object(rag_retriever, "QdrantClient", return_value=mock_qdrant_success):
        with TestClient(api_server.app) as test_client:
            yield test_client


class TestSearchAPI:
    """语义检索API测试 /api/search"""

    def test_search_normal(self, client, mock_qdrant_success):
        """TC-API-001：正常语义检索"""
        response = client.post(
            "/api/search",
            json={"query": "人工智能", "top_k": 5, "use_rag": False}
        )

        assert response.status_code == 200
        data = response.json()
        assert "sources" in data
        assert "query" in data
        assert data["query"] == "人工智能"
        assert data["mode"] == "hybrid"  # 默认mode="hybrid"，use_rag=False时返回"hybrid"
        assert len(data["sources"]) >= 1  # 至少返回1个结果

    def test_search_with_rag(self, client, mock_qdrant_success, mock_ollama):
        """TC-API-002：RAG增强检索"""
        response = client.post(
            "/api/search",
            json={"query": "机器学习原理", "top_k": 3, "use_rag": True}
        )

        assert response.status_code == 200
        data = response.json()
        assert data["mode"] == "hybrid+rag"
        assert data["answer"] is not None
        assert len(data["answer"]) > 0

    def test_search_missing_query(self, client):
        """TC-API-003：缺失必需参数query"""
        response = client.post(
            "/api/search",
            json={}
        )

        assert response.status_code == 422  # Validation Error

    def test_search_default_topk(self, client, mock_qdrant_success):
        """TC-API-004：默认top_k参数"""
        response = client.post(
            "/api/search",
            json={"query": "测试"}
        )

        assert response.status_code == 200
        data = response.json()
        assert len(data["sources"]) <= 5  # 默认top_k=5

    def test_search_invalid_topk_type(self, client):
        """TC-API-005：top_k类型错误"""
        response = client.post(
            "/api/search",
            json={"query": "测试", "top_k": "abc"}
        )

        assert response.status_code == 422

    def test_search_empty_query_string(self, client, mock_qdrant_success):
        """TC-API-006：空query字符串"""
        response = client.post(
            "/api/search",
            json={"query": ""}
        )

        # 允许空查询返回空结果
        assert response.status_code == 200

    def test_search_response_structure(self, client, mock_qdrant_success):
        """验证响应数据结构"""
        response = client.post(
            "/api/search",
            json={"query": "测试", "top_k": 3}
        )

        assert response.status_code == 200
        data = response.json()

        assert "sources" in data
        for source in data["sources"]:
            assert "doc_title" in source
            assert "chunk_id" in source
            assert "vector_score" in source  # SourceDocument 使用 vector_score 字段
            assert "text" in source


class TestHealthAPI:
    """健康检查API测试 /api/health"""

    def test_health_check_success(self, client, mock_qdrant_success):
        """TC-API-HEALTH-001：健康检查成功"""
        response = client.get("/api/health")

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"
        assert "qdrant" in data

    def test_health_check_qdrant_down(self, mock_embedding_model):
        """TC-API-HEALTH-002：Qdrant不可用"""
        from fastapi.testclient import TestClient
        import api_server

        api_server.embedding_model = mock_embedding_model()

        with patch("qdrant_client.QdrantClient") as mock_cls:
            mock_cls.side_effect = ConnectionError("Qdrant unavailable")

            with TestClient(api_server.app) as test_client:
                response = test_client.get("/api/health")

        assert response.status_code == 503


class TestCollectionInfoAPI:
    """Collection信息API测试 /api/collection/info"""

    def test_collection_info_success(self, client, mock_qdrant_success):
        """TC-API-INFO-001：获取Collection信息"""
        import services.retrieval as rr_module
        # get_collection_info 在函数内局部导入 QdrantClient，
        # 需要 patch services.retrieval.QdrantClient
        original_qdrant = rr_module.QdrantClient
        rr_module.QdrantClient = lambda *a, **kw: mock_qdrant_success
        try:
            response = client.get("/api/collection/info")
            assert response.status_code == 200
            data = response.json()
            assert "name" in data
            assert "points_count" in data
            assert "status" in data
        finally:
            rr_module.QdrantClient = original_qdrant


class TestAPIErrorHandling:
    """API错误处理测试"""

    def test_qdrant_connection_error(self, mock_embedding_model):
        """Qdrant连接失败时返回500错误"""
        from fastapi.testclient import TestClient
        import api_server

        api_server.embedding_model = mock_embedding_model()

        # semantic_search 内部直接 import QdrantClient，必须 patch qdrant_client 模块
        with patch("qdrant_client.QdrantClient") as mock_cls:
            mock_cls.side_effect = ConnectionError("Connection refused")
            with TestClient(api_server.app) as test_client:
                response = test_client.post(
                    "/api/search",
                    json={"query": "测试"}
                )
            assert response.status_code == 500
            assert "detail" in response.json()

    def test_embedding_model_error(self, mock_qdrant_success):
        """Embedding模型加载失败时返回500错误"""
        from fastapi.testclient import TestClient
        import api_server

        with patch("sentence_transformers.SentenceTransformer") as mock_cls:
            mock_cls.side_effect = Exception("Model loading failed")

            # Reset and跳过 load_models（TESTING=1），手动触发失败场景
            api_server.embedding_model = None

            with TestClient(api_server.app) as test_client:
                # patch get_embedding_model 本身（load_models 已跳过）
                with patch("schemas.get_embedding_model") as mock_get:
                    mock_get.side_effect = Exception("Model loading failed")
                    response = test_client.post(
                        "/api/search",
                        json={"query": "测试"}
                    )

        assert response.status_code == 500


class TestAPIPerformance:
    """API性能测试（可选）"""

    def test_search_response_time(self, client, mock_qdrant_success):
        """TC-PERF-001：检索响应时间"""
        import time

        start = time.time()
        response = client.post(
            "/api/search",
            json={"query": "人工智能", "top_k": 5}
        )
        elapsed = time.time() - start

        assert response.status_code == 200
        assert elapsed < 5.0  # 响应时间应小于5秒

    def test_concurrent_requests(self, mock_qdrant_success, mock_embedding_model):
        """TC-PERF-002：并发检索请求"""
        from fastapi.testclient import TestClient
        import api_server
        import rag_retriever
        import middleware
        import concurrent.futures

        # 重置限流器状态（测试隔离）
        middleware.rate_limiter._store.clear()

        api_server.embedding_model = mock_embedding_model

        with patch.object(rag_retriever, "QdrantClient", return_value=mock_qdrant_success):
            with TestClient(api_server.app, raise_server_exceptions=False) as test_client:
                def make_request():
                    return test_client.post(
                        "/api/search",
                        json={"query": "测试", "top_k": 5}
                    )

                with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
                    futures = [executor.submit(make_request) for _ in range(5)]
                    results = [f.result() for f in concurrent.futures.as_completed(futures)]

        # 所有请求都应成功
        assert all(r.status_code == 200 for r in results)
