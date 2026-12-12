"""
services/retrieval.py — 检索与 RAG 生成服务
所有检索相关逻辑的单一入口
"""
import re
import sys
import threading
import time as time_module
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# 确保能导入 config
sys.path.insert(0, str(Path(__file__).parent.parent))
from config import (
    QDRANT_URL, COLLECTION_NAME, LLM_MODEL,
    TOP_K, BM25_TOP_K, RRF_K, RRF_ALPHA,
)

from qdrant_client import QdrantClient
from qdrant_client.http import models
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
    result = '\n'.join(filtered)
    return re.sub(r'\n{3,}', '\n\n', result)


# ============ BM25 分词 ============
def _tokenize(text: str):
    """中文 jieba 分词"""
    return [w for w in _jieba_mod.cut(text) if w.strip() and len(w) > 1]


_bm25_cache = {
    "index": None, "docs": [], "tokenized": [],
    "init_done": threading.Event(), "init_lock": threading.Lock(),
}
_bm25_init_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="bm25-init")


def _init_bm25_async():
    """后台线程：初始化 BM25 索引（从 Qdrant 全量数据，不阻塞主线程）"""
    def _do_init():
        t0 = time_module.time()
        print(f"[BM25] 后台初始化开始（{time_module.strftime('%H:%M:%S')}）...", flush=True)
        client = QdrantClient(url=QDRANT_URL)
        all_texts = []
        batch_size = 1000
        offset = None
        while True:
            results, offset = client.scroll(
                COLLECTION_NAME, limit=batch_size, offset=offset,
                with_payload=True, with_vectors=False
            )
            for rec in results:
                payload = rec.payload or {}
                text = payload.get("text", "")
                if text:
                    all_texts.append(text)
            if offset is None or not results:
                break
        print(f"[BM25] Qdrant 读取 {len(all_texts)} 篇文档，分词中...", flush=True)
        tokenized = [_tokenize(t) for t in all_texts]
        print(f"[BM25] 分词完成，构造索引...", flush=True)
        if tokenized:
            _bm25_cache["index"] = BM25Okapi(tokenized)
            _bm25_cache["docs"] = all_texts
            _bm25_cache["tokenized"] = tokenized
        print(f"[BM25] 后台初始化完成（{time_module.time()-t0:.1f}s）", flush=True)
        _bm25_cache["init_done"].set()

    _bm25_init_executor.submit(_do_init)


def _init_bm25():
    """返回 BM25 缓存（确保初始化完成，首次触发后台初始化）"""
    if _bm25_cache["index"] is None and not _bm25_cache["init_done"].is_set():
        # 尝试加锁（防止并发触发）
        acquired = _bm25_cache["init_lock"].acquire(blocking=False)
        if acquired:
            if _bm25_cache["index"] is None and not _bm25_cache["init_done"].is_set():
                # 同步初始化（极少发生，仅在后台线程未启动时）
                t0 = time_module.time()
                print(f"[BM25] 同步初始化（{time_module.strftime('%H:%M:%S')}）...", flush=True)
                client = QdrantClient(url=QDRANT_URL)
                all_texts = []
                batch_size = 1000
                offset = None
                while True:
                    results, offset = client.scroll(
                        COLLECTION_NAME, limit=batch_size, offset=offset,
                        with_payload=True, with_vectors=False
                    )
                    for rec in results:
                        payload = rec.payload or {}
                        text = payload.get("text", "")
                        if text:
                            all_texts.append(text)
                    if offset is None or not results:
                        break
                tokenized = [_tokenize(t) for t in all_texts]
                if tokenized:
                    _bm25_cache["index"] = BM25Okapi(tokenized)
                    _bm25_cache["docs"] = all_texts
                    _bm25_cache["tokenized"] = tokenized
                print(f"[BM25] 同步初始化完成（{time_module.time()-t0:.1f}s）", flush=True)
                _bm25_cache["init_done"].set()
                _bm25_cache["init_lock"].release()
                return _bm25_cache
            _bm25_cache["init_lock"].release()

    # 等待后台初始化完成（超时120s）
    if not _bm25_cache["init_done"].is_set():
        _bm25_cache["init_done"].wait(timeout=120)
    return _bm25_cache


# ============ 向量检索 ============
def semantic_search(query, top_k=TOP_K, collection_name=COLLECTION_NAME):
    model = get_embedding_model()
    client = get_qdrant_client()
    query_vec = model.encode(query).tolist()

    qr = client.query_points(
        collection_name=collection_name,
        query=query_vec,
        limit=top_k,
        with_payload=True,
        with_vectors=False,
    )
    return list(qr.points) if hasattr(qr, 'points') else list(qr)


# ============ BM25 检索 ============
def bm25_search(query, top_k=BM25_TOP_K):
    cache = _init_bm25()
    bm25 = cache["index"]
    if bm25 is None:
        return []
    docs = cache["docs"]
    tokens = _tokenize(query)
    scores = bm25.get_scores(tokens)
    top_indices = np.argsort(scores)[::-1][:top_k]
    return [
        {"id": str(i), "score": float(scores[i]), "text": docs[i]}
        for i in top_indices if i < len(docs)
    ]


# ============ RRF 融合 ============
def rrf_fusion(dense_hits, sparse_hits, k=RRF_K):
    """倒数排名融合"""
    scores = {}
    for i, hit in enumerate(dense_hits):
        doc_id = hit.id
        scores[doc_id] = scores.get(doc_id, 0) + 1 / (k + i + 1)

    sparse_dict = {str(s["id"]): s["score"] for s in sparse_hits}
    for i, hit in enumerate(dense_hits):
        doc_id = hit.id
        sparse_score = sparse_dict.get(doc_id, 0)
        scores[doc_id] = scores.get(doc_id, 0) + sparse_score * 0.1 + 1 / (k + i + 1)

    sorted_ids = sorted(scores, key=scores.get, reverse=True)
    doc_map = {h.id: h for h in dense_hits}
    doc_map.update({str(s["id"]): s for s in sparse_hits})
    return [doc_map[sid] for sid in sorted_ids if sid in doc_map]


# ============ 混合检索 ============
def hybrid_search(query, top_k=TOP_K, alpha=RRF_ALPHA):
    dense = semantic_search(query, top_k=top_k)
    sparse = bm25_search(query, top_k=BM25_TOP_K)
    return rrf_fusion(dense, sparse, k=RRF_K)


# ============ 构建来源列表 ============
def build_sources(results, include_full_text=False, max_chunks_per_doc: int = 1):
    """将检索结果转换为 SearchResponse.SourceDocument 格式（dict list）
    
    兼容两类输入：
    - ScoredPoint 对象（hybrid/semantic_search 返回）
    - dict（search_docs 中 semantic 路径转换过）
    """
    doc_map = {}
    for rec in results:
        if hasattr(rec, "payload"):
            payload = rec.payload or {}
            score = rec.score
        else:
            payload = rec or {}
            score = payload.get("score", 0.0)

        source = payload.get("source", "未知")
        if source not in doc_map:
            doc_map[source] = {
                "doc_title": source,
                "chunks": [],
                "vector_score": score,
                "chunk_id": payload.get("chunk_id", 0),
            }
        chunk_text = payload.get("text", "")[:300]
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
    req = urllib.request.Request(
        "http://127.0.0.1:11434/api/generate",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=600) as resp:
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
    return FakeHit(
        id_val=sparse_result["id"],
        score=sparse_result["score"],
        payload={"source": "unknown", "text": sparse_result["text"]},
    )


# ============ 启动时触发 BM25 后台初始化 ============
_init_bm25_async()
