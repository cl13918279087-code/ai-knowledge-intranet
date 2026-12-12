#!/usr/bin/env python3
"""跨平台文档校验：链接、编码、BOM、行尾、文件名规范化。

用法：python tools/check_docs.py
退出码：0 通过，1 存在问题。
仅依赖标准库，可在 Windows / Linux / macOS 上运行。
"""
from __future__ import annotations

import pathlib
import re
import sys
import unicodedata

ROOT = pathlib.Path(__file__).resolve().parent.parent
SKIP_DIRS = {".git", "node_modules", ".venv", ".venv-port", "__pycache__"}
LINK_RE = re.compile(r'!?\[[^\]]*\]\(([^)\s]+)\)')

errors: list[str] = []
warnings: list[str] = []


def iter_markdown() -> list[pathlib.Path]:
    files = []
    for p in ROOT.rglob("*.md"):
        if any(part in SKIP_DIRS for part in p.parts):
            continue
        files.append(p)
    return sorted(files)


def check_file(path: pathlib.Path) -> None:
    rel = path.relative_to(ROOT).as_posix()
    raw = path.read_bytes()

    if raw.startswith(b"\xef\xbb\xbf"):
        errors.append(f"{rel}: 存在 UTF-8 BOM")
    if b"\r\n" in raw:
        errors.append(f"{rel}: 存在 CRLF 行尾（应统一为 LF）")
    if raw and not raw.endswith(b"\n"):
        warnings.append(f"{rel}: 文件末尾缺少换行")

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        errors.append(f"{rel}: 非 UTF-8 编码")
        return

    # macOS 常见 NFD 规范化问题：文件名含分解形式字符
    name = path.name
    if unicodedata.normalize("NFC", name) != name:
        errors.append(f"{rel}: 文件名不是 NFC 规范形式（macOS 易产生 NFD）")

    for match in LINK_RE.finditer(text):
        target = match.group(1)
        if target.startswith(("http://", "https://", "mailto:", "#")):
            continue
        clean = target.split("#", 1)[0]
        if not clean:
            continue
        if not (path.parent / clean).exists():
            errors.append(f"{rel}: 断链 -> {target}")


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:
        pass

    files = iter_markdown()
    for path in files:
        check_file(path)

    print(f"检查文件数: {len(files)}")
    for item in errors:
        print(f"[ERROR] {item}")
    for item in warnings:
        print(f"[WARN ] {item}")
    print(f"结果: {len(errors)} 个错误, {len(warnings)} 个警告")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
