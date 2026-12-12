#!/usr/bin/env python3
"""校验审计日志哈希链。

用法：
    python tools/verify_audit.py [--home <AIKB_HOME>] [--path <audit.log 路径>]

退出码 0 = 链完整，1 = 断链或记录被改动。
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR / "src"))


def main() -> int:
    parser = argparse.ArgumentParser(description="校验审计日志哈希链")
    parser.add_argument("--home", help="AIKB_HOME 目录")
    parser.add_argument("--path", help="直接指定 audit.log 路径")
    args = parser.parse_args()

    if args.home:
        os.environ["AIKB_HOME"] = args.home
    os.environ.setdefault("AIKB_AUDIT_ENABLED", "false")

    from security import verify_audit_chain, audit_path

    target = Path(args.path) if args.path else audit_path()
    ok, lineno, message = verify_audit_chain(target)
    print(f"文件: {target}")
    if ok:
        print(f"结果: {message}")
        return 0
    print(f"结果: 第 {lineno} 行断链 — {message}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
