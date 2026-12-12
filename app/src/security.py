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


def audit_path() -> Path:
    base = os.environ.get("AIKB_HOME")
    root = Path(base).expanduser() if base else Path.home() / "AIKnowledgeBase"
    return root / "logs" / "audit.log"


def write_audit(entry: dict) -> None:
    """Append one JSON line. Never raises: auditing must not break serving."""
    if not AUDIT_ENABLED:
        return
    try:
        path = audit_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n"
        with _audit_lock:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(line)
    except Exception:  # pragma: no cover - defensive
        logger.warning("audit write failed", exc_info=True)


def _rotate_if_needed() -> None:
    try:
        path = audit_path()
        if path.exists() and path.stat().st_size > AUDIT_MAX_BYTES:
            path.replace(path.with_suffix(".log.1"))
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
