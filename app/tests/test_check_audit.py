"""依赖漏洞门禁的回归测试。

门禁最危险的失效方式不是报错，而是"永远返回 0"——看起来一直是绿的，
实际上什么都没拦。所以这里重点测三种必须变红的路径（未豁免 / 豁免过期 /
豁免缺字段），以及报告缺失时必须区分成输入错误（2）而不是通过（0）。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1] / "tools" / "check_audit.py"


def _run(report: Path, allowlist: Path, today: str | None = None):
    args = [sys.executable, str(TOOL), "--report", str(report), "--allowlist", str(allowlist)]
    if today:
        args += ["--today", today]
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )


def _write_report(path: Path, items: list[tuple[str, str, str]]) -> Path:
    """items: [(包名, 版本, 漏洞ID)]"""
    by_pkg: dict[str, dict] = {}
    for name, version, vid in items:
        dep = by_pkg.setdefault(name, {"name": name, "version": version, "vulns": []})
        dep["vulns"].append({"id": vid, "fix_versions": ["9.9.9"]})
    path.write_text(json.dumps({"dependencies": list(by_pkg.values())}), encoding="utf-8")
    return path


def _write_allowlist(path: Path, entries: list[dict]) -> Path:
    path.write_text(json.dumps({"allow": entries}, ensure_ascii=False), encoding="utf-8")
    return path


def test_clean_report_passes(tmp_path):
    report = _write_report(tmp_path / "audit.json", [])
    allow = _write_allowlist(tmp_path / "allow.json", [])
    result = _run(report, allow)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "通过" in result.stdout


def test_unexempted_vulnerability_blocks(tmp_path):
    report = _write_report(tmp_path / "audit.json", [("starlette", "0.38.6", "PYSEC-2026-1943")])
    allow = _write_allowlist(tmp_path / "allow.json", [])
    result = _run(report, allow)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "[BLOCK]" in result.stdout
    assert "starlette" in result.stdout


def test_valid_exemption_passes(tmp_path):
    report = _write_report(tmp_path / "audit.json", [("jinja2", "3.1.4", "PYSEC-2026-1")])
    allow = _write_allowlist(tmp_path / "allow.json", [{
        "id": "PYSEC-2026-1",
        "package": "jinja2",
        "reason": "调用路径不经过模板沙箱",
        "expires": "2030-01-01",
        "owner": "陈黎",
    }])
    result = _run(report, allow, today="2026-12-12")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "已豁免且在有效期内: 1" in result.stdout


def test_expired_exemption_blocks(tmp_path):
    """到期必须转红，否则豁免会变成永久白名单。"""
    report = _write_report(tmp_path / "audit.json", [("jinja2", "3.1.4", "PYSEC-2026-1")])
    allow = _write_allowlist(tmp_path / "allow.json", [{
        "id": "PYSEC-2026-1",
        "package": "jinja2",
        "reason": "临时豁免",
        "expires": "2026-01-01",
        "owner": "陈黎",
    }])
    result = _run(report, allow, today="2026-12-12")
    assert result.returncode == 1, result.stdout + result.stderr
    assert "[STALE]" in result.stdout


def test_exemption_missing_fields_rejected(tmp_path):
    """五字段缺一即失败：防止出现没有责任人和到期日的无主豁免。"""
    report = _write_report(tmp_path / "audit.json", [("jinja2", "3.1.4", "PYSEC-2026-1")])
    allow = _write_allowlist(tmp_path / "allow.json", [{"id": "PYSEC-2026-1", "package": "jinja2"}])
    result = _run(report, allow)
    assert result.returncode != 0
    assert "缺字段" in (result.stdout + result.stderr)
    assert "reason" in (result.stdout + result.stderr)


def test_alias_duplicates_are_deduplicated(tmp_path):
    """同一漏洞以 CVE 与 PYSEC 两个别名出现时，不应重复计数。"""
    report = _write_report(tmp_path / "audit.json", [("pillow", "10.4.0", "PYSEC-2026-7")])
    data = json.loads(report.read_text(encoding="utf-8"))
    data["dependencies"][0]["vulns"].append({"id": "PYSEC-2026-7", "fix_versions": ["13.0.0"]})
    report.write_text(json.dumps(data), encoding="utf-8")
    allow = _write_allowlist(tmp_path / "allow.json", [])
    result = _run(report, allow)
    assert result.returncode == 1
    assert "漏洞条目: 1" in result.stdout


def test_missing_report_is_input_error(tmp_path):
    """报告缺失是环境问题（2），不能与"有漏洞"（1）混为一谈。"""
    result = _run(tmp_path / "nope.json", tmp_path / "allow.json")
    assert result.returncode == 2


def test_broken_json_is_input_error(tmp_path):
    bad = tmp_path / "audit.json"
    bad.write_text("{not json", encoding="utf-8")
    result = _run(bad, tmp_path / "allow.json")
    assert result.returncode == 2
