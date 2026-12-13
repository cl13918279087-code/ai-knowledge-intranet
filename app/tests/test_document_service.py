# -*- coding: utf-8 -*-
"""services/document 的分页与透传自测。

这一层是"知识库里有哪些文档"的唯一口径，分页写错的表现是列表少一半或
删除只删掉第一批——都不报错，只是数字不对。
"""
import pytest

import services.document as doc_svc


class _Rec:
    def __init__(self, point_id, payload):
        self.id = point_id
        self.payload = payload


class _PagedClient:
    """按 offset 分页返回预置页面，并记录每次调用的参数。"""

    def __init__(self, pages):
        self.pages = pages
        self.calls = []
        self.deleted = []

    def scroll(self, collection_name, limit=None, offset=None, **kwargs):
        self.calls.append({"limit": limit, "offset": offset, **kwargs})
        index = 0 if offset is None else offset
        page = self.pages[index] if index < len(self.pages) else []
        next_offset = index + 1 if index + 1 < len(self.pages) else None
        return page, next_offset

    def delete(self, collection_name=None, points_selector=None, **kwargs):
        self.deleted.append(list(points_selector))


@pytest.fixture()
def paged(monkeypatch):
    def _install(pages):
        client = _PagedClient(pages)
        monkeypatch.setattr(doc_svc, "QdrantClient", lambda url=None: client, raising=False)
        return client

    return _install


def test_list_documents_groups_by_source_across_pages(paged):
    client = paged([
        [_Rec(1, {"source": "a.pdf", "doc_id": "d1"}), _Rec(2, {"source": "a.pdf"})],
        [_Rec(3, {"source": "b.docx", "doc_id": "d2"})],
    ])

    docs = doc_svc.list_documents()

    assert {d["source"]: d["count"] for d in docs} == {"a.pdf": 2, "b.docx": 1}
    assert [c["offset"] for c in client.calls] == [None, 1]
    assert all(c["limit"] == 1000 for c in client.calls)


def test_list_documents_handles_missing_payload(paged):
    paged([[_Rec(1, None), _Rec(2, {})]])
    docs = doc_svc.list_documents()
    assert docs[0]["source"] == "未知"
    assert docs[0]["count"] == 2


def test_list_documents_empty_collection(paged):
    paged([[]])
    assert doc_svc.list_documents() == []


def test_vectorize_document_passes_classification_and_owner(monkeypatch):
    captured = {}

    def _fake_vectorize(name, original_name=None, classification=None, owner=None):
        captured.update(
            name=name, original_name=original_name,
            classification=classification, owner=owner,
        )
        return {"status": "ok", "chunk_count": 3}

    monkeypatch.setattr(doc_svc, "vectorize_file", _fake_vectorize, raising=False)

    from pathlib import Path

    result = doc_svc.vectorize_document(
        Path("/tmp/documents/x.pdf"),
        original_name="报表.pdf", classification="confidential", owner="tester",
    )

    assert result["chunk_count"] == 3
    assert captured == {
        "name": "x.pdf", "original_name": "报表.pdf",
        "classification": "confidential", "owner": "tester",
    }


def test_update_document_deletes_old_points_then_vectorizes(paged, monkeypatch):
    client = paged([[_Rec("p1", {"source": "a.pdf"}), _Rec("p2", {"source": "a.pdf"})]])
    called = {}
    monkeypatch.setattr(
        doc_svc, "vectorize_file",
        lambda name, **kw: called.setdefault("name", name) or {"status": "ok"},
        raising=False,
    )

    from pathlib import Path

    doc_svc.update_document_vectorized(Path("/tmp/documents/a.pdf"))

    assert client.deleted == [["p1", "p2"]]
    assert called["name"] == "a.pdf"


def test_update_document_skips_delete_when_nothing_indexed(paged, monkeypatch):
    client = paged([[]])
    monkeypatch.setattr(doc_svc, "vectorize_file", lambda name, **kw: {"status": "ok"}, raising=False)

    from pathlib import Path

    doc_svc.update_document_vectorized(Path("/tmp/documents/new.pdf"))
    assert client.deleted == []


def test_delete_document_vectors_paginates_and_sums(paged):
    client = paged([
        [_Rec("a", {"source": "a.pdf"}), _Rec("b", {"source": "a.pdf"})],
        [_Rec("c", {"source": "a.pdf"})],
    ])

    assert doc_svc.delete_document_vectors("a.pdf") == 3
    assert client.deleted == [["a", "b"], ["c"]]
    # 分页必须推进，漏传 offset 会把第一批删了又删
    assert [c["offset"] for c in client.calls] == [None, 1]


def test_delete_document_vectors_stops_on_empty_page(paged):
    paged([[]])
    assert doc_svc.delete_document_vectors("none.pdf") == 0
