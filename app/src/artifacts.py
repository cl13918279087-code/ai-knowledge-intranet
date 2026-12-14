"""生成物归属命名。

`/api/files` 与 `/api/download` 靠文件名前缀 `<owner>__<name>` 判断归属。
没有前缀的历史文件一律视为"无主"，只有管理员可读。

这里集中提供命名与改名工具，避免各路由各写一套前缀规则。
"""
from __future__ import annotations

import secrets
import time
from pathlib import Path

OWNER_SEP = "__"

# 两个平台都把这两个字符当路径分隔符：ntpath 认反斜杠，posixpath 不认，
# 于是 "a\\b__x.pdf" 在 Windows 上 basename 成 "b__x.pdf"、在 POSIX 上原样保留，
# 同一份文件在两端解析出不同属主。这里统一按"两者都是分隔符"处理。
_SEPARATORS = ("/", "\\")


def unique_stamp() -> str:
    """生成不会重复的文件名时间戳后缀。

    只用 ``%H%M%S_%f`` 不够：Windows 的时钟粒度约 15.6ms，同一 tick 内连续两次
    调用拿到完全相同的微秒值，两次生成会互相覆盖（用户拿到的第一条内容变成第二条）。
    前缀保留可读时间，后缀用 8 位随机十六进制保证唯一。
    """
    return time.strftime("%H%M%S") + "_" + secrets.token_hex(4)


def _basename(name: str) -> str:
    """平台无关的取末段：两种分隔符都当目录分隔符。"""
    trimmed = name
    for sep in _SEPARATORS:
        trimmed = trimmed.rsplit(sep, 1)[-1]
    return trimmed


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
    """从前缀解析归属；没有前缀返回 None（无主文件）。

    前缀本身也要做形状校验：``..__x.pdf``、``a/b__x.pdf`` 这类"看着像前缀"
    的名字不能当归属用，否则一个纯字符串就能冒充任意用户。
    """
    name = _basename(filename)
    if OWNER_SEP not in name:
        return None
    prefix = name.split(OWNER_SEP, 1)[0]
    if not prefix or prefix in (".", ".."):
        return None
    if any(sep in prefix for sep in _SEPARATORS):
        return None
    return prefix


def owned_name(name: str, owner: str | None = None) -> str:
    """给文件名加归属前缀。

    原实现"只要名字里已经有 ``__`` 就原样返回"，等于把归属判定交给了调用方
    传进来的字符串：任何一条把用户可控文件名递进来的路径，都能用它冒充别人
    （``admin__报表.pdf``）。现在只有"已存在的前缀恰好就是当前属主"才原样返回
    （保证 ``adopt`` 幂等），其余情况一律先把文件名自身里的分隔符压平再拼前缀，
    让第一次出现的前缀永远是写入方自己。
    """
    owner = owner or owner_prefix()
    base = _basename(name)
    if parse_owner(base) == owner:
        return base
    return f"{owner}{OWNER_SEP}{base.replace(OWNER_SEP, '_')}"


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
