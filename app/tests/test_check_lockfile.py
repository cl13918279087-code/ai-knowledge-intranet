# -*- coding: utf-8 -*-
"""`tools/check_lockfile.py` 的回归测试。

这个门禁守住的是"哈希锁文件到底有没有锁住"：少一条哈希，装的时候才会报错，
代价是整条 CI 队列。所以它必须对"缺哈希""裸依赖""文件不存在"三种情况都判失败，
而不是只在情况正常时才给个绿色。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]
SCRIPT = APP_DIR / "tools" / "check_lockfile.py"


def run(path: Path) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=120,
    )


def test_fully_hashed_lock_passes(tmp_path):
    lock = tmp_path / "requirements.lock"
    lock.write_text(
        "requests==2.32.3 \\\n"
        "    --hash=sha256:aaa \\\n"
        "    --hash=sha256:bbb\n"
        "# 注释行\n",
        encoding="utf-8",
    )
    result = run(lock)
    assert result.returncode == 0, result.stdout
    assert "OK" in result.stdout


def test_dependency_without_hash_fails(tmp_path):
    lock = tmp_path / "requirements.lock"
    lock.write_text("requests==2.32.3\n", encoding="utf-8")
    result = run(lock)
    assert result.returncode == 1
    assert "缺哈希" in result.stdout


def test_unpinned_dependency_fails(tmp_path):
    lock = tmp_path / "requirements.lock"
    lock.write_text(
        "requests==2.32.3 \\\n"
        "    --hash=sha256:aaa\n"
        "urllib3\n",
        encoding="utf-8",
    )
    result = run(lock)
    assert result.returncode == 1
    assert "未锁版本" in result.stdout


def test_missing_lock_file_fails(tmp_path):
    """文件不存在必须判失败——静默放行等于没这个门禁。"""
    result = run(tmp_path / "不存在.lock")
    assert result.returncode == 1
    assert "找不到" in result.stdout


def test_real_lock_file_is_valid():
    """仓库里的真实锁文件必须通过；这条红了说明锁文件被改坏了。"""
    lock = APP_DIR / "requirements.lock"
    if not lock.exists():
        return
    result = run(lock)
    assert result.returncode == 0, result.stdout
