"""
routers/batch_upload.py — 批量文档上传
POST /api/docs/upload/batch       批量上传（异步）
GET  /api/docs/upload/jobs        任务列表
GET  /api/docs/upload/jobs/{id}   任务详情
DELETE /api/docs/upload/jobs/{id} 取消任务
"""
import hashlib
import uuid, time as _time, os, shutil, sys, traceback
from pathlib import Path
from fastapi import APIRouter, BackgroundTasks, UploadFile, File, HTTPException
from routers.documents import _read_upload_bounded, _UploadTooLarge
from fastapi.responses import JSONResponse

sys.path.insert(0, str(Path(__file__).parent.parent))
from config import UPLOAD_DIR, DOCUMENTS_DIR
from schemas import (
    JobListResponse, JobDetailResponse,
    FileStatus, UploadJob,
)

router = APIRouter(prefix="", tags=["批量上传"])

# ── 任务存储（内存）──────────────────────────────────────────────────────────
_jobs: dict[str, UploadJob] = {}

MAX_FILES_PER_BATCH = 100
MAX_FILE_SIZE = 50 * 1024 * 1024   # 50 MB
# 单批次总字节上限：100 个 50MB 文件等于 5GB 常驻内存，必须再加一道总闸。
MAX_BATCH_BYTES = int(os.environ.get("AIKB_MAX_BATCH_BYTES", str(200 * 1024 * 1024)))
ALLOWED_EXTS = {
    ".pdf", ".doc", ".docx", ".txt", ".md",
    ".xlsx", ".xls", ".pptx",
    ".png", ".jpg", ".jpeg", ".gif", ".webp",
}


def _validate_ext(filename: str) -> bool:
    ext = os.path.splitext(filename or "")[1].lower()
    return ext in ALLOWED_EXTS


def _doc_id_for(filename: str, content: bytes) -> str:
    """与单文件上传同一套约定：内容 SHA-256 截 32 位 + 扩展名。

    不能用文件名做 key：同名不同内容会互相覆盖状态，同内容不同名又会被当成两个
    文档重复向量化。也不能用内置 hash()，它按进程加盐，重启后 id 全变。
    """
    ext = os.path.splitext(filename or "")[1].lower()
    return f"{hashlib.sha256(content).hexdigest()[:32]}{ext}"


def _process_single_file(
    job: UploadJob,
    file_idx: int,
    filename: str,
    content: bytes,
):
    """
    后台线程处理单个文件：写入磁盘 + 向量化。
    content 已在上层从 UploadFile 读取，不依赖 FastAPI 请求上下文。
    """

    file_status = job.files[file_idx]
    doc_id = _doc_id_for(filename, content)

    import threading as _threading
    print(f"[_process_single_file][{_threading.current_thread().name}] START idx={file_idx} filename={filename} doc_id={doc_id}")

    # ── 幂等检查：已在向量化中或已完成，跳过 ────────────────────
    from routers.documents import _upload_status, _upload_status_lock
    with _upload_status_lock:
        existing = _upload_status.get(doc_id)
    if existing and existing.get("status") in ("processing", "success"):
        print(f"[_process_single_file][{_threading.current_thread().name}] SKIP (idempotent) doc_id={doc_id} status={existing.get('status')}")
        # get() 的静态类型是 Any | None，这里落到的字段是 str，需要兜一层
        _status = str(existing.get("status"))
        file_status.upload_status = _status
        file_status.vectorize_status = _status
        file_status.doc_id = doc_id
        return

    try:
        # ── 1. 写 UPLOAD_DIR ─────────────────────────────────
        file_status.upload_status = "uploading"
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        safe_name = f"{uuid.uuid4().hex}_{filename}"
        dest = UPLOAD_DIR / safe_name
        dest.write_bytes(content)
        file_status.file_size = len(content)
        print(f"[_process_single_file][{_threading.current_thread().name}] wrote file idx={file_idx} size={len(content)}")

        # ── 2. 复制到 DOCUMENTS_DIR（用 doc_id 作文件名，与单文件上传一致）──
        dest_doc = DOCUMENTS_DIR / doc_id
        dest_doc.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(dest, dest_doc)
        print(f"[_process_single_file][{_threading.current_thread().name}] copied to DOCUMENTS_DIR idx={file_idx} as {doc_id}")

        # ── 3. 向量化（通过 BackgroundTasks 异步执行）─────────
        file_status.upload_status = "processing"
        # 同步写入 _upload_status，让前端轮询能查到
        with _upload_status_lock:
            _upload_status[doc_id] = {"status": "processing", "chunks": 0, "error": ""}
        print(f"[_process_single_file][{_threading.current_thread().name}] calling _bg_vectorize_batch for {doc_id}")
        # 在同一线程同步调用（BackgroundTasks 已在 _process_batch 的线程中运行）
        from routers.documents import _bg_vectorize_batch
        _bg_vectorize_batch(dest_doc, filename, doc_id=doc_id)
        print(f"[_process_single_file][{_threading.current_thread().name}] _bg_vectorize_batch done for {doc_id}")

        # _bg_vectorize_batch 自己吃掉异常并把结果写进 _upload_status。这里必须回读，
        # 否则向量化失败的文件会被标成 success（磁盘上有文件、检索里没有）。
        with _upload_status_lock:
            final = dict(_upload_status.get(doc_id) or {})
        if final.get("status") == "success":
            file_status.upload_status = "success"
            file_status.vectorize_status = "success"
        elif final.get("status") == "failed":
            file_status.upload_status = "failed"
            file_status.vectorize_status = "failed"
            file_status.error_message = str(final.get("error") or "向量化失败")[:200]
        else:
            # 没有任何结果就是异常：不能当成成功
            file_status.upload_status = "failed"
            file_status.vectorize_status = "failed"
            file_status.error_message = f"向量化未返回结果（status={final.get('status')!r}）"
        file_status.doc_id = doc_id

    except Exception as e:
        tb = traceback.format_exc()
        print(f"[_process_single_file][{_threading.current_thread().name}] EXCEPTION file={filename}: {e}\n{tb}")
        file_status.upload_status = "failed"
        file_status.vectorize_status = "failed"
        file_status.error_message = str(e)[:200]


