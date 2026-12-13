# -*- coding: utf-8 -*-
"""`tools/scan_env_deps.py` 的回归测试。

这条门禁守的是「代码里不许出现只在某台机器上成立的东西」：绝对家目录、
homebrew 路径、临时目录、平台专属命令、写死的端口。它的历史版本只有一条
grep，漏掉了 Windows 盘符和平台命令；而规则每收紧一格，误报就会逼团队整体
绕过。所以正反两向都要钉住。

被测脚本在仓库 `tools/` 下，用子进程跑真实 CLI（顺带验证 --root 与退出码）。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "tools" / "scan_env_deps.py"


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


def write(tmp_path: Path, name: str, body: str) -> Path:
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8", newline="\n")
    return path


def test_clean_file_passes(tmp_path):
    write(tmp_path, "a.py", "import os\nprint(os.getcwd())\n")
    result = run(tmp_path)
    assert result.returncode == 0, result.stdout
    assert "OK" in result.stdout


def test_posix_home_is_reported(tmp_path):
    write(tmp_path, "a.py", 'BASE = "/Users/someone/data"\n')
    result = run(tmp_path)
    assert result.returncode == 1
    assert "posix_home" in result.stdout


def test_homebrew_path_is_reported(tmp_path):
    write(tmp_path, "a.py", 'BIN = "/opt/homebrew/bin/ffmpeg"\n')
    assert run(tmp_path).returncode == 1


def test_temp_dir_literal_is_reported(tmp_path):
    write(tmp_path, "a.py", 'TMP = "/tmp/aikb"\n')
    result = run(tmp_path)
    assert result.returncode == 1
    assert "temp_dir" in result.stdout


def test_platform_only_command_is_reported(tmp_path):
    write(tmp_path, "a.py", 'import subprocess\nsubprocess.run(["say", "hi"])\n')
    result = run(tmp_path)
    assert result.returncode == 1
    assert "mac_only_cmd" in result.stdout


def test_hardcoded_port_is_reported(tmp_path):
    write(tmp_path, "a.py", 'URL = "http://127.0.0.1:8000/api"\n')
    result = run(tmp_path)
    assert result.returncode == 1
    assert "hardcoded_host" in result.stdout


def test_launchd_reference_is_reported(tmp_path):
    write(tmp_path, "a.py", 'PLIST = "com.example.ai.plist"\n')
    assert run(tmp_path).returncode == 1


def test_allow_marker_with_reason_passes(tmp_path):
    write(tmp_path, "a.py", 'TMP = "/tmp/aikb"  # env-scan-allow: 仅用于单元测试隔离\n')
    result = run(tmp_path)
    assert result.returncode == 0, result.stdout


def test_allow_marker_without_reason_still_fails(tmp_path):
    """空理由的豁免等于没理由，必须继续报——否则 `# env-scan-allow:` 一行就能绕过门禁。"""
    write(tmp_path, "a.py", 'TMP = "/tmp/aikb"  # env-scan-allow:\n')
    result = run(tmp_path)
    assert result.returncode == 1
    assert "empty_allow_reason" in result.stdout


def test_comment_lines_are_not_reported(tmp_path):
    """注释里写“不要用 /Users/xxx”是说明，不是硬编码。"""
    write(tmp_path, "a.py", "# 禁止写 /Users/someone 这种绝对路径\nX = 1\n")
    assert run(tmp_path).returncode == 0


def test_skip_dirs_are_ignored(tmp_path):
    write(tmp_path, "node_modules/pkg/a.py", 'P = "/opt/homebrew/bin/x"\n')
    write(tmp_path, "ok.py", "X = 1\n")
    assert run(tmp_path).returncode == 0


def test_missing_root_fails_loudly(tmp_path):
    result = run(tmp_path / "不存在")
    assert result.returncode == 1
    assert "目录不存在" in result.stdout


def test_real_repo_is_clean():
    """真实源码树必须干净；这条挂了说明有人把本机路径写进了代码。"""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    result = subprocess.run(
        [sys.executable, str(SCRIPT)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=180,
    )
    assert result.returncode == 0, result.stdout + result.stderr
