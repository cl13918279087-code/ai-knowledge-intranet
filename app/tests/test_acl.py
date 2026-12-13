# -*- coding: utf-8 -*-
"""acl 层自测：把"谁能读到什么"翻译成存储过滤条件。

这层是权限的最后一道闸门，它的失效方式是**静默放行**——不报错，只是少了一个
must 条件，用户于是能搜到别人的密级文档。所以每个用例都要能反向证明：
拿掉这条约束就会漏。
"""
import sys

import pytest

import acl
from security_policy import Principal


def _principal(role="editor", username="tester"):
    # clearance 由 role 派生（ROLE_CLEARANCE），不能直接传
    return Principal(username=username, role=role)


# ---------- 主体解析 ----------

def test_current_or_given_prefers_explicit_principal():
    given = _principal()
    assert acl.current_or_given(given) is given


def test_current_or_given_returns_none_without_context():
    assert acl.current_or_given() is None


# ---------- 过滤器 ----------

def test_filter_spec_without_principal_denies_everything():
    spec = acl.filter_spec()
    assert spec["must"][0]["match"]["any"] == []


def test_filter_spec_includes_classification_and_roles():
    spec = acl.filter_spec(_principal(role="viewer"))
    keys = [c["key"] for c in spec["must"]]
    assert keys == ["classification", "acl_roles"]
    # viewer 的可见密级是其密级及以下，不是只有一级
    assert spec["must"][0]["match"]["any"] == ["public", "internal"]


def test_to_qdrant_filter_turns_empty_allowlist_into_deny_all_token():
    f = acl.to_qdrant_filter()
    assert len(f.must) == 1
    # 空 any 若直接扔掉，Filter(must=[]) 等价于"无条件"——那就是全放开
    assert f.must[0].match.value == acl.DENY_ALL_TOKEN


def test_to_qdrant_filter_keeps_role_any_marker():
    f = acl.to_qdrant_filter(_principal(role="admin"))
    assert len(f.must) == 2
    assert "admin" in f.must[1].match.any


def test_to_qdrant_filter_returns_none_when_models_missing(monkeypatch):
    """返回 None 表示"无法过滤"，调用方必须当成拒绝检索，而不是当成不过滤。"""
    real = sys.modules.get("qdrant_client")
    monkeypatch.setitem(sys.modules, "qdrant_client", None)
    try:
        assert acl.to_qdrant_filter(_principal()) is None
    finally:
        if real is not None:
            monkeypatch.setitem(sys.modules, "qdrant_client", real)


def test_search_allowed_false_without_principal():
    assert acl.search_allowed() is False


def test_search_allowed_true_for_any_clearance():
    assert acl.search_allowed(_principal()) is True


def test_search_allowed_false_when_classification_list_empty(monkeypatch):
    monkeypatch.setattr(
        acl, "filter_spec",
        lambda p=None: {"must": [{"key": "classification", "match": {"any": []}}]},
    )
    assert acl.search_allowed(_principal()) is False


def test_filter_spec_uses_given_principal_via_search_allowed(monkeypatch):
    seen = {}
    def _spec(p):
        seen["p"] = p
        return {"must": []}

    monkeypatch.setattr(acl, "build_filter_spec", _spec, raising=False)
    p = _principal()
    acl.search_allowed(p)
    assert seen["p"] is p


# ---------- 入库元数据 ----------

def test_ingest_metadata_defaults_owner_and_roles(monkeypatch):
    monkeypatch.delenv("AIKB_DEFAULT_ACL_ROLES", raising=False)
    meta = acl.ingest_metadata(_principal(), classification="internal")
    assert meta["owner"] == "tester"
    assert meta["classification"] == "internal"
    assert meta["acl_roles"] == ["*"]


def test_ingest_metadata_reads_default_roles_from_env(monkeypatch):
    monkeypatch.setenv("AIKB_DEFAULT_ACL_ROLES", " finance , hr ,")
    meta = acl.ingest_metadata(_principal())
    assert meta["acl_roles"] == ["finance", "hr"]


def test_ingest_metadata_rejects_classification_above_clearance():
    with pytest.raises(PermissionError):
        acl.ingest_metadata(_principal(role="viewer"), classification="restricted")


def test_ingest_metadata_without_principal_is_system_owned():
    meta = acl.ingest_metadata(None)
    assert meta["owner"] == "system"
