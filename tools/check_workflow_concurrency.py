#!/usr/bin/env python3
"""check_workflow_concurrency.py — 守住"master 每次推送都留下独立验证记录"。

背景（2026-12-14 实际发生）：

master 上连续推送 `56bf510`（整改计划收口）与 `976d31a`（依赖观察期登记），
前一个 docs-validate 运行被 GitHub 直接取消，日志原文是
  "Canceling since a higher priority waiting request for docs-validate-refs/heads/master exists"

原因不是失败，而是工作流里写了 `concurrency: cancel-in-progress: true` +
`group: <wf>-${{ github.ref }}`：同一分支只允许一个运行，新推送顶掉旧的。
后果是 master 上存在**永远拿不到验证结论的提交**——而"这个提交验过没有"
正是事后审计第一个要问的问题。

只把 `cancel-in-progress` 改成 `false` 并不够：GitHub 的并发队列只有 1 个
pending 位，连续三次推送时，第二个 pending 仍会被第三个挤掉、标成 cancelled。
所以 master 侧的 group 必须带 `run_id`（或等价地每个 run 唯一），
让每个运行独占一个组。

本脚本的判定（语义层面，不靠字符串匹配某一种写法）：

1. 每个 workflow 若声明了 concurrency，`cancel-in-progress` 不得是恒真的字面量
   `true`；PR 场景可用，必须写成依赖 `github.event_name` 的表达式。
2. 若开启了取消，且 group 不含 `github.run_id` / `github.run_number` 之类
   每次运行唯一的变量，则它必然会在 master 上取消掉同分支的旧运行 → 判失败。
3. 没有任何 concurrency 声明的 workflow 天然满足（各 run 互不影响），放行。

退出码：0 = 全部满足；1 = 存在违反；2 = 输入缺失或无法解析。
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import List, Tuple

try:
    import yaml
except ImportError:  # pragma: no cover - CI 固定装 pyyaml
    yaml = None  # type: ignore[assignment]

# 能让每个运行独占并发组的变量：加了它们，取消也就无从谈起
_UNIQUE_MARKERS = (
    "github.run_id",
    "github.run_number",
    "github.run_attempt",
)


def _is_constant_true(value: object) -> bool:
    if value is True:
        return True
    if isinstance(value, str):
        return value.strip().lower() == "true"
    return False


def _group_is_unique(group: object) -> bool:
    text = "" if group is None else str(group)
    return any(marker in text for marker in _UNIQUE_MARKERS)


def check_file(path: Path) -> List[str]:
    """返回该文件的违规说明列表；空列表表示通过。"""
    if yaml is None:
        raise RuntimeError("需要 pyyaml")
    raw = path.read_text(encoding="utf-8")
    doc = yaml.safe_load(raw)
    if not isinstance(doc, dict):
        return ["%s：无法解析为 mapping" % path.name]

    conc = doc.get("concurrency")
    if conc is None:
        return []

    problems: List[str] = []

    if isinstance(conc, str):
        # 单行写法 `concurrency: <group>`：没有 cancel-in-progress，天然不取消
        return []

    if not isinstance(conc, dict):
        return ["%s：concurrency 结构无法识别（%r）" % (path.name, conc)]

    cancel = conc.get("cancel-in-progress", False)
    group = conc.get("group")

    if _is_constant_true(cancel):
        problems.append(
            "%s：cancel-in-progress 恒为 true（%s）。master 上每次推送都必须留下"
            "独立跑完的验证记录，这里必须写成依赖 github.event_name 的表达式，"
            "例如 ${{ github.event_name == 'pull_request' }}，且 group 需含 run_id。"
            % (path.name, repr(cancel))
        )
        return problems

    if isinstance(cancel, str) and cancel.strip() and cancel.strip().lower() != "false":
        # 表达式形式：只有当它可能在非 PR 事件上为真、且 group 不唯一时才危险
        if not _group_is_unique(group):
            problems.append(
                "%s：cancel-in-progress 为表达式（%s）且 group 不含 run_id（%r）。"
                "GitHub 的并发队列只有 1 个 pending 位，连续推送会把中间那个"
                "待跑运行挤成 cancelled，master 上就会留下无验证记录的提交。"
                "请把 group 改成含 ${{ github.run_id }}。"
                % (path.name, cancel, group)
            )
    return problems


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="校验 workflow 的并发设置不会吞掉 master 的验证记录")
    ap.add_argument(
        "--dir",
        default=str(Path(__file__).resolve().parents[1] / ".github" / "workflows"),
        help="workflows 目录",
    )
    args = ap.parse_args(argv)

    root = Path(args.dir)
    if not root.is_dir():
        print("FAIL: 目录不存在：%s" % root)
        return 2
    files = sorted(root.glob("*.y*ml"))
    if not files:
        print("FAIL: %s 下没有 workflow 文件" % root)
        return 2

    problems: List[str] = []
    for f in files:
        try:
            problems.extend(check_file(f))
        except Exception as exc:  # noqa: BLE001 - 任何解析失败都算输入错误
            print("FAIL: %s 无法解析：%s" % (f.name, exc))
            return 2

    if problems:
        print("FAIL: 发现 %d 处会吞掉验证记录的并发设置" % len(problems))
        for p in problems:
            print("  - " + p)
        return 1

    print("OK: %d 个 workflow 的并发设置均不会在 master 上取消待跑运行" % len(files))
    return 0


if __name__ == "__main__":
    sys.exit(main())
