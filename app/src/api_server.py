#!/usr/bin/env python3
"""
AI知识库 - 语义检索API服务 v0.4.0
FastAPI + 混合检索 + RAG生成 + 原文溯源
端口：8080
"""
from fastapi import FastAPI, HTTPException, Query, UploadFile, File, Depends, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, JSONResponse
from pydantic import BaseModel, Field
from typing import Optional, List, Dict
from datetime import datetime
import asyncio
import os
import sys
import time as time_module

# 添加项目路径
sys.path.insert(0, os.path.dirname(__file__))

# ============ 中心化配置（避免重复定义）============
from config import (
    QDRANT_URL, COLLECTION_NAME, EMBEDDING_MODEL, LLM_MODEL,
    TOP_K, DEFAULT_TOP_K, BM25_TOP_K, RRF_K, OLLAMA_HOST, RUNTIME_DIR,
)

# ============ 代理修正（仅在不符预期时补一致值，不覆盖用户配置）============
# 内网直连 Ollama，避免系统 http_proxy 把本地请求转出去
os.environ.setdefault('no_proxy', '*')
os.environ.setdefault('NO_PROXY', '*')
os.environ.setdefault('OLLAMA_HOST', OLLAMA_HOST)

# ============ Ollama HTTP辅助函数（绕过Python SDK的连接问题）============
OLLAMA_API_BASE = OLLAMA_HOST
import requests as _requests
def _ollama_generate(model: str, prompt: str, **kwargs):
    """直接用urllib调用ollama API，避免requests在特定环境下的超时问题"""
    import json as _json
    import urllib.request
    options = dict(kwargs.pop("options", {}))
    # gemma4: num_predict 单独使用会导致输出为空，必须配合 temperature
    # gemma4 对 num_predict 敏感，移除以避免输出截断问题
    options.pop("num_predict", None)
    # 确保 temperature 有值
    if "temperature" not in options:
        options["temperature"] = 0.3
    payload = {"model": model, "prompt": prompt, "options": options, "stream": False}
    data = _json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{OLLAMA_API_BASE}/api/generate",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST"
    )
    with urllib.request.urlopen(req, timeout=600) as resp:
        result = _json.loads(resp.read().decode("utf-8"))
    # gemma4 将内容输出到 thinking 字段（而非 response），需做兼容
    if not result.get("response") and result.get("thinking"):
        result["response"] = result.pop("thinking")
    return result



# ============ 错误处理 & 限流 & 认证模块 ============
from errors import (
    ErrorCode, ErrorResponse, APIError, api_error_handler,
    generic_exception_handler, DegradedMode
)
from middleware import RateLimitMiddleware, rate_limiter

# Auth模块（可选，PyJWT未安装时降级）
_AUTH_AVAILABLE = False
_auth_placeholder = type('obj', (object,), {
    'get_current_user': lambda *args, **kwargs: None,
    'require_permission': lambda *args, **kwargs: (lambda *a, **kw: None),
    'log_action': lambda *args, **kwargs: None,
    'create_auth_router': lambda: None,
    'TokenData': type('TokenData', (), {'role': None}),
    'AuthConfig': type('AuthConfig', (), {
        'is_auth_enabled': lambda: False,
        'ALLOW_ALL': True
    }),
})()

try:
    from auth import create_auth_router, get_current_user, TokenData, AuthConfig, user_store
    from permissions import require_permission, log_action
    _AUTH_AVAILABLE = True
except Exception:
    # 认证模块加载失败（PyJWT未安装或其他错误），使用降级实现
    pass

# ============ Prompt注入防护 ============
def sanitize_prompt_input(text: str, max_length: int = 2000) -> str:
    """
    清理用户输入，防止 Prompt Injection 攻击

    规则：
    - 截断超长输入（防止上下文溢出）
    - 移除常见指令注入模式（忽略大小写）
    - 禁止在用户输入区嵌入系统指令
    """
    import re

    if not text:
        return ""

    # 1. 长度限制
    text = text[:max_length]

    # 2. 移除指令注入模式（系统角色扮演绕过）
    injection_patterns = [
        # 忽略内容重置提示
        re.compile(r'ignore\s+(all\s+)?previous\s+instructions?', re.IGNORECASE),
        # 忽略系统提示
        re.compile(r'(ignore|disregard|discard)\s+(all\s+)?(system|instruction|directive)s?', re.IGNORECASE),
        # 你是另一个AI
        re.compile(r'(you\s+are|you\s+are\s+now|pretend\s+you\s+are)\s+[a-z]', re.IGNORECASE),
        # 系统角色扮演指令
        re.compile(r'(system|prompt|instruction)[\s:]+', re.IGNORECASE),
        # Base64/编码指令
        re.compile(r'decode\s+this', re.IGNORECASE),
        # SQL/代码注入
        re.compile(r'(sql|inject|xss)\s+', re.IGNORECASE),
        # 嵌套Markdown代码块绕过
        re.compile(r'```+[\s\S]*?```+'),
    ]

    for pattern in injection_patterns:
        text = pattern.sub('[内容已过滤]', text)

    # 3. 移除首尾空白
    text = text.strip()

    return text


