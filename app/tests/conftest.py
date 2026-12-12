"""
AI知识库 RAG模块 - Pytest配置
提供测试夹具和共享测试资源
"""
import pytest
import sys
import os
from unittest.mock import MagicMock

# 添加项目src路径
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

# 测试配置
TEST_QDRANT_URL = "http://localhost:6333"
TEST_COLLECTION_NAME = "ai_knowledge_base"
TEST_EMBEDDING_MODEL = "moka-ai/m3e-base"
TEST_LLM_MODEL = "qwen2.5:7b"


@pytest.fixture(scope="session")
def qdrant_url():
    """Qdrant服务URL"""
    return TEST_QDRANT_URL


@pytest.fixture(scope="session")
def collection_name():
    """Collection名称"""
    return TEST_COLLECTION_NAME


@pytest.fixture(scope="session")
def embedding_model_path():
    """Embedding模型路径"""
    return TEST_EMBEDDING_MODEL


@pytest.fixture(scope="session")
def llm_model():
    """LLM模型名称"""
    return TEST_LLM_MODEL


@pytest.fixture(scope="session")
def sample_query():
    """测试查询语句"""
    return "人工智能的应用"


@pytest.fixture(scope="session")
def sample_hit():
    """模拟检索命中对象（用于向量检索结果）"""
    hit = MagicMock()
    hit.id = "doc_001"
    hit.score = 0.95
    hit.payload = {
        "source": "测试文档",
        "text": "这是测试文档的内容，包含人工智能相关知识。",
        "chunk_id": 1,
        "total_chunks": 5
    }
    return hit


@pytest.fixture(scope="session")
def sample_bm25_hit():
    """模拟BM25检索命中对象（字典格式）"""
    return {
        "id": "doc_001",
        "score": 0.85,
        "text": "这是测试文档的内容，包含人工智能相关知识。"
    }
