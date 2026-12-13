# -*- coding: utf-8 -*-
"""`tools/scan_secrets.py` 的回归测试。

密钥扫描的两种错都很贵：漏报＝密钥进仓库；误报＝团队往 allowlist 里堆垃圾，
最后 allowlist 变成"啥都放行"。所以这里两个方向都钉住，并且在临时 git 仓库里
跑真实 CLI（历史扫描离开 git 就无从验证）。

样本里的密钥一律是**格式合法但内容虚构**的串，写在这里也只用于测试。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "tools" / "scan_secrets.py"

FAKE_AWS = "AKIA" + "Q" * 16
FAKE_GH = "ghp_" + "z" * 36


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.com",
        },
    )


def make_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    return repo


def run(repo: Path, *args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=120,
    )


def test_clean_repo_passes(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "a.py").write_text("print('hello')\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    result = run(repo)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "OK" in result.stdout


def test_aws_key_in_worktree_is_reported(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "cfg.py").write_text(f'AWS = "{FAKE_AWS}"\n', encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    result = run(repo, "--tree")
    assert result.returncode == 1
    assert "aws_key" in result.stdout


def test_github_token_is_reported(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "ci.py").write_text(f'TOKEN = "{FAKE_GH}"\n', encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    result = run(repo, "--tree")
    assert result.returncode == 1
    assert "github_token" in result.stdout


def test_generic_password_literal_is_reported(tmp_path):
    repo = make_repo(tmp_path)
    # 拼出来而不是写成字面量：否则本文件自己就是一处命中，真实仓库扫描会变红
    # （第一次提交就是这么被自己的门禁拦下来的——规则是对的，样本得让路）
    literal = 'password = "' + "s3cr3t" + '-值-9"\n'
    (repo / "db.py").write_text(literal, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    assert run(repo, "--tree").returncode == 1


def test_allowlist_entry_suppresses_hit(tmp_path):
    """豁免必须自带理由；这条同时也保证 allowlist 的匹配键真的生效。"""
    repo = make_repo(tmp_path)
    (repo / "cfg.py").write_text(f'AWS = "{FAKE_AWS}"\n', encoding="utf-8")
    (repo / ".secrets-allowlist").write_text(
        "cfg.py:aws_key  # 测试样本，非真实凭据\n", encoding="utf-8"
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    result = run(repo, "--tree")
    assert result.returncode == 0, result.stdout


def test_placeholder_values_are_not_reported(tmp_path):
    """占位符不该逼人写豁免，否则 allowlist 会被垃圾淹没。"""
    repo = make_repo(tmp_path)
    (repo / "sample.py").write_text(
        'password = "changeme-please"\nAPI_KEY = "test-secret-1234"\n', encoding="utf-8"
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    result = run(repo, "--tree")
    assert result.returncode == 0, result.stdout


def test_binary_and_doc_suffixes_are_skipped(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "logo.png").write_bytes(FAKE_AWS.encode())
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    assert run(repo, "--tree").returncode == 0


def test_history_scan_catches_deleted_secret(tmp_path):
    """密钥删掉也没用——旧提交里仍然取得出来，所以历史必须单独扫。"""
    repo = make_repo(tmp_path)
    (repo / "cfg.py").write_text(f'AWS = "{FAKE_AWS}"\n', encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "add key")
    (repo / "cfg.py").write_text("AWS = None\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "remove key")

    tree_only = run(repo, "--tree")
    assert tree_only.returncode == 0, tree_only.stdout
    hist = run(repo, "--history")
    assert hist.returncode == 1
    assert "aws_key" in hist.stdout


def test_allowlist_file_does_not_match_itself(tmp_path):
    """allowlist 里必然写着被豁免的串，扫它自己会永久自命中。"""
    repo = make_repo(tmp_path)
    (repo / "cfg.py").write_text(f'AWS = "{FAKE_AWS}"\n', encoding="utf-8")
    (repo / ".secrets-allowlist").write_text(f"cfg.py  # {FAKE_AWS}\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    assert run(repo, "--tree").returncode == 0


def test_non_git_root_fails_loudly(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    result = run(plain)
    assert result.returncode == 1
    assert "不是 git 仓库" in result.stdout


def test_real_repo_is_clean():
    """真实仓库必须干净；这条挂了说明有人提交了凭据。"""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--tree"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=180,
    )
    assert result.returncode == 0, result.stdout + result.stderr
