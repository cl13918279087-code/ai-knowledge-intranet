"""
AI知识库 - Phase 4 性能测试脚本
版本：v0.1
测试目标：api_server.py v0.3.1 (端口 8080)

测试内容：
  - 并发用户测试（5 / 10 / 20 并发）
  - 响应时间测试（p50 / p95 / p99）
  - 服务端健康检查

测试方法：
  - Python requests + threading
  - 每并发 10 次请求，计算延迟分布
"""

import requests
import time
import threading
import statistics
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List, Dict, Any

# ─────────────────────────────────────────────
# 配置
# ─────────────────────────────────────────────
BASE_URL = "http://localhost:8080"
HEALTH_URL = f"{BASE_URL}/api/health"
SEARCH_URL = f"{BASE_URL}/api/search"

# 并发等级配置
CONCURRENCY_LEVELS = [5, 10, 20]
REQUESTS_PER_WORKER = 10          # 每并发用户发 10 次请求

# 测试用查询语句
TEST_QUERIES = [
    "如何创建工单",
    "密码重置流程",
    "报销单审核步骤",
    "IT服务台联系方式",
    "请假申请流程",
    "门禁卡办理",
    "会议室预约",
    "网络故障报修",
    "打印机使用说明",
    "VPN连接设置",
]


# ─────────────────────────────────────────────
# 工具函数
# ─────────────────────────────────────────────

def calculate_percentile(data: List[float], p: float) -> float:
    """计算百分位数"""
    if not data:
        return 0.0
    sorted_data = sorted(data)
    idx = int(len(sorted_data) * p / 100)
    idx = min(idx, len(sorted_data) - 1)
    return sorted_data[idx]


def health_check() -> Dict[str, Any]:
    """服务端健康检查，返回状态和响应时间"""
    start = time.perf_counter()
    try:
        resp = requests.get(HEALTH_URL, timeout=10)
        elapsed = (time.perf_counter() - start) * 1000
        return {
            "status_code": resp.status_code,
            "elapsed_ms": elapsed,
            "ok": resp.status_code == 200,
            "body": resp.json() if resp.status_code == 200 else None,
        }
    except Exception as e:
        elapsed = (time.perf_counter() - start) * 1000
        return {
            "status_code": None,
            "elapsed_ms": elapsed,
            "ok": False,
            "error": str(e),
        }


def single_search(worker_id: int, query: str) -> Dict[str, Any]:
    """单次检索请求"""
    start = time.perf_counter()
    try:
        resp = requests.post(
            SEARCH_URL,
            json={"query": query, "top_k": 5, "use_rag": False},
            timeout=30,
        )
        elapsed = (time.perf_counter() - start) * 1000
        return {
            "worker_id": worker_id,
            "elapsed_ms": elapsed,
            "status_code": resp.status_code,
            "ok": resp.status_code == 200,
            "query": query,
        }
    except Exception as e:
        elapsed = (time.perf_counter() - start) * 1000
        return {
            "worker_id": worker_id,
            "elapsed_ms": elapsed,
            "status_code": None,
            "ok": False,
            "error": str(e),
            "query": query,
        }


