"""CI 依赖清单一致性检查的回归测试。

这个脚本守护的是"两份清单不许漂移"这条纪律。它自身最危险的失效方式是
永远返回 0 —— 那样漂移会静默通过，门禁又变回装饰品。因此这里正反两个方向
都要覆盖：一致必须放行，漂移必须拦住，输入有问题必须区别于"一致"（返回 2）。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"


def _load_module():
    spec = importlib.util.spec_from_file_location(
        "check_ci_requirements", TOOLS / "check_ci_requirements.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


check_ci = _load_module()


def _run(tmp_path: Path, shipped: str, ci: str, capsys):
    shipped_path = tmp_path / "requirements.txt"
    ci_path = tmp_path / "requirements-ci.txt"
    shipped_path.write_text(shipped, encoding="utf-8")
    ci_path.write_text(ci, encoding="utf-8")
    code = check_ci.main(["--shipped", str(shipped_path), "--ci", str(ci_path)])
    out, err = capsys.readouterr()
    return code, out + err


def test_identical_lists_pass(tmp_path, capsys):
    content = "fastapi==0.168.0\npydantic==2.9.2\n"
    code, output = _run(tmp_path, content, content, capsys)
    assert code == 0, output
    assert "[OK]" in output


def test_version_drift_fails(tmp_path, capsys):
    code, output = _run(
        tmp_path,
        "fastapi==0.168.0\npydantic==2.9.2\n",
        "fastapi==0.168.0\npydantic==2.14.4\n",
        capsys,
    )
    assert code == 1, output
    assert "版本不一致" in output
    assert "pydantic" in output


def test_unpinned_ci_entry_fails(tmp_path, capsys):
    code, output = _run(tmp_path, "fastapi==0.168.0\n", "fastapi\n", capsys)
    assert code == 1, output
    assert "未锁版本" in output


def test_unknown_ci_only_package_fails(tmp_path, capsys):
    code, output = _run(
        tmp_path,
        "fastapi==0.168.0\n",
        "fastapi==0.168.0\nsentence-transformers==6.3.0\n",
        capsys,
    )
    assert code == 1, output
    assert "白名单" in output


def test_allowed_tooling_packages_pass(tmp_path, capsys):
    code, output = _run(
        tmp_path,
        "fastapi==0.168.0\n",
        "fastapi==0.168.0\npytest==9.2.0\nruff==0.17.7\nmypy==2.4.1\n",
        capsys,
    )
    assert code == 0, output


def test_extras_and_comments_are_parsed(tmp_path, capsys):
    code, output = _run(
        tmp_path,
        "uvicorn[standard]==0.30.6\n",
        "uvicorn[standard]==0.30.6  # 与发布清单一致\n",
        capsys,
    )
    assert code == 0, output


def test_missing_file_returns_2(tmp_path, capsys):
    shipped_path = tmp_path / "requirements.txt"
    shipped_path.write_text("fastapi==0.168.0\n", encoding="utf-8")
    code = check_ci.main([
        "--shipped", str(shipped_path),
        "--ci", str(tmp_path / "does-not-exist.txt"),
    ])
    _, err = capsys.readouterr()
    assert code == 2
    assert "找不到依赖清单" in err


def test_empty_list_returns_2(tmp_path, capsys):
    code, output = _run(tmp_path, "# 只有注释\n", "fastapi==0.168.0\n", capsys)
    assert code == 2, output


def test_repo_lists_are_consistent():
    """仓库里真实的两份清单必须一致 —— 防止有人改了一处就跑。"""
    app_dir = Path(__file__).resolve().parents[1]
    code = check_ci.main([
        "--shipped", str(app_dir / "requirements.txt"),
        "--ci", str(app_dir / "requirements-ci.txt"),
    ])
    assert code == 0


def test_chinese_output_survives_cp1252_console(tmp_path, monkeypatch):
    """Windows 控制台是 cp1252，打印中文会抛 UnicodeEncodeError。

    这里用一个真实的 cp1252 流模拟：脚本必须先自愈成 UTF-8 再输出，
    否则门禁会在 Windows 上因"打印失败"而红 —— 与判定结果无关的失败。
    """
    import io

    shipped = tmp_path / "requirements.txt"
    ci = tmp_path / "requirements-ci.txt"
    shipped.write_text("fastapi==0.168.0\n", encoding="utf-8")
    ci.write_text("fastapi==0.168.0\n", encoding="utf-8")

    raw = io.BytesIO()
    console = io.TextIOWrapper(raw, encoding="cp1252", errors="strict")
    monkeypatch.setattr(sys, "stdout", console)

    code = check_ci.main(["--shipped", str(shipped), "--ci", str(ci)])

    console.flush()
    assert code == 0
    assert "[OK]" in raw.getvalue().decode("utf-8")
