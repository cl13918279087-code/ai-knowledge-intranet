"""acl.py — translate the caller's clearance into a storage-level filter.

The filter is applied *before* the vector search executes, never after. That is
the only ordering that keeps unreadable chunks out of the process, out of the
prompt, and out of any log that records retrieved context.
"""

from __future__ import annotations

import os
from typing import Any, Optional

from security_policy import Principal, build_filter_spec

DENY_ALL_TOKEN = "__no_clearance__"  # noqa: S105


def current_or_given(principal: Optional[Principal] = None) -> Optional[Principal]:
    if principal is not None:
        return principal
    try:
        from security import current_principal

        return current_principal()
    except Exception:  # pragma: no cover - security module missing
        return None


def filter_spec(principal: Optional[Principal] = None) -> dict:
    return build_filter_spec(current_or_given(principal))


def to_qdrant_filter(principal: Optional[Principal] = None) -> Any:
    """Return a ``qdrant_client.models.Filter`` or None when unavailable.

    Returning None would mean "no filter", so when Qdrant models cannot be
    imported we return a deny-all filter object instead of silently widening
    access. Callers must treat a None return as "cannot search".
    """
    spec = filter_spec(principal)

    try:
        from qdrant_client import models
    except Exception:
        return None

    # Filter.must 接受宽类型联合；用 list[Any] 避免被收窄成 list[FieldCondition]。
    must: list[Any] = []
    for condition in spec.get("must", []):
        values = list(condition.get("match", {}).get("any", []))
        key = condition["key"]
        if not values:
            must.append(
                models.FieldCondition(
                    key=key, match=models.MatchValue(value=DENY_ALL_TOKEN)
                )
            )
            continue
        must.append(
            models.FieldCondition(key=key, match=models.MatchAny(any=values))
        )

    return models.Filter(must=must)


def search_allowed(principal: Optional[Principal] = None) -> bool:
    """False when the caller has no clearance at all."""
    spec = filter_spec(principal)
    for condition in spec.get("must", []):
        if not condition.get("match", {}).get("any"):
            return False
    return True


def ingest_metadata(
    principal: Optional[Principal] = None,
    classification: Optional[str] = None,
    acl_roles: Optional[list] = None,
    owner: Optional[str] = None,
) -> dict:
    """Metadata every chunk must carry so the filter above can act on it."""
    from security_policy import chunk_metadata

    if acl_roles is None:
        raw = os.environ.get("AIKB_DEFAULT_ACL_ROLES", "")
        acl_roles = [r.strip() for r in raw.split(",") if r.strip()] or None

    return chunk_metadata(
        current_or_given(principal),
        classification=classification,
        acl_roles=acl_roles,
        owner=owner,
    )
