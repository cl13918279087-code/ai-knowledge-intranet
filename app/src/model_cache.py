"""
共享模型缓存 - 避免重复加载 embedding 模型
所有需要用到 m3e-base 的地方统一从这里获取实例
"""
import os, logging

# ⚠️ 必须在 import sentence_transformers 之前设置（module-level）
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TOKENIZERS_PARALLELISM"] = "false"
from typing import Optional

logger = logging.getLogger(__name__)

EMBEDDING_MODEL_PATH = os.environ.get(
    "EMBEDDING_MODEL",
    "moka-ai/m3e-base"
)

_model_instance: Optional[object] = None
_client_instance: Optional[object] = None


def get_embedding_model():
    """获取或初始化共享的 embedding 模型（单例）"""
    global _model_instance
    if _model_instance is None:
        logger.info(f"[ModelCache] 加载Embedding模型: {EMBEDDING_MODEL_PATH}")
        from sentence_transformers import SentenceTransformer
        _model_instance = SentenceTransformer(EMBEDDING_MODEL_PATH, device="cpu")
        logger.info("[ModelCache] Embedding模型加载完成")
    return _model_instance


def get_qdrant_client():
    """获取或初始化共享的 Qdrant 客户端（单例）"""
    global _client_instance
    if _client_instance is None:
        from qdrant_client import QdrantClient
        _client_instance = QdrantClient(host="localhost", port=6333)
        logger.info("[ModelCache] Qdrant客户端初始化完成")
    return _client_instance


def preload():
    """预热加载（可选，在服务启动时调用一次）"""
    get_embedding_model()
    get_qdrant_client()
