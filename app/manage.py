#!/usr/bin/env python3
"""
manage.py — 跨平台启动器（Windows / Linux / macOS 通用）

替代原仓库 start_service.sh 与 macOS 服务描述文件方案：
1. 不依赖 bash，直接 python manage.py <command>
2. 进程管理用 PID 文件 + psutil 校验，三平台行为一致
3. 不注册系统服务，避免 macOS / Windows / Linux 三套服务配置分叉

用法:
    python manage.py init            创建数据目录与 .env 模板
    python manage.py check           环境自检（Python 版本、依赖、端口）
    python manage.py serve           前台启动 API
    python manage.py start           后台启动 API
    python manage.py stop            停止后台进程
    python manage.py status          查看运行状态
"""

from __future__ import annotations

import argparse
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
SRC_DIR = APP_DIR / "src"
sys.path.insert(0, str(SRC_DIR))

import config  # noqa: E402
import paths  # noqa: E402

PID_FILE = paths.runtime_dir() / "api.pid"
LOG_FILE = config.LOG_DIR / "api.log"

REQUIRED = [
    "fastapi",
    "uvicorn",
    "pydantic",
    "qdrant_client",
    "rank_bm25",
    "requests",
]

#: 检索主链路依赖。缺了它，/api/search、/api/qa 与上传后的向量化全部不可用。
#: 以前 check 只查上面六个包，缺 sentence-transformers 时仍打印“全部通过”，
#: 运维拿着绿灯上线，第一个检索请求就报 No module named 'sentence_transformers'。
#: 自检不能比真实能力更乐观（ADR-007 fail-closed），所以单列一组：
#: 默认记为警告并改变结论文案，--strict（部署/发布验收用）则直接判失败。
RETRIEVAL_REQUIRED = [
    "sentence_transformers",
]


def _python_version_ok() -> bool:
    return sys.version_info >= (3, 10)


def cmd_init(_: argparse.Namespace) -> int:
    paths.ensure_dirs()
    env_example = APP_DIR / ".env.example"
    env_target = APP_DIR / ".env"
    if env_example.exists() and not env_target.exists():
        env_target.write_text(env_example.read_text(encoding="utf-8"), encoding="utf-8")
        print(f"已生成 {env_target}")
    print(f"数据目录: {paths.home_dir()}")
    for d in sorted(p for p in paths.home_dir().iterdir() if p.is_dir()):
        print(f"  - {d.name}")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    strict = bool(getattr(args, "strict", False))
    print(f"平台      : {platform.system()} {platform.release()} ({platform.machine()})")
    print(f"Python    : {sys.version.split()[0]} @ {sys.executable}")
    print(f"数据目录  : {paths.home_dir()}")
    print(f"API 端口  : {config.API_PORT}")
    print(f"Qdrant    : {config.QDRANT_URL}")

    failures = 0
    if not _python_version_ok():
        print("[FAIL] 需要 Python 3.10+")
        failures += 1

    for mod in REQUIRED:
        try:
            __import__(mod)
            print(f"[ OK ] {mod}")
        except ImportError:
            print(f"[FAIL] 缺少依赖: {mod}")
            failures += 1

    warnings = 0
    for mod in RETRIEVAL_REQUIRED:
        try:
            __import__(mod)
            print(f"[ OK ] {mod}")
        except ImportError:
            warnings += 1
            print(f"[WARN] 缺少检索依赖: {mod}")
            print("       影响: /api/search、/api/qa 与上传后的向量化全部不可用（不是变慢，是直接报错）")
            print(f"       修复: {sys.executable} -m pip install -r requirements.txt")

    if warnings == 0:
        model = os.environ.get("EMBEDDING_MODEL", "moka-ai/m3e-base")
        print(f"[ OK ] 嵌入模型配置: {model}")

    # 中文文件名往返测试：验证文件系统编码与权限
    probe = paths.runtime_dir() / paths.safe_filename("中文 测试 a:b?.txt")
    try:
        paths.write_text(probe, "编码测试")
        content = paths.read_text(probe)
        assert content == "编码测试"
        probe.unlink()
        print("[ OK ] 中文文件名与 UTF-8 往返")
    except Exception as exc:  # noqa: BLE001
        print(f"[FAIL] 文件系统编码测试失败: {exc}")
        failures += 1

    if failures:
        print(f"结果      : {failures} 项未通过" + (f"（另 {warnings} 项警告）" if warnings else ""))
        return 1
    if warnings and strict:
        print(f"结果      : {warnings} 项警告（--strict 模式视为失败）")
        return 1
    if warnings:
        print(f"结果      : 通过，但 {warnings} 项能力未就绪（检索链路不可用）")
        print("            → 部署/验收请加 --strict，让缺依赖直接失败而不是给出绿灯")
        return 0
    print("结果      : 全部通过")
    return 0


def cmd_serve(_: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run(
        "api_server:app",
        host=config.API_HOST,
        port=config.API_PORT,
        app_dir=str(SRC_DIR),
        log_level=os.environ.get("LOG_LEVEL", "info").lower(),
    )
    return 0


def _read_pid() -> int | None:
    if not PID_FILE.exists():
        return None
    try:
        return int(PID_FILE.read_text(encoding="utf-8").strip())
    except ValueError:
        return None


def _alive(pid: int) -> bool:
    try:
        import psutil
    except ImportError:
        return True
    return psutil.pid_exists(pid)


def cmd_start(_: argparse.Namespace) -> int:
    pid = _read_pid()
    if pid and _alive(pid):
        print(f"已在运行，PID={pid}")
        return 0

    config.LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_handle = open(LOG_FILE, "a", encoding="utf-8")
    creationflags = 0
    if paths.IS_WINDOWS:
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]

    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "api_server:app",
         "--host", config.API_HOST, "--port", str(config.API_PORT)],
        cwd=str(SRC_DIR),
        stdout=log_handle,
        stderr=subprocess.STDOUT,
        creationflags=creationflags,
    )
    PID_FILE.write_text(str(proc.pid), encoding="utf-8")
    time.sleep(1.5)
    if proc.poll() is not None:
        print(f"启动失败，请查看日志: {LOG_FILE}")
        return 1
    print(f"已启动，PID={proc.pid}，端口={config.API_PORT}，日志={LOG_FILE}")
    return 0


def cmd_stop(_: argparse.Namespace) -> int:
    pid = _read_pid()
    if not pid:
        print("未发现 PID 文件")
        return 0
    try:
        import psutil

        proc = psutil.Process(pid)
        proc.terminate()
        proc.wait(timeout=10)
        print(f"已停止 PID={pid}")
    except Exception as exc:  # noqa: BLE001
        print(f"停止失败: {exc}")
        return 1
    finally:
        PID_FILE.unlink(missing_ok=True)
    return 0


def cmd_status(_: argparse.Namespace) -> int:
    pid = _read_pid()
    if pid and _alive(pid):
        print(f"运行中 PID={pid} 端口={config.API_PORT}")
        return 0
    print("未运行")
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="AI 知识库跨平台管理器")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, fn, help_text in (
        ("init", cmd_init, "创建数据目录与 .env"),
        ("check", cmd_check, "环境自检"),
        ("serve", cmd_serve, "前台启动"),
        ("start", cmd_start, "后台启动"),
        ("stop", cmd_stop, "停止"),
        ("status", cmd_status, "查看状态"),
    ):
        p = sub.add_parser(name, help=help_text)
        p.set_defaults(func=fn)
        if name == "check":
            p.add_argument("--strict", action="store_true",
                           help="警告（如检索依赖缺失）视为失败，部署/发布验收用")
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
