"""
schemas.py — 共享数据模型（所有路由共用）
"""
from pydantic import BaseModel, Field, model_validator
from typing import Optional, List, Dict
from datetime import datetime


# ============ 检索 / 问答 ============
class SearchRequest(BaseModel):
    query: str = Field(..., description="查询文本")
    top_k: Optional[int] = Field(5, description="返回结果数量", ge=1, le=50)
    mode: Optional[str] = Field("hybrid", description="检索模式: semantic|bm25|hybrid")
    use_rag: Optional[bool] = Field(False, description="是否使用RAG增强生成")
    alpha: Optional[float] = Field(0.7, description="混合检索中向量权重 (0-1)")

class SourceDocument(BaseModel):
    id: str = Field(..., description="文档ID")
    doc_title: str = Field(..., description="文档标题")
    chunk_id: int = Field(..., description="Chunk编号")
    total_chunks: int = Field(1, description="总Chunk数")
    page_num: Optional[int] = Field(None, description="页码")
    doc_path: Optional[str] = Field(None, description="文档路径")
    vector_score: float = Field(..., description="向量相似度")
    rrf_score: Optional[float] = Field(None, description="RRF融合分数")
    text: str = Field(..., description="文档内容摘要")
    text_full: Optional[str] = Field(None, description="文档完整内容")
    download_url: Optional[str] = Field(None, description="文档下载链接")

class SearchResponse(BaseModel):
    answer: Optional[str] = Field(None, description="RAG生成的回答")
    sources: List[SourceDocument] = Field(..., description="来源文档列表")
    query: str = Field(..., description="查询文本")
    mode: str = Field(..., description="使用的检索模式")
    metadata: dict = Field(..., description="检索元数据")
    timestamp: str = Field(default_factory=lambda: datetime.now().isoformat())

class QARequest(BaseModel):
    query: str = Field(..., description="问题文本")
    top_k: Optional[int] = Field(5, description="上下文数量", ge=1, le=20)
    mode: Optional[str] = Field("hybrid", description="检索模式")
    stream: Optional[bool] = Field(False, description="是否流式输出")

class TraceRequest(BaseModel):
    query: str = Field(..., description="查询文本")
    top_k: Optional[int] = Field(5, description="返回溯源数量", ge=1, le=20)
    mode: Optional[str] = Field("hybrid", description="检索模式: semantic|bm25|hybrid")

class SourceTrace(BaseModel):
    id: str
    doc_title: str
    chunk_id: int
    page_num: Optional[int] = None
    doc_path: Optional[str] = None
    position: dict = Field(default_factory=dict)
    text_excerpt: str
    score: float

class SourceTraceResponse(BaseModel):
    query: str
    traces: List[SourceTrace]
    total_traces: int


# ============ 摘要 ============
class SummarizeRequest(BaseModel):
    doc_id: Optional[str] = Field(None, description="文档ID（从Qdrant），与text二选一")
    text: Optional[str] = Field(None, description="直接输入文本，与doc_id二选一")
    level: Optional[str] = Field("short", description="摘要级别: one_sentence|short|long")
    include_source: Optional[bool] = Field(True, description="是否包含来源信息")

class SummarySource(BaseModel):
    doc_title: Optional[str] = None
    chunk_id: Optional[int] = None

class SummarizeResponse(BaseModel):
    summary: str
    level: str
    output: dict = Field(default_factory=dict)
    sources: List[SummarySource] = Field(default_factory=list)
    metadata: dict


# ============ 合成 ============
class SynthesizeRequest(BaseModel):
    query: str = Field(..., description="查询主题")
    top_k: Optional[int] = Field(5, description="检索文档数量", ge=3, le=20)
    mode: Optional[str] = Field("hybrid", description="检索模式")
    output_format: Optional[str] = Field("markdown", description="输出格式: markdown|text|json")
    include_sources: Optional[bool] = Field(True, description="是否列出参考文档")

class SynthesizeSource(BaseModel):
    doc_title: str
    chunk_id: int
    relevance_score: float
    text_excerpt: str

class SynthesizeResponse(BaseModel):
    content: str
    format: str
    output: dict = Field(default_factory=dict)
    sources: List[SynthesizeSource] = Field(default_factory=list)
    total_docs_used: int
    metadata: dict


# ============ 会话 ============
class ChatMessage(BaseModel):
    role: str
    content: str
    timestamp: Optional[str] = ""

