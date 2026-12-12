#!/usr/bin/env python3
"""内网知识库压测脚本（仅标准库，三平台可运行）。

用途：为《非功能需求基线》里的 P95 / 并发能力提供真实测量数据，
替代文档中的规划参照值。测量结果需连同命令、环境、样本量一并归档。

用法示例：
    python tools/loadtest.py --base-url http://127.0.0.1:8081 \
        --username admin --password '<口令>' --scenario search \
        --concurrency 8 --duration 60 --p95-budget-ms 800 --json out.json

退出码：0 达标，1 未达标（P95 超预算或错误率超阈值），2 环境/认证失败。
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import statistics
import ssl
import sys
import threading
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

try:  # POSIX 专有；Windows 上退化为不报告内存
    import resource
except ImportError:  # pragma: no cover - 平台差异分支
    resource = None  # type: ignore[assignment]

DEFAULT_USER_AGENT = "aikb-loadtest/1.0"
SCENARIOS = ("health", "search", "qa")


@dataclass
class Sample:
    """单次请求的观测值。"""

    status: int
    latency_ms: float
    error: str = ""


@dataclass
class Result:
    """一次压测的汇总结果。"""

    samples: list[Sample] = field(default_factory=list)
    elapsed_s: float = 0.0

    def summary(self, scenario: str, concurrency: int) -> dict[str, object]:
        latencies = sorted(s.latency_ms for s in self.samples)
        ok = [s for s in self.samples if 200 <= s.status < 400]
        failed = [s for s in self.samples if not (200 <= s.status < 400)]
        total = len(self.samples)
        return {
            "scenario": scenario,
            "concurrency": concurrency,
            "elapsed_s": round(self.elapsed_s, 2),
            "total": total,
            "ok": len(ok),
            "failed": len(failed),
            "error_rate": round(len(failed) / total, 4) if total else 1.0,
            "rps": round(total / self.elapsed_s, 2) if self.elapsed_s > 0 else 0.0,
            "latency_ms": {
                "min": round(latencies[0], 1) if latencies else 0.0,
                "p50": round(percentile(latencies, 50), 1),
                "p90": round(percentile(latencies, 90), 1),
                "p95": round(percentile(latencies, 95), 1),
                "p99": round(percentile(latencies, 99), 1),
                "max": round(latencies[-1], 1) if latencies else 0.0,
                "mean": round(statistics.fmean(latencies), 1) if latencies else 0.0,
            },
            "status_distribution": status_distribution(self.samples),
            "peak_rss_mb": peak_rss_mb(),
        }


def percentile(sorted_values: list[float], pct: float) -> float:
    """线性插值分位数，避免小样本下取整到相邻值。"""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    rank = (len(sorted_values) - 1) * pct / 100.0
    low = int(rank)
    high = min(low + 1, len(sorted_values) - 1)
    weight = rank - low
    return sorted_values[low] * (1 - weight) + sorted_values[high] * weight


def status_distribution(samples: list[Sample]) -> dict[str, int]:
    dist: dict[str, int] = {}
    for s in samples:
        key = str(s.status) if s.status else (s.error or "unknown")
        dist[key] = dist.get(key, 0) + 1
    return dict(sorted(dist.items()))


def peak_rss_mb() -> float | None:
    """当前进程峰值常驻内存。仅 POSIX 可测，Windows 返回 None。"""
    if resource is None:
        return None
    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # Linux 单位 KB，macOS 单位字节
    if sys.platform == "darwin":
        return round(usage / (1024 * 1024), 1)
    return round(usage / 1024, 1)


class Client:
    """单线程持有的长连接客户端（keep-alive）。"""

    def __init__(self, base_url: str, timeout: float) -> None:
        parts = urlsplit(base_url)
        if parts.scheme not in ("http", "https"):
            raise SystemExit(f"不支持的协议：{parts.scheme}（需 http 或 https）")
        self.scheme = parts.scheme
        self.host = parts.hostname or "127.0.0.1"
        self.port = parts.port or (443 if parts.scheme == "https" else 80)
        self.prefix = parts.path.rstrip("/")
        self.timeout = timeout
        self._conn: http.client.HTTPConnection | None = None

    def _connection(self) -> http.client.HTTPConnection:
        if self._conn is None:
            if self.scheme == "https":
                ctx = ssl.create_default_context()
                self._conn = http.client.HTTPSConnection(self.host, self.port, timeout=self.timeout, context=ctx)
            else:
                self._conn = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        return self._conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def request(self, method: str, path: str, body: dict | None, token: str | None) -> Sample:
        payload = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"User-Agent": DEFAULT_USER_AGENT, "Accept": "application/json"}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        if token:
            headers["Authorization"] = f"Bearer {token}"

        started = time.perf_counter()
        try:
            conn = self._connection()
            conn.request(method, self.prefix + path, body=payload, headers=headers)
            resp = conn.getresponse()
            resp.read()
            elapsed = (time.perf_counter() - started) * 1000
            return Sample(status=resp.status, latency_ms=elapsed)
        except (http.client.HTTPException, OSError) as exc:
            elapsed = (time.perf_counter() - started) * 1000
            # 连接可能已损坏，下一次重建，避免整轮压测被一个坏连接带走
            self.close()
            return Sample(status=0, latency_ms=elapsed, error=type(exc).__name__)


def build_request(scenario: str, query: str) -> tuple[str, str, dict | None]:
    if scenario == "health":
        return "GET", "/api/health", None
    if scenario == "search":
        return "POST", "/api/search", {"query": query, "top_k": 5, "mode": "hybrid"}
    return "POST", "/api/qa", {"query": query, "top_k": 5, "mode": "hybrid", "stream": False}


def worker(
    base_url: str,
    scenario: str,
    token: str | None,
    query: str,
    deadline: float,
    timeout: float,
    out: list[Sample],
) -> None:
    client = Client(base_url, timeout)
    method, path, body = build_request(scenario, query)
    local: list[Sample] = []
    try:
        while time.monotonic() < deadline:
            local.append(client.request(method, path, body, token))
    finally:
        client.close()
        out.extend(local)


def main() -> int:
    parser = argparse.ArgumentParser(description="内网知识库压测（标准库实现）")
    parser.add_argument("--base-url", required=True, help="服务地址，如 http://127.0.0.1:8081")
    parser.add_argument("--scenario", default="search", choices=SCENARIOS, help="压测场景（登录受锁定策略保护，不纳入压测）")
    parser.add_argument("--concurrency", type=int, default=4, help="并发线程数")
    parser.add_argument("--duration", type=float, default=30.0, help="持续秒数")
    parser.add_argument("--timeout", type=float, default=30.0, help="单请求超时秒数")
    parser.add_argument("--username", help="登录用户名（search/qa 场景必需）")
    parser.add_argument("--password", help="登录口令（优先读 AIKB_BENCH_PASSWORD 环境变量）")
    parser.add_argument("--query", default="权限与密级如何配置", help="检索/问答场景使用的查询文本")
    parser.add_argument("--p95-budget-ms", type=float, default=None, help="P95 预算，超则退出码 1")
    parser.add_argument("--max-error-rate", type=float, default=0.01, help="允许的最大错误率")
    parser.add_argument("--json", dest="json_out", help="把汇总结果写入 JSON 文件")
    args = parser.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except (AttributeError, ValueError):
        pass

    if args.concurrency < 1:
        print("并发数必须 >= 1", file=sys.stderr)
        return 2

    token: str | None = None
    if args.scenario in ("search", "qa"):
        if not args.username:
            print("search/qa 场景需要 --username", file=sys.stderr)
            return 2
        password = args.password or os.environ.get("AIKB_BENCH_PASSWORD", "")
        if not password:
            print("缺少口令：用 --password 或环境变量 AIKB_BENCH_PASSWORD 传入", file=sys.stderr)
            return 2
        status, token = fetch_token(args.base_url, args.timeout, args.username, password)
        if status != 200:
            print(f"登录失败：HTTP {status}（检查账号、锁定策略与服务地址）", file=sys.stderr)
            return 2
        if not token:
            print("登录成功但响应中无 access_token，契约可能已变更", file=sys.stderr)
            return 2

    print(f"场景={args.scenario} 并发={args.concurrency} 时长={args.duration}s 目标={args.base_url}")
    deadline = time.monotonic() + args.duration
    buckets: list[list[Sample]] = [[] for _ in range(args.concurrency)]
    threads = [
        threading.Thread(
            target=worker,
            args=(args.base_url, args.scenario, token, args.query, deadline, args.timeout, buckets[i]),
            daemon=True,
        )
        for i in range(args.concurrency)
    ]
    started = time.perf_counter()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    elapsed = time.perf_counter() - started

    result = Result(samples=[s for b in buckets for s in b], elapsed_s=elapsed)
    report = result.summary(args.scenario, args.concurrency)
    report["base_url"] = args.base_url
    report["query"] = args.query if args.scenario in ("search", "qa") else None
    report["measured_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")

    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
        print(f"结果已写入 {args.json_out}")

    lat = report["latency_ms"]
    assert isinstance(lat, dict)
    p95 = float(lat["p95"])
    error_rate = float(report["error_rate"])
    verdict = True
    if args.p95_budget_ms is not None and p95 > args.p95_budget_ms:
        print(f"未达标：P95 {p95}ms 超过预算 {args.p95_budget_ms}ms", file=sys.stderr)
        verdict = False
    if error_rate > args.max_error_rate:
        print(f"未达标：错误率 {error_rate:.2%} 超过阈值 {args.max_error_rate:.2%}", file=sys.stderr)
        verdict = False
    if not verdict:
        return 1
    print("达标：P95 与错误率均在阈值内")
    return 0


def fetch_token(base_url: str, timeout: float, username: str, password: str) -> tuple[int, str | None]:
    """单次登录，返回（状态码，令牌）。不重复登录，避免触发锁定计数。"""
    parts = urlsplit(base_url)
    if parts.scheme == "https":
        conn: http.client.HTTPConnection = http.client.HTTPSConnection(
            parts.hostname or "127.0.0.1", parts.port or 443, timeout=timeout, context=ssl.create_default_context()
        )
    else:
        conn = http.client.HTTPConnection(parts.hostname or "127.0.0.1", parts.port or 80, timeout=timeout)
    try:
        body = json.dumps({"username": username, "password": password}).encode("utf-8")
        conn.request(
            "POST",
            parts.path.rstrip("/") + "/api/auth/login",
            body=body,
            headers={"Content-Type": "application/json", "User-Agent": DEFAULT_USER_AGENT},
        )
        resp = conn.getresponse()
        raw = resp.read()
    finally:
        conn.close()
    if resp.status != 200:
        return resp.status, None
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return resp.status, None
    token = data.get("access_token")
    return resp.status, (str(token) if token else None)


if __name__ == "__main__":
    raise SystemExit(main())
