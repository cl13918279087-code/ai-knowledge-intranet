"""OpenAPI 契约与安全策略一致性检查。

两个漂移方向都要挡住：
1. 代码新增端点但没同步 app/openapi.json（由 CI 的 export_openapi.py --check 兜住）；
2. 代码新增端点但没在 security_policy 里登记策略（本文件兜住），
   否则新端点会以 ENDPOINT_NOT_MAPPED 被默认拒绝——安全上是对的，
   但说明策略表已过期，属于必须修的问题而非可忽略的告警。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR / "src"))

import security_policy  # noqa: E402

CONTRACT = APP_DIR / "openapi.json"


def _concrete(path: str) -> str:
    """把 /api/docs/{doc_id} 变成 /api/docs/example，便于走前缀匹配。"""
    return re.sub(r"\{[^}]+\}", "example", path)


def _operations() -> list[tuple[str, str]]:
    from api_server import app  # 导入即注册路由

    ops: list[tuple[str, str]] = []
    for path, item in app.openapi()["paths"].items():
        for method in item:
            ops.append((method.upper(), path))
    return ops


def test_contract_file_exists():
    assert CONTRACT.exists(), "app/openapi.json 缺失，请运行 python tools/export_openapi.py"


def test_every_operation_is_covered_by_policy():
    uncovered = []
    for method, path in _operations():
        concrete = _concrete(path)
        if security_policy.is_public(method, concrete):
            continue
        if security_policy.resolve_policy(method, concrete) is None:
            uncovered.append(f"{method} {path}")
    assert not uncovered, "以下端点未登记策略（默认拒绝，但策略表已过期）：\n" + "\n".join(uncovered)


def test_public_endpoints_are_minimal():
    """公开端点必须逐个可解释，避免"顺手加个 public"慢慢放开。"""
    allowed_public = {
        ("GET", "/api/health"),
        ("GET", "/api/version"),
        ("POST", "/api/auth/login"),
        ("POST", "/api/auth/refresh"),
        # 注册：端点可达性由 ALLOW_REGISTER 开关控制，默认关闭
        ("POST", "/api/auth/register"),
        # 根路径：只做 302 跳到前端，不返回任何数据；未登记会变成裸域名访问 403
        ("GET", "/"),
    }
    assert set(security_policy.PUBLIC_ENDPOINTS) == allowed_public


def test_contract_has_no_stub_endpoints():
    """测试残留端点不应出现在生产契约里。"""
    paths = {p for _, p in _operations()}
    assert "/api/test_bg" not in paths, "调试端点 /api/test_bg 仍在路由表中"