# ============ Ollama 兼容层（解决 ollama 库与 v0.20.x 服务端协议不兼容） ============
def _ollama_request_sync(payload: dict):
    """非流式调用 Ollama REST API"""
    import json as _json
    import urllib.request
    options = dict(payload.get("options", {}))
    options.pop("num_predict", None)
    if "temperature" not in options:
        options["temperature"] = 0.3
    payload = dict(payload)
    payload["options"] = options
    data = _json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{OLLAMA_API_BASE}/api/generate",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST"
    )
    with urllib.request.urlopen(req, timeout=600) as resp:
        result = _json.loads(resp.read().decode("utf-8"))
    if not result.get("response") and result.get("thinking"):
        result["response"] = result.pop("thinking")
    return result

def _ollama_request_stream(payload: dict):
    """流式调用 Ollama REST API（生成器）"""
    import json as _json
    import urllib.request
    options = dict(payload.get("options", {}))
    options.pop("num_predict", None)
    if "temperature" not in options:
        options["temperature"] = 0.3
    payload = dict(payload)
    payload["options"] = options
    data = _json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{OLLAMA_API_BASE}/api/generate",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST"
    )
    with urllib.request.urlopen(req, timeout=600) as resp:
        for line in resp:
            line = line.decode("utf-8").strip()
            if line:
                try:
                    chunk = _json.loads(line)
                    if not chunk.get("response") and chunk.get("thinking"):
                        chunk["response"] = chunk.pop("thinking")
                    yield chunk
                except Exception:
                    pass


def ollama_generate_stream(model: str, prompt: str, **kwargs):
    """同步流式生成"""
    options = dict(kwargs.get("options", {}))
    options.setdefault("temperature", 0.3)
    options.setdefault("num_predict", 1500)
    payload = {"model": model, "prompt": prompt, "stream": True, "options": options}
    return _ollama_request_stream(payload)


def ollama_generate(model: str, prompt: str, **kwargs):
    """同步非流式生成"""
    options = dict(kwargs.get("options", {}))
    options.setdefault("temperature", 0.3)
    options.setdefault("num_predict", 1500)
    payload = {"model": model, "prompt": prompt, "stream": False, "options": options}
    return _ollama_request_sync(payload)


# ============ FastAPI应用 ============
app = FastAPI(
    title="AI知识库检索API",
    version="0.5.6",
    description="Phase 3 v0.4.0 - 支持检索/问答/摘要/合成/会话/认证"
)

# 注册异常处理器
app.add_exception_handler(APIError, api_error_handler)

# 注册限流中间件（默认启用）
_rate_limit_enabled = os.environ.get("RATE_LIMIT_ENABLED", "true").lower() == "true"
app.add_middleware(RateLimitMiddleware, enabled=_rate_limit_enabled)

# 注册认证路由（如果可用）
if _AUTH_AVAILABLE:
    auth_router = create_auth_router()
    app.include_router(auth_router)

# 注册企业微信回调路由
try:
    from channels.wecom_callback import router as wecom_router
    app.include_router(wecom_router)
except Exception as e:
    print(f"[警告] 企业微信回调模块加载失败: {e}")

# 注册批量上传路由
try:
    from routers.batch_upload import router as batch_upload_router
    app.include_router(batch_upload_router)
except Exception as e:
    print(f"[警告] 批量上传路由加载失败: {e}")

app.add_middleware(
    CORSMiddleware,
    allow_origins=os.environ.get("CORS_ORIGINS", "").split(",") if os.environ.get("CORS_ORIGINS") else [],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ============ 路由注册（延迟到 startup 避免循环依赖）============

from contextlib import asynccontextmanager
import logging

logger = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(app: FastAPI):
    """异步 lifespan：预热模型 + 路由注册"""
    # 同步预热 Embedding 模型（首次加载需 60-90s，之后秒级）
    logger.info("⏳ 正在预热 Embedding 模型（首次需 60-90s）...")
    from model_cache import preload
    preload()
    logger.info("✅ Embedding 模型预热完成")

    # 注册路由
    import importlib
    router_names = [
        "routers.system", "routers.search", "routers.summarize",
        "routers.synthesize", "routers.chat", "routers.documents",
        "routers.generate",
        "routers.search_test",
    ]
    for name in router_names:
        mod = importlib.import_module(name)
        router = getattr(mod, "router", None)
        if router is not None:
            app.include_router(router)
            print(f"  ✅ {name} registered")
    print(f"[路由注册] 共注册 {len(app.routes)} 个路由端点")

    yield  # 服务器运行中...
    logger.info("服务器关闭")

# 替换 app 的 lifespan
app.router.lifespan_context = lifespan

# ═══════════════════════════════════════════════════════════════




@app.get("/api/test_bg")
async def test_bg():
    import sys, os
    sys.stderr.write(f"[test_bg] START pid={os.getpid()}\n"); sys.stderr.flush()
    print(f"[test_bg] direct print", flush=True)
    # 直接在前台调用 _bg_vectorize（同一线程）
    from routers.documents import _bg_vectorize
    test_file = str(RUNTIME_DIR / "test_print.txt")
    with open(test_file, "w", encoding="utf-8") as _fh:
        _fh.write("hello")
    _bg_vectorize(test_file, "test_doc_id", "test.txt")
    sys.stderr.write(f"[test_bg] DONE\n"); sys.stderr.flush()
    return {"ok": True}
