#!/usr/bin/env python3
"""跨平台文档校验：链接、编码、BOM、行尾、文件名规范化。

用法：python tools/check_docs.py [--root <目录>]
退出码：0 通过，1 存在问题。
仅依赖标准库，可在 Windows / Linux / macOS 上运行。

`--root` 存在的理由：校验器原先只能检查自己所在仓库，想验证"它能发现问题"
就必须往真实文档树里塞坏文件——所以它一直没测试。指定根目录后，可以拿临时
目录构造 BOM/CRLF/断链/非 UTF-8 的样本，反证每条规则真的会报错。
"""
from __future__ import annotations

import argparse
import pathlib
import re
import sys
import unicodedata

ROOT = pathlib.Path(__file__).resolve().parent.parent
SKIP_DIRS = {".git", "node_modules", ".venv", ".venv-port", "__pycache__"}
LINK_RE = re.compile(r'!?\[[^\]]*\]\(([^)\s]+)\)')

errors: list[str] = []
warnings: list[str] = []


def iter_markdown(root: pathlib.Path) -> list[pathlib.Path]:
    files = []
    for p in root.rglob("*.md"):
        if any(part in SKIP_DIRS for part in p.relative_to(root).parts):
            continue
        files.append(p)
    return sorted(files)


def check_file(path: pathlib.Path, root: pathlib.Path) -> None:
    rel = path.relative_to(root).as_posix()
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


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:
        pass

    parser = argparse.ArgumentParser(description="跨平台文档校验")
    parser.add_argument("--root", default=None, help="待校验目录（默认：本脚本所在仓库根）")
    args = parser.parse_args(argv)
    root = pathlib.Path(args.root).resolve() if args.root else ROOT
    if not root.is_dir():
        print(f"[ERROR] 目录不存在: {root}")
        return 1

    files = iter_markdown(root)
    for path in files:
        check_file(path, root)

    print(f"检查文件数: {len(files)}")
    for item in errors:
        print(f"[ERROR] {item}")
    for item in warnings:
        print(f"[WARN ] {item}")
    print(f"结果: {len(errors)} 个错误, {len(warnings)} 个警告")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
