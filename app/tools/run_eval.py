#!/usr/bin/env python3
"""评测集回归执行器（仅标准库，三平台可运行）。

用途：把《评测集设计与回归》里的用例真正跑一遍，输出 Recall@K / MRR@K /
拒答准确率，并按阈值判定退出码，便于接 CI 与验收。

设计取舍：
1. 默认走**离线关键词通道**（`--mode local`），直接读语料目录建 BM25，
   不需要起服务、不需要 Qdrant 与 Embedding 模型。回归要能天天跑，
   依赖越少越可能被真的执行——这与"评测集必须能跑"是一回事。
2. `--mode http` 打线上 `/api/search`，用于发布前对照；两种模式输出同一份指标。
3. 指标只认 `expected_docs`（文档 ID 命中），不认"答案像不像"——
   后者需要 LLM 判分，稳定性和成本都不适合做门禁。

用例格式（JSON 数组或 {"cases": [...]}）：
    [{"id": "q1", "question": "...", "expected_docs": ["doc-001"],
      "must_refuse": false, "tags": ["fact"]}]

用法：
    python tools/run_eval.py --cases evalset.json --corpus ./corpus \
        --top-k 5 --min-recall 0.6 --min-mrr 0.4 --json out.json

退出码：0 达标，1 指标低于阈值，2 输入/环境错误。
"""
from __future__ import annotations

import argparse
import io
import json
import math
import os
import re
import sys
import unicodedata
from typing import Any, Iterable

DEFAULT_TOP_K = 5

_TOKEN_RE = re.compile(r"[0-9a-z]+|[\u4e00-\u9fff]+")


def tokenize(text: str) -> list[str]:
    """中英混排切词：英文按词、中文按二元组。

    中文不能用单字：单字重合太容易，"食堂几点开饭"会靠一个"开"字命中
    "账号开通"，拒答用例因此被判成"检索成功"，指标全线失真。
    也不用 jieba：评测集只有几百条，多一个必须安装且版本敏感的依赖，
    就会少一个人真的去跑。二元组在同一口径下版本间可比，够做门禁。
    """
    text = unicodedata.normalize("NFKC", str(text)).lower()
    out: list[str] = []
    for chunk in _TOKEN_RE.findall(text):
        if chunk[0].isascii():
            out.append(chunk)
            continue
        if len(chunk) == 1:
            out.append(chunk)
        else:
            out.extend(chunk[i:i + 2] for i in range(len(chunk) - 1))
    return out


def load_cases(path: str) -> list[dict[str, Any]]:
    with io.open(path, encoding="utf-8") as fh:
        raw = json.load(fh)
    if isinstance(raw, dict):
        raw = raw.get("cases")
    if not isinstance(raw, list) or not raw:
        raise ValueError("用例文件必须是非空数组，或 {\"cases\": [...]}")
    cases = []
    for i, item in enumerate(raw, 1):
        if not isinstance(item, dict) or not item.get("question"):
            raise ValueError("第 %d 条用例缺少 question" % i)
        cases.append(
            {
                "id": item.get("id") or "case-%d" % i,
                "question": item["question"],
                "expected_docs": [str(d) for d in item.get("expected_docs") or []],
                "must_refuse": bool(item.get("must_refuse")),
                "tags": item.get("tags") or [],
            }
        )
    return cases


