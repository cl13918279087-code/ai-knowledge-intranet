#!/usr/bin/env python3
"""覆盖率门槛检查（整改第 29 项）。

全局覆盖率对这个仓库意义不大：`vectorizer.py`、`services/retrieval.py` 这类
模块需要 Qdrant / 向量模型才能真正跑到，本地与 CI 都跑不起来，把它们计入
全局会让数字长期停在 30% 左右，"过门槛"变成一句空话。

所以门槛分两层：
1. 安全边界模块逐个设阈值（这些模块的测试是真能跑的，掉了就是掉了）。
2. 全局只设一个棘轮下限，防止整体倒退；门槛只允许往上调。

用法：
    python tools/check_coverage.py [--require] [coverage.json]
退出码 0 = 全部达标，1 = 有模块低于阈值，2 = 输入缺失（仅 `--require` 下判失败）。

关于 `--require`：本地没跑过 pytest 时手上没有 coverage.json，跳过是合理的；
但 CI 里 coverage.json 必须存在——它不存在说明上游步骤坏了，此时静默返回 0
等于把门禁自己关掉了。CI 必须传 `--require`。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]

# 模块 -> 最低覆盖率（百分点）。只允许上调，下调需要在评审中说明理由。
#
# 2026-12-15 起门槛覆盖全部模块：原来只管 8 个模块，其余 25 个模块覆盖率掉到 0
# 门禁也不会响。既然实测覆盖率六个平台完全一致（79%），就没理由只盯着其中几个。
# 取值 = CI 实测最小值 - 1 个点，留一点余量给平台差异。
MODULE_THRESHOLDS = {
    "src/acl.py": 98,
    "src/answer_policy.py": 79,
    "src/api_server.py": 80,
    "src/artifacts.py": 95,
    "src/auth.py": 78,
    "src/channels/wecom_callback.py": 52,
    "src/config.py": 98,
    "src/content_gen/__init__.py": 98,
    "src/content_gen/infographic_generator.py": 92,
    "src/content_gen/ppt_generator.py": 75,
    "src/content_gen/tts_generator.py": 58,
    "src/errors.py": 73,
    "src/hit_normalizer.py": 98,
    "src/middleware.py": 96,
    "src/model_cache.py": 98,
    "src/paths.py": 92,
    "src/routers/__init__.py": 98,
    "src/routers/batch_upload.py": 83,
    "src/routers/chat.py": 69,
    "src/routers/documents.py": 79,
    "src/routers/generate.py": 72,
    "src/routers/search.py": 82,
    "src/routers/summarize.py": 70,
    "src/routers/synthesize.py": 82,
    "src/routers/system.py": 87,
    "src/schemas.py": 84,
    "src/security.py": 86,
    "src/security_policy.py": 95,
    "src/services/__init__.py": 98,
    "src/services/content_gen.py": 96,
    "src/services/document.py": 98,
    "src/services/retrieval.py": 93,
    "src/task_pool.py": 95,
    "src/vectorizer.py": 86,
}

#: 全局棘轮下限。2026-12-15 起从 30 抬到 75——实测 79.3，六平台一致，
#: 门槛留在 30 等于没有门槛。
GLOBAL_FLOOR = 75.0

#: 棘轮基线：门槛只许上调，不许下调。下调必须同时改这里并写明理由，
#: 改动本身会出现在 diff 里，由评审拦；门禁运行时会再核一遍，
#: 避免"改小门槛"这种事只靠自觉。
FLOOR_BASELINE = {
    "src/security_policy.py": 90,
    "src/security.py": 80,
    "src/task_pool.py": 90,
    "src/paths.py": 90,
    "src/config.py": 90,
    "src/auth.py": 65,
    "src/errors.py": 70,
    "src/artifacts.py": 50,
}

#: 全局下限的棘轮基线。
GLOBAL_FLOOR_BASELINE = 30.0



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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="覆盖率门槛检查")
    parser.add_argument("target", nargs="?", default=str(APP_DIR / "coverage.json"),
                        help="coverage.json 路径")
    parser.add_argument("--require", action="store_true",
                        help="输入文件缺失时判失败（CI 用），默认跳过")
    args = parser.parse_args(argv)

    target = Path(args.target)
    if not target.exists():
        if args.require:
            print(f"FAIL: 找不到 {target}（CI 要求覆盖率报告存在；"
                  "先跑 pytest --cov=src --cov-report=json）")
            return 2
        print(f"SKIP: 找不到 {target}（先跑 pytest --cov=src --cov-report=json)")
        return 0

    ratchet = []
    for module, base in FLOOR_BASELINE.items():
        current = MODULE_THRESHOLDS.get(module)
        if current is None:
            ratchet.append(f"{module} 门槛被删除（基线 {base}）")
        elif current < base:
            ratchet.append(f"{module} 门槛 {current}% 低于基线 {base}%")
    if GLOBAL_FLOOR < GLOBAL_FLOOR_BASELINE:
        ratchet.append(f"全局门槛 {GLOBAL_FLOOR}% 低于基线 {GLOBAL_FLOOR_BASELINE}%")
    if ratchet:
        print("FAIL: 覆盖率门槛被下调，棘轮只允许上调：")
        for line in ratchet:
            print("  " + line)
        return 1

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
    raise SystemExit(main(sys.argv[1:]))
