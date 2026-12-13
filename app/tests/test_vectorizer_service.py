# -*- coding: utf-8 -*-
"""vectorizer 的解析/入库自测。

钉住四件事：
1. Markdown 清洗只动"语法标记"，不许改坏正文（`C# 语言`、`user_id`）。
2. `.xls` 不能被悄悄挂到 xlsx 解析器上——那是"宣称支持但必然失败"。
3. 旧版本清理必须带 source 过滤（不是全库扫描）。
4. 提取不到文本时要清掉旧块，不能"接口报 empty、检索仍命中旧版本"。
"""
import sys
import types

import numpy as np
import pytest

import acl
import model_cache
import vectorizer


# ---------- Markdown 清洗 ----------

def _md(tmp_path, text):
    p = tmp_path / "a.md"
    p.write_text(text, encoding="utf-8")
    return vectorizer.extract_text_from_markdown(p)


def test_markdown_heading_removed_only_at_line_start(tmp_path):
    out = _md(tmp_path, "## 一级章节\n正常段落\n")
    assert out.splitlines()[0] == "一级章节"


def test_markdown_keeps_sharp_inside_sentence(tmp_path):
    """'C# 语言' 里的 # 不是标题标记，删掉就把正文改坏了。"""
    out = _md(tmp_path, "本章介绍 C# 语言与 .NET 平台\n")
    assert "C# 语言" in out


def test_markdown_keeps_hash_reference_mid_line(tmp_path):
    out = _md(tmp_path, "详见 # 3 节的风险说明\n")
    assert "# 3 节" in out


def test_markdown_keeps_snake_case_identifiers(tmp_path):
    """下划线是标识符的一部分；全删会让技术文档的关键词检索失效。"""
    out = _md(tmp_path, "表 user_id 与 order_sn 建立唯一索引\n")
    assert "user_id" in out
    assert "order_sn" in out


def test_markdown_strips_emphasis_but_keeps_words(tmp_path):
    out = _md(tmp_path, "这是**重点**和`代码`以及~~废弃~~内容\n")
    assert "重点" in out and "代码" in out and "废弃" in out
    assert "*" not in out and "`" not in out and "~~" not in out


def test_markdown_drops_standalone_emphasis_underscores(tmp_path):
    out = _md(tmp_path, "这是 _斜体_ 标记\n")
    assert "斜体" in out
    assert "_" not in out.replace("user_id", "")


# ---------- .xls ----------

def test_xls_without_xlrd_gives_actionable_error(tmp_path, monkeypatch):
    p = tmp_path / "old.xls"
    p.write_bytes(b"\xd0\xcf\x11\xe0binary")
    monkeypatch.setitem(sys.modules, "xlrd", None)
    with pytest.raises(ValueError) as ei:
        vectorizer.extract_text_from_xls(p)
    assert "另存为 .xlsx" in str(ei.value)


def test_xls_uses_xlrd_when_available(tmp_path, monkeypatch):
    class _Sheet:
        name = "Sheet1"
        nrows = 2

        def row_values(self, idx):
            return [["姓名", "余额"], ["张三", 100.0]][idx]

    class _Book:
        def sheets(self):
            return [_Sheet()]

    fake = types.ModuleType("xlrd")
    fake.open_workbook = lambda path: _Book()
    monkeypatch.setitem(sys.modules, "xlrd", fake)

    p = tmp_path / "old.xls"
    p.write_bytes(b"whatever")
    out = vectorizer.extract_text_from_xls(p)
    assert "=== Sheet1 ===" in out
    assert "姓名 | 余额" in out
    assert "张三 | 100.0" in out


def test_xls_is_not_routed_to_xlsx_extractor():
    assert vectorizer.EXTRACTORS[".xls"] is vectorizer.extract_text_from_xls
    assert vectorizer.EXTRACTORS[".xlsx"] is not vectorizer.extract_text_from_xls


# ---------- 旧版本清理 ----------

class _Rec:
    def __init__(self, id_, payload=None):
        self.id = id_
        self.payload = payload or {}


class _ScrollClient:
    def __init__(self, pages):
        self.pages = pages
        self.scroll_calls = []
        self.deleted = []

    def scroll(self, collection_name=None, scroll_filter=None, limit=None,
               offset=None, with_payload=True, with_vectors=False):
        self.scroll_calls.append({"offset": offset, "filter": scroll_filter,
                                  "with_payload": with_payload})
        idx = 0 if offset is None else offset
        page = self.pages[idx]
        return page, (None if idx + 1 >= len(self.pages) else idx + 1)

    def delete(self, collection_name=None, points_selector=None):
        self.deleted.append(list(points_selector))


def test_purge_uses_source_filter_not_full_scan():
    client = _ScrollClient([[_Rec("p1"), _Rec("p2")]])
    count = vectorizer._purge_source_chunks(client, "制度.docx")
    assert count == 2
    flt = client.scroll_calls[0]["filter"]
    cond = flt.must[0]
    assert cond.key == "source"
    assert cond.match.value == "制度.docx"
    # 不再为了挑 source 而把 payload 全拉回来
    assert client.scroll_calls[0]["with_payload"] is False


def test_purge_pages_through_all_matches():
    client = _ScrollClient([[_Rec("p1")], [_Rec("p2")], []])
    assert vectorizer._purge_source_chunks(client, "a.docx") == 2
    assert [c["offset"] for c in client.scroll_calls] == [None, 1, 2]
    assert client.deleted == [["p1"], ["p2"]]


