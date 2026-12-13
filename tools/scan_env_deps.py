#!/usr/bin/env python3
"""硬编码环境扫描（整改第 33 项）。

原来的门禁只有一条 grep：`/Users/[a-z]|/opt/homebrew|.plist|launchd`。
它漏掉了 Windows 盘符、临时目录、平台专用命令（say/ffmpeg/powershell）、
以及写死的端口与主机名 —— 而这几类恰恰是跨平台失败的主因。

豁免方式：在命中行加注释 `# env-scan-allow: <理由>`，理由不能为空。
用注释而不是全局白名单，是因为豁免必须贴着代码，评审时一眼能看到。

`--root <目录>`：只扫指定目录（默认扫 src/、tools/ 与本文件所在仓库的 manage.py）。
加它是为了让规则可被反证——把样本写进真实源码树是自找麻烦，而没被反证过的
正则，松一格漏一类、紧一格就被团队整体绕过。
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "app"
TARGETS = [APP / "src", APP / "manage.py", APP / "tools", REPO / "tools"]

PATTERNS = [
    ("posix_home", re.compile(r"/Users/[A-Za-z]|/home/[A-Za-z]")),
    ("brew_path", re.compile(r"/opt/homebrew|/usr/local/Cellar")),
    ("windows_path", re.compile(r"\b[A-Za-z]:\\\\?[A-Za-z]")),
    ("temp_dir", re.compile(r"[\"'](?:/tmp/|/var/tmp/|C:\\\\Temp)")),
    # 只匹配"被当成命令用"的写法：加引号的命令名，或出现在 subprocess 调用里。
    # 文档/注释里提到 say 是说明，不该报。
    ("mac_only_cmd", re.compile(r"[\"'](?:say|osascript|pbcopy)[\"']|subprocess\.\w+\(\s*\[\s*[\"']say[\"']")),
    ("win_only_cmd", re.compile(r"(?<![\w./-])(?:powershell|cmd\.exe|\.bat\b)")),
    ("hardcoded_host", re.compile(r"(?<![\w.])localhost:\d{2,5}|127\.0\.0\.1:\d{2,5}")),
    ("launchd", re.compile(r"launchctl|\.plist\b")),
]

ALLOW_MARK = "env-scan-allow:"
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", ".venv-port", "frontend"}


SELF = Path(__file__).resolve()



def _utf8_stdout() -> None:
    """Windows 控制台默认 cp1252，打印中文/框线字符会抛 UnicodeEncodeError。
    统一改成 UTF-8 并按需替换不可编码字符，避免门禁因编码问题假失败。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

def iter_files(targets=None, self_path=SELF):
    for root in (targets or TARGETS):
        if not root.exists():
            continue
        if root.is_file():
            yield root
            continue
        for path in root.rglob("*.py"):
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            if path.resolve() == self_path:  # 扫描器自身的模式定义不是待检代码
                continue
            yield path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="硬编码环境依赖扫描")
    ap.add_argument("--root", default=None, help="只扫该目录（默认：src/tools/manage.py）")
    args = ap.parse_args(argv)

    if args.root:
        target = Path(args.root).resolve()
        if not target.is_dir():
            print(f"[ERROR] 目录不存在: {target}")
            return 1
        targets = [target]
        base = target
    else:
        targets = TARGETS
        base = REPO

    hits = []
    for path in iter_files(targets=targets):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (UnicodeDecodeError, OSError):
            continue
        for lineno, line in enumerate(lines, start=1):
            stripped = line.lstrip()
            if stripped.startswith("#"):
                continue  # 注释里提到平台命令是说明，不是调用
            if ALLOW_MARK in line:
                reason = line.split(ALLOW_MARK, 1)[1].strip()
                if not reason:
                    hits.append((path, lineno, "empty_allow_reason", line.strip()[:120]))
                continue
            for kind, rx in PATTERNS:
                if rx.search(line):
                    hits.append((path, lineno, kind, line.strip()[:120]))
                    break

    if not hits:
        print("OK: 未发现硬编码环境依赖")
        return 0

    print(f"FAIL: 发现 {len(hits)} 处硬编码环境依赖")
    for path, lineno, kind, text in hits:
        try:
            rel = path.relative_to(base)
        except ValueError:
            rel = path
        print(f"  [{kind}] {rel}:{lineno} {text}")
    print(f"\n如确需保留，在该行加注释：{ALLOW_MARK} <理由>")
    return 1


if __name__ == "__main__":
    _utf8_stdout()
    raise SystemExit(main())
