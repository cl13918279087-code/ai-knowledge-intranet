"""检索结果类型的归一化。

单独放一个模块，是为了让它可以脱离 Qdrant、BM25、模型运行时被测试：
它只做结构转换，不该长在 import 了 torch/numpy/qdrant 的大模块里。

背景：`hybrid_search` 返回 Qdrant 的 `ScoredPoint` 对象（属性访问），
而 BM25 与 semantic 分支手工拼的是 dict（下标访问）。同一个 `results`
列表因此可能混装两种类型，下游只能靠 `hasattr(item, "payload")` 猜。

靠猜的实际后果（均已在真实代码中修复）：
1. `item.payload` 碰到 dict 直接 `AttributeError` → BM25 模式的合成/对话接口 500。
2. `getattr(item.payload, "text", "")` 对 dict 恒为空串 → 向量路径的上下文被静默清空，
   回答变成没有依据的编造，但接口仍然 200。
3. `item.get("vector_score")` 碰到 `ScoredPoint` 直接 `AttributeError` → 溯源接口 500。

第 2 条最值得警惕：它不报错，只是让答案质量悄悄退化。
"""


def _as_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def normalize_hits(results):
    """把混合的检索结果归一成 `{id, score, payload, vector_score}` 列表。

    payload 保证是 dict，分数保证是 float，缺什么补默认值而不是留 None 给下游。
    """
    normalized = []
    for rec in results or []:
        if isinstance(rec, dict):
            payload = rec.get("payload") or {}
            score = rec.get("score", 0.0)
            vector_score = rec.get("vector_score", 0.0)
            hit_id = rec.get("id")
        else:
            payload = getattr(rec, "payload", None) or {}
            score = getattr(rec, "score", 0.0)
            vector_score = getattr(rec, "vector_score", 0.0)
            hit_id = getattr(rec, "id", None)
        normalized.append({
            "id": hit_id,
            "score": _as_float(score),
            "payload": payload if isinstance(payload, dict) else {},
            "vector_score": _as_float(vector_score),
        })
    return normalized
