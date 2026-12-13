"""
routers/system.py — 系统端点 / 文件下载 / 通用文件预览
GET /api/health  ·  GET /api/status  ·  GET /api/modes
GET /api/collection/info  ·  GET /api/download/{filename}
GET /api/files/{path:path}
"""
from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse, RedirectResponse, FileResponse
import os, urllib.parse, time as _time, psutil

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

# ✅ Direct imports from config (avoids circular dependency)
from config import LLM_MODEL, EMBEDDING_MODEL, COLLECTION_NAME, DEFAULT_TOP_K, __VERSION__, RUNTIME_DIR, TTS_OUTPUT_DIR, GENERATED_FILES_DIR
# ✅ Use centralized Qdrant client
from schemas import get_qdrant_client

router = APIRouter(prefix="", tags=["系统"])


def _tts_backend_status() -> dict:
    """TTS 后端可用性；探测失败不影响健康检查本身。"""
    try:
        from content_gen.tts_generator import tts_backend_status

        return tts_backend_status()
    except Exception:
        return {"available": False}


@router.get("/", include_in_schema=False)
async def root_redirect():
    """根路径 → 前端"""
    return RedirectResponse(url="/app/", status_code=302)


@router.get("/api/health")
async def health_check():
    """健康检查"""
    try:
        client = get_qdrant_client()
        info = client.get_collection(COLLECTION_NAME)
        return {
            "status": "healthy",
            "version": __VERSION__,
            "qdrant": "connected",
            "collection": COLLECTION_NAME,
            "points_count": info.points_count,
            # TTS 依赖平台外部命令（say/ffmpeg），非 macOS 上不可用时
            # 调用方需要能提前知道，而不是等到生成任务失败才发现。
            "tts_backend": _tts_backend_status(),
        }
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"服务异常: {str(e)}")  # noqa: B904


@router.get("/api/status")
async def get_system_status():
    """详细系统状态"""
    from services.document import list_documents

    status_info = {
        "timestamp": _time.strftime("%Y-%m-%dT%H:%M:%S"),
        "version": __VERSION__,
        "services": {},
        "performance": {},
        "config": {
            "llm_model": LLM_MODEL,
            "embedding_model": EMBEDDING_MODEL.split("/")[-1] if "/" in EMBEDDING_MODEL else EMBEDDING_MODEL,
            "collection": COLLECTION_NAME,
            "top_k_default": DEFAULT_TOP_K,
        },
        "features": {}
    }

    # Qdrant
    try:
        client = get_qdrant_client()
        info = client.get_collection(COLLECTION_NAME)
        docs = list_documents()
        status_info["services"]["qdrant"] = {
            "status": "healthy",
            "points_count": info.points_count,
            "documents_count": len(docs),
        }
    except Exception as e:
        status_info["services"]["qdrant"] = {"status": "error", "detail": str(e)}

    # Ollama
    try:
        import ollama
        models = ollama.list()
        model_names = [m.get("name", "") for m in models.get("models", [])]
        status_info["services"]["ollama"] = {
            "status": "healthy",
            "loaded_models": model_names,
        }
    except Exception as e:
        status_info["services"]["ollama"] = {"status": "error", "detail": str(e)}

    # CPU / Memory
    try:
        status_info["performance"]["cpu_percent"] = psutil.cpu_percent(interval=0.1)
        mem = psutil.virtual_memory()
        status_info["performance"]["memory"] = {
            "total_gb": round(mem.total / 1024**3, 1),
            "used_gb": round(mem.used / 1024**3, 1),
            "percent": mem.percent,
        }
    except Exception:  # noqa: S110
        pass

    return JSONResponse(status_info)


@router.get("/api/modes")
async def get_modes():
    """支持的检索/对话模式列表"""
    return JSONResponse({
        "search_modes": [
            {"value": "semantic", "label": "语义检索"},
            {"value": "bm25", "label": "关键词检索"},
            {"value": "hybrid", "label": "混合检索"},
        ],
        "chat_modes": [
            {"value": "pure_chat", "label": "纯对话"},
            {"value": "knowledge_only", "label": "知识库问答"},
            {"value": "with_history", "label": "带历史记录"},
        ],
    })


