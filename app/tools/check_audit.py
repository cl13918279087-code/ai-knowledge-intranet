#!/usr/bin/env python3
"""依赖漏洞门禁：把 pip-audit 的 JSON 报告与豁免清单比对。

为什么需要这一层：pip-audit 的退出码只有"有漏洞/无漏洞"两态，
无法表达"这条漏洞已评估、暂时无法修复、到期必须重看"。直接拿它当门禁，
要么长期红着没人看，要么被人加个 `|| true` 永久失效。这里把豁免做成
显式条目，每条都有理由、责任人和到期日，到期即失效。

用法：
    pip-audit -r requirements.txt --no-deps -f json -o audit.json
    python tools/check_audit.py --report audit.json --allowlist .audit-allowlist.json

退出码：0 全部已处置，1 存在未豁免或已过期的漏洞，2 输入/格式错误。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

REQUIRED_FIELDS = ("id", "package", "reason", "expires", "owner")


def load_allowlist(path: Path) -> dict[tuple[str, str], dict[str, str]]:
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"豁免清单不是合法 JSON：{exc}") from exc
    entries = raw.get("allow") if isinstance(raw, dict) else raw
    if not isinstance(entries, list):
        raise SystemExit("豁免清单格式错误：顶层应为 {\"allow\": [...]} 或数组")

    result: dict[tuple[str, str], dict[str, str]] = {}
    for i, item in enumerate(entries):
        missing = [f for f in REQUIRED_FIELDS if not str(item.get(f, "")).strip()]
        if missing:
            raise SystemExit(f"豁免清单第 {i + 1} 条缺字段：{', '.join(missing)}（五字段必填，防止无主豁免）")
        key = (str(item["id"]).strip(), str(item["package"]).strip().lower())
        result[key] = {k: str(item[k]).strip() for k in REQUIRED_FIELDS}
    return result


def normalize(report: dict) -> list[dict[str, str]]:
    """把 pip-audit 报告压成 (包, 漏洞) 去重清单。

    pip-audit 同一条漏洞可能以 CVE 与 PYSEC 两个别名出现，按 id 去重会漏，
    所以这里按 (包, id) 保留，交给豁免清单逐条表态。
    """
    deps = report.get("dependencies")
    if not isinstance(deps, list):
        raise SystemExit("报告格式错误：缺少 dependencies 数组（需 pip-audit -f json）")

    seen: set[tuple[str, str]] = set()
    rows: list[dict[str, str]] = []
    for dep in deps:
        name = str(dep.get("name", "")).strip()
        version = str(dep.get("version", "")).strip()
        for vuln in dep.get("vulns") or []:
            vid = str(vuln.get("id", "")).strip()
            if not vid or (name.lower(), vid) in seen:
                continue
            seen.add((name.lower(), vid))
            fixes = ", ".join(vuln.get("fix_versions") or [])
            rows.append({"package": name, "version": version, "id": vid, "fix": fixes or "无"})
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description="依赖漏洞门禁")
    parser.add_argument("--report", required=True, help="pip-audit 输出的 JSON 路径")
    parser.add_argument("--allowlist", default=".audit-allowlist.json", help="豁免清单路径")
    parser.add_argument("--today", help="覆盖当前日期（YYYY-MM-DD），便于验证到期逻辑")
    args = parser.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except (AttributeError, ValueError):
        pass

    report_path = Path(args.report)
    if not report_path.exists():
        print(f"报告不存在：{report_path}（先运行 pip-audit）", file=sys.stderr)
        return 2
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"报告不是合法 JSON：{exc}", file=sys.stderr)
        return 2

    allow = load_allowlist(Path(args.allowlist))
    today = dt.date.fromisoformat(args.today) if args.today else dt.date.today()
    rows = normalize(report)

    open_items: list[str] = []
    expired: list[str] = []
    acked = 0
    for row in rows:
        entry = allow.get((row["id"], row["package"].lower()))
        if entry is None:
            open_items.append(f"{row['package']}=={row['version']} {row['id']} 修复版本: {row['fix']}")
            continue
        try:
            expires = dt.date.fromisoformat(entry["expires"])
        except ValueError:
            expired.append(f"{row['package']} {row['id']} 豁免到期日格式错误：{entry['expires']}")
            continue
        if expires < today:
            expired.append(f"{row['package']} {row['id']} 豁免已于 {entry['expires']} 到期（责任人 {entry['owner']}）")
            continue
        acked += 1

    print(f"漏洞条目: {len(rows)}  已豁免且在有效期内: {acked}  未豁免: {len(open_items)}  过期: {len(expired)}")
    for line in open_items:
        print(f"[BLOCK] {line}")
    for line in expired:
        print(f"[STALE] {line}")
    if open_items or expired:
        print("处置方式：升级依赖，或在 .audit-allowlist.json 登记理由/责任人/到期日（最长 180 天）")
        return 1
    print("通过：所有已知漏洞均已升级或显式豁免")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
