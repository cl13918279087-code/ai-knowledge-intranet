"""
services/retrieval.py — 检索与 RAG 生成服务
所有检索相关逻辑的单一入口
"""
import re
import sys
import threading
import time as time_module
from pathlib import Path

# 确保能导入 config
sys.path.insert(0, str(Path(__file__).parent.parent))
from config import (
    QDRANT_URL, COLLECTION_NAME, LLM_MODEL,
    TOP_K, BM25_TOP_K, RRF_K, RRF_ALPHA, OLLAMA_HOST,
)

from qdrant_client import QdrantClient
import numpy as np
from rank_bm25 import BM25Okapi
from model_cache import get_embedding_model, get_qdrant_client

# ============ 模块级预热（服务启动时初始化，避免首次请求延迟）============
import jieba as _jieba_mod
_jieba_mod.initialize()  # 预加载 jieba 字典（约5s）
print("[BM25] jieba 字典预热完成", flush=True)


# ============ 文本过滤器 ============
def filter_noisy_lines(text: str) -> str:
    """过滤 PDF 表格残片等噪音行，保留连贯段落"""
    text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', text)
    lines = text.split('\n')
    filtered = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if re.match(r'^[\d\s,.\-+eE]+$', stripped):
            continue
        if (len(stripped) < 40 and re.search(r'\d', stripped)
                and not re.search(r'[\u4e00-\u9fff]', stripped)):
            alpha_count = len(re.findall(r'[a-zA-Z]', stripped))
            if alpha_count <= 2:
                continue
        filtered.append(stripped)
    # 空行在上面已全部丢弃，这里不可能再出现连续空行，
    # 原来的 re.sub(r'\n{3,}', '\n\n', ...) 是永远不会命中的死代码。
    return '\n'.join(filtered)


# ============ BM25 分词 ============
def _tokenize(text: str):
    """中文 jieba 分词"""
    return [w for w in _jieba_mod.cut(text) if w.strip() and len(w) > 1]


# BM25 索引按「主体可见范围」分别构建并缓存。
# 绝不能维护一份全量语料索引：稀疏检索同样会返回无权访问的正文。
_bm25_caches: dict = {}
_bm25_guard = threading.Lock()


def _cache_key(principal=None) -> str:
    from acl import current_or_given

    p = current_or_given(principal)
    return f"{p.role}:{p.clearance}" if p else "deny"


def _empty_cache() -> dict:
    # ids / payloads 与 docs 一一对应：BM25 只算得分，正文之外的「这条谁属、
    # 来自哪个文件」必须留着，否则关键词命中的文档标题会全部变成 unknown。
    return {
        "index": None,
        "docs": [],
        "tokenized": [],
        "ids": [],
        "payloads": [],
        "init_done": threading.Event(),
    }


def _build_index(cache_key: str, principal=None) -> dict:
    """按可见范围从 Qdrant 拉取语料并构建 BM25 索引（带过滤）。"""
    from acl import search_allowed, to_qdrant_filter

    cache = _bm25_caches.setdefault(cache_key, _empty_cache())
    if cache["init_done"].is_set():
        return cache

    if not search_allowed(principal):
        cache["init_done"].set()
        return cache

    query_filter = to_qdrant_filter(principal)
    if query_filter is None:
        raise RuntimeError("权限过滤器不可用（qdrant_client 未安装），已拒绝 BM25 检索")

    t0 = time_module.time()
    client = QdrantClient(url=QDRANT_URL)
    all_texts = []
    all_ids = []
    all_payloads = []
    offset = None
    while True:
        results, offset = client.scroll(
            COLLECTION_NAME,
            limit=1000,
            offset=offset,
            scroll_filter=query_filter,
            with_payload=True,
            with_vectors=False,
        )
        for rec in results:
            payload = rec.payload or {}
            text = payload.get("text", "")
            if text:
                all_texts.append(text)
                all_ids.append(rec.id)
                all_payloads.append(payload)
        if offset is None or not results:
            break

    tokenized = [_tokenize(t) for t in all_texts]
    if tokenized:
        cache["index"] = BM25Okapi(tokenized)
        cache["docs"] = all_texts
        cache["tokenized"] = tokenized
        cache["ids"] = all_ids
        cache["payloads"] = all_payloads
    cache["init_done"].set()
    print(
        f"[BM25] 范围 {cache_key} 索引完成：{len(all_texts)} 块，"
        f"{time_module.time() - t0:.1f}s",
        flush=True,
    )
    return cache


