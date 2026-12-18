# -*- coding: utf-8 -*-
"""`tools/check_frontend_xss.py` 的回归测试。

这个门禁的判断本身偏保守（宁可误报），真正要盯住的是它的失效方式：
前端文件不见了、或者拼接方式换了形状，检查器就静默说"通过"。
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]
SCRIPT = APP_DIR / "tools" / "check_frontend_xss.py"
REAL_FRONTEND = APP_DIR / "frontend" / "app.js"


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


def load_module():
    spec = importlib.util.spec_from_file_location("check_frontend_xss_under_test", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_unescaped_concat_is_reported(tmp_path):
    js = tmp_path / "app.js"
    js.write_text(
        "el.innerHTML = '<div>' + userInput + '</div>';\n",
        encoding="utf-8",
    )
    result = run("--target", str(js))
    assert result.returncode == 1
    assert "未转义" in result.stdout


def test_template_interpolation_is_reported(tmp_path):
    js = tmp_path / "app.js"
    js.write_text("el.innerHTML = `<div>${userInput}</div>`;\n", encoding="utf-8")
    result = run("--target", str(js))
    assert result.returncode == 1


def test_escaped_concat_passes(tmp_path):
    js = tmp_path / "app.js"
    js.write_text(
        "el.innerHTML = '<div>' + escHtml(userInput) + '</div>';\n",
        encoding="utf-8",
    )
    result = run("--target", str(js))
    assert result.returncode == 0, result.stdout


def test_static_literal_passes(tmp_path):
    js = tmp_path / "app.js"
    js.write_text("el.innerHTML = '<div>固定内容</div>';\n", encoding="utf-8")
    result = run("--target", str(js))
    assert result.returncode == 0, result.stdout


def test_allowlist_suppresses_a_known_line(tmp_path, monkeypatch):
    mod = load_module()
    allow = tmp_path / "allow.txt"
    allow.write_text("app.js:1\n", encoding="utf-8")
    monkeypatch.setattr(mod, "ALLOWLIST", allow)

    js = tmp_path / "app.js"
    js.write_text("el.innerHTML = '<div>' + userInput + '</div>';\n", encoding="utf-8")
    assert mod.scan(js) == []


def test_missing_target_skips_by_default(tmp_path):
    result = run("--target", str(tmp_path / "不存在.js"))
    assert result.returncode == 0
    assert "SKIP" in result.stdout


def test_missing_target_fails_when_required(tmp_path):
    """前端文件没了，XSS 门禁必须喊出来——否则它等于不存在。"""
    result = run("--require", "--target", str(tmp_path / "不存在.js"))
    assert result.returncode == 2
    assert "FAIL" in result.stdout


def test_real_frontend_has_no_findings():
    """真实前端必须干净；这条红了说明有人提交了未转义拼接。"""
    if not REAL_FRONTEND.exists():
        return
    result = run("--require", "--target", str(REAL_FRONTEND))
    assert result.returncode == 0, result.stdout