@router.get("/api/collection/info")
async def get_collection_info():
    """获取 Collection 元信息"""
    # 字段说明：qdrant-client 1.12 起弃用 `vectors_count`、1.17 已从模型里移除。
    # 沿用它会让本端点无条件 500（'CollectionInfo' object has no attribute
    # 'vectors_count'）。改用 `indexed_vectors_count`（已建索引的向量数），
    # 并用 getattr 兼容旧版客户端，避免再次因客户端升级而整只接口垮掉。
    # 这段写注释而不是 docstring：docstring 会原样进 OpenAPI 契约描述，
    # 契约是给集成方看的，不该承载内部实现史。
    try:
        from schemas import get_qdrant_client
        client = get_qdrant_client()
        info = client.get_collection(COLLECTION_NAME)
        return JSONResponse({
            "name": COLLECTION_NAME,
            "indexed_vectors_count": getattr(info, "indexed_vectors_count", None),
            "points_count": info.points_count,
            "status": str(info.status),
        })
    except Exception as e:
        return JSONResponse(status_code=500, content={"detail": str(e)})


@router.get("/api/download/{filename}", name="下载生成文件")
def download_file(filename: str):
    """下载生成文件。

    只接受纯文件名（不接受路径分隔符），在允许的根目录内解析后
    再做包含判断与属主校验：无属主前缀的文件仅管理员可下载。
    """
    from security import current_principal
    from artifacts import parse_owner

    safe_name = os.path.basename(urllib.parse.unquote(filename))
    if not safe_name or safe_name in (".", "..") or "/" in safe_name or "\\" in safe_name:
        return JSONResponse(status_code=400, content={"detail": "文件名不合法"})

    search_dirs = [
        RUNTIME_DIR,
        GENERATED_FILES_DIR,
        GENERATED_FILES_DIR / "infographics",
        TTS_OUTPUT_DIR,
    ]
    found_path = None
    for root in search_dirs:
        root_path = Path(root).resolve()
        candidate = (root_path / safe_name).resolve()
        try:
            candidate.relative_to(root_path)
        except ValueError:
            continue
        if candidate.is_file():
            found_path = candidate
            break

    if not found_path:
        return JSONResponse(status_code=404, content={"detail": f"文件不存在: {safe_name}"})

    principal = current_principal()
    if principal is None:
        return JSONResponse(status_code=403, content={"detail": "无权访问该文件"})
    owner = parse_owner(found_path.name)
    if principal.role != "admin" and owner != principal.username:
        return JSONResponse(status_code=403, content={"detail": "无权访问该文件"})

    ext = os.path.splitext(safe_name)[1].lower()
    mime_map = {
        ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".mp3": "audio/mpeg", ".srt": "application/x-subrip",
        ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".pdf": "application/pdf",
        ".txt": "text/plain", ".md": "text/markdown",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    }
    mime_type = mime_map.get(ext, "application/octet-stream")
    return FileResponse(
        str(found_path), filename=safe_name, media_type=mime_type,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{urllib.parse.quote(safe_name)}"}
    )


@router.get("/api/files/{path:path}", name="预览生成文件")
async def serve_file(path: str):
    """预览/下载生成文件。

    仅限 ``$AIKB_HOME/generated`` 与 ``$AIKB_HOME/tts`` 两个根目录，且使用
    路径包含判断而非字符串前缀判断（``/tmpfoo`` 不再能冒充 ``/tmp``）。
    访问者必须是文件归属用户或管理员。
    """
    allowed_roots = [GENERATED_FILES_DIR, TTS_OUTPUT_DIR]
    decoded = urllib.parse.unquote(path)
    if decoded.startswith(("/", "\\")) or ".." in decoded.split("/"):
        return JSONResponse(status_code=403, content={"detail": "禁止访问"})

    resolved = None
    for root in allowed_roots:
        candidate = (Path(root) / decoded).resolve()
        try:
            candidate.relative_to(Path(root).resolve())
        except ValueError:
            continue
        if candidate.is_file():
            resolved = candidate
            break

    if resolved is None:
        return JSONResponse(status_code=404, content={"detail": "文件不存在"})

    # 归属校验：文件属主写在文件名前缀（``<owner>__<name>``）。
    # 无前缀的历史文件按"无主"处理，只有管理员可读 —— 之前的实现里
    # `owner is None` 会让判断短路成功，任何已登录用户都能读到无主文件。
    from security import current_principal
    from artifacts import parse_owner

    principal = current_principal()
    if principal is None:
        return JSONResponse(status_code=403, content={"detail": "无权访问该文件"})
    owner = parse_owner(resolved.name)
    if principal.role != "admin" and owner != principal.username:
        return JSONResponse(status_code=403, content={"detail": "无权访问该文件"})

    filepath = str(resolved)
    if not os.path.isfile(filepath):
        return JSONResponse(status_code=404, content={"detail": "文件不存在"})

    ext = os.path.splitext(filepath)[1].lower()
    mime_map = {
        ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".mp3": "audio/mpeg",
        ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".pdf": "application/pdf",
    }
    return FileResponse(
        filepath, media_type=mime_map.get(ext, "application/octet-stream")
    )