def test_purge_no_match_deletes_nothing():
    client = _ScrollClient([[]])
    assert vectorizer._purge_source_chunks(client, "nope.docx") == 0
    assert client.deleted == []


# ---------- vectorize_file ----------

class _UpsertClient(_ScrollClient):
    def __init__(self, pages):
        super().__init__(pages)
        self.upserts = []

    def upsert(self, collection_name=None, points=None):
        self.upserts.append(list(points))


class _Model:
    def encode(self, text):
        return np.array([0.1, 0.2, 0.3])


@pytest.fixture
def vault(tmp_path, monkeypatch):
    monkeypatch.setattr(vectorizer, "DOCUMENTS_DIR", tmp_path)
    client = _UpsertClient([[]])
    monkeypatch.setattr(model_cache, "get_embedding_model", lambda: _Model())
    monkeypatch.setattr(model_cache, "get_qdrant_client", lambda: client)
    monkeypatch.setattr(acl, "ingest_metadata", lambda classification=None, owner=None: {
        "classification": classification or "internal", "acl_roles": ["all"], "owner": owner or "u1"
    })
    return types.SimpleNamespace(dir=tmp_path, client=client, monkeypatch=monkeypatch)


def test_vectorize_missing_file_raises(vault):
    with pytest.raises(FileNotFoundError):
        vectorizer.vectorize_file("不存在.pdf")


def test_vectorize_empty_text_purges_old_chunks(vault):
    """被换成扫描件/加密 PDF 后重传：旧块必须清掉，否则检索继续返回旧版本。"""
    (vault.dir / "制度.docx").write_bytes(b"PK\x03\x04")
    vault.monkeypatch.setattr(vectorizer, "extract_text", lambda p: ("", "DOCX"))

    result = vectorizer.vectorize_file("制度.docx")

    assert result["status"] == "empty"
    assert result["chunks"] == 0
    assert result["deleted_old"] == 0
    assert vault.client.scroll_calls, "empty 分支也应当去清理旧块"


def test_vectorize_batches_upserts_by_32(vault):
    (vault.dir / "制度.docx").write_bytes(b"PK\x03\x04")
    chunks = [f"第{i}块内容" for i in range(40)]
    vault.monkeypatch.setattr(vectorizer, "extract_text", lambda p: ("原文", "DOCX"))
    vault.monkeypatch.setattr(vectorizer, "chunk_text", lambda text, **kw: chunks)

    result = vectorizer.vectorize_file("制度.docx", original_name="制度.docx")

    assert result == {
        "filename": "制度.docx", "status": "ok", "chunks": 40,
        "deleted_old": 0, "chars": 2,
    }
    assert [len(b) for b in vault.client.upserts] == [32, 8]
    first = vault.client.upserts[0][0]
    assert first.payload["text"] == "第0块内容"
    assert first.payload["chunk_id"] == 0
    assert first.payload["total_chunks"] == 40
    assert first.payload["source"] == "制度.docx"
    assert first.payload["doc_title"] == "制度.docx"
    assert first.payload["file_type"] == "DOCX"
    assert first.payload["ocr"] is False
    assert first.payload["classification"] == "internal"


def test_vectorize_marks_ocr_for_images(vault):
    (vault.dir / "扫描.png").write_bytes(b"\x89PNG")
    vault.monkeypatch.setattr(vectorizer, "extract_text", lambda p: ("OCR 文本", "PNG"))
    vault.monkeypatch.setattr(vectorizer, "chunk_text", lambda text, **kw: ["OCR 文本"])

    vectorizer.vectorize_file("扫描.png")
    assert vault.client.upserts[0][0].payload["ocr"] is True


def test_vectorize_downgrades_classification_on_permission_error(vault):
    (vault.dir / "机密.docx").write_bytes(b"PK\x03\x04")
    vault.monkeypatch.setattr(vectorizer, "extract_text", lambda p: ("正文", "DOCX"))
    vault.monkeypatch.setattr(vectorizer, "chunk_text", lambda text, **kw: ["正文"])

    def _guard(classification=None, owner=None):
        if classification == "restricted":
            raise PermissionError("超出上传者可见上限")
        return {"classification": classification, "acl_roles": ["all"], "owner": owner}

    vault.monkeypatch.setattr(acl, "ingest_metadata", _guard)
    vault.monkeypatch.setattr(acl, "current_or_given", lambda principal=None: acl.Principal(
        username="u1", role="editor", auth_method="jwt"))

    vectorizer.vectorize_file("机密.docx", classification="restricted")
    # editor 的上传上限是 confidential，不能悄悄按 restricted 入库
    assert vault.client.upserts[0][0].payload["classification"] == "confidential"


def test_vectorize_downgrade_without_principal_falls_back_internal(vault):
    """取不到主体时（后台线程无请求上下文）不能直接崩，降级到 internal。"""
    (vault.dir / "机密2.docx").write_bytes(b"PK\x03\x04")
    vault.monkeypatch.setattr(vectorizer, "extract_text", lambda p: ("正文", "DOCX"))
    vault.monkeypatch.setattr(vectorizer, "chunk_text", lambda text, **kw: ["正文"])
    vault.monkeypatch.setattr(acl, "current_or_given", lambda principal=None: None)

    def _guard(classification=None, owner=None):
        if classification != "internal":
            raise PermissionError("denied")
        return {"classification": "internal", "acl_roles": ["all"], "owner": owner}

    vault.monkeypatch.setattr(acl, "ingest_metadata", _guard)

    result = vectorizer.vectorize_file("机密2.docx", classification="restricted")
    assert result["status"] == "ok"
    assert vault.client.upserts[0][0].payload["classification"] == "internal"