def run_concurrent_test(concurrency: int, total_requests: int) -> Dict[str, Any]:
    """
    运行并发测试
    - concurrency: 并发用户数
    - total_requests: 总请求数 (= concurrency * REQUESTS_PER_WORKER)
    返回统计数据
    """
    print(f"\n{'='*60}")
    print(f"  并发测试：{concurrency} 并发用户 × {total_requests//concurrency} 请求")
    print(f"{'='*60}")

    latencies: List[float] = []
    errors = 0
    successes = 0
    lock = threading.Lock()
    request_id = 0

    def worker():
        nonlocal errors, successes, request_id
        queries = TEST_QUERIES * ((total_requests // concurrency) // len(TEST_QUERIES) + 1)
        for i in range(total_requests // concurrency):
            qid = request_id % len(TEST_QUERIES)
            request_id += 1
            result = single_search(worker_id=threading.current_thread().name, query=queries[qid])
            with lock:
                latencies.append(result["elapsed_ms"])
                if result["ok"]:
                    successes += 1
                else:
                    errors += 1
                    err = result.get('error') or f"HTTP {result.get('status_code')}"
                    print(f"    [ERROR] Worker {result['worker_id']}: {err}")

    start_time = time.perf_counter()

    threads = []
    for i in range(concurrency):
        t = threading.Thread(target=worker, name=f"Worker-{i+1}")
        threads.append(t)
        t.start()

    for t in threads:
        t.join()

    wall_time = (time.perf_counter() - start_time) * 1000

    if not latencies:
        print("  ❌ 无有效响应数据")
        return {}

    total = successes + errors
    rps = total / (wall_time / 1000) if wall_time > 0 else 0

    stats = {
        "concurrency": concurrency,
        "total_requests": total,
        "successes": successes,
        "errors": errors,
        "success_rate": f"{successes/total*100:.1f}%",
        "wall_time_ms": round(wall_time, 1),
        "rps": round(rps, 2),
        "latency_min_ms": round(min(latencies), 2),
        "latency_max_ms": round(max(latencies), 2),
        "latency_avg_ms": round(statistics.mean(latencies), 2),
        "latency_p50_ms": round(calculate_percentile(latencies, 50), 2),
        "latency_p95_ms": round(calculate_percentile(latencies, 95), 2),
        "latency_p99_ms": round(calculate_percentile(latencies, 99), 2),
        "latency_std_ms": round(statistics.stdev(latencies), 2) if len(latencies) > 1 else 0,
    }

    print(f"\n  ✅ 成功: {successes} | ❌ 失败: {errors} | 成功率: {stats['success_rate']}")
    print(f"  总耗时: {stats['wall_time_ms']:.0f} ms | QPS: {stats['rps']}")
    print(f"\n  响应延迟 (ms)：")
    print(f"    最小   = {stats['latency_min_ms']:.2f}")
    print(f"    平均   = {stats['latency_avg_ms']:.2f}")
    print(f"    标准差 = {stats['latency_std_ms']:.2f}")
    print(f"    p50    = {stats['latency_p50_ms']:.2f}")
    print(f"    p95    = {stats['latency_p95_ms']:.2f}")
    print(f"    p99    = {stats['latency_p99_ms']:.2f}")
    print(f"    最大   = {stats['latency_max_ms']:.2f}")

    return stats


# ─────────────────────────────────────────────
# 主测试流程
# ─────────────────────────────────────────────

def main():
    print("=" * 60)
    print("  AI知识库 - Phase 4 性能测试")
    print(f"  目标服务：{BASE_URL}")
    print(f"  测试时间：{time.strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 60)

    # ── 1. 健康检查 ──
    print("\n【1】服务端健康检查")
    print("-" * 40)
    hc = health_check()
    if hc["ok"]:
        body = hc["body"]
        print(f"  ✅ 服务正常 | HTTP {hc['status_code']}")
        print(f"     Qdrant: {body.get('qdrant', 'unknown')}")
        print(f"     Collection: {body.get('collection', 'unknown')}")
        print(f"     Points: {body.get('points_count', 'unknown')}")
        print(f"     响应时间: {hc['elapsed_ms']:.2f} ms")
    else:
        err = hc.get('error') or f"HTTP {hc.get('status_code')}"
        print(f"  ❌ 服务异常 | {err}")
        print("  请确认 api_server.py 已启动（端口 8080）")
        return

    # ── 2. 预热请求 ──
    print("\n【2】预热请求（3次）")
    print("-" * 40)
    for i in range(3):
        r = single_search(0, TEST_QUERIES[i])
        status = "✅" if r["ok"] else "❌"
        print(f"  {status} Query: {r['query']} | {r['elapsed_ms']:.1f} ms")

    # ── 3. 并发测试 ──
    print("\n【3】并发用户测试")
    print("-" * 40)

    all_results = []
    for level in CONCURRENCY_LEVELS:
        total_req = level * REQUESTS_PER_WORKER
        result = run_concurrent_test(level, total_req)
        if result:
            all_results.append(result)

    # ── 4. 结果汇总 ──
    print("\n" + "=" * 60)
    print("  测试结果汇总")
    print("=" * 60)
    print(f"\n{'并发':>8} {'总请求':>8} {'成功':>8} {'失败':>8} "
          f"{'成功率':>8} {'p50(ms)':>10} {'p95(ms)':>10} {'p99(ms)':>10} {'QPS':>10}")
    print("-" * 90)
    for r in all_results:
        print(f"{r['concurrency']:>8} {r['total_requests']:>8} {r['successes']:>8} "
              f"{r['errors']:>8} {r['success_rate']:>8} "
              f"{r['latency_p50_ms']:>10.2f} {r['latency_p95_ms']:>10.2f} "
              f"{r['latency_p99_ms']:>10.2f} {r['rps']:>10.2f}")

    # ── 5. 结论 ──
    print("\n【4】测试结论")
    print("-" * 40)
    if all_results:
        latest = all_results[-1]
        if latest["errors"] == 0 and latest["latency_p95_ms"] < 2000:
            print("  ✅ 在 20 并发下表现良好：0 错误，p95 < 2s")
        elif latest["errors"] == 0:
            print("  ⚠️  20 并发下无错误，但 p95 超过 2s，建议关注性能优化")
        else:
            print(f"  ❌ 存在问题：{latest['errors']} 个失败请求，请检查服务状态")

    print("\n  测试完成！\n")


if __name__ == "__main__":
    main()
