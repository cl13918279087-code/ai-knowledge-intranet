# -*- coding: utf-8 -*-
"""`tools/verify_audit.py` 的回归测试。

重点是一条容易想当然的判定："审计日志不存在"曾被当成"空链 = 链完整"，
于是"审计这块压根没在工作"会显示成绿色。校验工具必须把这种情况喊出来。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]
SCRIPT = APP_DIR / "tools" / "verify_audit.py"
SRC_DIR = APP_DIR / "src"


def run(*args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=120,
    )


def write_audit(home: Path, count: int = 3) -> Path:
    """用真实的写审计接口产生一条链，而不是手工拼 JSON——手工拼的链不算证据。"""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC_DIR)
    env["AIKB_HOME"] = str(home)
    code = (
        "import security\n"
        "security.AUDIT_ENABLED = True\n"
        "security._last_hash = None\n"
        "for i in range(%d):\n"
        "    security.write_audit({'action': 'act' + str(i)})\n" % count
    )
    subprocess.run([sys.executable, "-c", code], env=env, check=True, timeout=120)
    return home / "logs" / "audit.log"


def test_intact_chain_passes(tmp_path):
    path = write_audit(tmp_path / "home")
    result = run("--path", str(path))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "链完整" in result.stdout or "结果" in result.stdout


def test_tampered_record_fails(tmp_path):
    path = write_audit(tmp_path / "home")
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    record = json.loads(lines[1])
    record["result"] = "deny"
    lines[1] = json.dumps(record, ensure_ascii=False, sort_keys=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    result = run("--path", str(path))
    assert result.returncode == 1
    assert "断链" in result.stdout


def test_missing_log_is_not_reported_as_intact(tmp_path):
    """日志不存在 = 没有审计痕迹，必须判失败，不能显示成绿色。"""
    result = run("--path", str(tmp_path / "根本没有.log"))
    assert result.returncode == 2
    assert "FAIL" in result.stdout


def test_missing_log_can_be_allowed_explicitly(tmp_path):
    result = run("--allow-missing", "--path", str(tmp_path / "根本没有.log"))
    assert result.returncode == 0
    assert "SKIP" in result.stdout
