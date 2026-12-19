"""security.py — authentication, authorization and audit middleware.

Fail-closed by default:
- A request to an unmapped endpoint is refused with 403, not allowed.
- A missing or invalid token is refused with 401, not downgraded to anonymous.
- Every state-changing request and every retrieval request is written to an
  append-only JSONL audit sink under ``$AIKB_HOME/logs/audit.log``.

Set ``AIKB_AUTH_MODE=permissive`` only for isolated local development. In that
mode a request without a token is treated as a viewer and the fact is logged at
WARNING on every request, so the downgrade can never be silent.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from contextvars import ContextVar
from pathlib import Path
from typing import Optional

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from security_policy import (
    Principal,
    authorize,
    is_public,
    resolve_policy,
)

logger = logging.getLogger(__name__)

AUTH_MODE = os.environ.get("AIKB_AUTH_MODE", "strict").strip().lower()
AUDIT_ENABLED = os.environ.get("AIKB_AUDIT_ENABLED", "true").strip().lower() == "true"
AUDIT_MAX_BYTES = int(os.environ.get("AIKB_AUDIT_MAX_BYTES", str(20 * 1024 * 1024)))

# Identity of the current request, readable from retrieval code without
# threading a parameter through 45 call sites.
_current_principal: ContextVar[Optional[Principal]] = ContextVar("aikb_principal", default=None)


def current_principal() -> Optional[Principal]:
    return _current_principal.get()


def set_current_principal(principal: Optional[Principal]):
    return _current_principal.set(principal)


def reset_current_principal(token) -> None:
    try:
        _current_principal.reset(token)
    except (ValueError, LookupError):
        _current_principal.set(None)


# ---------------------------------------------------------------------------
# Audit sink
# ---------------------------------------------------------------------------

_audit_lock = threading.Lock()
# 链尾哈希缓存在进程内，避免每写一条都回溯整个文件。
# ⚠ 缓存必须与它所属的日志路径绑定：audit_path() 每次按 AIKB_HOME 现算，
# 同一个进程里可能先后写到不同文件（测试切 HOME、轮转、多实例调试）。
# 只缓存哈希不缓存路径，切换后就会把"别的文件"的链尾当作本文件的前驱，
# 在真实日志里留下一条永远对不上的 prev_hash（2026-12-19 实锤，见测试报告 F2）。
_last_hash: Optional[str] = None
_last_hash_path: Optional[str] = None
_HASH_FIELD_PREV = "prev_hash"
_HASH_FIELD_SELF = "entry_hash"


def audit_path() -> Path:
    base = os.environ.get("AIKB_HOME")
    root = Path(base).expanduser() if base else Path.home() / "AIKnowledgeBase"
    return root / "logs" / "audit.log"


def _canonical_hash(record: dict) -> str:
    """对记录做规范化序列化后取 SHA-256，字段顺序不影响结果。"""
    canonical = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _tail_hash(path: Path) -> str:
    """读取已有日志最后一条的 entry_hash；文件不存在或为空返回空串。"""
    try:
        if not path.exists() or path.stat().st_size == 0:
            return ""
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            # 最后一行通常不到 1KB，多读一点确保拿到完整行
            back = min(size, 64 * 1024)
            fh.seek(size - back)
            chunk = fh.read().decode("utf-8", errors="replace")
        for line in reversed([ln for ln in chunk.splitlines() if ln.strip()]):
            try:
                return str(json.loads(line).get(_HASH_FIELD_SELF, ""))
            except json.JSONDecodeError:
                continue
        return ""
    except Exception:  # pragma: no cover - defensive
        return ""


def write_audit(entry: dict) -> None:
    """Append one JSON line chained to the previous entry.

    每条记录带 ``prev_hash`` 与 ``entry_hash``，形成哈希链：删改中间任意一条，
    后续记录的 prev_hash 就对不上。这不能阻止有写权限的人重建整条链，但能
    让"改一条不影响其他"的顺手修改留下痕迹，配合异地归档即可发现篡改。

    Never raises: auditing must not break serving.
    """
    global _last_hash, _last_hash_path
    if not AUDIT_ENABLED:
        return
    try:
        path = audit_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with _audit_lock:
            key = str(path)
            # 换文件必须重新取链尾，否则缓存里的哈希属于另一个文件。
            if _last_hash is None or _last_hash_path != key:
                _last_hash = _tail_hash(path)
                _last_hash_path = key
            record = dict(entry)
            record[_HASH_FIELD_PREV] = _last_hash
            record[_HASH_FIELD_SELF] = _canonical_hash(record)
            line = json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(line)
            _last_hash = str(record[_HASH_FIELD_SELF])
    except Exception:  # pragma: no cover - defensive
        logger.warning("audit write failed", exc_info=True)


def verify_audit_chain(path: Optional[Path] = None) -> tuple:
    """校验审计日志哈希链。返回 (是否完整, 断链行号, 说明)。

    第 1 条记录的 prev_hash 视为锚点（轮转后它指向前一个文件的链尾），
    从第 2 条开始逐条比对。
    """
    target = Path(path) if path else audit_path()
    if not target.exists():
        return (True, 0, "日志不存在，视为空链")
    prev = None
    with open(target, "r", encoding="utf-8") as fh:
        for lineno, raw in enumerate(fh, start=1):
            raw = raw.strip()
            if not raw:
                continue
            try:
                record = json.loads(raw)
            except json.JSONDecodeError:
                return (False, lineno, "记录不是合法 JSON")
            claimed = record.get(_HASH_FIELD_SELF)
            body = {k: v for k, v in record.items() if k != _HASH_FIELD_SELF}
            if _canonical_hash(body) != claimed:
                return (False, lineno, "记录内容与 entry_hash 不符（被改动）")
            if prev is not None and record.get(_HASH_FIELD_PREV) != prev:
                return (False, lineno, "prev_hash 与上一条不衔接（中间被删除或插入）")
            prev = claimed
    return (True, 0, "哈希链完整")


def _rotate_if_needed() -> None:
    """轮转：旧文件改名后新文件从头开始，链尾缓存必须一起清掉。"""
    global _last_hash, _last_hash_path
    try:
        path = audit_path()
        if path.exists() and path.stat().st_size > AUDIT_MAX_BYTES:
            path.replace(path.with_suffix(".log.1"))
            # 新文件的第一条是链锚点（prev_hash 为空），不能沿用旧文件的链尾，
            # 否则旧文件被归档后，新文件首条就指向一份查不到的记录。
            with _audit_lock:
                _last_hash = None
                _last_hash_path = None
    except Exception:  # pragma: no cover
        logger.warning("audit rotate failed", exc_info=True)


# ---------------------------------------------------------------------------
# Token handling
# ---------------------------------------------------------------------------


def _bearer_token(request: Request) -> Optional[str]:
    header = request.headers.get("authorization") or ""
    if header.lower().startswith("bearer "):
        return header[7:].strip() or None
    # Browser clients that cannot set headers use a cookie.
    return request.cookies.get("aikb_token") or None


def _principal_from_token(token: str) -> Optional[Principal]:
    try:
        from auth import JWTManager, token_still_valid  # imported lazily: needs PyJWT
    except Exception:
        logger.error("auth module unavailable; cannot validate token")
        return None
    try:
        data = JWTManager.decode_token(token)
    except Exception:
        return None
    # 无状态 JWT 无法自行失效；这里必须再比对令牌版本，否则改密/降权后
    # 旧令牌仍能穿过中间件。
    try:
        if not token_still_valid(data):
            return None
    except Exception:
        logger.error("token version check failed; denying")
        return None
    return Principal(username=data.username, role=data.role.value)


def verified_principal(request: Request) -> Optional[Principal]:
    """校验请求携带的令牌并返回主体；无效一律返回 None。

    其它中间件（限流）需要知道"这个请求到底是不是已认证用户"。判断依据必须是
    **验过的令牌**，不能是"有没有 Authorization 头"——否则匿名用户随手写一行
    `Authorization: Bearer x` 就能拿到认证用户的配额。
    """
    token = _bearer_token(request)
    if not token:
        return None
    return _principal_from_token(token)


def _should_audit(method: str, path: str) -> bool:
    if method.upper() in {"POST", "PUT", "PATCH", "DELETE"}:
        return True
    return path.startswith(("/api/search", "/api/qa", "/api/chat", "/api/files", "/api/audit"))


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


# ---------------------------------------------------------------------------
# Middleware
# ---------------------------------------------------------------------------


class SecurityMiddleware(BaseHTTPMiddleware):
    """Authentication + authorization + audit in one pass."""

    async def dispatch(self, request: Request, call_next):
        method = request.method.upper()
        path = request.url.path

        # Health and documentation are public; nothing else is.
        if is_public(method, path):
            response = await call_next(request)
            return response

        principal: Optional[Principal] = None
        token = _bearer_token(request)
        if token:
            principal = _principal_from_token(token)
            if principal is None:
                return self._deny(request, 401, "UNAUTHENTICATED", "invalid or expired token", principal=None)

        if principal is None:
            if AUTH_MODE == "permissive" and os.environ.get("AIKB_ALLOW_ANONYMOUS") == "1":
                principal = Principal(username="anonymous", role="viewer", auth_method="permissive")
                logger.warning(
                    "PERMISSIVE MODE: anonymous viewer request %s %s", method, path
                )
            else:
                return self._deny(request, 401, "UNAUTHENTICATED", "missing bearer token", principal=None)

        allowed, reason = authorize(principal, method, path)
        if not allowed:
            status = 403 if reason != "UNAUTHENTICATED" else 401
            return self._deny(request, status, reason, None, principal=principal)

        rule = resolve_policy(method, path)
        if rule is None:
            logger.error("unmapped endpoint reached authorization: %s %s", method, path)
            return self._deny(request, 403, "ENDPOINT_NOT_MAPPED", None, principal=principal)

        token_ctx = set_current_principal(principal)
        request.state.principal = principal
        request.state.required_permission = rule.permission
        started = time.time()
        try:
            response = await call_next(request)
        finally:
            reset_current_principal(token_ctx)

        if _should_audit(method, path):
            _rotate_if_needed()
            write_audit(
                {
                    "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                    "user": principal.username,
                    "role": principal.role,
                    "auth": principal.auth_method,
                    "method": method,
                    "path": path,
                    "query": str(request.url.query)[:500],
                    "status": response.status_code,
                    "duration_ms": round((time.time() - started) * 1000, 1),
                    "ip": _client_ip(request),
                }
            )
        return response

    def _deny(
        self,
        request: Request,
        status: int,
        code: str,
        detail: Optional[str],
        principal: Optional[Principal],
    ):
        write_audit(
            {
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "user": principal.username if principal else "-",
                "role": principal.role if principal else "-",
                "method": request.method.upper(),
                "path": request.url.path,
                "status": status,
                "denied": code,
                "ip": _client_ip(request),
            }
        )
        return JSONResponse(
            status_code=status,
            content={
                "error": {
                    "code": code,
                    "message": detail or "request denied by access policy",
                }
            },
        )
