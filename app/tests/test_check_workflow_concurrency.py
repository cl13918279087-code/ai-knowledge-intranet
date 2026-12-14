# -*- coding: utf-8 -*-
"""并发守卫工具的回归。

一个永远输出 OK 的检查器比没有检查器更糟：它给人"这条约束有人守着"的错觉。
所以这里既测放行，也测它在各种退化写法下必须判失败。
"""
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "check_workflow_concurrency.py"


def _run(tmp_path, content):
    (tmp_path / "wf.yml").write_text(content, encoding="utf-8", newline="\n")
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--dir", str(tmp_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )


BASE = """name: t
on: push
jobs:
  j:
    runs-on: ubuntu-latest
    steps:
      - run: echo hi
"""


def test_constant_cancel_on_master_is_rejected(tmp_path):
    """就是 2026-12-14 把 56bf510 吞掉的那份写法。"""
    r = _run(
        tmp_path,
        BASE.replace(
            "jobs:",
            "concurrency:\n  group: wf-${{ github.ref }}\n  cancel-in-progress: true\n\njobs:",
        ),
    )
    assert r.returncode == 1, r.stdout
    assert "cancel-in-progress 恒为 true" in r.stdout


def test_string_true_also_rejected(tmp_path):
    """YAML 里写成字符串 "true" 一样会被 GitHub 当真值。"""
    r = _run(
        tmp_path,
        BASE.replace(
            "jobs:",
            'concurrency:\n  group: wf-${{ github.ref }}\n  cancel-in-progress: "true"\n\njobs:',
        ),
    )
    assert r.returncode == 1, r.stdout


def test_expression_cancel_without_run_id_is_rejected(tmp_path):
    """把 true 换成表达式还不够：group 不唯一时，pending 仍会被挤掉。"""
    r = _run(
        tmp_path,
        BASE.replace(
            "jobs:",
            "concurrency:\n"
            "  group: wf-${{ github.ref }}\n"
            "  cancel-in-progress: ${{ github.event_name == 'pull_request' }}\n\njobs:",
        ),
    )
    assert r.returncode == 1, r.stdout
    assert "run_id" in r.stdout


def test_pr_only_cancel_with_run_id_passes(tmp_path):
    """当前的标准写法：PR 取消、master 每次独占组。"""
    r = _run(
        tmp_path,
        BASE.replace(
            "jobs:",
            "concurrency:\n"
            "  group: wf-${{ github.ref }}-${{ github.event_name == 'pull_request'"
            " && 'pr' || github.run_id }}\n"
            "  cancel-in-progress: ${{ github.event_name == 'pull_request' }}\n\njobs:",
        ),
    )
    assert r.returncode == 0, r.stdout


def test_no_concurrency_passes(tmp_path):
    r = _run(tmp_path, BASE)
    assert r.returncode == 0, r.stdout


def test_cancel_false_passes(tmp_path):
    r = _run(
        tmp_path,
        BASE.replace(
            "jobs:",
            "concurrency:\n  group: wf-${{ github.ref }}\n  cancel-in-progress: false\n\njobs:",
        ),
    )
    assert r.returncode == 0, r.stdout


def test_missing_dir_is_input_error(tmp_path):
    r = subprocess.run(
        [sys.executable, str(SCRIPT), "--dir", str(tmp_path / "nope")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert r.returncode == 2


def test_empty_dir_is_input_error(tmp_path):
    r = subprocess.run(
        [sys.executable, str(SCRIPT), "--dir", str(tmp_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert r.returncode == 2


def test_broken_yaml_is_input_error(tmp_path):
    r = _run(tmp_path, "name: [unclosed\n")
    assert r.returncode == 2


def test_real_repo_passes():
    """真实仓库必须干净：这条挂了说明有人把取消行为加回来了。"""
    r = subprocess.run(
        [sys.executable, str(SCRIPT)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert r.returncode == 0, r.stdout + r.stderr