class ChatSource(BaseModel):
    doc_title: str
    chunk_id: int
    relevance_score: float
    text_excerpt: str

class ChatRequest(BaseModel):
    query: str = Field(..., description="用户问题")
    session_id: Optional[str] = Field(None, description="会话ID")
    chat_mode: Optional[str] = Field("pure_chat", description="对话模式: pure_chat|knowledge_only|with_history")
    mode: Optional[str] = Field("hybrid", description="检索模式: semantic|bm25|hybrid")
    top_k: Optional[int] = Field(5, description="检索数量", ge=1, le=20)
    top_k_history: Optional[int] = Field(5, description="历史消息对数", ge=0, le=20)
    stream: Optional[bool] = Field(False, description="是否流式")
    format: Optional[str] = Field("markdown", description="输出格式")

class ChatResponse(BaseModel):
    answer: str
    format: str
    output: dict
    session_id: str
    sources: List[ChatSource] = Field(default_factory=list)
    history_used: List[ChatMessage] = Field(default_factory=list)
    metadata: dict


# ============ 文档管理 ============
class DocListItem(BaseModel):
    doc_id: str
    doc_title: str
    file_size: int
    upload_time: str
    chunk_count: int
    page_count: int = 0

class DocListResponse(BaseModel):
    total: int
    docs: List[DocListItem]

class DocumentUpdateRequest(BaseModel):
    filename: str = Field(..., description="要更新的文档文件名")
    action: str = Field(..., description="操作类型: reindex|soft_delete|restore")
    doc_ids: Optional[List[str]] = Field(None, description="指定要更新的doc_id列表")

class DocumentUpdateResponse(BaseModel):
    success: bool
    message: str


# ── 批量上传 ────────────────────────────────────────────────────────────────

class FileStatus(BaseModel):
    filename: str
    file_size: int = 0
    upload_status: str = "pending"      # pending | uploading | processing | success | failed | skipped
    vectorize_status: str = "pending"   # pending | processing | success | failed
    error_message: str = ""
    doc_id: str = ""


class UploadJob(BaseModel):
    job_id: str
    total_files: int
    status: str = "pending"             # pending | processing | completed | partial_fail | cancelled
    files: List[FileStatus] = Field(default_factory=list)
    created_at: float
    updated_at: float


class BatchUploadResponse(BaseModel):
    job_id: str
    total_files: int
    status: str
    created_at: float


class JobListResponse(BaseModel):
    jobs: List[UploadJob]


class JobDetailResponse(BaseModel):
    job_id: str
    total_files: int
    status: str
    files: List[FileStatus]
    created_at: float
    updated_at: float


# ============ 内容生成 ============
class PPTGenerateRequest(BaseModel):
    topic: str = Field(..., description="PPT 主题")
    query: str = Field(default="", description="知识库检索关键词")
    top_k: int = Field(default=5, description="检索文档数")
    llm_text: str = Field(default="", description="LLM 已生成的内容")
    output_dir: str = Field(default="/tmp", description="输出目录")
    theme: str = Field(default="classic", description="配色主题: classic|executive|fresh|warm|purple")

class InfographicGenerateRequest(BaseModel):
    topic: str = Field(..., description="信息图主题")
    query: str = Field(default="", description="知识库检索关键词")
    layout: str = Field(default="article", description="布局: article|timeline|comparison|stats")
    style: str = Field(default="modern", description="风格: modern|gradient|elegant|fresh")
    top_k: int = Field(default=5, description="检索文档数")
    llm_text: str = Field(default="", description="LLM 已生成的内容")

class TTSGenerateRequest(BaseModel):
    text: str = Field(default="", description="要转语音的文本（与 script 二选一）")
    script: List[Dict] = Field(default_factory=list, description="双人对话脚本")
    mode: str = Field(default="single", description="single=单人播报, dialogue=双人播客")
    content_type: Optional[str] = Field(None, description="content_type alias for mode: dialogue|single")
    voice: str = Field(default="zh-CN-XiaoxiaoNeural", description="TTS 音色")
    use_knowledge: bool = Field(default=True, description="是否先检索知识库再生成播客")
    query: str = Field(default="", description="知识库检索关键词")
    top_k: int = Field(default=5, description="检索文档数")
    with_subtitle: bool = Field(default=True, description="是否生成 SRT 字幕文件")

    @model_validator(mode='before')
    @classmethod
    def map_content_type(cls, values):
        # content_type from frontend takes priority over mode
        if values.get('content_type'):
            ct = values['content_type']
            values['mode'] = 'dialogue' if ct in ('dialogue', 'podcast', 'debate') else 'single'
        return values

