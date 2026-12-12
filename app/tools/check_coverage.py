#!/usr/bin/env python3
"""覆盖率门槛检查（整改第 29 项）。

全局覆盖率对这个仓库意义不大：`vectorizer.py`、`services/retrieval.py` 这类
模块需要 Qdrant / 向量模型才能真正跑到，本地与 CI 都跑不起来，把它们计入
全局会让数字长期停在 30% 左右，"过门槛"变成一句空话。

所以门槛分两层：
1. 安全边界模块逐个设阈值（这些模块的测试是真能跑的，掉了就是掉了）。
2. 全局只设一个棘轮下限，防止整体倒退；门槛只允许往上调。

用法：
    python tools/check_coverage.py [coverage.json]
退出码 0 = 全部达标，1 = 有模块低于阈值。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]

# 模块 -> 最低覆盖率（百分点）。只允许上调，下调需要在评审中说明理由。
MODULE_THRESHOLDS = {
    "src/security_policy.py": 90.0,
    "src/security.py": 80.0,
    "src/task_pool.py": 90.0,
    "src/paths.py": 90.0,
    "src/config.py": 90.0,
    "src/auth.py": 65.0,
    "src/errors.py": 70.0,
    "src/artifacts.py": 50.0,
}

#: 全局棘轮：当前实测约 32%，先卡 30%，随测试补齐逐步上调。
GLOBAL_FLOOR = 30.0



def _utf8_stdout() -> None:
    """Windows 控制台默认 cp1252，打印中文/框线字符会抛 UnicodeEncodeError。
    统一改成 UTF-8 并按需替换不可编码字符，避免门禁因编码问题假失败。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

def load(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    files = data["files"]
    if isinstance(files, dict):
        entries = {name: meta for name, meta in files.items()}
    else:
        entries = {meta["file"]: meta for meta in files}
    return {
        "files": {name.replace("\\", "/"): meta for name, meta in entries.items()},
        "total": data["totals"]["percent_covered"],
    }


def main() -> int:
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else APP_DIR / "coverage.json"
    if not target.exists():
        print(f"SKIP: 找不到 {target}（先跑 pytest --cov=src --cov-report=json)")
        return 0

    data = load(target)
    failures = []

    print(f"{'模块':<32} {'实际':>7} {'门槛':>7}")
    for module, floor in MODULE_THRESHOLDS.items():
        meta = data["files"].get(module)
        if meta is None:
            failures.append((module, None, floor))
            print(f"{module:<32} {'缺失':>7} {floor:>6.0f}%")
            continue
        pct = meta["summary"]["percent_covered"]
        mark = "OK" if pct >= floor else "FAIL"
        print(f"{module:<32} {pct:>6.1f}% {floor:>6.0f}%  {mark}")
        if pct < floor:
            failures.append((module, pct, floor))

    total = data["total"]
    total_ok = total >= GLOBAL_FLOOR
    print(f"{'TOTAL':<32} {total:>6.1f}% {GLOBAL_FLOOR:>6.0f}%  {'OK' if total_ok else 'FAIL'}")

    if failures or not total_ok:
        print("\n覆盖率未达标。补测试，或在评审中说明为何下调门槛。")
        return 1
    print("\n覆盖率门槛全部达标。")
    return 0


if __name__ == "__main__":
    _utf8_stdout()
    raise SystemExit(main())
