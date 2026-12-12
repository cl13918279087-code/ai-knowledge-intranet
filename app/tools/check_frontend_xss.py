#!/usr/bin/env python3
"""前端 XSS 静态检查：innerHTML 拼接未转义的动态值即失败。

判断规则（故意保守，宁可误报）：
1. 只看 `innerHTML =` 赋值语句及其后续 3 行（多行拼接常见）。
2. 赋值内容里出现变量拼接（`+ ident`）或模板插值（`${...}`）时，
   要求同一片段中出现 escHtml( / safeUrl( / textContent。
3. 纯字符串字面量赋值（静态骨架）不算问题。

退出码 0 = 通过，1 = 发现可疑拼接。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]
TARGET = APP_DIR / "frontend" / "app.js"
ALLOWLIST = Path(__file__).resolve().parent / "xss_allowlist.txt"
WINDOW = 3

CONCAT = re.compile(r"\+\s*[A-Za-z_$][\w$.\[\]']*")
TEMPLATE = re.compile(r"\$\{")
ESCAPED = ("escHtml(", "safeUrl(", "textContent", "renderMarkdown(")



def _utf8_stdout() -> None:
    """Windows 控制台默认 cp1252，打印中文/框线字符会抛 UnicodeEncodeError。
    统一改成 UTF-8 并按需替换不可编码字符，避免门禁因编码问题假失败。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

def load_allowlist() -> set:
    allowed = set()
    if not ALLOWLIST.exists():
        return allowed
    for raw in ALLOWLIST.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key = line.split("#", 1)[0].strip()
        if key:
            allowed.add(key)
    return allowed


def scan(path: Path) -> list[tuple[int, str]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    allowed = load_allowlist()
    findings = []
    for idx, line in enumerate(lines):
        if "innerHTML" not in line:
            continue
        chunk = "\n".join(lines[idx : idx + WINDOW])
        if not (CONCAT.search(chunk) or TEMPLATE.search(chunk)):
            continue
        if any(token in chunk for token in ESCAPED):
            continue
        if f"{path.name}:{idx + 1}" in allowed:
            continue
        findings.append((idx + 1, line.strip()[:120]))
    return findings


def main() -> int:
    if not TARGET.exists():
        print(f"SKIP: {TARGET} 不存在")
        return 0
    findings = scan(TARGET)
    if not findings:
        print(f"OK: {TARGET.name} 未发现未转义的 innerHTML 拼接")
        return 0
    print(f"FAIL: {TARGET.name} 发现 {len(findings)} 处未转义的 innerHTML 拼接")
    for lineno, text in findings:
        print(f"  {TARGET.name}:{lineno}: {text}")
    return 1


if __name__ == "__main__":
    _utf8_stdout()
    raise SystemExit(main())
