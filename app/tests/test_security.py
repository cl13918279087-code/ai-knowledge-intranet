"""fail-closed 策略与中间件的回归测试。

这些用例只覆盖"能否被绕过"，不覆盖业务正确性：任何一条变红都意味着
匿名或越权请求可能再次穿透到检索层。
"""

import os
import sys
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP_DIR / "src"))

os.environ.setdefault("AIKB_AUTH_MODE", "strict")
os.environ.pop("AIKB_ALLOW_ANONYMOUS", None)

from security_policy import (  # noqa: E402
    Principal,
    authorize,
    build_filter_spec,
    chunk_metadata,
    is_public,
    resolve_policy,
)


# ---------------------------------------------------------------- policy core


@pytest.mark.parametrize("method,path", [("GET", "/api/health"), ("POST", "/api/auth/login")])
def test_public_endpoints_need_no_principal(method, path):
    assert is_public(method, path) is True
    allowed, reason = authorize(None, method, path)
    assert allowed is True and reason == "PUBLIC"


@pytest.mark.parametrize(
    "method,path",
    [
        ("POST", "/api/search"),
        ("POST", "/api/qa"),
        ("POST", "/api/chat"),
        ("GET", "/api/docs"),
        ("POST", "/api/docs/upload"),
        ("GET", "/api/files/report.pdf"),
        ("DELETE", "/api/docs/abc.pdf"),
        ("GET", "/api/auth/users"),
    ],
)
def test_anonymous_is_rejected_everywhere_else(method, path):
    allowed, reason = authorize(None, method, path)
    assert allowed is False
    assert reason == "UNAUTHENTICATED"


def test_unmapped_endpoint_is_denied_not_opened():
    allowed, reason = authorize(Principal("u", "admin"), "GET", "/api/secret/unknown")
    assert allowed is False
    assert reason == "ENDPOINT_NOT_MAPPED"


def test_resolve_policy_returns_none_for_unknown_path():
    assert resolve_policy("GET", "/api/secret/unknown") is None


def test_viewer_cannot_manage_users():
    allowed, reason = authorize(Principal("v", "viewer"), "GET", "/api/auth/users")
    assert allowed is False
    assert reason.startswith("FORBIDDEN")


def test_viewer_can_search():
    allowed, _ = authorize(Principal("v", "viewer"), "POST", "/api/search")
    assert allowed is True


def test_viewer_cannot_upload_document():
    allowed, reason = authorize(Principal("v", "viewer"), "POST", "/api/docs/upload")
    assert allowed is False and reason.startswith("FORBIDDEN")


def test_admin_can_manage_users():
    allowed, _ = authorize(Principal("a", "admin"), "GET", "/api/auth/users")
    assert allowed is True


def test_subpath_inherits_parent_rule():
    """``/api/docs/xxx/download`` 不能被前缀差异绕过。"""
    viewer = Principal("v", "viewer")
    assert authorize(viewer, "GET", "/api/docs/abc/download")[0] is True
    assert authorize(viewer, "DELETE", "/api/docs/abc")[0] is False


def test_unknown_role_is_rejected_at_construction():
    with pytest.raises(ValueError):
        Principal("x", "superuser")


# ------------------------------------------------------------ retrieval ACL


def test_no_principal_gets_empty_filter_spec():
    spec = build_filter_spec(None)
    assert spec["must"][0]["match"]["any"] == []


def test_viewer_filter_excludes_confidential_and_restricted():
    spec = build_filter_spec(Principal("v", "viewer"))
    readable = spec["must"][0]["match"]["any"]
    assert set(readable) == {"public", "internal"}
    assert "confidential" not in readable
    assert "restricted" not in readable


def test_admin_filter_covers_all_classifications():
    spec = build_filter_spec(Principal("a", "admin"))
    assert set(spec["must"][0]["match"]["any"]) == {
        "public",
        "internal",
        "confidential",
        "restricted",
    }


def test_filter_always_constrains_role():
    for role in ("viewer", "editor", "admin"):
        spec = build_filter_spec(Principal("u", role))
        keys = [c["key"] for c in spec["must"]]
        assert "acl_roles" in keys


# ------------------------------------------------------------- ingest gate


def test_viewer_cannot_assign_confidential():
    with pytest.raises(PermissionError):
        chunk_metadata(Principal("v", "viewer"), classification="confidential")


def test_editor_can_assign_confidential_but_not_restricted():
    meta = chunk_metadata(Principal("e", "editor"), classification="confidential")
    assert meta["classification"] == "confidential"
    with pytest.raises(PermissionError):
        chunk_metadata(Principal("e", "editor"), classification="restricted")


def test_chunk_metadata_defaults_are_closed():
    meta = chunk_metadata(Principal("u", "admin"))
    assert meta["classification"] == "internal"
    assert meta["acl_roles"] == ["*"]
    assert meta["owner"] == "u"


def test_chunk_metadata_records_owner_from_principal():
    meta = chunk_metadata(Principal("alice", "editor"), owner=None)
    assert meta["owner"] == "alice"


# ------------------------------------------------------------- middleware


@pytest.fixture()
def client():
    fastapi = pytest.importorskip("fastapi")  # noqa: F841
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from security import SecurityMiddleware

    app = FastAPI()

    @app.get("/api/health")
    def health():
        return {"ok": True}

    @app.post("/api/search")
    def search():
        return {"hits": []}

    @app.get("/api/docs")
    def docs():
        return {"docs": []}

    app.add_middleware(SecurityMiddleware)
    return TestClient(app, raise_server_exceptions=False)


def test_middleware_allows_health_without_token(client):
    assert client.get("/api/health").status_code == 200


def test_middleware_blocks_anonymous_search(client):
    response = client.post("/api/search", json={"query": "x"})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHENTICATED"


def test_middleware_blocks_anonymous_document_list(client):
    assert client.get("/api/docs").status_code == 401


def test_middleware_rejects_garbage_token(client):
    response = client.post(
        "/api/search", json={"query": "x"}, headers={"Authorization": "Bearer not-a-jwt"}
    )
    assert response.status_code == 401
