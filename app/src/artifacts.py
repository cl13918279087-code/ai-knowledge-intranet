"""生成物归属命名。

`/api/files` 与 `/api/download` 靠文件名前缀 `<owner>__<name>` 判断归属。
没有前缀的历史文件一律视为"无主"，只有管理员可读。

这里集中提供命名与改名工具，避免各路由各写一套前缀规则。
"""
from __future__ import annotations

import os
from pathlib import Path

OWNER_SEP = "__"


def owner_prefix() -> str:
    """当前请求的主体作为前缀；后台任务或未认证上下文返回 system。"""
    try:
        from security import current_principal

        principal = current_principal()
        if principal is not None and getattr(principal, "username", None):
            return str(principal.username)
    except Exception:  # pragma: no cover - 审计/认证模块缺失时不能影响生成  # noqa: S110
        pass
    return "system"


def parse_owner(filename: str) -> str | None:
    """从前缀解析归属；没有前缀返回 None（无主文件）。"""
    name = os.path.basename(filename)
    if OWNER_SEP not in name:
        return None
    prefix = name.split(OWNER_SEP, 1)[0]
    return prefix or None


def owned_name(name: str, owner: str | None = None) -> str:
    """给文件名加归属前缀。已带前缀则原样返回，避免重复叠加。"""
    base = os.path.basename(name)
    if OWNER_SEP in base and base.split(OWNER_SEP, 1)[0]:
        return base
    return f"{owner or owner_prefix()}{OWNER_SEP}{base}"


def owned_path(directory: Path | str, name: str, owner: str | None = None) -> Path:
    return Path(directory) / owned_name(name, owner)


def adopt(path: Path | str, owner: str | None = None) -> Path:
    """把已落盘的无主文件改名成带归属前缀，返回新路径。"""
    src = Path(path)
    if not src.exists():
        return src
    target = src.with_name(owned_name(src.name, owner))
    if target == src:
        return src
    try:
        src.replace(target)
        return target
    except OSError:  # pragma: no cover - 跨设备或占用时保留原文件
        return src
