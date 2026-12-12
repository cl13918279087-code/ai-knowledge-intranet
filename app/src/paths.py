"""
paths.py — 跨平台路径与文本 I/O 抽象。

设计原则：
1. 不出现任何绝对路径常量；一切由 AIKB_HOME 或平台默认目录推导。
2. 所有文本读写显式 UTF-8，杜绝 Windows 默认 cp936 造成的乱码。
3. 文件名经过净化，满足 Windows 保留字符、保留名、末尾点号与长度限制。
4. 临时文件统一走 tempfile，不再写死 /tmp（Windows 无此目录）。

支持平台：Linux / macOS / Windows。
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
import tempfile
import unicodedata
from pathlib import Path

__all__ = [
    "IS_WINDOWS",
    "IS_MACOS",
    "IS_LINUX",
    "home_dir",
    "documents_dir",
    "uploads_dir",
    "models_dir",
    "logs_dir",
    "data_dir",
    "generated_dir",
    "tts_dir",
    "runtime_dir",
    "ensure_dirs",
    "safe_filename",
    "read_text",
    "write_text",
    "atomic_write_text",
    "to_posix",
    "same_file",
]

IS_WINDOWS = sys.platform.startswith("win")
IS_MACOS = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")

_ENV_HOME = "AIKB_HOME"

# Windows 文件名禁用字符与保留设备名
_WIN_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WIN_RESERVED = {
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}
_MAX_NAME_BYTES = 200


def home_dir() -> Path:
    """返回数据根目录，可用 AIKB_HOME 覆盖。"""
    override = os.environ.get(_ENV_HOME)
    if override:
        return Path(override).expanduser().resolve()
    # 统一使用 ASCII 目录名，避免不同平台默认编码差异
    return Path.home() / "AIKnowledgeBase"


def _sub(name: str) -> Path:
    return home_dir() / name


def documents_dir() -> Path:
    return _sub("documents")


def uploads_dir() -> Path:
    return _sub("uploads")


def models_dir() -> Path:
    return _sub("models")


def logs_dir() -> Path:
    return _sub("logs")


def data_dir() -> Path:
    return _sub("data")


def generated_dir() -> Path:
    return _sub("generated")


def tts_dir() -> Path:
    return _sub("tts")


def runtime_dir() -> Path:
    """运行期临时目录（Python 启动时清理）。"""
    path = _sub("runtime")
    path.mkdir(parents=True, exist_ok=True)
    return path


def ensure_dirs() -> None:
    """一次性创建全部依赖目录，幂等。"""
    for fn in (
        home_dir,
        documents_dir,
        uploads_dir,
        models_dir,
        logs_dir,
        data_dir,
        generated_dir,
        tts_dir,
        runtime_dir,
    ):
        fn().mkdir(parents=True, exist_ok=True)


def safe_filename(name: str, fallback: str = "untitled", max_bytes: int = _MAX_NAME_BYTES) -> str:
    """
    将任意输入转为三平台都可落盘的文件名。

    - NFC 归一化，避免 macOS NFD 与 Linux NFC 不一致
    - 移除路径分隔符与控制字符
    - 规避 Windows 保留设备名
    - 去除首尾空格与末尾点号
    - 超长时保留扩展名并追加短哈希，避免碰撞
    """
    original = name or ""
    name = unicodedata.normalize("NFC", original).strip()
    name = name.replace("\\", "_").replace("/", "_")
    name = _WIN_FORBIDDEN.sub("_", name)
    name = name.rstrip(" .")

    if not name:
        name = fallback

    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""

    if stem.lower() in _WIN_RESERVED:
        stem = f"_{stem}"

    candidate = f"{stem}.{ext}" if ext else stem
    encoded = candidate.encode("utf-8")
    if len(encoded) > max_bytes:
        digest = hashlib.sha1(original.encode("utf-8")).hexdigest()[:8]  # noqa: S324
        keep_bytes = max_bytes - len(digest) - len(ext.encode("utf-8")) - 2
        trimmed = stem.encode("utf-8")[: max(keep_bytes, 1)].decode("utf-8", "ignore")
        candidate = f"{trimmed}-{digest}.{ext}" if ext else f"{trimmed}-{digest}"

    return candidate


def read_text(path: os.PathLike[str] | str) -> str:
    """按 UTF-8 读取，兼容带 BOM 的文件（Windows 记事本产物）。"""
    with open(path, "r", encoding="utf-8-sig", newline=None) as fh:
        return fh.read()


def write_text(path: os.PathLike[str] | str, content: str) -> None:
    """按 UTF-8 + LF 写出，保证三平台字节一致。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(content)


def atomic_write_text(path: os.PathLike[str] | str, content: str) -> None:
    """
    先写同目录临时文件再替换，避免 Windows 上写入中断留下半截文件。
    os.replace 在三平台均为原子操作（同分区）。
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), prefix=".tmp-", suffix=".part")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def to_posix(path: os.PathLike[str] | str) -> str:
    """统一输出正斜杠路径，用于 URL、日志与文档展示。"""
    return str(path).replace(os.sep, "/")


def same_file(a: os.PathLike[str] | str, b: os.PathLike[str] | str) -> bool:
    """
    判断两个路径是否指向同一文件。
    Windows 与 macOS 文件系统大小写不敏感，Linux 敏感，因此按平台选择比较策略。
    """
    pa, pb = Path(a), Path(b)
    if IS_LINUX:
        return str(pa) == str(pb)
    return str(pa).lower() == str(pb).lower()
