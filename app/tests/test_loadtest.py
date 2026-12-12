"""压测脚本的回归测试。

为什么值得测一个"工具"：`loadtest.py` 的结论会被写进验收报告，
它的退出码（0 达标 / 1 未达标 / 2 环境或认证失败）直接决定流水线上的
通过与否。这三档一旦错位，最坏情况是把"没测通"当成"性能达标"。
本测试用本地桩服务覆盖三档，不依赖 Qdrant、模型或目标环境。
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[1] / "tools" / "loadtest.py"


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, status: int, payload: dict | None = None) -> None:
        body = json.dumps(payload).encode() if payload is not None else b""
        self.send_response(status)
        if body:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler 约定
        if self.path.startswith("/api/health"):
            self._send(200, {"status": "ok"})
        else:
            self._send(404)

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length) or b"{}") if length else {}
        if self.path.startswith("/api/auth/login"):
            # 只有口令 "good" 才发令牌：这样才能真正验证认证失败的退出码
            if payload.get("password") != "good":
                self._send(401, {"detail": "用户名或口令错误"})
                return
            self._send(200, {"access_token": "tok-test"})
            return
        if self.headers.get("Authorization") != "Bearer tok-test":
            self._send(401)
            return
        self._send(200, {"items": []})

    def log_message(self, *args):  # 静音，避免污染测试输出
        return


@pytest.fixture()
def stub_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _run(args):
    # Windows 默认用 cp1252 解码子进程输出，而脚本自身按 UTF-8 输出，
    # 不定编码会直接解码失败并导致 stdout 为 None。
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=dict(os.environ),
        timeout=180,
    )


def test_tool_is_runnable():
    assert TOOL.exists(), "loadtest.py 应存在于 app/tools/"
    result = _run(["--help"])
    assert result.returncode == 0
    assert "--scenario" in result.stdout


def test_health_scenario_passes(stub_server, tmp_path):
    out = tmp_path / "health.json"
    result = _run([
        "--base-url", stub_server,
        "--scenario", "health",
        "--concurrency", "2",
        "--duration", "2",
        "--p95-budget-ms", "800",
        "--json", str(out),
    ])
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["total"] > 0
    assert report["error_rate"] == 0.0
    assert report["latency_ms"]["p95"] < 800
    assert report["rps"] > 0


def test_auth_scenario_sends_token(stub_server, tmp_path):
    """鉴权场景能跑通且零错误，说明 Authorization 头真的带上了。"""
    out = tmp_path / "search.json"
    result = _run([
        "--base-url", stub_server,
        "--scenario", "search",
        "--username", "tester",
        "--password", "good",
        "--concurrency", "1",
        "--duration", "2",
        "--json", str(out),
    ])
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["error_rate"] == 0.0
    assert "200" in report["status_distribution"]


def test_budget_violation_exits_one(stub_server):
    """预算越界必须是 1 而不是 0：否则"未达标"会被当"达标"。"""
    result = _run([
        "--base-url", stub_server,
        "--scenario", "health",
        "--concurrency", "2",
        "--duration", "2",
        "--p95-budget-ms", "0",
    ])
    assert result.returncode == 1, result.stdout + result.stderr
    assert "未达标" in (result.stdout + result.stderr)


def test_bad_credentials_exit_two(stub_server):
    """认证失败必须是 2，与"性能未达标"（1）区分，避免混为一谈。"""
    result = _run([
        "--base-url", stub_server,
        "--scenario", "search",
        "--username", "tester",
        "--password", "bad",
        "--concurrency", "1",
        "--duration", "1",
    ])
    assert result.returncode == 2, result.stdout + result.stderr


def test_percentile_is_monotonic_and_bounded():
    spec = importlib.util.spec_from_file_location("loadtest_tool", TOOL)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses 解析注解需要模块已注册
    spec.loader.exec_module(module)
    samples = [float(i) for i in range(1, 101)]
    p50 = module.percentile(samples, 50)
    p95 = module.percentile(samples, 95)
    p99 = module.percentile(samples, 99)
    assert p50 < p95 < p99 <= 100
    assert module.percentile([], 95) == 0.0
    assert module.percentile([7.0], 95) == 7.0
