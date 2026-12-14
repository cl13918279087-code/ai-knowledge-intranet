#!/usr/bin/env python3
"""
AI知识库 - 语义检索API服务 v0.4.0
FastAPI + 混合检索 + RAG生成 + 原文溯源
端口：8080
"""
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import os
import sys
from typing import cast

# 添加项目路径
sys.path.insert(0, os.path.dirname(__file__))

# ============ 中心化配置（避免重复定义）============
from config import (
    OLLAMA_HOST,
)

# ============ 代理修正（仅在不符预期时补一致值，不覆盖用户配置）============
# 内网直连 Ollama，避免系统 http_proxy 把本地请求转出去
os.environ.setdefault('no_proxy', '*')
os.environ.setdefault('NO_PROXY', '*')
os.environ.setdefault('OLLAMA_HOST', OLLAMA_HOST)

# ============ Ollama HTTP辅助函数（绕过Python SDK的连接问题）============
OLLAMA_API_BASE = OLLAMA_HOST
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
    req = urllib.request.Request(  # noqa: S310
        f"{OLLAMA_API_BASE}/api/generate",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST"
    )
    with urllib.request.urlopen(req, timeout=600) as resp:  # noqa: S310
        result = _json.loads(resp.read().decode("utf-8"))
    # gemma4 将内容输出到 thinking 字段（而非 response），需做兼容
    if not result.get("response") and result.get("thinking"):
        result["response"] = result.pop("thinking")
    return result



# ============ 错误处理 & 限流 & 认证模块 ============
from errors import (
    APIError, api_error_handler
)
from middleware import RateLimitMiddleware

# Auth模块（必需，缺失即拒绝启动：绝不降级为匿名）
try:
    from auth import create_auth_router
    _AUTH_AVAILABLE = True