# ============ 统一格式化输出 ============
class OutputFormatter:
    """统一格式化输出工具"""

    @staticmethod
    def format_output(text: str, format_type: str = "markdown", metadata: dict = None) -> dict:
        """
        将文本格式化为多种输出格式

        Args:
            text: 原始文本
            format_type: 目标格式（markdown/html/text/json）
            metadata: 额外元数据

        Returns:
            包含多种格式的字典
        """
        import re

        if metadata is None:
            metadata = {}

        result = {
            "markdown": text,
            "text": text,
            "html": "",
            "metadata": metadata
        }

        # HTML 转换（简单的 Markdown → HTML）
        html = text
        html = re.sub(r'^### (.+)$', r'<h3>\1</h3>', html, flags=re.MULTILINE)
        html = re.sub(r'^## (.+)$', r'<h2>\1</h2>', html, flags=re.MULTILINE)
        html = re.sub(r'^# (.+)$', r'<h1>\1</h1>', html, flags=re.MULTILINE)
        html = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', html)
        html = re.sub(r'\*(.+?)\*', r'<em>\1</em>', html)
        html = re.sub(r'`(.+?)`', r'<code>\1</code>', html)
        html = re.sub(r'\n', '<br>', html)
        result["html"] = html

        return result


# ============ 会话历史管理 ============
_sessions: dict = {}

def _get_or_create_session(session_id: str) -> dict:
    global _sessions
    if session_id not in _sessions:
        _sessions[session_id] = {"messages": [], "created_at": str(datetime.now())}
    return _sessions[session_id]

def _append_message(session_id: str, role: str, content: str):
    session = _get_or_create_session(session_id)
    from datetime import datetime as _dt
    session["messages"].append({
        "role": role,
        "content": content,
        "timestamp": _dt.now().isoformat()
    })
    # 最多保留 50 条
    if len(session["messages"]) > 50:
        session["messages"] = session["messages"][-50:]


