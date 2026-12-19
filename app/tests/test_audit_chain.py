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


def test_switching_audit_path_does_not_break_chain(tmp_path, monkeypatch):
    """切换到另一个审计文件再切回来，两边都不能断链。

    2026-12-19 实锤缺陷（F2）：链尾只缓存哈希不缓存路径，换文件后把
    “别的文件”的哈希当本条的前驱，真实日志第 4 行就断链了。
    """
    home_a = tmp_path / "a"
    home_b = tmp_path / "b"
    monkeypatch.setattr(security, "AUDIT_ENABLED", True)
    monkeypatch.setattr(security, "_last_hash", None)
    monkeypatch.setattr(security, "_last_hash_path", None)

    monkeypatch.setenv("AIKB_HOME", str(home_a))
    security.write_audit({"action": "a1"})
    security.write_audit({"action": "a2"})

    monkeypatch.setenv("AIKB_HOME", str(home_b))
    security.write_audit({"action": "b1"})

    monkeypatch.setenv("AIKB_HOME", str(home_a))
    security.write_audit({"action": "a3"})

    for home in (home_a, home_b):
        path = home / "logs" / "audit.log"
        ok, lineno, message = security.verify_audit_chain(path)
        assert ok, f"{home} 断链于第 {lineno} 行: {message}"

    # B 文件的第一条必须是链锚点，不能指向 A 文件里的哈希
    b_records = [json.loads(ln) for ln in _lines(home_b / "logs" / "audit.log")]
    assert b_records[0]["prev_hash"] == ""

    # A 文件切回来后的第四条，必须接自己的第三条
    a_records = [json.loads(ln) for ln in _lines(home_a / "logs" / "audit.log")]
    assert len(a_records) == 3
    assert a_records[2]["prev_hash"] == a_records[1]["entry_hash"]


def test_rotation_starts_new_chain_anchor(tmp_path, monkeypatch):
    """轮转后新文件的第一条是锚点，不能指向已归档的旧文件链尾。"""
    monkeypatch.setattr(security, "AUDIT_ENABLED", True)
    monkeypatch.setattr(security, "_last_hash", None)
    monkeypatch.setattr(security, "_last_hash_path", None)
    monkeypatch.setenv("AIKB_HOME", str(tmp_path))
    monkeypatch.setattr(security, "AUDIT_MAX_BYTES", 1)

    security.write_audit({"action": "before-rotate"})
    security._rotate_if_needed()
    security.write_audit({"action": "after-rotate"})

    rotated = tmp_path / "logs" / "audit.log.1"
    fresh = tmp_path / "logs" / "audit.log"
    assert rotated.exists() and fresh.exists()
    ok, lineno, message = security.verify_audit_chain(fresh)
    assert ok, f"新文件断链于第 {lineno} 行: {message}"
    first = json.loads(_lines(fresh)[0])
    assert first["prev_hash"] == ""
    # 归档文件自身也要是完整链
    ok_old, lineno_old, message_old = security.verify_audit_chain(rotated)
    assert ok_old, f"归档文件断链于第 {lineno_old} 行: {message_old}"
