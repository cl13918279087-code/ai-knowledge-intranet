"""manage.py check：自检不能比真实能力更乐观（2026-12-19 缺陷 F1 回归）。

现场：环境缺 sentence-transformers 时 check 打印“全部通过”，随后 /api/search
直接 500。默认行为改为“通过但有 N 项能力未就绪”，--strict 下判失败。

注意：用例必须自己指定依赖清单。CI 用 requirements-ci.txt 安装（故意不含
uvicorn 的重依赖），真实 REQUIRED 在 CI 环境本来就不全 —— 拿真实清单断言
会变成“测试依赖 CI 恰好装了什么”，与 cmd_check 的逻辑无关。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))

import manage  # noqa: E402


@pytest.fixture()
def isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("AIKB_HOME", str(tmp_path))
    # 只用标准库模块当“已安装依赖”，把用例与 CI 实际装了什么解耦
    monkeypatch.setattr(manage, "REQUIRED", ["json", "os"])
    return tmp_path


def _run(monkeypatch, capsys, strict=False):
    monkeypatch.setattr(manage, "RETRIEVAL_REQUIRED", ["no_such_module_for_check_test"])
    rc = manage.cmd_check(argparse.Namespace(strict=strict))
    out = capsys.readouterr().out
    return rc, out


def test_missing_retrieval_dep_is_warning_not_silent_pass(isolated_home, monkeypatch, capsys):
    rc, out = _run(monkeypatch, capsys)
    assert rc == 0, "默认模式不应因检索依赖缺失而失败（开发机精简环境）"
    assert "[WARN] 缺少检索依赖: no_such_module_for_check_test" in out
    # 关键：结论文案不得再是“全部通过”
    assert "全部通过" not in out
    assert "能力未就绪" in out
    assert "pip install -r requirements.txt" in out, "必须给出修复命令，否则运维不知道怎么办"


def test_strict_mode_fails_on_missing_retrieval_dep(isolated_home, monkeypatch, capsys):
    rc, out = _run(monkeypatch, capsys, strict=True)
    assert rc == 1
    assert "--strict" in out


def test_missing_core_dependency_is_failure(isolated_home, monkeypatch, capsys):
    monkeypatch.setattr(manage, "REQUIRED", ["no_such_core_module_for_check_test"])
    monkeypatch.setattr(manage, "RETRIEVAL_REQUIRED", [])
    rc = manage.cmd_check(argparse.Namespace(strict=False))
    out = capsys.readouterr().out
    assert rc == 1
    assert "缺少依赖: no_such_core_module_for_check_test" in out
    assert "全部通过" not in out


def test_clean_environment_reports_all_green(isolated_home, monkeypatch, capsys):
    monkeypatch.setattr(manage, "RETRIEVAL_REQUIRED", [])
    rc = manage.cmd_check(argparse.Namespace(strict=True))
    out = capsys.readouterr().out
    assert rc == 0
    assert "全部通过" in out


def test_cli_exposes_strict_flag(isolated_home, monkeypatch):
    """CLI 必须暴露 --strict，否则 CI/部署无从选择严格模式。"""
    seen = {}

    def fake(args):
        seen["strict"] = getattr(args, "strict", "MISSING")
        return 0

    monkeypatch.setattr(manage, "cmd_check", fake)
    monkeypatch.setattr(sys, "argv", ["manage.py", "check", "--strict"])
    assert manage.main() == 0
    assert seen["strict"] is True
