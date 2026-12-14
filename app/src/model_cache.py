"""
共享模型缓存 - 避免重复加载 embedding 模型
所有需要用到 m3e-base 的地方统一从这里获取实例
"""
import os, logging
import threading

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

# 加载 embedding 模型要读几百 MB 权重、耗时数秒。FastAPI 的同步路由跑在线程池里，
# 两个首次请求并发进来会各自看到 `_model_instance is None`，于是把模型加载两遍：
# 内存翻倍（容器里直接 OOM），后面那个实例还会把前面那个覆盖掉，属于典型的
# "检查-然后-赋值"竞态。加锁 + 双重检查。
_model_lock = threading.Lock()
_client_lock = threading.Lock()


def get_embedding_model():
    """获取或初始化共享的 embedding 模型（单例，线程安全）"""
    global _model_instance
    if _model_instance is not None:
        return _model_instance
    with _model_lock:
        if _model_instance is None:
            logger.info(f"[ModelCache] 加载Embedding模型: {EMBEDDING_MODEL_PATH}")
            from sentence_transformers import SentenceTransformer
            _model_instance = SentenceTransformer(EMBEDDING_MODEL_PATH, device="cpu")
            logger.info("[ModelCache] Embedding模型加载完成")
    return _model_instance


def get_qdrant_client():
    """获取或初始化共享的 Qdrant 客户端（单例，线程安全）"""
    global _client_instance
    if _client_instance is not None:
        return _client_instance
    with _client_lock:
        if _client_instance is None:
            # 必须走全局配置：项目里其它地方（services/document.py、retrieval.py、
            # schemas.py）全部读 QDRANT_URL，只有这里硬编码了 localhost:6333。
            # 部署时把 QDRANT_URL 指向容器/远端实例后，除向量化链路外的功能都正常，
            # 只有写入和清理还打在 localhost —— 结果要么连不上，要么把数据写进
            # 同机上另一个 Qdrant 实例，检索永远查不到刚上传的文档。
            from config import QDRANT_URL
            from qdrant_client import QdrantClient

            _client_instance = QdrantClient(url=QDRANT_URL)
            logger.info(f"[ModelCache] Qdrant客户端初始化完成: {QDRANT_URL}")
    return _client_instance


def preload():
    """预热加载（可选，在服务启动时调用一次）"""
    get_embedding_model()
    get_qdrant_client()