except Exception as exc:  # pragma: no cover
    raise RuntimeError(
        "Authentication module failed to load. The service refuses to start "
        "rather than serve anonymous traffic. Install PyJWT (pip install pyjwt) "
        f"and restart. Original error: {exc}"
    ) from exc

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
    #
    # 规则边界：只拦"指令形态"，不拦"日常词汇"。
    # 旧规则把 (system|prompt|instruction)[\s:]+ 和 (sql|inject|xss)\s+ 直接替换掉，
    # 于是"如何写 prompt""MySQL 索引优化""请介绍 XSS 风险的防护方法"这类
    # 正常提问被改成"[内容已过滤]"——答案被毁，用户只看到一句莫名其妙的占位符。
    # 同时真正带冒号的注入话术（"sql: drop table users"）反而没被拦到。
    # 现在改成：角色/指令词必须带冒号才算注入，SQL 注入按特征串判定。
    injection_patterns = [
        # 忽略内容重置提示
        re.compile(r'ignore\s+(all\s+)?previous\s+instructions?', re.IGNORECASE),
        # 忽略系统提示
        re.compile(r'(ignore|disregard|discard)\s+(all\s+)?(system|instruction|directive)s?', re.IGNORECASE),
        # 你是另一个AI
        re.compile(r'(you\s+are|you\s+are\s+now|pretend\s+you\s+are)\s+[a-z]', re.IGNORECASE),
        # 角色扮演前缀（必须带冒号/等号，否则"系统设计""prompt 工程"会被误伤）
        re.compile(r'(system|prompt|instruction|assistant)\s*[:：=]', re.IGNORECASE),
        # Base64/编码指令
        re.compile(r'decode\s+this', re.IGNORECASE),
        # SQL 注入特征（按注入形态判定，不按日常词汇）
        re.compile(r'union\s+(all\s+)?select\b', re.IGNORECASE),
        re.compile(r'\bor\s+1\s*=\s*1\b', re.IGNORECASE),
        re.compile(r';\s*(--|#|/\*)', re.IGNORECASE),
        re.compile(r'(sql|javascript|html)\s*[:：]', re.IGNORECASE),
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
    req = urllib.request.Request(  # noqa: S310
        f"{OLLAMA_API_BASE}/api/generate",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST"
    )
    with urllib.request.urlopen(req, timeout=600) as resp:  # noqa: S310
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
    req = urllib.request.Request(  # noqa: S310
        f"{OLLAMA_API_BASE}/api/generate",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST"
    )
    with urllib.request.urlopen(req, timeout=600) as resp:  # noqa: S310
        for line in resp:
            line = line.decode("utf-8").strip()
            if line:
                try:
                    chunk = _json.loads(line)
                    if not chunk.get("response") and chunk.get("thinking"):
                        chunk["response"] = chunk.pop("thinking")
                    yield chunk
                except Exception:  # noqa: S110
                    pass


def ollama_generate_stream(model: str, prompt: str, **kwargs):
    """同步流式生成"""
    options = dict(kwargs.get("options", {}))
    options.setdefault("temperature", 0.3)
    # 不在这里设 num_predict：下游请求函数会把它去掉（gemma4 兼容性），
    # 设了也是死参数，留着只会让人误以为输出长度受控。
    payload = {"model": model, "prompt": prompt, "stream": True, "options": options}
    return _ollama_request_stream(payload)


def ollama_generate(model: str, prompt: str, **kwargs):
    """同步非流式生成"""
    options = dict(kwargs.get("options", {}))
    options.setdefault("temperature", 0.3)
    # 同上：num_predict 由下游统一剔除，这里不设死参数
    payload = {"model": model, "prompt": prompt, "stream": False, "options": options}
    return _ollama_request_sync(payload)


# ============ FastAPI应用 ============
app = FastAPI(
    title="通用知识库检索API",
    version="0.8.0",
    description="通用知识库 v0.8.0 - 检索/问答/摘要/合成/会话，默认拒绝的认证与权限控制"
)

# 注册异常处理器
# FastAPI 的类型签名要求处理函数接受 Exception；这里在实际处理时收窄为 APIError。
async def _api_error_handler(request: Request, exc: Exception) -> JSONResponse:
    return await api_error_handler(request, cast(APIError, exc))


app.add_exception_handler(APIError, _api_error_handler)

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

# 安全中间件必须最后注册（Starlette 中后注册的中间件在最外层），
# 保证认证/鉴权先于限流、CORS 与业务路由执行，且默认拒绝。
from security import SecurityMiddleware

app.add_middleware(SecurityMiddleware)

# ============ 路由注册 ============
# 路由必须在导入期完成注册，不能等到 lifespan：否则 OpenAPI 契约导出、
# 路由清单审计与集成测试都拿不到路由表（只能看到框架自带的 8 条）。
# 循环依赖已通过各 router 内部延迟导入解决，逐个模块 try/except 隔离，
# 单个路由模块失败不应导致整个服务不可用。

import importlib

ROUTER_MODULES = (
    "routers.system",
    "routers.search",
    "routers.summarize",
    "routers.synthesize",
    "routers.chat",
    "routers.documents",
    "routers.generate",
)


def register_routers(target_app: FastAPI) -> list[str]:
    """注册业务路由，返回成功注册的模块名。失败模块只告警不抛出。"""
    registered: list[str] = []
    for name in ROUTER_MODULES:
        try:
            mod = importlib.import_module(name)
        except Exception as exc:  # noqa: BLE001 — 单模块失败不拖垮服务
            print(f"[警告] 路由模块加载失败 {name}: {exc}")
            continue
        router = getattr(mod, "router", None)
        if router is None:
            print(f"[警告] {name} 未导出 router，已跳过")
            continue
        target_app.include_router(router)
        registered.append(name)
    return registered


_REGISTERED_ROUTERS = register_routers(app)


# ============ 应用生命周期 ============

from contextlib import asynccontextmanager
import logging

logger = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(app: FastAPI):
    """异步 lifespan：预热模型 + 路由注册"""
    # 同步预热 Embedding 模型（首次加载需 60-90s，之后秒级）
    logger.info("⏳ 正在预热 Embedding 模型（首次需 60-90s）...")
    from model_cache import preload
    # 预热失败不能让整个进程起不来：模型缺失、路径配错、磁盘满都会抛异常，
    # 而这一步挂掉意味着连 /api/health 都没有，监控直接判全站宕机、
    # 运维也拿不到任何可用信息。降级为"服务可启动、检索类接口按需报错"。
    try:
        preload()
        logger.info("✅ Embedding 模型预热完成")
    except Exception as exc:  # noqa: BLE001 - 启动阶段必须兜住所有异常
        logger.error(
            "⚠️ Embedding 模型预热失败，服务以降级模式启动（检索/问答不可用）：%s: %s",
            type(exc).__name__, exc,
        )

    yield  # 服务器运行中...
    logger.info("服务器关闭")

# 替换 app 的 lifespan
app.router.lifespan_context = lifespan

# ═══════════════════════════════════════════════════════════════




