"""security_policy.py — fail-closed authorization policy.

Pure standard library. Importable without FastAPI, Qdrant or PyJWT so that the
policy can be unit-tested on any machine and audited in CI.

Design rules (bank intranet baseline):
1. Default deny. An endpoint that is not explicitly listed is refused, not opened.
2. Authentication never falls back to anonymous. There is no implicit viewer role.
3. Retrieval is filtered before it runs, using the caller's clearance and role.
4. Classification can only be lowered by an administrator, never by the uploader.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Dict, FrozenSet, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Roles and classifications
# ---------------------------------------------------------------------------

ROLES: Tuple[str, ...] = ("viewer", "editor", "admin")

ROLE_LEVEL: Dict[str, int] = {"viewer": 1, "editor": 2, "admin": 3}

# Permission matrix. Kept deliberately small and explicit.
ROLE_PERMISSIONS: Dict[str, Dict[str, bool]] = {
    "admin": {
        "can_search": True,
        "can_upload": True,
        "can_update": True,
        "can_delete": True,
        "can_download": True,
        "can_manage_users": True,
        "can_read_audit": True,
    },
    "editor": {
        "can_search": True,
        "can_upload": True,
        "can_update": True,
        "can_delete": False,
        "can_download": True,
        "can_manage_users": False,
        "can_read_audit": False,
    },
    "viewer": {
        "can_search": True,
        "can_upload": False,
        "can_update": False,
        "can_delete": False,
        "can_download": True,
        "can_manage_users": False,
        "can_read_audit": False,
    },
}

CLASSIFICATIONS: Tuple[str, ...] = ("public", "internal", "confidential", "restricted")

CLASSIFICATION_LEVEL: Dict[str, int] = {
    "public": 0,
    "internal": 1,
    "confidential": 2,
    "restricted": 3,
}

# Highest classification each role may retrieve.
ROLE_CLEARANCE: Dict[str, str] = {
    "viewer": "internal",
    "editor": "confidential",
    "admin": "restricted",
}

# Highest classification each role may assign at upload time.
ROLE_UPLOAD_CEILING: Dict[str, str] = {
    "viewer": "public",
    "editor": "confidential",
    "admin": "restricted",
}

DEFAULT_CLASSIFICATION = os.environ.get("AIKB_DEFAULT_CLASSIFICATION", "internal").lower()

# ACL tag attached to every chunk; "*" means "any authenticated role".
ACL_ANY = "*"


def _norm_classification(value: Optional[str]) -> str:
    value = (value or DEFAULT_CLASSIFICATION).strip().lower()
    return value if value in CLASSIFICATION_LEVEL else DEFAULT_CLASSIFICATION


# ---------------------------------------------------------------------------
# Principal
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Principal:
    """Authenticated caller. `role` must be one of ROLES."""

    username: str
    role: str = "viewer"
    auth_method: str = "jwt"

    def __post_init__(self) -> None:
        if self.role not in ROLES:
            raise ValueError(f"unknown role: {self.role!r}")

    @property
    def level(self) -> int:
        return ROLE_LEVEL[self.role]

    @property
    def clearance(self) -> str:
        return ROLE_CLEARANCE[self.role]

    @property
    def clearance_level(self) -> int:
        return CLASSIFICATION_LEVEL[self.clearance]

    def has(self, permission: str) -> bool:
        return ROLE_PERMISSIONS.get(self.role, {}).get(permission, False)

    def can_assign(self, classification: str) -> bool:
        ceiling = ROLE_UPLOAD_CEILING[self.role]
        return (
            CLASSIFICATION_LEVEL[_norm_classification(classification)]
            <= CLASSIFICATION_LEVEL[ceiling]
        )

    def readable_classifications(self) -> List[str]:
        ceiling = self.clearance_level
        return [c for c in CLASSIFICATIONS if CLASSIFICATION_LEVEL[c] <= ceiling]

    def to_dict(self) -> Dict[str, str]:
        return {"username": self.username, "role": self.role, "auth_method": self.auth_method}


ANONYMOUS: Optional[Principal] = None


# ---------------------------------------------------------------------------
# Endpoint policy
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PolicyRule:
    method: str
    prefix: str
    permission: Optional[str] = None  # None => authentication only

    def matches(self, method: str, path: str) -> bool:
        if self.method not in ("*", method):
            return False
        if self.prefix.endswith("*"):
            return path.startswith(self.prefix[:-1])
        return path == self.prefix or path.startswith(self.prefix.rstrip("/") + "/")


# Public endpoints: health probes, login, docs, and the static frontend.
PUBLIC_ENDPOINTS: FrozenSet[Tuple[str, str]] = frozenset(
    {
        ("GET", "/api/health"),
        # 根路径：PUBLIC_PREFIXES 里写了 ("/") 但 is_public() 会跳过 "p != \"/\""，
        # 两边矛盾导致裸域名访问永远 403（“端点未登记”）。这里按声明的意图登记。
        ("GET", "/"),
        ("GET", "/api/version"),
        ("POST", "/api/auth/login"),
        ("POST", "/api/auth/refresh"),
        # 注册是否真正放行由 AuthConfig.ALLOW_REGISTER 决定（默认关闭）；
        # 这里必须登记为公开，否则端点永远不可达，开关形同虚设。
        ("POST", "/api/auth/register"),
    }
)

PUBLIC_PREFIXES: Tuple[Tuple[str, str], ...] = (
    ("GET", "/docs"),
    ("GET", "/redoc"),
    ("GET", "/openapi.json"),
    ("GET", "/static/"),
    ("GET", "/favicon.ico"),
    ("GET", "/"),
    ("GET", "/wecom/receive"),   # 企业微信回调，签名在 handler 内校验
    ("POST", "/wecom/receive"),
)

# Ordered: exact/longest-prefix wins, but every rule is explicit.
POLICY_RULES: Tuple[PolicyRule, ...] = (
    # --- identity ---
    PolicyRule("GET", "/api/auth/me", None),
    PolicyRule("POST", "/api/auth/change-password", None),
    PolicyRule("GET", "/api/auth/users", "can_manage_users"),
    PolicyRule("POST", "/api/auth/users", "can_manage_users"),
    PolicyRule("DELETE", "/api/auth/users", "can_manage_users"),
    # --- retrieval ---
    PolicyRule("POST", "/api/search", "can_search"),
    PolicyRule("GET", "/api/search", "can_search"),
    PolicyRule("POST", "/api/qa", "can_search"),
    PolicyRule("POST", "/api/trace", "can_search"),
    PolicyRule("POST", "/api/chat", "can_search"),
    PolicyRule("POST", "/api/chat/stream", "can_search"),
    PolicyRule("GET", "/api/chat", "can_search"),
    # --- documents ---
    PolicyRule("GET", "/api/documents", "can_download"),
    PolicyRule("POST", "/api/documents/upload", "can_upload"),
    PolicyRule("POST", "/api/documents/batch", "can_upload"),
    PolicyRule("POST", "/api/documents/update", "can_update"),
    PolicyRule("DELETE", "/api/documents", "can_delete"),
    PolicyRule("GET", "/api/docs", "can_download"),
    PolicyRule("POST", "/api/docs", "can_upload"),
    PolicyRule("DELETE", "/api/docs", "can_delete"),
    # --- generation ---
    PolicyRule("POST", "/api/summarize", "can_search"),
    PolicyRule("POST", "/api/synthesize", "can_search"),
    PolicyRule("POST", "/api/generate", "can_search"),
    PolicyRule("GET", "/api/generate", "can_download"),
    # --- generated artefact download ---
    PolicyRule("GET", "/api/files", "can_download"),
    # --- system ---
    PolicyRule("GET", "/api/status", None),
    PolicyRule("GET", "/api/modes", None),
    PolicyRule("GET", "/api/download", "can_download"),
    PolicyRule("GET", "/api/collection", None),
    PolicyRule("GET", "/api/system", "can_search"),
    PolicyRule("POST", "/api/system", "can_manage_users"),
    PolicyRule("GET", "/api/audit", "can_read_audit"),
)


def is_public(method: str, path: str) -> bool:
    method = method.upper()
    if (method, path) in PUBLIC_ENDPOINTS:
        return True
    return any(m == method and path.startswith(p) for m, p in PUBLIC_PREFIXES if p != "/")


def resolve_policy(method: str, path: str) -> Optional[PolicyRule]:
    """Return the governing rule, or None when the endpoint is not mapped.

    None means deny: an unmapped endpoint is a defect, not an open door.
    """
    method = method.upper()
    normalized = path.rstrip("/") or "/"

    exact = [r for r in POLICY_RULES if r.method == method and r.prefix == normalized]
    if exact:
        return exact[0]

    candidates = [r for r in POLICY_RULES if r.matches(method, normalized)]
    if candidates:
        return max(candidates, key=lambda r: len(r.prefix))

    wildcard = [r for r in POLICY_RULES if r.method == "*" and r.prefix.endswith("*") and normalized.startswith(r.prefix[:-1])]
    if wildcard:
        return max(wildcard, key=lambda r: len(r.prefix))
    return None


def authorize(principal: Optional[Principal], method: str, path: str) -> Tuple[bool, str]:
    """Return (allowed, reason). Reason is a stable machine-readable code."""
    if is_public(method, path):
        return True, "PUBLIC"

    if principal is None:
        return False, "UNAUTHENTICATED"

    rule = resolve_policy(method, path)
    if rule is None:
        return False, "ENDPOINT_NOT_MAPPED"

    if rule.permission and not principal.has(rule.permission):
        return False, f"FORBIDDEN:{rule.permission}"

    return True, "OK"


# ---------------------------------------------------------------------------
# Retrieval filter specification (backend agnostic)
# ---------------------------------------------------------------------------


def build_filter_spec(principal: Optional[Principal]) -> Dict[str, object]:
    """Build a metadata filter that must be applied *before* vector search.

    Returns a plain dict so it can be asserted in tests and translated to
    Qdrant, Milvus or pgvector without importing any of them here.
    """
    if principal is None:
        # No principal => nothing is readable. Not "everything".
        return {"must": [{"key": "classification", "match": {"any": []}}]}

    return {
        "must": [
            {
                "key": "classification",
                "match": {"any": principal.readable_classifications()},
            },
            {
                "key": "acl_roles",
                "match": {"any": [principal.role, ACL_ANY]},
            },
        ]
    }


def chunk_metadata(
    principal: Optional[Principal],
    classification: Optional[str] = None,
    acl_roles: Optional[List[str]] = None,
    owner: Optional[str] = None,
) -> Dict[str, object]:
    """Metadata written onto every chunk at ingest time."""
    if principal is not None and not principal.can_assign(_norm_classification(classification)):
        raise PermissionError("classification above uploader clearance")

    return {
        "classification": _norm_classification(classification),
        "acl_roles": list(acl_roles or [ACL_ANY]),
        "owner": owner or (principal.username if principal else "system"),
    }
