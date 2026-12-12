"""
config.py — 集中配置。

所有配置均可通过环境变量覆盖，不包含任何开发者本机绝对路径。
跨平台默认值由 paths.py 推导，见 app/README.md 的环境变量表。
"""
from __future__ import annotations

import os
from pathlib import Path

import paths

__VERSION__ = "0.6.0-crossos"

# ============ 路径 ============
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DOCUMENTS_DIR = Path(os.environ.get("AIKB_DOCUMENTS_DIR") or paths.documents_dir())
UPLOAD_DIR = Path(os.environ.get("AIKB_UPLOAD_DIR") or paths.uploads_dir())
TTS_OUTPUT_DIR = Path(os.environ.get("AIKB_TTS_DIR") or paths.tts_dir())
GENERATED_FILES_DIR = Path(os.environ.get("AIKB_GENERATED_DIR") or paths.generated_dir())
RUNTIME_DIR = Path(os.environ.get("AIKB_RUNTIME_DIR") or paths.runtime_dir())
LOG_DIR = Path(os.environ.get("AIKB_LOG_DIR") or paths.logs_dir())
DATA_DIR = Path(os.environ.get("AIKB_DATA_DIR") or paths.data_dir())

paths.ensure_dirs()

# ============ 向量数据库 ============
QDRANT_URL = os.environ.get("QDRANT_URL", "http://localhost:6333").rstrip("/")  # env-scan-allow: 可被 QDRANT_URL 覆盖的默认值
COLLECTION_NAME = os.environ.get("COLLECTION_NAME", "ai_knowledge_base")

# ============ 模型 ============
# 默认走 HuggingFace 模型 ID，由 sentence-transformers 自行解析缓存；
# 若内网需离线加载，将 AIKB_EMBEDDING_MODEL 指向本地目录即可。
EMBEDDING_MODEL = os.environ.get("AIKB_EMBEDDING_MODEL", "moka-ai/m3e-base")
LLM_MODEL = os.environ.get("AIKB_LLM_MODEL", "qwen2.5:1.5b")
MODEL_CACHE_DIR = os.environ.get("AIKB_MODEL_CACHE") or str(paths.models_dir())

# ============ 检索参数 ============
TOP_K = int(os.environ.get("AIKB_TOP_K", "5"))
DEFAULT_TOP_K = TOP_K
BM25_TOP_K = int(os.environ.get("AIKB_BM25_TOP_K", "20"))
RRF_K = int(os.environ.get("AIKB_RRF_K", "60"))
RRF_ALPHA = float(os.environ.get("AIKB_RRF_ALPHA", "0.7"))

# ============ 向量化参数 ============
CHUNK_SIZE = int(os.environ.get("AIKB_CHUNK_SIZE", "500"))
CHUNK_OVERLAP = int(os.environ.get("AIKB_CHUNK_OVERLAP", "50"))

# ============ TTS 参数 ============
CHARS_PER_SECOND = float(os.environ.get("AIKB_CHARS_PER_SECOND", "5.0"))

# ============ API 服务 ============
API_PORT = int(os.environ.get("API_PORT", "8081"))
API_HOST = os.environ.get("API_HOST", "0.0.0.0")  # noqa: S104
OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")  # env-scan-allow: 默认值即本机 Ollama，可被环境变量覆盖

# 进程内自调用基址（企业微信回调等场景需要回调自身 API）。
# 以前这里在 6 处写死 localhost:8081，容器部署时必然打错地址。
API_SELF_BASE = os.environ.get(
    "AIKB_SELF_BASE", f"http://127.0.0.1:{API_PORT}"
).rstrip("/")

# ============ 平台信息 ============
PLATFORM = "windows" if paths.IS_WINDOWS else "macos" if paths.IS_MACOS else "linux"
