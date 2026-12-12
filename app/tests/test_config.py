"""
配置层测试：确保配置完全由环境变量与平台默认值驱动，不含本机绝对路径。

运行：python -m pytest app/tests/test_config.py -v
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = APP_DIR / "src"
sys.path.insert(0, str(SRC_DIR))


def _fresh_config(monkeypatch, tmp_path):
    """在隔离的数据目录下重新导入 config。"""
    monkeypatch.setenv("AIKB_HOME", str(tmp_path))
    for mod in [m for m in list(sys.modules) if m in {"config", "paths"}]:
        del sys.modules[mod]
    import config  # noqa: WPS433

    return config


def test_no_absolute_paths_in_source():
    """源码中不得出现 /Users/、/opt/homebrew、盘符路径。"""
    offenders = []
    pattern = re.compile(r"(/Users/|/opt/homebrew|[A-Za-z]:\\\\|launchctl)")
    for py in SRC_DIR.rglob("*.py"):
        for lineno, line in enumerate(py.read_text(encoding="utf-8").splitlines(), 1):
            if pattern.search(line):
                offenders.append(f"{py.relative_to(APP_DIR)}:{lineno}: {line.strip()}")
    assert not offenders, "发现硬编码本机路径:\n" + "\n".join(offenders)


def test_dirs_follow_aikb_home(monkeypatch, tmp_path):
    config = _fresh_config(monkeypatch, tmp_path)
    assert Path(config.DOCUMENTS_DIR) == tmp_path / "documents"
    assert Path(config.UPLOAD_DIR) == tmp_path / "uploads"
    assert Path(config.RUNTIME_DIR) == tmp_path / "runtime"
    assert Path(config.DOCUMENTS_DIR).exists()


def test_env_overrides(monkeypatch, tmp_path):
    monkeypatch.setenv("AIKB_HOME", str(tmp_path))
    monkeypatch.setenv("AIKB_TOP_K", "9")
    monkeypatch.setenv("QDRANT_URL", "http://qdrant.internal:6333/")
    monkeypatch.setenv("COLLECTION_NAME", "custom_collection")
    config = _fresh_config(monkeypatch, tmp_path)
    assert config.TOP_K == 9
    assert config.DEFAULT_TOP_K == 9
    assert config.QDRANT_URL == "http://qdrant.internal:6333"
    assert config.COLLECTION_NAME == "custom_collection"


def test_platform_flag_matches_runtime(monkeypatch, tmp_path):
    config = _fresh_config(monkeypatch, tmp_path)
    assert config.PLATFORM in {"windows", "macos", "linux"}


def test_embedding_model_override_for_offline(monkeypatch, tmp_path):
    monkeypatch.setenv("AIKB_HOME", str(tmp_path))
    monkeypatch.setenv("AIKB_EMBEDDING_MODEL", str(tmp_path / "models" / "m3e-base"))
    config = _fresh_config(monkeypatch, tmp_path)
    assert config.EMBEDDING_MODEL.endswith("m3e-base")