def _init_bm25(principal=None) -> dict:
    """返回当前主体可见范围内的 BM25 缓存（未构建则同步构建一次）。"""
    key = _cache_key(principal)
    cache = _bm25_caches.get(key)
    if cache is None or not cache["init_done"].is_set():
        with _bm25_guard:
            cache = _bm25_caches.get(key)
            if cache is None or not cache["init_done"].is_set():
                cache = _build_index(key, principal)
    return cache


# ============ 向量检索 ============
def semantic_search(query, top_k=TOP_K, collection_name=COLLECTION_NAME):
    model = get_embedding_model()
    client = get_qdrant_client()
    query_vec = model.encode(query).tolist()

    # 权限过滤在检索前完成：检索不到的文档不会进入上下文、日志或提示词。
    from acl import search_allowed, to_qdrant_filter

    if not search_allowed():
        return []
    query_filter = to_qdrant_filter()
    if query_filter is None:
        raise RuntimeError(
            "权限过滤器不可用（qdrant_client 未安装），已拒绝本次检索"
        )

    qr = client.query_points(
        collection_name=collection_name,
        query=query_vec,
        query_filter=query_filter,
        limit=top_k,
        with_payload=True,
        with_vectors=False,
    )
    return list(qr.points) if hasattr(qr, 'points') else list(qr)


# ============ BM25 检索 ============
def bm25_search(query, top_k=BM25_TOP_K, principal=None):
    cache = _init_bm25(principal)
    bm25 = cache["index"]
    if bm25 is None:
        return []
    docs = cache["docs"]
    ids = cache.get("ids") or []
    payloads = cache.get("payloads") or []
    tokens = _tokenize(query)
    scores = bm25.get_scores(tokens)
    top_indices = np.argsort(scores)[::-1][:top_k]
    tokenized = cache.get("tokenized") or []
    query_tokens = set(tokens)
    hits = []
    for i in top_indices:
        if i >= len(docs):
            continue
        # 与查询没有任何词重合的文档必须丢掉：argsort 会把它们一并排进 top_k，
        # 这些段落随后被拼进提示词，模型就会照着无关内容编答案
        # （混合检索里更隐蔽——RRF 会给它们 1/(k+rank+1) 的分数）。
        #
        # 判定用"词重合"而不是"分数大于 0"：rank_bm25 的 IDF 在小语料上会退化成
        # 0（2 条文档、词只出现在 1 条里时 idf 恰好为 0），此时真正命中的文档
        # 分数也是 0，按分数过滤会把正确结果一起丢掉。
        doc_tokens = tokenized[i] if i < len(tokenized) else _tokenize(docs[i])
        if query_tokens and not (query_tokens & set(doc_tokens)):
            continue
        payload = payloads[i] if i < len(payloads) else {"source": "unknown", "text": docs[i]}
        hits.append({
            # 必须回传真实 point id：融合阶段要靠它和向量结果对齐，
            # 用「数组下标字符串」永远对不上，关键词那一路等于白算。
            "id": ids[i] if i < len(ids) else str(i),
            "score": float(scores[i]),
            "text": docs[i],
            "payload": payload,
        })
    return hits


# ============ RRF 融合 ============
def rrf_fusion(dense_hits, sparse_hits, k=RRF_K):
    """倒数排名融合：每个通道按名次贡献 1/(k + rank + 1)，同一文档累加。

    旧实现只对 dense 列表遍历两次、用 sparse 的分数去乘 dense 的 id，
    而两边 id 空间完全不同（Qdrant point id vs 数组下标），于是：
    关键词独有的文档被整条丢弃、两路都命中的文档分数被重复累加。
    表现是"混合检索"其实只有向量检索，且排序被污染——都不报错。
    """
    scores = {}
    merged = {}

    for rank, hit in enumerate(dense_hits or []):
        hit_id = getattr(hit, "id", None) if not isinstance(hit, dict) else hit.get("id")
        if hit_id is None:
            continue
        key = str(hit_id)
        scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank + 1)
        merged.setdefault(key, hit)

    for rank, hit in enumerate(sparse_hits or []):
        hit_id = hit.get("id") if isinstance(hit, dict) else getattr(hit, "id", None)
        if hit_id is None:
            continue
        key = str(hit_id)
        scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank + 1)
        merged.setdefault(key, hit)

    sorted_keys = sorted(scores, key=lambda key: scores[key], reverse=True)
    return [merged[key] for key in sorted_keys]


# ============ 混合检索 ============
def hybrid_search(query, top_k=TOP_K, alpha=RRF_ALPHA):
    dense = semantic_search(query, top_k=top_k)
    sparse = bm25_search(query, top_k=BM25_TOP_K)
    return rrf_fusion(dense, sparse, k=RRF_K)


