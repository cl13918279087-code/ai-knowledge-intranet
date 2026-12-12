#!/usr/bin/env python3
"""校验哈希锁文件完整性（整改第 31 项）。

--require-hashes 模式下 pip 要求每个依赖都带哈希。锁文件少写一条哈希，
安装时才会报错，代价是整条 CI 队列。这里提前检查：每个 `name==version`
行必须至少带一条 `--hash=sha256:`，且不能出现未锁版本的裸依赖。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

PIN = re.compile(r"^([A-Za-z0-9_.\-]+)==([^\s;]+)")



def _utf8_stdout() -> None:
    """Windows 控制台默认 cp1252，打印中文/框线字符会抛 UnicodeEncodeError。
    统一改成 UTF-8 并按需替换不可编码字符，避免门禁因编码问题假失败。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

def main(argv: list[str]) -> int:
    path = Path(argv[1] if len(argv) > 1 else "requirements.lock")
    if not path.exists():
        print(f"FAIL: 找不到 {path}")
        return 1

    lines = path.read_text(encoding="utf-8").splitlines()
    index = {line.split("==")[0].lower(): i for i, line in enumerate(lines) if PIN.match(line)}

    bare, unhashed = [], []
    for idx, line in enumerate(lines):
        if not PIN.match(line):
            continue
        block = [line]
        j = idx + 1
        while j < len(lines) and (lines[j].startswith((" ", "\t")) or "--hash=" in lines[j]):
            block.append(lines[j])
            j += 1
        if not any("--hash=sha256:" in b for b in block):
            unhashed.append(line)

    for line in lines:
        if line.strip() and not line.startswith(("#", "-", " ", "\t")) and "==" not in line:
            bare.append(line)

    print(f"锁定依赖 {len(index)} 个")
    if unhashed:
        print(f"FAIL: {len(unhashed)} 个依赖缺哈希：")
        for line in unhashed[:10]:
            print("  " + line)
        return 1
    if bare:
        print(f"FAIL: {len(bare)} 行未锁版本：")
        for line in bare[:10]:
            print("  " + line)
        return 1
    print("OK: 所有依赖均已锁定且带 sha256 哈希")
    return 0


if __name__ == "__main__":
    _utf8_stdout()
    raise SystemExit(main(sys.argv))
