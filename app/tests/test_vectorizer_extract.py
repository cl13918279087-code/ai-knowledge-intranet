# -*- coding: utf-8 -*-
"""vectorizer 的文本提取与分块自测。

这些函数是"知识库到底存进去了什么"的唯一入口：提取错了，后面检索再准也没用。
覆盖重点放在**降级路径**（编码、缺工具、坏文件）与**分块边界**（重叠、空块）。
"""
import sys
import types
from pathlib import Path

import pytest

import vectorizer


# ---------- 分块 ----------

def test_chunk_text_empty_returns_nothing():
    assert vectorizer.chunk_text("") == []
    assert vectorizer.chunk_text("   \n\t ") == []


def test_chunk_text_without_overlap_covers_whole_text():
    text = "0123456789"
    chunks = vectorizer.chunk_text(text, chunk_size=5, overlap=0)
    assert chunks == ["01234", "56789"]


def test_chunk_text_with_overlap_repeats_boundary():
    text = "ABCDEFGHIJ"
    chunks = vectorizer.chunk_text(text, chunk_size=5, overlap=2)
    assert chunks[0] == "ABCDE"
    assert chunks[1].startswith("DEF")  # 后一块必须与前一块重叠两个字符
    assert chunks[-1].endswith("J")


def test_chunk_text_rejects_overlap_not_smaller_than_chunk():
    """overlap >= chunk_size 会让步进量变成 0 或负数，while 永远不结束。

    这里宁可让它立刻报错，也不接受"卡死"——卡死在生产上表现为上传任务
    永远 running，且没有任何日志。
    """
    with pytest.raises(ValueError):
        vectorizer.chunk_text("abcdef", chunk_size=10, overlap=10)


def test_chunk_text_does_not_emit_blank_chunks():
    text = "a" + " " * 20 + "b"
    chunks = vectorizer.chunk_text(text, chunk_size=10, overlap=0)
    assert all(c.strip() for c in chunks)


# ---------- 文本提取：纯文本与 Markdown ----------

def test_extract_txt_utf8(tmp_path):
    p = tmp_path / "a.txt"
    p.write_text("你好世界", encoding="utf-8")
    assert vectorizer.extract_text_from_txt(p) == "你好世界"


def test_extract_txt_falls_back_to_gbk(tmp_path):
    p = tmp_path / "a.txt"
    p.write_bytes("中文内容".encode("gbk"))
    assert "中文内容" in vectorizer.extract_text_from_txt(p)


def test_extract_txt_last_resort_decodes_latin1(tmp_path):
    p = tmp_path / "a.txt"
    p.write_bytes(b"\xff\xfe\x00bad\x81bytes")
    text = vectorizer.extract_text_from_txt(p)
    assert isinstance(text, str)


def test_extract_markdown_strips_syntax_but_keeps_text(tmp_path):
    p = tmp_path / "a.md"
    p.write_text(
        "# 标题\n\n![图片](http://x/y.png)\n\n见 [文档](http://x/z) 的**说明**。\n",
        encoding="utf-8",
    )
    text = vectorizer.extract_text_from_markdown(p)
    assert "标题" in text
    assert "#" not in text
    assert "![图片]" not in text
    assert "y.png" not in text
    assert "文档" in text
    assert "http://x/z" not in text
    assert "**" not in text


# ---------- 文本提取：Office ----------

def test_extract_docx_reads_paragraphs_and_tables(tmp_path):
    from docx import Document

    p = tmp_path / "a.docx"
    doc = Document()
    doc.add_paragraph("第一段")
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "姓名"
    table.cell(0, 1).text = "张三"
    doc.save(str(p))

    text = vectorizer.extract_text_from_docx(p)
    assert "第一段" in text
    assert "姓名 | 张三" in text


def test_extract_xlsx_joins_rows_per_sheet(tmp_path):
    import openpyxl

    p = tmp_path / "a.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "台账"
    ws.append(["项目", "金额"])
    ws.append(["改造", 100])
    wb.save(str(p))

    text = vectorizer.extract_text_from_xlsx(p)
    assert "=== 台账 ===" in text
    assert "项目 | 金额" in text
    assert "改造 | 100" in text


def test_extract_xlsx_broken_file_raises_runtime_error(tmp_path):
    p = tmp_path / "broken.xlsx"
    p.write_bytes(b"not a zip at all")
    with pytest.raises(RuntimeError):
        vectorizer.extract_text_from_xlsx(p)


def test_extract_pptx_reads_slide_text(tmp_path):
    from pptx import Presentation

    p = tmp_path / "a.pptx"
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "季度汇报"
    prs.save(str(p))

    text = vectorizer.extract_text_from_pptx(p)
    assert "=== Slide 1 ===" in text
    assert "季度汇报" in text


# ---------- 文本提取：需要外部工具的格式 ----------

def test_extract_pdf_joins_pages_when_fitz_available(tmp_path, monkeypatch):
    """pymupdf 不进 CI 依赖（重），用假模块验证"按页取文本并跳过空页"的逻辑。"""
    class _Page:
        def __init__(self, text):
            self._text = text

        def get_text(self, mode):
            assert mode == "text"
            return self._text

    class _Doc:
        def __enter__(self):
            return [_Page("  第一页  "), _Page("   "), _Page("第二页")]

        def __exit__(self, *exc):
            return False

    fake = types.ModuleType("fitz")
    fake.open = lambda path: _Doc()
    monkeypatch.setitem(sys.modules, "fitz", fake)

    p = tmp_path / "a.pdf"
    p.write_bytes(b"%PDF-1.4 stub")
    assert vectorizer.extract_text_from_pdf(p) == "第一页\n第二页"


def test_extract_doc_without_antiword_returns_readable_fragment(tmp_path, monkeypatch):
    def _no_antiword(*args, **kwargs):
        raise FileNotFoundError("antiword")

    monkeypatch.setattr("subprocess.run", _no_antiword)
    p = tmp_path / "a.doc"
    p.write_bytes(b"\x00\x01legacy doc text\x00\x02")

    text = vectorizer.extract_text_from_doc(p)
    assert "legacy doc text" in text
    assert "\x00" not in text


def test_extract_image_without_pytesseract_returns_empty(tmp_path, monkeypatch):
    from PIL import Image

    p = tmp_path / "a.png"
    Image.new("RGB", (4, 4), "white").save(str(p))

    monkeypatch.setitem(sys.modules, "pytesseract", None)
    assert vectorizer.extract_text_from_image(p) == ""


# ---------- 主调度 ----------

def test_extract_text_dispatches_and_labels_type(tmp_path):
    p = tmp_path / "note.md"
    p.write_text("# 标题\n正文", encoding="utf-8")
    text, label = vectorizer.extract_text(p)
    assert "正文" in text
    assert label == "MD"


def test_extract_text_unknown_extension_raises(tmp_path):
    p = tmp_path / "a.unknownext"
    p.write_bytes(b"x")
    with pytest.raises(ValueError):
        vectorizer.extract_text(p)


def test_extract_text_is_case_insensitive(tmp_path):
    p = tmp_path / "A.TXT"
    p.write_text("大写扩展名", encoding="utf-8")
    text, label = vectorizer.extract_text(Path(p))
    assert text == "大写扩展名"
    assert label == "TXT"
