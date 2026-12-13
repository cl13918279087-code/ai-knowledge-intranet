"""
routers/documents.py — 文档上传 / 列表 / 删除 / 下载
GET  /api/docs  ·  POST /api/docs/upload  ·  DELETE /api/docs/{doc_id}
GET  /api/docs/{doc_id}/download
"""
from fastapi import APIRouter, UploadFile, File
from fastapi.responses import JSONResponse, FileResponse
import os, uuid, hashlib, time as _time, json

import sys
import threading
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

from config import COLLECTION_NAME, DOCUMENTS_DIR, RUNTIME_DIR, UPLOAD_DIR
from schemas import (
    DocListItem, DocListResponse,
)
from schemas import get_qdrant_client
from services.document import vectorize_document
import task_pool

router = APIRouter(prefix="", tags=["文档"])

# 上传大小上限。此前靠 `File(..., max_size=...)` 表达，但 FastAPI 不支持该参数，
# 传了会被忽略 —— 也就是说 50MB 限制从来没有生效过。
MAX_UPLOAD_BYTES = int(os.environ.get("AIKB_MAX_UPLOAD_BYTES", str(50 * 1024 * 1024)))
_READ_CHUNK = 1024 * 1024


class _UploadTooLarge(Exception):
    def __init__(self, limit: int):
        self.limit = limit


async def _read_upload_bounded(file: UploadFile, limit: int = MAX_UPLOAD_BYTES) -> bytes:
    """分块读取并强制大小上限，超限立刻中止，不会一直读到内存耗尽。"""
    buf = bytearray()
    while True:
        chunk = await file.read(_READ_CHUNK)
        if not chunk:
            return bytes(buf)
        buf.extend(chunk)
        if len(buf) > limit:
            raise _UploadTooLarge(limit)


