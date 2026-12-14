# -*- coding: utf-8 -*-
"""生成物归属命名与输出目录收敛。

归属前缀是 `/api/files`、`/api/download` 唯一的权限判据，任何一处判错都是越权。
"""
from pathlib import Path

import pytest

import artifacts as A


@pytest.fixture
def no_principal(monkeypatch):
    monkeypatch.setattr("security.current_principal", lambda: None)


@pytest.fixture
def as_user(monkeypatch):
    def _set(username):
        class _P:
            role = "viewer"
            auth_method = "jwt"

        p = _P()
        p.username = username
        monkeypatch.setattr("security.current_principal", lambda: p)
        return p

    return _set


# ---------- owner_prefix ----------

def test_owner_prefix_without_principal_is_system(no_principal):
    assert A.owner_prefix() == "system"


def test_owner_prefix_uses_username(as_user):
    as_user("alice")
    assert A.owner_prefix() == "alice"


def test_owner_prefix_survives_security_failure(monkeypatch):
    """认证模块出问题时不能把生成流程带崩，退回 system。"""
    def _boom():
        raise RuntimeError("no context")

    monkeypatch.setattr("security.current_principal", _boom)
    assert A.owner_prefix() == "system"


def test_owner_prefix_empty_username_falls_back(monkeypatch):
    class _P:
        username = ""
        role = "viewer"

    monkeypatch.setattr("security.current_principal", lambda: _P())
    assert A.owner_prefix() == "system"


# ---------- parse_owner ----------

def test_parse_owner_without_sep_is_none():
    assert A.parse_owner("report.pdf") is None


def test_parse_owner_returns_prefix():
    assert A.parse_owner("alice__report.pdf") == "alice"


def test_parse_owner_strips_directories():
    assert A.parse_owner("/var/gen/bob__x.png") == "bob"


def test_parse_owner_rejects_empty_prefix():
    assert A.parse_owner("__report.pdf") is None


def test_parse_owner_rejects_dot_prefixes():
    assert A.parse_owner("..__x.pdf") is None
    assert A.parse_owner(".__x.pdf") is None


def test_parse_owner_treats_both_separators_as_directories():
    # 旧实现用 os.path.basename：Windows 把 "a\\b__x.pdf" 截成 "b__x.pdf"、
    # POSIX 原样保留再因为前缀含反斜杠被拒——同一份文件两端解析出不同属主。
    # 现在两种分隔符一律当目录分隔符，结果是确定的。
    assert A.parse_owner("a\\b__x.pdf") == "b"
    assert A.parse_owner("a/b__x.pdf") == "b"


def test_parse_owner_never_returns_a_separator_in_prefix():
    for name in ("a\\b__x.pdf", "a/b__x.pdf", "/tmp/alice__x.pdf", "..\\..__x.pdf"):
        owner = A.parse_owner(name)
        assert owner is None or ("/" not in owner and "\\" not in owner), name


# ---------- owned_name ----------

def test_owned_name_prefixes_plain_name():
    assert A.owned_name("a.pdf", "alice") == "alice__a.pdf"


def test_owned_name_is_idempotent_for_same_owner():
    assert A.owned_name("alice__a.pdf", "alice") == "alice__a.pdf"


def test_owned_name_cannot_be_used_to_impersonate():
    """用户可控文件名自带别人的前缀时，必须被压平再挂到真实属主下。"""
    assert A.owned_name("admin__报表.pdf", "viewer1") == "viewer1__admin_报表.pdf"


def test_owned_name_flattens_separators_to_keep_prefix_trustworthy():
    name = A.owned_name("a__b__c.pdf", "alice")
    assert A.parse_owner(name) == "alice"


def test_owned_name_uses_current_principal_when_owner_omitted(as_user):
    as_user("carol")
    assert A.owned_name("x.png") == "carol__x.png"


def test_owned_name_strips_directories():
    assert A.owned_name("../../etc/x.pdf", "alice") == "alice__x.pdf"


def test_owned_path_joins_directory(tmp_path):
    assert A.owned_path(tmp_path, "x.png", "alice") == tmp_path / "alice__x.png"


# ---------- adopt ----------

def test_adopt_missing_file_is_noop(tmp_path):
    missing = tmp_path / "nope.png"
    assert A.adopt(missing, "alice") == missing


def test_adopt_renames_into_owned_name(tmp_path):
    src = tmp_path / "info.png"
    src.write_bytes(b"x")
    out = A.adopt(src, "alice")
    assert out.name == "alice__info.png"
    assert out.exists() and not src.exists()


def test_adopt_is_idempotent(tmp_path):
    src = tmp_path / "alice__info.png"
    src.write_bytes(b"x")
    assert A.adopt(src, "alice") == src


def test_adopt_keeps_original_when_rename_fails(tmp_path, monkeypatch):
    src = tmp_path / "info.png"
    src.write_bytes(b"x")

    def _fail(self, target):
        raise OSError("cross-device")

    monkeypatch.setattr(Path, "replace", _fail)
    assert A.adopt(src, "alice") == src
    assert src.exists()


# ---------- 生成目录收敛 ----------

def test_confined_output_dir_defaults_to_generated_root(monkeypatch, tmp_path):
    from routers import generate as R

    monkeypatch.setattr(R, "GENERATED_FILES_DIR", tmp_path)
    assert R._confined_output_dir(None) == str(tmp_path.resolve())
    assert R._confined_output_dir("") == str(tmp_path.resolve())


def test_confined_output_dir_allows_subdirectory(monkeypatch, tmp_path):
    from routers import generate as R

    monkeypatch.setattr(R, "GENERATED_FILES_DIR", tmp_path)
    sub = tmp_path / "ppt"
    sub.mkdir()
    assert R._confined_output_dir(str(sub)) == str(sub.resolve())


def test_confined_output_dir_accepts_the_root_itself(monkeypatch, tmp_path):
    from routers import generate as R

    monkeypatch.setattr(R, "GENERATED_FILES_DIR", tmp_path)
    assert R._confined_output_dir(str(tmp_path)) == str(tmp_path.resolve())


@pytest.mark.parametrize("requested", ["/tmp", "/etc", "/", "/etc/cron.d"])
def test_confined_output_dir_rejects_outside_paths(monkeypatch, tmp_path, requested):
    """``output_dir`` 是请求体字段，不能让它把文件写到系统目录。"""
    from routers import generate as R

    monkeypatch.setattr(R, "GENERATED_FILES_DIR", tmp_path)
    assert R._confined_output_dir(requested) == str(tmp_path.resolve())


def test_confined_output_dir_blocks_traversal(monkeypatch, tmp_path):
    from routers import generate as R

    root = tmp_path / "generated"
    root.mkdir()
    monkeypatch.setattr(R, "GENERATED_FILES_DIR", root)
    assert R._confined_output_dir(str(root / ".." / "..")) == str(root.resolve())


def test_confined_output_dir_handles_broken_path(monkeypatch, tmp_path):
    from routers import generate as R

    monkeypatch.setattr(R, "GENERATED_FILES_DIR", tmp_path)
    assert R._confined_output_dir("a\x00b") == str(tmp_path.resolve())


# ---------- unique_stamp ----------

def test_unique_stamp_does_not_repeat_within_one_tick():
    """Windows 时钟粒度约 15.6ms，微秒字段会重复，连续两次生成会互相覆盖。"""
    stamps = [A.unique_stamp() for _ in range(500)]
    assert len(set(stamps)) == len(stamps)


def test_unique_stamp_keeps_readable_time_prefix():
    import re

    assert re.fullmatch(r"\d{6}_[0-9a-f]{8}", A.unique_stamp())
