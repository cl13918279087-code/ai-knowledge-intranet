#!/usr/bin/env python3
"""check_ci_requirements.py — 校验 CI 依赖清单与发布清单的版本一致性。

背景：CI 曾经用一行 `pip install pytest ... mypy fastapi` 安装依赖，全部浮动。
后果有两个，2026-12-13 都实际发生过：

1. 门禁跑的不是发布版本。CI 当时装的是 pydantic 2.14.4 / qdrant-client 1.20.1 /
   httpx 0.29.0，而 requirements.txt 锁的是 2.9.2 / 1.17.1 / 0.27.2 —— 测试通过
   并不能说明要发布的那套依赖能通过。
2. 门禁会因为上游发版而变红。mypy 与 pydantic 的存根行为一变，同一份源码就从
   0 错变成 13 错，红的是提交，坏的是上游。

做法：新增 app/requirements-ci.txt（精确固定、去掉 torch 系重依赖），CI 改用它安装。
本脚本负责守住"两份清单不许漂移"这条纪律：

- 两份清单里同名包，版本必须逐字相同；
- 只允许 requirements-ci.txt 独有的包出现在白名单里（测试/静态检查工具）。

退出码：0 = 一致；1 = 漂移（列出逐条差异）；2 = 输入文件缺失或无法解析。
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# requirements-ci.txt 允许独有（发布清单里不需要）的包
CI_ONLY_ALLOWED = {
    "pytest",
    "pytest-cov",
    "ruff",
    "mypy",
    "pypdf",
    # 门禁工具 tools/check_workflow_concurrency.py 的 YAML 解析依赖。
    # 发布清单不直接依赖它（运行期由 uvicorn[standard] 带入），
    # 但硬门禁不能吊在别人的 extra 上。
    "pyyaml",
}

_LINE_RE = re.compile(r"^\s*([A-Za-z0-9_.\-]+)\s*(?:\[[^\]]*\])?\s*(==|>=|<=|~=|>|<)?\s*([^\s#;]*)?")


def parse_requirements(path: Path) -> Dict[str, Optional[str]]:
    """返回 {规范化包名: 版本字符串}；不含版本约束的返回 None。"""
    result: Dict[str, Optional[str]] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("-"):
            continue
        match = _LINE_RE.match(line)
        if not match:
            continue
        name, _op, version = match.group(1), match.group(2), match.group(3)
        result[name.lower().replace("_", "-")] = version or None
    return result


def compare(
    shipped: Dict[str, Optional[str]],
    ci: Dict[str, Optional[str]],
    ci_only_allowed: set[str],
) -> Tuple[List[str], List[str]]:
    """返回 (错误列表, 提示列表)。"""
    errors: List[str] = []
    notes: List[str] = []

    for name, ci_version in sorted(ci.items()):
        if name in shipped:
            shipped_version = shipped[name]
            if ci_version is None:
                errors.append(f"{name}: CI 清单未锁版本（发布清单为 {shipped_version}）")
            elif shipped_version is None:
                errors.append(f"{name}: 发布清单未锁版本（CI 清单为 {ci_version}）")
            elif ci_version != shipped_version:
                errors.append(
                    f"{name}: 版本不一致 — 发布 {shipped_version} / CI {ci_version}"
                )
        elif name not in ci_only_allowed:
            errors.append(
                f"{name}: 只出现在 CI 清单里，且不在允许白名单 "
                f"({', '.join(sorted(ci_only_allowed))}) 中"
            )

    for name in sorted(ci_only_allowed):
        if name not in ci:
            notes.append(f"{name}: 白名单里有，但 CI 清单里没有（可清理白名单）")

    return errors, notes


def _ensure_utf8_stdio() -> None:
    """Windows 控制台默认 cp1252，打印中文会抛 UnicodeEncodeError。

    不能只靠 workflow 里的 PYTHONIOENCODING：本工具也会被本地和其它环境
    直接调用，所以在进程内自愈，失败也不影响判定结果。
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):  # pragma: no cover - 已重定向到不可改的流
            pass


def main(argv: Optional[List[str]] = None) -> int:
    _ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="校验 CI 依赖清单与发布清单版本一致")
    parser.add_argument("--shipped", default="requirements.txt", help="发布清单路径")
    parser.add_argument("--ci", default="requirements-ci.txt", help="CI 清单路径")
    args = parser.parse_args(argv)

    shipped_path = Path(args.shipped)
    ci_path = Path(args.ci)

    for path in (shipped_path, ci_path):
        if not path.exists():
            print(f"[ERROR] 找不到依赖清单: {path}", file=sys.stderr)
            return 2

    try:
        shipped = parse_requirements(shipped_path)
        ci = parse_requirements(ci_path)
    except (OSError, UnicodeDecodeError) as exc:
        print(f"[ERROR] 读取依赖清单失败: {exc}", file=sys.stderr)
        return 2

    if not shipped or not ci:
        print("[ERROR] 依赖清单为空或格式无法解析", file=sys.stderr)
        return 2

    errors, notes = compare(shipped, ci, CI_ONLY_ALLOWED)

    for note in notes:
        print(f"[NOTE] {note}")

    if errors:
        print(f"[FAIL] CI 清单与发布清单不一致（{len(errors)} 处）:", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        print(
            "修法：改 requirements.txt 时同步改 requirements-ci.txt 的同名条目。",
            file=sys.stderr,
        )
        return 1

    print(f"[OK] CI 清单与发布清单版本一致（共同包 {len(set(ci) & set(shipped))} 个）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