# ── 列表（分页，兼容前端 library 面板）─────────────────
@router.get("/api/documents/list", name="文档列表(分页)")
async def list_documents_paginated(
    q: str = "",
    page: int = 1,
    page_size: int = 20,
    sort_by: str = "upload_time",
    sort_order: str = "desc",
):
    """
    前端 library 面板调用的分页接口。
    返回格式：{total, documents, page, page_size, total_pages}
    """
    try:
        client = get_qdrant_client()
        results, offset = [], None
        while True:
            page_res, offset = client.scroll(
                collection_name=COLLECTION_NAME, limit=1000, offset=offset,
                with_payload=True, with_vectors=False
            )
            results.extend(page_res)
            if offset is None or not page_res:
                break

        # Aggregate by doc_id (source); use doc_title (original filename) for display
        seen: dict[str, dict] = {}
        chunk_counts: dict[str, int] = {}
        for rec in results:
            payload = rec.payload or {}
            source = payload.get("source") or payload.get("doc_title") or "unnamed"
            # Prefer doc_title from payload (original filename), fall back to source (UUID)
            doc_title = payload.get("doc_title") or source
            if q and q.lower() not in source.lower() and q.lower() not in doc_title.lower():
                continue
            if source not in seen:
                # 优先从 Qdrant payload 读，payload 没有则尝试磁盘文件
                file_size = payload.get("file_size", 0)
                upload_time = payload.get("upload_time", "")
                if not file_size or not upload_time:
                    disk_path = DOCUMENTS_DIR / source
                    if disk_path.exists():
                        stat = disk_path.stat()
                        if not file_size:
                            file_size = stat.st_size
                        if not upload_time:
                            upload_time = _time.strftime("%Y-%m-%d %H:%M:%S", _time.localtime(stat.st_mtime))
                seen[source] = {
                    "doc_id": source,
                    "doc_title": doc_title,
                    "file_size": file_size,
                    "created_at": upload_time,
                    "size_mb": round((file_size or 0) / 1024 / 1024, 2),
                    "download_url": f"/api/docs/{source}/download",
                }
            chunk_counts[source] = chunk_counts.get(source, 0) + 1

        docs = list(seen.values())
        for d in docs:
            d["chunk_count"] = chunk_counts.get(d["doc_id"], 0)

        # 排序
        reverse = sort_order == "desc"
        sort_key = {"created_at": "created_at", "name": "doc_title", "size": "file_size"}.get(sort_by, "created_at")
        docs.sort(key=lambda x: x.get(sort_key) or "", reverse=reverse)

        total = len(docs)
        total_pages = max(1, (total + page_size - 1) // page_size)
        page = max(1, min(page, total_pages))
        start = (page - 1) * page_size
        paginated = docs[start:start + page_size]

        return {
            "total": total,
            "documents": paginated,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
        }
    except Exception:
        import traceback; traceback.print_exc()
        return {"total": 0, "documents": [], "page": 1, "page_size": page_size, "total_pages": 0}


# ── 列表（旧接口，保持兼容）───────────────────────────────
@router.get("/api/docs", response_model=DocListResponse, name="文档列表")
async def list_docs(search: str = ""):
    """获取知识库文档列表（按文件名搜索）"""
    try:
        client = get_qdrant_client()
        results, offset = [], None
        while True:
            page, offset = client.scroll(
                collection_name=COLLECTION_NAME, limit=1000, offset=offset,
                with_payload=True, with_vectors=False
            )
            results.extend(page)
            if offset is None or not page:
                break

        seen: dict[str, DocListItem] = {}
        chunk_counts: dict[str, int] = {}
        for rec in results:
            payload = rec.payload or {}
            source = payload.get("source") or payload.get("doc_title") or "未命名"
            doc_title = payload.get("doc_title") or source
            if search and search.lower() not in source.lower() and search.lower() not in doc_title.lower():
                continue
            if source not in seen:
                seen[source] = DocListItem(
                    doc_id=source, doc_title=doc_title,
                    file_size=payload.get("file_size", 0),
                    upload_time=payload.get("upload_time", ""),
                    chunk_count=0,
                    page_count=payload.get("page_count", 0)
                )
            chunk_counts[source] = chunk_counts.get(source, 0) + 1

        docs = list(seen.values())
        for d in docs:
            d.chunk_count = chunk_counts.get(d.doc_id, 0)
        docs.sort(key=lambda x: x.upload_time or "", reverse=True)
        return DocListResponse(total=len(docs), docs=docs[:200])
    except Exception:
        import traceback; traceback.print_exc()
        return DocListResponse(total=0, docs=[])


# ── 上传 ────────────────────────────────────────────────
# ── 单文件上传状态（内存存储 + JSON 持久化）────────────────────────────
# doc_id → {status: str, chunks: int, error: str}
_upload_status_file = Path(RUNTIME_DIR) / "upload_status.json"

def _load_upload_status() -> dict:
    """从磁盘加载已保存的上传状态（服务器重启后恢复）。"""
    try:
        if _upload_status_file.exists():
            data = json.loads(_upload_status_file.read_text(encoding="utf-8"))
            # 只恢复终态（success/failed），processing 状态不恢复（让重新处理）
            restored = {k: v for k, v in data.items() if v.get("status") in ("success", "failed")}
            if restored:
                print(f"[_upload_status] 从磁盘恢复 {len(restored)} 条终态记录")
            return restored
    except Exception as e:
        print(f"[_upload_status] 恢复失败: {e}")
    return {}

def _save_upload_status():
    """将当前所有终态写入磁盘。"""
    try:
        # 只持久化终态，不持久化 processing（防止重启后状态卡死）
        to_save = {k: v for k, v in _upload_status.items() if v.get("status") in ("success", "failed")}
        _upload_status_file.write_text(json.dumps(to_save, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        print(f"[_upload_status] 持久化失败: {e}")

_upload_status: dict[str, dict] = _load_upload_status()
_upload_status_lock = threading.Lock()
# 每个 doc_id 一把锁，保证只有一个线程对该文件进行向量化
_vectorize_locks: dict[str, threading.Lock] = {}
_vectorize_locks_lock = threading.Lock()   # 保护 _vectorize_locks 字典


def _magic_matches(ext: str, content: bytes) -> bool:
    """Check the leading bytes for formats where a signature is well defined.

    Formats without a reliable magic number (``.md``, ``.txt``, ``.xls``) are
    accepted; the point of this gate is to reject an executable or an archive
    renamed to ``.pdf``, not to build a full DLP engine.
    """
    signatures = {
        ".pdf": (b"%PDF-",),
        ".png": (b"\x89PNG\r\n\x1a\n",),
        ".jpg": (b"\xff\xd8\xff",),
        ".jpeg": (b"\xff\xd8\xff",),
        ".gif": (b"GIF87a", b"GIF89a"),
        ".webp": (b"RIFF",),
        ".docx": (b"PK\x03\x04",),
        ".xlsx": (b"PK\x03\x04",),
        ".pptx": (b"PK\x03\x04",),
        ".doc": (b"\xd0\xcf\x11\xe0",),
    }
    expected = signatures.get(ext)
    if not expected:
        return True
    return content.startswith(expected)


def _grant_classification(requested, principal, doc_id: str) -> str:
    """Clamp the requested classification to the uploader's ceiling."""
    from security_policy import ROLE_UPLOAD_CEILING, CLASSIFICATION_LEVEL, _norm_classification

    wanted = _norm_classification(requested)
    if principal is None:
        return "internal"
    ceiling = ROLE_UPLOAD_CEILING[principal.role]
    if CLASSIFICATION_LEVEL[wanted] > CLASSIFICATION_LEVEL[ceiling]:
        print(
            f"[upload] {doc_id} 分类降级：{wanted} → {ceiling}（上传者 {principal.username}/{principal.role}）",
            flush=True,
        )
        return ceiling
    return wanted


def _bg_vectorize(file_path, doc_id, original_name, classification="internal", owner=None):
    """后台线程：向量化，成功/失败写入 _upload_status。"""
    import sys, traceback as _tb
    # ── 获取 per-doc-id 独占锁 ──
    with _vectorize_locks_lock:
        if doc_id not in _vectorize_locks:
            _vectorize_locks[doc_id] = threading.Lock()
        doc_lock = _vectorize_locks[doc_id]
        print(f"[_bg_vectorize] thread={threading.current_thread().name} got doc_lock for {doc_id}", flush=True)
    acquired = doc_lock.acquire(blocking=False)
    if not acquired:
        # 另一个线程已在向量化中，阻塞等待其完成
        doc_lock.acquire()
        # 等锁释放后，检查状态——可能已是 success/failed（由其他线程处理）
        with _upload_status_lock:
            status = _upload_status.get(doc_id, {}).get("status")
        print(f"[_bg_vectorize] thread={threading.current_thread().name} waited and found status={status} for {doc_id}", flush=True)
        doc_lock.release()
        if status == "success":
            print(f"[_bg_vectorize] thread={threading.current_thread().name} SKIP (already done) doc_id={doc_id}", flush=True)
            return
        # 如果状态不是 success（比如是 failed 或没有），仍需继续处理
        print(f"[_bg_vectorize] thread={threading.current_thread().name} proceeding despite wait (status={status}) doc_id={doc_id}", flush=True)
    try:
        # 再次检查状态（可能在等待期间已由其他线程处理完成）
        with _upload_status_lock:
            status = _upload_status.get(doc_id, {}).get("status")
        if status == "success":
            print(f"[_bg_vectorize] thread={threading.current_thread().name} SKIP (already success) doc_id={doc_id}", flush=True)
            return
        with _upload_status_lock:
            _upload_status[doc_id] = {"status": "processing", "chunks": 0, "error": ""}
        print(f"[_bg_vectorize] thread={threading.current_thread().name} calling vectorize_document for {doc_id}", flush=True)
        sys.stderr.write(f"[_bg_vectorize] thread={threading.current_thread().name} calling vectorize_document for {doc_id}\n"); sys.stderr.flush()
        result = vectorize_document(
            file_path,
            original_name=original_name,
            classification=classification,
            owner=owner,
        )
        print(f"[_bg_vectorize] thread={threading.current_thread().name} SUCCESS doc_id={doc_id} chunks={result.get('chunks', 0)}", flush=True)
        sys.stderr.write(f"[_bg_vectorize] thread={threading.current_thread().name} SUCCESS doc_id={doc_id} chunks={result.get('chunks', 0)}\n"); sys.stderr.flush()
        with _upload_status_lock:
            _upload_status[doc_id] = {
                "status": "success",
                "chunks": result.get("chunks", 0),
                "error": ""
            }
    except Exception as e:
        print(f"[_bg_vectorize] thread={threading.current_thread().name} EXCEPTION doc_id={doc_id}: {e}", flush=True)
        sys.stderr.write(f"[_bg_vectorize] thread={threading.current_thread().name} EXCEPTION doc_id={doc_id}: {e}\n"); sys.stderr.flush()
        _tb.print_exc()
        with _upload_status_lock:
            _upload_status[doc_id] = {"status": "failed", "chunks": 0, "error": str(e)}
    finally:
        doc_lock.release()
        _save_upload_status()


def _bg_vectorize_batch(dest_doc, filename, doc_id=None):
    """batch_upload 专用：写 _upload_status[doc_id]，避免循环导入 documents。

    key 必须与单文件上传一致（内容 SHA-256 派生的 doc_id），否则同一文件走两条
    上传路径会各自记一份状态，重复检测永远不命中。
    """
    import traceback as _tb
    import threading
    key = doc_id or filename
    try:
        print(f"[_bg_vectorize_batch][{threading.current_thread().name}] START key={key} file={dest_doc}")
        with _upload_status_lock:
            _upload_status[key] = {"status": "processing", "chunks": 0, "error": ""}
        print(f"[_bg_vectorize_batch][{threading.current_thread().name}] calling vectorize_document for {key}")
        # original_name 不传会让标题变成盘上的文件名（哈希 id），所以必须显式给原名
        result = vectorize_document(dest_doc, original_name=filename)
        print(f"[_bg_vectorize_batch][{threading.current_thread().name}] SUCCESS key={key} chunks={result.get('chunks', 0)}")
        with _upload_status_lock:
            _upload_status[key] = {"status": "success", "chunks": result.get("chunks", 0), "error": ""}
    except Exception as e:
        print(f"[_bg_vectorize_batch][{threading.current_thread().name}] EXCEPTION key={key}: {e}")
        _tb.print_exc()
        with _upload_status_lock:
            _upload_status[key] = {"status": "failed", "chunks": 0, "error": str(e)}
    finally:
        _save_upload_status()


@router.get("/api/docs/upload/status/{doc_id}", name="查询单文件上传状态")
async def get_upload_status(doc_id: str):
    """查询异步向量化进度。"""
    with _upload_status_lock:
        s = _upload_status.get(doc_id, {"status": "not_found"})
    if s["status"] == "not_found":
        return JSONResponse(status_code=404, content={"detail": "任务不存在或已超时"})
    return {"doc_id": doc_id, **s}


@router.post("/api/docs/upload", name="上传文档")
async def upload_document(
    file: UploadFile = File(...),  # 大小校验在函数体内执行（File() 不支持 max_size）  # noqa: B008
    classification: str = "internal",
):
    """
    Upload and process a document (PDF/TXT/MD/DOCX), max 50MB.
    Vectorization runs asynchronously in background; poll GET /api/docs/upload/status/{doc_id}.

    `classification` must not exceed the uploader's clearance; a higher value is
    downgraded and the event is recorded rather than silently accepted.
    """
    if not file.filename:
        return JSONResponse(status_code=400, content={"detail": "未提供文件名"})

    ext = os.path.splitext(file.filename)[1].lower()
    allowed = {".pdf", ".txt", ".md", ".docx", ".doc",
               ".xlsx", ".xls", ".pptx",
               ".png", ".jpg", ".jpeg", ".gif", ".webp"}
    if ext not in allowed:
        return JSONResponse(status_code=400,
                            content={"detail": f"不支持的文件类型: {ext}，支持: pdf, txt, md, docx, xlsx, xls, pptx"})

    # ── 幂等检查：基于文件内容 SHA-256 识别重复上传 ──
    # 不能用内置 hash()：它按进程随机加盐，重启后 doc_id 全部变化。
    try:
        content = await _read_upload_bounded(file)
    except _UploadTooLarge:
        return JSONResponse(
            status_code=413,
            content={"detail": f"文件超过上限 {MAX_UPLOAD_BYTES // 1024 // 1024}MB"},
        )
    file_size = len(content)

    # ── 内容嗅探：扩展名可伪造，必须校验魔数 ──
    if not _magic_matches(ext, content):
        return JSONResponse(
            status_code=400,
            content={"detail": f"文件内容与扩展名 {ext} 不符，已拒绝"},
        )

    content_hash = hashlib.sha256(content).hexdigest()
    hash_based_doc_id = f"{content_hash[:32]}{ext}"
    dest_path = DOCUMENTS_DIR / hash_based_doc_id

    # 原子化检查 + 写入 processing 状态，防止并发 race condition
    with _upload_status_lock:
        existing = _upload_status.get(hash_based_doc_id)
        if dest_path.exists() and existing and existing.get("status") == "success":
            return {
                "doc_id": hash_based_doc_id,
                "doc_title": file.filename,
                "file_size": file_size,
                "status": "success"
            }
        if dest_path.exists() and existing and existing.get("status") == "processing":
            return {
                "doc_id": hash_based_doc_id,
                "doc_title": file.filename,
                "file_size": file_size,
                "status": "processing"
            }
        if dest_path.exists() and existing and existing.get("status") == "failed":
            # 重试：删除旧记录，重新开始
            del _upload_status[hash_based_doc_id]
        # 第一个请求：原子地标记为 processing 并启动线程，拦住后续并发请求
        _upload_status[hash_based_doc_id] = {"status": "processing", "chunks": 0, "error": ""}

        # 文件写入在锁内完成（内容已读入内存，写入很快），然后启动线程
        file_id = str(uuid.uuid4())
        safe_name = f"{file_id}{ext}"
        file_path = UPLOAD_DIR / safe_name
        file_path.write_bytes(content)
        if str(file_path) != str(dest_path):
            import shutil
            shutil.copy2(file_path, dest_path)

        from security import current_principal

        principal = current_principal()
        owner = principal.username if principal else "system"
        granted = _grant_classification(classification, principal, hash_based_doc_id)

        # 在锁内提交到有界线程池，保证同一 doc_id 不会同时启动两个向量化任务
        try:
            task_pool.submit(
                _bg_vectorize,
                dest_path, hash_based_doc_id, file.filename, granted, owner,
            )
        except task_pool.QueueFull as exc:
            _upload_status[hash_based_doc_id] = {
                "status": "failed", "chunks": 0, "error": str(exc),
            }
            return JSONResponse(
                status_code=503,
                headers={"Retry-After": "30"},
                content={"detail": "服务繁忙，请稍后重试"},
            )
        return {
            "doc_id": hash_based_doc_id,
            "doc_title": file.filename,
            "file_size": file_size,
            "status": "processing"
        }

    # 写入临时文件（最终路径由后台线程复制到 DOCUMENTS_DIR）
    file_id = str(uuid.uuid4())
    safe_name = f"{file_id}{ext}"
    file_path = UPLOAD_DIR / safe_name
    file_path.write_bytes(content)

    # 如果目标路径不同（内容 hash 不同于当前 UUID），则复制；否则直接用 file_path
    if str(file_path) != str(dest_path):
        import shutil
        shutil.copy2(file_path, dest_path)

    # 异步向量化（后台线程，不阻塞 worker）
    # doc_id 用 hash_based_doc_id，同一内容永远使用相同 doc_id（幂等 key）
    try:
        task_pool.submit(_bg_vectorize, dest_path, hash_based_doc_id, file.filename)
    except task_pool.QueueFull:
        return JSONResponse(
            status_code=503,
            headers={"Retry-After": "30"},
            content={"detail": "服务繁忙，请稍后重试"},
        )

    # 立即返回，前端轮询状态
    return {
        "doc_id": hash_based_doc_id,
        "doc_title": file.filename,
        "file_size": file_size,
        "status": "processing"
    }



# ── 删除 ────────────────────────────────────────────────
@router.delete("/api/docs/{doc_id}", name="删除文档")
async def delete_document(doc_id: str):
    """删除文档（从 Qdrant 删除所有关联 chunks）"""
    try:
        client = get_qdrant_client()
        deleted = 0
        offset = None
        while True:
            results, offset = client.scroll(
                collection_name=COLLECTION_NAME,
                scroll_filter={"must": [{"key": "doc_id", "match": {"value": doc_id}}]},
                limit=100, with_payload=False, with_vectors=False
            )
            if not results:
                break
            ids = [r.id for r in results]
            client.delete(collection_name=COLLECTION_NAME, points=ids)
            deleted += len(ids)
            if offset is None or not results:
                break

        for fname in os.listdir(UPLOAD_DIR):
            if fname.startswith(doc_id):
                try:
                    (UPLOAD_DIR / fname).unlink()
                except Exception:  # noqa: S110
                    pass

        return {"doc_id": doc_id, "deleted_chunks": deleted}
    except Exception:
        import traceback; traceback.print_exc()
        return JSONResponse(status_code=500, content={"detail": str(sys.exc_info()[1])})


# ── 下载 ────────────────────────────────────────────────
@router.get("/api/docs/{doc_id}/download", name="下载文档")
async def download_doc(doc_id: str):
    """Download a document by doc_id (source / filename in DOCUMENTS_DIR)."""
    from config import DOCUMENTS_DIR
    # doc_id must be a plain filename under DOCUMENTS_DIR — reject path traversal
    if ".." in doc_id or "/" in doc_id or "\\" in doc_id or doc_id.startswith("."):
        return JSONResponse(status_code=400, content={"detail": "无效的文件名"})
    # Only allow safe extensions
    safe_exts = {".pdf", ".txt", ".md", ".docx", ".doc",
                ".xlsx", ".xls", ".pptx",
                ".png", ".jpg", ".jpeg", ".gif", ".webp"}
    ext = Path(doc_id).suffix.lower()
    if ext not in safe_exts:
        return JSONResponse(status_code=400, content={"detail": f"不支持的文件类型: {ext}"})
    candidate = DOCUMENTS_DIR / doc_id
    # Must be inside DOCUMENTS_DIR (no symlink escape)
    if not candidate.is_file() or not candidate.resolve().parent == DOCUMENTS_DIR.resolve():
        return JSONResponse(status_code=404, content={"detail": "文件不存在"})
    mime_map = {
        ".pdf": "application/pdf",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".txt": "text/plain",
        ".md": "text/markdown",
        ".doc": "application/msword",
    }
    return FileResponse(
        str(candidate),
        filename=doc_id,
        media_type=mime_map.get(ext, "application/octet-stream")
    )