def load_corpus(root: str) -> list[dict[str, str]]:
    """读语料目录：文件名（不含扩展名）即文档 ID，正文为全文。"""
    docs = []
    for base, _dirs, files in os.walk(root):
        for name in sorted(files):
            if name.startswith("."):
                continue
            if os.path.splitext(name)[1].lower() not in (".txt", ".md", ".text", ""):
                continue
            path = os.path.join(base, name)
            try:
                with io.open(path, encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
            except OSError:
                continue
            doc_id = os.path.splitext(name)[0]
            docs.append({"id": doc_id, "text": text or name})
    return docs


class BM25:
    """最小 BM25（k1=1.5, b=0.75），避免为跑评测引入额外依赖。"""

    def __init__(self, docs: list[dict[str, str]]):
        self.docs = docs
        self.tokens = [tokenize(d["text"]) for d in docs]
        self.doc_len = [len(t) for t in self.tokens]
        self.avg_len = (sum(self.doc_len) / len(self.doc_len)) if self.doc_len else 0.0
        self.tf: list[dict[str, int]] = []
        df: dict[str, int] = {}
        for toks in self.tokens:
            counts: dict[str, int] = {}
            for t in toks:
                counts[t] = counts.get(t, 0) + 1
            self.tf.append(counts)
            for t in counts:
                df[t] = df.get(t, 0) + 1
        n = len(docs)
        self.idf = {
            t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()
        }

    def search(self, query: str, top_k: int) -> list[dict[str, Any]]:
        q_tokens = tokenize(query)
        q_set = set(q_tokens)
        if not q_set:
            return []
        k1, b = 1.5, 0.75
        scored = []
        for i, counts in enumerate(self.tf):
            # 与查询无词重合的文档直接丢掉：BM25 会给出 0 分但它们仍占排名，
            # 判"命中"时会把无关文档算进前 K（同 bm25_search 的教训）。
            if not (q_set & set(counts)):
                continue
            score = 0.0
            norm = k1 * (1 - b + b * (self.doc_len[i] / self.avg_len if self.avg_len else 0))
            for t in q_tokens:
                f = counts.get(t)
                if not f:
                    continue
                score += self.idf.get(t, 0.0) * (f * (k1 + 1)) / (f + norm)
            scored.append((score, i))
        scored.sort(key=lambda x: (-x[0], x[1]))
        return [
            {"id": self.docs[i]["id"], "score": round(s, 6)}
            for s, i in scored[:top_k]
        ]


def recall_at_k(ranked_ids: list[str], expected: Iterable[str], k: int) -> float:
    expected = list(expected)
    if not expected:
        return 0.0
    top = set(ranked_ids[:k])
    return len(top & set(expected)) / len(expected)


def reciprocal_rank(ranked_ids: list[str], expected: Iterable[str]) -> float:
    expected = set(expected)
    if not expected:
        return 0.0
    for i, doc_id in enumerate(ranked_ids, 1):
        if doc_id in expected:
            return 1.0 / i
    return 0.0


def evaluate(cases, search, top_k: int) -> dict[str, Any]:
    per_case = []
    recalls, rrs = [], []
    refused_ok = refused_total = 0
    for case in cases:
        hits = search(case["question"], top_k)
        ranked = [h["id"] for h in hits]
        if case["must_refuse"]:
            # 拒答用例的判据是"没有返回任何可信来源"，不是排名字面匹配
            refused_total += 1
            ok = not ranked
            refused_ok += 1 if ok else 0
            recalls.append(0.0)
            rrs.append(0.0)
        else:
            r = recall_at_k(ranked, case["expected_docs"], top_k)
            rr = reciprocal_rank(ranked, case["expected_docs"])
            recalls.append(r)
            rrs.append(rr)
            ok = r > 0
        per_case.append(
            {
                "id": case["id"],
                "question": case["question"],
                "ranked": ranked,
                "expected": case["expected_docs"],
                "must_refuse": case["must_refuse"],
                "pass": bool(ok),
                "recall": round(recalls[-1], 4),
                "rr": round(rrs[-1], 4),
            }
        )
    # Recall/MRR 只统计"应该答出来"的用例：把拒答用例按 0 计入分母，
    # 会让指标随拒答用例占比一起漂——评测集一扩充，数字就变，无法跨版本比较。
    answerable = len(cases) - refused_total
    n = len(cases) or 1
    return {
        "total": len(cases),
        "answerable": answerable,
        "refusal_cases": refused_total,
        "top_k": top_k,
        "recall_at_k": round(sum(recalls) / answerable, 4) if answerable else 0.0,
        "mrr_at_k": round(sum(rrs) / answerable, 4) if answerable else 0.0,
        "refusal_accuracy": (
            round(refused_ok / refused_total, 4) if refused_total else None
        ),
        "pass_rate": round(sum(1 for c in per_case if c["pass"]) / n, 4),
        "cases": per_case,
    }


def _http_search(base_url: str, token: str | None, timeout: float):
    import urllib.error
    import urllib.request

    def search(query: str, top_k: int) -> list[dict[str, Any]]:
        payload = json.dumps({"query": query, "top_k": top_k}).encode("utf-8")
        req = urllib.request.Request(  # noqa: S310 —— scheme 已限死为 http(s)
            base_url.rstrip("/") + "/api/search",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        if token:
            req.add_header("Authorization", "Bearer " + token)
        if not base_url.lower().startswith(("http://", "https://")):
            # 只允许 http(s)：urllib 认 file:// 和自定义 scheme，
            # 让 --base-url 变成任意本地文件读取或意外协议处理器调用。
            raise SystemExit("--base-url 必须是 http:// 或 https:// 开头：%s" % base_url)
        try:
            # noqa: S310 —— 上面已把 scheme 限死为 http(s)
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise SystemExit(
                "搜索接口返回 %s：%s" % (exc.code, exc.read()[:200])
            ) from exc
        except urllib.error.URLError as exc:
            raise SystemExit("无法连接 %s：%s" % (base_url, exc.reason)) from exc
        items = body.get("sources") or body.get("results") or []
        out = []
        for it in items[:top_k]:
            doc_id = it.get("doc_id") or it.get("id") or it.get("source")
            if doc_id is not None:
                out.append({"id": str(doc_id), "score": it.get("score")})
        return out

    return search


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="评测集回归执行器")
    ap.add_argument("--cases", required=True, help="用例 JSON 路径")
    ap.add_argument("--corpus", help="语料目录（local 模式必填）")
    ap.add_argument("--mode", choices=("local", "http"), default="local")
    ap.add_argument("--base-url", default="http://127.0.0.1:8081")  # env-scan-allow: CLI 本机默认端口，非部署依赖，可用 --base-url 覆盖
    ap.add_argument("--token", default=os.environ.get("AIKB_EVAL_TOKEN"))
    ap.add_argument("--top-k", type=int, default=DEFAULT_TOP_K)
    ap.add_argument("--min-recall", type=float, default=None)
    ap.add_argument("--min-mrr", type=float, default=None)
    ap.add_argument("--min-refusal", type=float, default=None)
    ap.add_argument("--json", help="把结果写入该文件")
    args = ap.parse_args(argv)

    try:
        cases = load_cases(args.cases)
    except (OSError, ValueError) as exc:
        print("用例加载失败：%s" % exc, file=sys.stderr)
        return 2

    if args.mode == "local":
        if not args.corpus:
            print("local 模式需要 --corpus", file=sys.stderr)
            return 2
        if not os.path.isdir(args.corpus):
            print("语料目录不存在：%s" % args.corpus, file=sys.stderr)
            return 2
        index = BM25(load_corpus(args.corpus))
        if not index.docs:
            print("语料目录下没有可用文本文件（.txt/.md）", file=sys.stderr)
            return 2
        result = evaluate(cases, index.search, args.top_k)
        result["mode"] = "local"
        result["corpus_docs"] = len(index.docs)
    else:
        result = evaluate(
            cases, _http_search(args.base_url, args.token, 30.0), args.top_k
        )
        result["mode"] = "http"
        result["base_url"] = args.base_url

    if args.json:
        with io.open(args.json, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=2)

    print(
        "Recall@%d=%.3f  MRR@%d=%.3f  拒答准确率=%s  通过率=%.1f%%  (%d 例)"
        % (
            args.top_k,
            result["recall_at_k"],
            args.top_k,
            result["mrr_at_k"],
            "n/a"
            if result["refusal_accuracy"] is None
            else "%.3f" % result["refusal_accuracy"],
            result["pass_rate"] * 100,
            result["total"],
        )
    )
    failed = [
        c for c in result["cases"] if not c["pass"]
    ]
    if failed:
        print("未通过用例：")
        for c in failed[:10]:
            print("  - %s  %s" % (c["id"], c["question"][:40]))

    gate = []
    if args.min_recall is not None and result["recall_at_k"] < args.min_recall:
        gate.append("Recall %.3f < %.3f" % (result["recall_at_k"], args.min_recall))
    if args.min_mrr is not None and result["mrr_at_k"] < args.min_mrr:
        gate.append("MRR %.3f < %.3f" % (result["mrr_at_k"], args.min_mrr))
    if (
        args.min_refusal is not None
        and result["refusal_accuracy"] is not None
        and result["refusal_accuracy"] < args.min_refusal
    ):
        gate.append(
            "拒答准确率 %.3f < %.3f"
            % (result["refusal_accuracy"], args.min_refusal)
        )
    if gate:
        print("未达标：" + "；".join(gate), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())