# ============ 构建来源列表 ============
# 检索结果归一逻辑在 hit_normalizer，独立成模块以便脱离 Qdrant/torch 测试
__all__ = ["normalize_hits", "build_sources"]
from hit_normalizer import normalize_hits  # noqa: E402


def build_sources(results, include_full_text=False, max_chunks_per_doc: int = 1):
    """将检索结果转换为 SearchResponse.SourceDocument 格式（dict list）

    入口先走 `normalize_hits` 归一再取字段，不自己靠 `hasattr` 猜类型。
    旧实现按 `hasattr(rec, "payload")` 分支：碰到 `{id, score, payload,
    vector_score}` 这种已归一化的 dict 时，会把整个外层 dict 当成 payload，
    于是 `payload.get("source")` 拿不到东西 → 标题统一变“未知”、正文变空串。
    这种退化不报错、接口仍然 200，但检索结果对用户等于白给。
    """
    doc_map = {}
    for item in normalize_hits(results):
        payload = item["payload"]
        # vector_score 有值就优先用于展示“向量相似度”；BM25 命中时它为 0
        score = item["vector_score"] or item["score"]

        source = payload.get("source") or payload.get("doc_title") or "未知"
        if source not in doc_map:
            doc_map[source] = {
                "doc_title": source,
                "chunks": [],
                "vector_score": score,
                "chunk_id": payload.get("chunk_id", 0),
            }
        chunk_text = str(payload.get("text", ""))[:300]
        if len(doc_map[source]["chunks"]) < max_chunks_per_doc:
            doc_map[source]["chunks"].append(chunk_text)

    sources = []
    for doc_id, info in doc_map.items():
        combined = " ".join(info["chunks"])
        sources.append({
            "id": doc_id,
            "doc_title": info["doc_title"],
            "chunk_id": info["chunk_id"],
            "total_chunks": 1,
            "page_num": None,
            "doc_path": None,
            "vector_score": info["vector_score"],
            "rrf_score": None,
            "text": combined[:500],
            "text_full": None,
            "download_url": None,
        })
    return sources

# ============ 上下文组装 ============
def build_context(query, top_k=TOP_K, mode="hybrid", use_llm=True):
    if mode == "semantic":
        results = semantic_search(query, top_k)
    elif mode == "bm25":
        sparse = bm25_search(query, top_k)
        results = [_make_hit(s) for s in sparse]
    else:
        results = hybrid_search(query, top_k)

    sources = build_sources(results, max_chunks_per_doc=1)

    context_parts = []
    for s in sources:
        context_parts.append(f"[来源：{s['doc_title']}]\n{s['text']}")
    context = "\n\n".join(context_parts)

    return {
        "context": context,
        "sources": sources,
        "mode": mode,
        "result_count": len(results),
    }


# ============ RAG 生成 ============
def rag_generate(query, use_llm=True, mode="hybrid", top_k=TOP_K):
    info = build_context(query, top_k=top_k, mode=mode, use_llm=use_llm)
    if not use_llm:
        return info

    context = info["context"]
    prompt = f"""基于以下上下文回答问题。如果上下文不足，直接回答"知识库中未找到相关信息"。

上下文：
{context}

问题：{query}

回答："""
    return _ollama_call(prompt, query, info["sources"])


def _ollama_call(prompt: str, query: str, sources: list):
    """调用 Ollama 生成回答"""
    import json, urllib.request, urllib.error

    payload = {
        "model": LLM_MODEL,
        "prompt": prompt,
        "options": {"temperature": 0.3},
        "stream": False,
    }
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(  # noqa: S310 — 目标地址来自配置项，不是外部输入
        f"{OLLAMA_HOST}/api/generate",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=600) as resp:  # noqa: S310
            result = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError) as e:
        return {
            "answer": f"LLM 服务暂时不可用：{e}",
            "sources": sources,
            "error": str(e),
        }

    answer = result.get("response", "")
    if not answer and result.get("thinking"):
        answer = result["thinking"]

    return {"answer": answer, "sources": sources}


def _make_hit(sparse_result: dict):
    """将 BM25 结果模拟为 Hit 对象"""
    class FakeHit:
        def __init__(self, id_val, score, payload):
            self.id = id_val
            self.score = score
            self.payload = payload
    payload = sparse_result.get("payload") or {
        "source": "unknown",
        "text": sparse_result.get("text", ""),
    }
    return FakeHit(
        id_val=sparse_result["id"],
        score=sparse_result["score"],
        payload=payload,
    )


# ============ 启动时不再预建全量索引 ============
# 旧实现在导入时构建全量 BM25，等价于把整个语料泄露给任何调用方。
# 现改为按主体可见范围懒加载（_init_bm25），不做任何全量预热。
