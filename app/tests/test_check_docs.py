# -*- coding: utf-8 -*-
"""`tools/check_docs.py` 的回归测试。

为什么门禁工具需要自己的测试：它每天拦别人的文档，自己却没人拦。规则写错的方向
只有两种，两种都很糟——太松（断链不报，坏文档合进来）或太紧（正常文档报错，团队
开始加 `|| true` 绕过）。这个文件对每条规则做正反两向验证。

被测脚本在仓库根 `tools/` 下、不在 `app/src` 里，因此用子进程跑真实 CLI，顺带
验证 `--root`、退出码和 stdout 编码（Windows 控制台默认 cp1252，中文输出会崩）。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "tools" / "check_docs.py"


def run(root: Path) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(root)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=120,
    )


def test_clean_tree_passes(tmp_path):
    (tmp_path / "a.md").write_text("# 标题\n\n正文\n", encoding="utf-8", newline="\n")
    result = run(tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "0 个错误" in result.stdout


def test_bom_is_an_error(tmp_path):
    (tmp_path / "a.md").write_bytes("# 标题\n".encode("utf-8-sig"))
    result = run(tmp_path)
    assert result.returncode == 1
    assert "BOM" in result.stdout


def test_crlf_is_an_error(tmp_path):
    (tmp_path / "a.md").write_bytes("# 标题\r\n正文\r\n".encode())
    result = run(tmp_path)
    assert result.returncode == 1
    assert "CRLF" in result.stdout


def test_missing_trailing_newline_is_only_a_warning(tmp_path):
    """只警告不失败：这条规则历史上误伤过正常文件，把它升级成错误会逼人绕过门禁。"""
    (tmp_path / "a.md").write_text("# 标题", encoding="utf-8", newline="\n")
    result = run(tmp_path)
    assert result.returncode == 0, result.stdout
    assert "缺少换行" in result.stdout


def test_broken_relative_link_is_an_error(tmp_path):
    (tmp_path / "a.md").write_text("[看这个](./b.md)\n", encoding="utf-8", newline="\n")
    result = run(tmp_path)
    assert result.returncode == 1
    assert "断链" in result.stdout


def test_existing_link_and_external_links_pass(tmp_path):
    (tmp_path / "b.md").write_text("# b\n", encoding="utf-8", newline="\n")
    (tmp_path / "a.md").write_text(
        "[内部](./b.md)\n[锚点](#小节)\n[外部](https://example.com/x)\n[邮件](mailto:a@b.c)\n",
        encoding="utf-8",
        newline="\n",
    )
    result = run(tmp_path)
    assert result.returncode == 0, result.stdout


def test_link_with_anchor_resolves_by_path_only(tmp_path):
    (tmp_path / "b.md").write_text("# b\n", encoding="utf-8", newline="\n")
    (tmp_path / "a.md").write_text("[内部](./b.md#小节)\n", encoding="utf-8", newline="\n")
    assert run(tmp_path).returncode == 0


def test_non_utf8_is_an_error(tmp_path):
    (tmp_path / "a.md").write_bytes("# 标题\n".encode("gbk"))
    result = run(tmp_path)
    assert result.returncode == 1
    assert "非 UTF-8" in result.stdout


def test_skip_dirs_are_ignored(tmp_path):
    """虚拟环境里成山的三方 README 不该让门禁变红，也不该拖慢它。"""
    skip = tmp_path / "node_modules" / "pkg"
    skip.mkdir(parents=True)
    (skip / "bad.md").write_bytes(b"\xef\xbb\xbf# bad\r\n")
    (tmp_path / "a.md").write_text("# 好\n", encoding="utf-8", newline="\n")
    result = run(tmp_path)
    assert result.returncode == 0, result.stdout
    assert "检查文件数: 1" in result.stdout


def test_missing_root_fails_loudly(tmp_path):
    result = run(tmp_path / "不存在")
    assert result.returncode == 1
    assert "目录不存在" in result.stdout


def test_repo_docs_are_clean():
    """门禁对真实仓库必须是通过的；这条挂了说明有人提交了坏文档。"""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    result = subprocess.run(
        [sys.executable, str(SCRIPT)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
