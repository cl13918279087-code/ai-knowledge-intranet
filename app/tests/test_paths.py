"""
跨平台基础能力测试。

不依赖 Qdrant / Ollama / 模型权重，可在三平台 CI 中直接运行：

    python -m pytest app/tests/test_paths.py -v

覆盖点：数据目录解析、文件名净化、UTF-8 往返、原子写、路径比较策略。
"""

from __future__ import annotations

import os
import sys
import unicodedata
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import paths  # noqa: E402


def test_home_dir_honours_env(monkeypatch, tmp_path):
    monkeypatch.setenv("AIKB_HOME", str(tmp_path))
    assert paths.home_dir() == tmp_path.resolve()


def test_home_dir_default_is_ascii(monkeypatch):
    monkeypatch.delenv("AIKB_HOME", raising=False)
    home = paths.home_dir()
    assert home.name == "AIKnowledgeBase"
    home.name.encode("ascii")  # 目录名必须可用 ASCII 表示


def test_ensure_dirs_is_idempotent(monkeypatch, tmp_path):
    monkeypatch.setenv("AIKB_HOME", str(tmp_path))
    paths.ensure_dirs()
    paths.ensure_dirs()
    for fn in (paths.documents_dir, paths.uploads_dir, paths.logs_dir, paths.runtime_dir):
        assert fn().is_dir()


@pytest.mark.parametrize(
    "raw,forbidden",
    [
        ('a<b>c:d"e/f\\g|h?i*j', '<>:"/\\|?*'),
        ("../../etc/passwd", "/\\"),
        ("name\x00with\x01control", "\x00\x01"),
    ],
)
def test_safe_filename_strips_forbidden(raw, forbidden):
    cleaned = paths.safe_filename(raw)
    for ch in forbidden:
        assert ch not in cleaned
    assert cleaned


@pytest.mark.parametrize("reserved", ["CON", "con", "NUL", "COM1", "LPT9", "aux.txt"])
def test_safe_filename_avoids_windows_reserved(reserved):
    cleaned = paths.safe_filename(reserved)
    stem = cleaned.rsplit(".", 1)[0].lower()
    assert stem not in {"con", "nul", "com1", "lpt9", "aux"}


def test_safe_filename_trims_trailing_dot_and_space():
    assert paths.safe_filename("报告. ") == "报告"
    assert paths.safe_filename("报告... ") == "报告"


def test_safe_filename_preserves_extension_when_truncating():
    long_name = "很长的文件名" * 60 + ".pdf"
    cleaned = paths.safe_filename(long_name)
    assert cleaned.endswith(".pdf")
    assert len(cleaned.encode("utf-8")) <= 200


def test_safe_filename_normalises_to_nfc():
    decomposed = unicodedata.normalize("NFD", "café报告")
    cleaned = paths.safe_filename(decomposed)
    assert cleaned == unicodedata.normalize("NFC", cleaned)


def test_safe_filename_fallback_on_empty():
    assert paths.safe_filename("   ") == "untitled"


def test_write_then_read_roundtrip(tmp_path):
    target = tmp_path / "中文目录" / "文档.txt"
    content = "第一行\n第二行 — 中文标点\n"
    paths.write_text(target, content)
    assert paths.read_text(target) == content
    assert target.read_bytes().endswith(b"\n")


def test_write_uses_lf_only(tmp_path):
    target = tmp_path / "line.txt"
    paths.write_text(target, "a\nb\n")
    assert b"\r\n" not in target.read_bytes()


def test_read_text_tolerates_bom(tmp_path):
    target = tmp_path / "bom.txt"
    target.write_bytes("\ufeff内容".encode("utf-8"))
    assert paths.read_text(target) == "内容"


def test_atomic_write_replaces_existing(tmp_path):
    target = tmp_path / "state.json"
    paths.write_text(target, "old")
    paths.atomic_write_text(target, "new")
    assert paths.read_text(target) == "new"
    assert not list(tmp_path.glob(".tmp-*"))


def test_to_posix_is_slash_separated(tmp_path):
    assert "\\" not in paths.to_posix(tmp_path / "a" / "b")


def test_same_file_case_sensitivity_by_platform(tmp_path):
    a = tmp_path / "Report.md"
    a.write_text("x", encoding="utf-8")
    b = tmp_path / "report.md"
    if paths.IS_LINUX:
        assert paths.same_file(a, b) is False
    else:
        assert paths.same_file(a, b) is True


def test_runtime_dir_uses_temp_not_hardcoded_tmp(monkeypatch, tmp_path):
    monkeypatch.setenv("AIKB_HOME", str(tmp_path))
    assert str(paths.runtime_dir()).startswith(str(tmp_path))
    assert paths.runtime_dir().name == "runtime"
