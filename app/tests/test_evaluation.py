#!/usr/bin/env python3
"""
AI知识库 - 评估指标测试

测试 RAG 系统：Recall@K、MRR、延迟、问答质量
运行：cd tests && python3 test_evaluation.py
"""
import requests
import time
import json
import os
from pathlib import Path

BASE_URL = "http://localhost:8080"

EVAL_QUERIES = [
    {"query": "AI在HR领域的应用", "keywords": ["AI", "HR", "人工智能", "招聘"]},
    {"query": "如何提升招聘效率", "keywords": ["招聘", "效率", "简历", "筛选"]},
    {"query": "薪酬管理的最佳实践", "keywords": ["薪酬", "工资", "绩效", "管理"]},
    {"query": "员工培训的方法", "keywords": ["培训", "员工", "学习", "发展"]},
    {"query": "绩效考核怎么做", "keywords": ["绩效", "考核", "评估", "KPI"]},
]


def recall_at_k(sources, keywords, k=5):
    if not sources or k == 0:
        return 0.0
    top_text = " ".join(
        str(s.get("doc_title", "")) + " " + str(s.get("text", ""))[:200]
        for s in sources[:k]
    ).lower()
    hits = sum(1 for kw in keywords if kw.lower() in top_text)
    return hits / len(keywords)


def mrr(sources, keywords):
    for i, s in enumerate(sources, 1):
        text = (str(s.get("doc_title", "")) + " " + str(s.get("text", ""))[:200]).lower()
        if any(kw.lower() in text for kw in keywords):
            return 1.0 / i
    return 0.0


def run_test(query, mode="semantic", top_k=5):
    start = time.time()
    r = requests.post(
        f"{BASE_URL}/api/search",
        json={"query": query, "top_k": top_k, "mode": mode},
        timeout=30
    )
    latency = (time.time() - start) * 1000
    if r.status_code == 200:
        data = r.json()
        return {"ok": True, "latency_ms": latency, "sources": data.get("sources", [])}
    return {"ok": False, "latency_ms": latency}


def main():
    print("=" * 50)
    print("AI知识库 - 评估指标测试")
    print("=" * 50)

    r = requests.get(f"{BASE_URL}/api/health", timeout=5)
    if r.status_code != 200:
        print(f"ERROR: service not ready ({r.status_code})")
        return
    info = r.json()
    print(f"Service OK | {info.get('points_count')} vectors")

    # Recall@K & MRR
    total_recall, total_mrr = 0.0, 0.0
    print("\n--- Recall@5 & MRR ---")
    for item in EVAL_QUERIES:
        res = run_test(item["query"])
        if not res["ok"]:
            print(f"  FAIL: {item['query'][:30]}")
            continue
        recall = recall_at_k(res["sources"], item["keywords"], k=5)
        mrr_score = mrr(res["sources"], item["keywords"])
        total_recall += recall
        total_mrr += mrr_score
        mark = "OK" if recall > 0 else "NG"
        print(f"  [{mark}] {item['query'][:25]} recall={recall:.2f} mrr={mrr_score:.2f}")

    n = len(EVAL_QUERIES)
    print(f"\nAvg Recall@5: {total_recall/n:.3f}")
    print(f"Avg MRR: {total_mrr/n:.3f}")

    # Latency
    print("\n--- Latency (10 runs) ---")
    lats = []
    for i in range(10):
        res = run_test("AI在HR领域的应用")
        if res["ok"]:
            lats.append(res["latency_ms"])
            print(f"  [{i+1}/10] {res['latency_ms']:.0f}ms", end="\r")
    if lats:
        lats.sort()
        p50 = lats[len(lats)//2]
        p95 = lats[int(len(lats)*0.95)]
        print(f"\n  p50={p50:.0f}ms p95={p95:.0f}ms")

    # QA Quality
    print("\n--- QA Quality ---")
    qa_queries = [
        "AI在HR领域有哪些应用？",
        "如何利用AI提升招聘效率？",
        "AI对薪酬管理有什么帮助？"
    ]
    for q in qa_queries:
        start = time.time()
        r = requests.post(f"{BASE_URL}/api/qa", json={"query": q, "top_k": 3}, timeout=40)
        lat = (time.time() - start) * 1000
        if r.status_code == 200:
            data = r.json()
            ans = data.get("answer", "")
            src = len(data.get("sources", []))
            print(f"  OK | {len(ans)}chars | {src}src | {lat:.0f}ms | {q[:20]}")
        else:
            print(f"  FAIL | {q[:20]}")

    # Save
    result = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "avg_recall_at_5": total_recall/n,
        "avg_mrr": total_mrr/n,
    }
    path = os.environ.get(
        "AIKB_EVAL_RESULT",
        str(Path(__file__).resolve().parents[1] / ".." / "logs" / "evaluation_results.json"),
    )
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"\nSaved: {path}")


if __name__ == "__main__":
    main()
