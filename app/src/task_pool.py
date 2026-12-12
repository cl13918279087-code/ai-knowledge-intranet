"""有界后台任务池。

原先每个上传请求起一个裸 `threading.Thread`，并发上传即线性增加线程，
内存与句柄无上限。这里改用固定大小线程池 + 有界排队：队列满时立刻拒绝，
让调用方收到 503，而不是把进程拖死。

环境变量：
    AIKB_VECTORIZE_WORKERS  线程数，默认 2（嵌入模型吃 CPU，线程多也无益）
    AIKB_VECTORIZE_QUEUE    允许排队的任务数上限，默认 16
"""
from __future__ import annotations

import os
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable


class QueueFull(Exception):
    """排队任务已满，调用方应返回 503 并提示稍后重试。"""


MAX_WORKERS = max(1, int(os.environ.get("AIKB_VECTORIZE_WORKERS", "2")))
MAX_PENDING = max(1, int(os.environ.get("AIKB_VECTORIZE_QUEUE", "16")))

_pool = ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix="aikb-worker")
_lock = threading.Lock()
_pending = 0


def stats() -> dict:
    with _lock:
        return {"workers": MAX_WORKERS, "queue_limit": MAX_PENDING, "pending": _pending}


def submit(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Future:
    """提交任务。队列满时抛 QueueFull，调用方必须处理。"""
    global _pending
    with _lock:
        if _pending >= MAX_PENDING:
            raise QueueFull(f"后台任务队列已满（{_pending}/{MAX_PENDING}）")
        _pending += 1

    def _wrapped() -> Any:
        global _pending
        try:
            return fn(*args, **kwargs)
        finally:
            with _lock:
                _pending -= 1

    return _pool.submit(_wrapped)


def shutdown(wait: bool = False) -> None:
    _pool.shutdown(wait=wait)