def _process_batch(job: UploadJob, collected: list):
    """
    后台线程处理所有文件（同步函数，供 to_thread 调用）。
    collected = [(filename: str, content: bytes), ...]
    """
    for i, (filename, content) in enumerate(collected):
        if job.status == "cancelled":
            for j in range(i, len(collected)):
                job.files[j].upload_status = "skipped"
                job.files[j].vectorize_status = "skipped"
            break
        _process_single_file(job, i, filename, content)
        job.updated_at = _time.time()

    # ── 最终状态 ──────────────────────────────────────────────
    if job.status != "cancelled":
        success = sum(1 for f in job.files if f.upload_status == "success")  # noqa: F841
        failed  = sum(1 for f in job.files if f.upload_status in ("failed", "skipped"))
        job.status = "completed" if failed == 0 else "partial_fail"
    job.updated_at = _time.time()


# ── 路由 ─────────────────────────────────────────────────────────────────────

@router.post("/api/docs/upload/batch")
async def batch_upload(
    bg: BackgroundTasks,
    files: list[UploadFile] = File(...),  # 大小校验在下方逐个执行（File() 不支持 max_size）  # noqa: B008
):
    """
    批量上传接口。
    立即返回 job_id，后台异步处理（文件内容在请求内全部读入内存）。
    """
    if not files:
        return JSONResponse(status_code=400,
                            content={"detail": "未提供文件"})

    if len(files) > MAX_FILES_PER_BATCH:
        return JSONResponse(status_code=400,
                            content={"detail": f"每次最多上传 {MAX_FILES_PER_BATCH} 个文件"})

    # ── 在请求上下文中读取所有文件内容 ────────────────────────
    collected: list[tuple[str, bytes]] = []
    rejected = []
    for f in files:
        fname = f.filename or "unnamed"
        if not _validate_ext(fname):
            rejected.append(fname)
            continue
        try:
            # 分块读取并强制上限，避免单个超大文件把整个批次拖垮
            content = await _read_upload_bounded(f)
        except _UploadTooLarge:
            rejected.append(f"{fname} (超过{MAX_FILE_SIZE // 1024 // 1024}MB)")
            continue
        except Exception as e:
            print(f"[BatchUpload] read error {fname}: {e}")
            rejected.append(fname)
            continue
        if len(content) > MAX_FILE_SIZE:
            rejected.append(f"{fname} (超过{MAX_FILE_SIZE // 1024 // 1024}MB)")
            continue
        if sum(len(c) for _, c in collected) + len(content) > MAX_BATCH_BYTES:
            rejected.append(f"{fname} (批次总量超过{MAX_BATCH_BYTES // 1024 // 1024}MB)")
            continue
        collected.append((fname, content))

    if not collected:
        return JSONResponse(status_code=400,
                            content={"detail": f"没有可上传的文件：{', '.join(rejected)}"})

    # ── 创建任务 ──────────────────────────────────────────────
    job_id = str(uuid.uuid4())
    now = _time.time()
    job = UploadJob(
        job_id=job_id,
        total_files=len(collected),
        status="pending",
        files=[FileStatus(filename=name, file_size=len(content)) for name, content in collected],
        created_at=now,
        updated_at=now,
    )
    _jobs[job_id] = job

    # ── 后台处理（sync 函数，FastAPI BackgroundTasks 会在线程池运行）
    bg.add_task(_process_batch, job, collected)

    resp = {
        "job_id": job_id,
        "total_files": len(collected),
        "status": "pending",
        "created_at": now,
    }
    if rejected:
        resp["rejected_files"] = rejected
    return JSONResponse(content=resp)


@router.get("/api/docs/upload/jobs")
async def list_jobs():
    """返回所有上传任务列表（最近 20 条，按创建时间倒序）"""
    jobs = []
    for j in sorted(_jobs.values(), key=lambda x: x.created_at, reverse=True)[:20]:
        success = sum(1 for f in j.files if f.upload_status == "success")
        fail    = sum(1 for f in j.files if f.upload_status in ("failed", "skipped"))
        pending = sum(1 for f in j.files
                      if f.upload_status in ("pending", "uploading", "processing"))
        jobs.append({
            "job_id": j.job_id,
            "total_files": j.total_files,
            "status": j.status,
            "success_count": success,
            "fail_count": fail,
            "pending_count": pending,
            "created_at": j.created_at,
        })
    return JobListResponse(jobs=jobs)


@router.get("/api/docs/upload/jobs/{job_id}")
async def get_job(job_id: str):
    """返回指定任务的详细状态"""
    job = _jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    return JobDetailResponse(
        job_id=job.job_id,
        total_files=job.total_files,
        status=job.status,
        files=job.files,
        created_at=job.created_at,
        updated_at=job.updated_at,
    )


@router.delete("/api/docs/upload/jobs/{job_id}")
async def cancel_job(job_id: str):
    """取消任务（已处理文件保留，剩余不再处理）"""
    job = _jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    if job.status in ("completed", "cancelled"):
        raise HTTPException(status_code=400, detail="任务已完成或已取消")
    job.status = "cancelled"
    job.updated_at = _time.time()
    return {"job_id": job_id, "status": "cancelled"}
