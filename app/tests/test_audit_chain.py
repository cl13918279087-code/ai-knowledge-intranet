"""审计日志哈希链：能发现改单条、删中间条、插条。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR / "src"))

import security  # noqa: E402


@pytest.fixture()
def audit_home(tmp_path, monkeypatch):
    monkeypatch.setenv("AIKB_HOME", str(tmp_path))
    monkeypatch.setattr(security, "AUDIT_ENABLED", True)
    monkeypatch.setattr(security, "_last_hash", None)
    return tmp_path


def _lines(path: Path) -> list[str]:
    return [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


def test_chain_is_built_and_verifies(audit_home):
    for i in range(4):
        security.write_audit({"action": f"act{i}", "result": "allow"})
    path = security.audit_path()
    ok, lineno, message = security.verify_audit_chain(path)
    assert ok, message
    records = [json.loads(ln) for ln in _lines(path)]
    assert records[0]["prev_hash"] == ""
    for prev, cur in zip(records, records[1:]):  # noqa: B905
        assert cur["prev_hash"] == prev["entry_hash"]


def test_tampered_field_is_detected(audit_home):
    for i in range(3):
        security.write_audit({"action": f"act{i}", "result": "allow"})
    path = security.audit_path()
    records = [json.loads(ln) for ln in _lines(path)]
    records[1]["result"] = "deny"
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False, sort_keys=True) for r in records) + "\n",
        encoding="utf-8",
    )
    ok, lineno, _ = security.verify_audit_chain(path)
    assert not ok and lineno == 2


def test_deleted_middle_record_is_detected(audit_home):
    for i in range(4):
        security.write_audit({"action": f"act{i}"})
    path = security.audit_path()
    lines = _lines(path)
    path.write_text("\n".join([lines[0], lines[2], lines[3]]) + "\n", encoding="utf-8")
    ok, lineno, message = security.verify_audit_chain(path)
    assert not ok and lineno == 2
    assert "prev_hash" in message


def test_chain_continues_across_process_restart(audit_home):
    security.write_audit({"action": "first"})
    # 模拟进程重启：内存里的链尾丢失，必须从文件末尾恢复
    security._last_hash = None
    security.write_audit({"action": "second"})
    ok, _, message = security.verify_audit_chain()
    assert ok, message
    records = [json.loads(ln) for ln in _lines(security.audit_path())]
    assert records[1]["prev_hash"] == records[0]["entry_hash"]
