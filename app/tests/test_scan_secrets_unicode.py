# -*- coding: utf-8 -*-
"""真 bug #53 的回归测试：历史里有中文时，扫描器不能在 Windows 上崩掉。

起因：新的"历史敏感信息扫描"门禁第一次进 CI，就在 Windows 作业上红了。
根因不是扫出了命中，而是 `subprocess.run(..., text=True)` 用 locale 编码解码
git 输出——Windows runner 默认 cp1252，历史里只要有一行中文就 UnicodeDecodeError，
工具直接崩在解码阶段。崩在解码阶段和"扫出命中"长得完全不一样，
很容易被当成"工具坏了"而不是"代码有 bug"。

这个测试在 macOS / Linux 上本来就会通过（locale 本来就是 UTF-8），
它的价值在于**会在 Windows CI 上失败**——所以它必须进 CI 的测试清单。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "tools" / "scan_secrets.py"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={
            **os.environ,
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.com",
        },
    )


def test_history_with_chinese_does_not_crash(tmp_path):
    """历史里含中文时，扫描器必须正常跑完并给出结论，而不是抛 UnicodeDecodeError。"""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "文档.md").write_text("# 说明\n\n这是一段中文内容，用于验证解码。\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "提交中文文档")

    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(repo), "--history"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=120,
    )
    assert result.returncode == 0, f"stdout={result.stdout}\nstderr={result.stderr}"
    assert "UnicodeDecodeError" not in result.stderr
    assert "未发现未豁免" in result.stdout


def test_chinese_history_with_secret_is_still_reported(tmp_path):
    """中文历史里的真命中不能因为修解码而被漏掉。"""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "配置.md").write_text(
        "# 配置\n\n数据库口令：password = \"s3cr3t-值-9\"\n", encoding="utf-8"
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "提交含中文的配置")

    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(repo), "--history"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=120,
    )
    assert result.returncode == 1
    assert "generic_secret" in result.stdout
