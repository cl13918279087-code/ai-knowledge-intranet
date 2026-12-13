#!/usr/bin/env python3
"""导出 OpenAPI 契约到 app/openapi.json，并支持漂移检查。

用法：
    python tools/export_openapi.py            # 写入 app/openapi.json
    python tools/export_openapi.py --check    # 与已入库文件比对，不一致退出码 1

为什么需要：集成方靠口头约定容易漂移；把契约入库后，任何新增/修改端点
只要没同步契约，CI 直接失败。

注意版本：契约的 JSON Schema 细节由 pydantic 版本决定（例如 2.9 不输出
dict 字段的 additionalProperties，2.14 会输出）。因此重新生成契约必须在
requirements-ci.txt 那套固定版本里做，否则本机看起来“漂移”，实际是版本不同。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = APP_DIR / "src"
TARGET = APP_DIR / "openapi.json"

# 导出契约不应触碰真实数据目录，也不该加载嵌入模型
os.environ.setdefault("AIKB_HOME", str(APP_DIR / ".openapi-tmp"))
os.environ.setdefault("AIKB_AUTH_MODE", "strict")
os.environ.setdefault("QDRANT_URL", "http://127.0.0.1:6333")  # env-scan-allow: 导出契约用的占位地址，不会真连库

sys.path.insert(0, str(SRC_DIR))



def _utf8_stdout() -> None:
    """Windows 控制台默认 cp1252，打印中文/框线字符会抛 UnicodeEncodeError。
    统一改成 UTF-8 并按需替换不可编码字符，避免门禁因编码问题假失败。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

def build_spec() -> dict:
    import api_server  # noqa: WPS433 — 必须在上面的 env/sys.path 之后导入

    return api_server.app.openapi()


def normalise(spec: dict) -> str:
    return json.dumps(spec, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _env_note() -> str:
    """带上生成环境的关键版本，避免把“版本不同”误判成“代码改了没同步”。"""
    try:
        import pydantic

        return f"pydantic {pydantic.VERSION} / Python {sys.version.split()[0]}"
    except Exception:  # pragma: no cover - 仅用于提示信息
        return f"Python {sys.version.split()[0]}"


def main() -> int:
    check_only = "--check" in sys.argv
    rendered = normalise(build_spec())

    if check_only:
        if not TARGET.exists():
            print(f"FAIL: {TARGET} 不存在，请先运行 python tools/export_openapi.py")
            return 1
        current = TARGET.read_text(encoding="utf-8")
        if current != rendered:
            print("FAIL: OpenAPI 契约与代码不一致（契约漂移）")
            print(f"当前生成环境：{_env_note()}")
            print(
                "修复：在与 CI 相同的环境里重新生成并提交 app/openapi.json——"
                "python -m pip install -r requirements-ci.txt 后运行 "
                "python tools/export_openapi.py（pydantic 版本会影响 schema 细节）"
            )
            return 1
        print(f"OK: OpenAPI 契约与代码一致（{_env_note()}）")
        return 0

    TARGET.write_text(rendered, encoding="utf-8")
    spec = json.loads(rendered)
    ops = sum(len(v) for v in spec["paths"].values())
    print(f"已写入 {TARGET}（{len(spec['paths'])} 路径 / {ops} 操作）")
    return 0


if __name__ == "__main__":
    _utf8_stdout()
    raise SystemExit(main())