# ============ 从 api_server 转发（避免循环依赖时的兼容导入）============
# 这些函数定义在 api_server.py，routers 通过 schemas.py 间接引用
def __getattr__(name):
    if name in (
        "get_qdrant_client", "get_embedding_model",
        "embedding_model", "semantic_search", "bm25_search",
        "hybrid_search_api", "build_sources", "rag_generate_response",
        "ollama_generate", "ollama_generate_stream",
        "_get_or_create_session", "_append_message",
        "sanitize_prompt_input",
    ):
        import api_server
        return getattr(api_server, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# ============ 核心工具函数（直接定义，避免循环导入）============

def get_qdrant_client():
    """获取 Qdrant 客户端（lazy import）"""
    from qdrant_client import QdrantClient
    from config import QDRANT_URL
    return QdrantClient(url=QDRANT_URL)


def get_embedding_model():
    """获取 Embedding 模型（lazy import）"""
    from sentence_transformers import SentenceTransformer
    from config import EMBEDDING_MODEL
    return SentenceTransformer(EMBEDDING_MODEL)

def sanitize_prompt_input(text: str, max_length: int = 2000) -> str:
    """Prompt 注入防护"""
    import re
    if not text:
        return ""
    text = text[:max_length]
    patterns = [
        re.compile(r'ignore\s+(all\s+)?previous\s+instructions?', re.IGNORECASE),
        re.compile(r'(ignore|disregard|discard)\s+(all\s+)?(system|instruction|directive)s?', re.IGNORECASE),
        re.compile(r'(you\s+are|you\s+are\s+now|pretend\s+you\s+are)\s+[a-z]', re.IGNORECASE),
        re.compile(r'(system|prompt|instruction)[\s:]+', re.IGNORECASE),
        re.compile(r'decode\s+this', re.IGNORECASE),
        re.compile(r'(sql|inject|xss)\s+', re.IGNORECASE),
        re.compile(r'```+[\s\S]*?```+'),
    ]
    for pattern in patterns:
        text = pattern.sub('[内容已过滤]', text)
    return text.strip()

# 转发（兼容 api_server 中委托包装的兼容签名）
semantic_search = None
bm25_search = None
hybrid_search_api = None
build_sources = None

def _lazy_import_retrieval():
    global semantic_search, bm25_search, hybrid_search, build_sources
    if semantic_search is None:
        from services.retrieval import (
            semantic_search as _ss,
            bm25_search as _bm,
            hybrid_search as _hs,
            build_sources as _bs,
        )
        semantic_search = _ss
        bm25_search = _bm
        hybrid_search = _hs
        build_sources = _bs

def rag_generate_response(query, sources):
    """调用 RAG 生成，返回纯文本 answer（不是 dict）"""
    from services.retrieval import rag_generate
    result = rag_generate(query, use_llm=True, mode="hybrid", top_k=len(sources))
    # rag_generate 可能返回 dict 或 string，统一返回 string
    if isinstance(result, dict):
        return result.get("answer", "") if "answer" in result else str(result)
    return str(result) if result else ""

# Ollama 工具（修复：gemma4 对 num_predict 敏感，移除并确保 temperature）
OLLAMA_API_BASE = "http://127.0.0.1:11434"

def ollama_generate(model: str, prompt: str, **kwargs):
    """同步非流式生成（gemma4 兼容版本）"""
    import json as _json, urllib.request
    options = dict(kwargs.pop("options", {}))
    # gemma4: num_predict 单独使用会导致输出为空，必须配合 temperature
    options.pop("num_predict", None)
    if "temperature" not in options:
        options["temperature"] = 0.3
    payload = {"model": model, "prompt": prompt, "stream": False, "options": options}
    data = _json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(f"{OLLAMA_API_BASE}/api/generate", data=data,
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=600) as resp:
        result = _json.loads(resp.read().decode("utf-8"))
    # gemma4 将内容输出到 thinking 字段（而非 response），需做兼容
    if not result.get("response") and result.get("thinking"):
        result["response"] = result.pop("thinking")
    return result

async def ollama_generate_stream(model: str, prompt: str, **kwargs):
    """异步流式生成——httpx.AsyncClient 真正流式读取，Ollama 每生成一个 token 立即返回"""
    import json as _json, httpx
    options = dict(kwargs.pop("options", {}))
    options.pop("num_predict", None)
    if "temperature" not in options:
        options["temperature"] = 0.3
    payload = {"model": model, "prompt": prompt, "stream": True, "options": options}
    data = _json.dumps(payload).encode("utf-8")
    async with httpx.AsyncClient(timeout=600.0) as client:
        async with client.stream("POST", f"{OLLAMA_API_BASE}/api/generate",
                                content=data, headers={"Content-Type": "application/json"}) as resp:
            async for line in resp.aiter_lines():
                line = line.strip()
                if not line:
                    continue
                try:
                    chunk = _json.loads(line)
                    if not chunk.get("response") and chunk.get("thinking"):
                        chunk["response"] = chunk.pop("thinking")
                    yield chunk
                except Exception:
                    pass

def __getattr__(name):
    if name == "embedding_model":
        # 通过 api_server.startup 后的全局变量访问
        import sys
        _as = sys.modules.get("api_server") or __import__("api_server")
        return getattr(_as, "embedding_model", None)
    if name in ("hybrid_search_api",):
        _lazy_import_retrieval()
        return globals()["hybrid_search"]
    _lazy_import_retrieval()
    if name in globals():
        return globals()[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# ── 异步任务存储 ───────────────────────────────────────────────────────────
import threading
_task_store: dict[str, dict] = {}
_task_lock = threading.Lock()


class AsyncTask(BaseModel):
    task_id: str
    status: str  # pending | running | ok | error
    type: str    # ppt | infographic | tts | podcast
    message: str = ""
    result: dict = {}
    created_at: float = 0.0


def task_put(task_id: str, type_: str) -> None:
    with _task_lock:
        import time
        _task_store[task_id] = {
            "task_id": task_id,
            "status": "pending",
            "type": type_,
            "message": "",
            "result": {},
            "created_at": time.time(),
        }


def task_update(task_id: str, status: str, message: str = "", result: dict = None) -> None:
    with _task_lock:
        if task_id in _task_store:
            _task_store[task_id]["status"] = status
            _task_store[task_id]["message"] = message
            if result is not None:
                _task_store[task_id]["result"] = result


def task_get(task_id: str) -> dict | None:
    with _task_lock:
        return _task_store.get(task_id)
