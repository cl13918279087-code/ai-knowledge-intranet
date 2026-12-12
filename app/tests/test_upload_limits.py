"""上传大小上限与有界任务池的行为验证。

两个曾经的漏洞：
1. `File(..., max_size=...)` 是非法参数，被 FastAPI 忽略 —— 50MB 限制从未生效；
2. 每个上传起一个裸线程 —— 并发上传线性涨线程，无上限。
"""
from __future__ import annotations

import asyncio
import sys
import threading
import time
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR / "src"))

import task_pool  # noqa: E402
from routers import documents as docs_router  # noqa: E402


class _FakeUpload:
    """最小 UploadFile 替身：只实现 read(size)。"""

    def __init__(self, total_bytes: int, chunk: int = 1024):
        self.remaining = total_bytes
        self.chunk = chunk

    async def read(self, size: int = -1) -> bytes:
        if self.remaining <= 0:
            return b""
        n = min(self.remaining, self.chunk if size in (-1, None) else min(size, self.chunk))
        self.remaining -= n
        return b"x" * n


def test_bounded_read_accepts_under_limit():
    data = asyncio.run(docs_router._read_upload_bounded(_FakeUpload(3000), limit=4096))
    assert len(data) == 3000


def test_bounded_read_rejects_over_limit():
    with pytest.raises(docs_router._UploadTooLarge):
        asyncio.run(docs_router._read_upload_bounded(_FakeUpload(10_000), limit=4096))


def test_bounded_read_stops_early():
    """超限必须立刻中止，不能把整个大文件读完再判断。"""
    upload = _FakeUpload(10_000_000, chunk=1000)
    with pytest.raises(docs_router._UploadTooLarge):
        asyncio.run(docs_router._read_upload_bounded(upload, limit=4096))
    assert upload.remaining > 9_000_000, "读取未提前终止"


def test_pool_rejects_when_queue_full(monkeypatch):
    release = threading.Event()

    def _block():
        release.wait(5)

    monkeypatch.setattr(task_pool, "MAX_PENDING", 2)
    monkeypatch.setattr(task_pool, "_pending", 0)
    try:
        task_pool.submit(_block)
        task_pool.submit(_block)
        with pytest.raises(task_pool.QueueFull):
            task_pool.submit(_block)
    finally:
        release.set()
        time.sleep(0.1)


def test_pool_pending_returns_to_zero():
    task_pool.submit(lambda: None).result(timeout=5)
    deadline = time.time() + 2
    while time.time() < deadline and task_pool.stats()["pending"] > 0:
        time.sleep(0.02)
    assert task_pool.stats()["pending"] == 0
