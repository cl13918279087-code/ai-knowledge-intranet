#!/usr/bin/env python3
"""
AI知识库 - RAG检索流程 v0.4.0
功能：混合检索（向量+BM25） + RRF融合 + Ollama LLM生成 + 原文溯源

⚠️ 本模块已迁移至 services/retrieval.py
本文件保留用于兼容旧调用，逐步废弃
"""
import os
import sys
from pathlib import Path

# ✅ 统一从 config 导入（不再重复定义）
from config import QDRANT_URL, COLLECTION_NAME, EMBEDDING_MODEL, LLM_MODEL, TOP_K, RRF_K, BM25_TOP_K

from qdrant_client import QdrantClient
from qdrant_client.http import models
import numpy as np
from rank_bm25 import BM25Okapi
import re
import ollama

# ============ 文本过滤器 ============
def filter_noisy_lines(text: str) -> str:
    """过滤 PDF 表格残片等噪音行，保留连贯段落
    
    规则：
    - 去掉纯数字或数字占比过高的行（通常是表格列）
    - 去掉极短的单独行（如 "StableDiffusion"）
    - 压缩多余空行
    """
    import re
    
    # 移除控制字符
    text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', text)
    
    lines = text.split('\n')
    filtered = []
    for line in lines:
        stripped = line.strip()
        # 跳过空行（保留最多一个）
        if not stripped:
            continue
        # 跳过纯数字行
        if re.match(r'^[\d\s,.\-+eE]+$', stripped):
            continue
        # 跳过"单词 + 数字"的短行（如 "StableDiffusion 299"）
        # 条件：行短 + 含数字 + 不含中文
        if len(stripped) < 40 and re.search(r'\d', stripped) and not re.search(r'[\u4e00-\u9fff]', stripped):
            # 但允许含有多于2个字母的词（如 "gemma4:9b" 这种允许）
            alpha_count = len(re.findall(r'[a-zA-Z]', stripped))
            if alpha_count <= 2:
                continue
        filtered.append(stripped)
    
    # 压缩连续空行为最多两个换行
    result = '\n'.join(filtered)
    result = re.sub(r'\n{3,}', '\n\n', result)
    return result.strip()

# ============ 缓存（按可见范围分片，禁止全量共享）============
_bm25_caches = {}
_bm25_corpus = None


def _acl_key():
    try:
        from acl import current_or_given

        p = current_or_given()
        return f"{p.role}:{p.clearance}" if p else "deny"
    except Exception:
        return "deny"

def _tokenize(text):
    """中文分词（简单实现）"""
    # 使用jieba分词，如果不可用则用简单字符分割
    try:
        import jieba
        return list(jieba.cut(text))
    except ImportError:
        # 简单按字符和数字分割
        return re.findall(r'[\w]+', text)

def _init_bm25():
    """初始化BM25索引（仅加载当前主体有权访问的文档）"""
    global _bm25_corpus

    key = _acl_key()
    if _bm25_caches.get(key) is not None:
        return _bm25_caches[key]

    from acl import search_allowed, to_qdrant_filter

    if not search_allowed():
        return None
    scroll_filter = to_qdrant_filter()
    if scroll_filter is None:
        raise RuntimeError("权限过滤器不可用（qdrant_client 未安装），已拒绝 BM25 检索")

    print(f"[BM25] 正在加载文档构建索引（范围 {key}）...")
    client = QdrantClient(url=QDRANT_URL)

    all_texts = []
    all_ids = []

    # 使用 scroll API 获取可见范围内的文档
    points, next_page_offset = client.scroll(
        collection_name=COLLECTION_NAME,
        limit=1000,
        scroll_filter=scroll_filter,
        with_payload=True,
        with_vectors=False
    )

    while points:
        for point in points:
            payload = point.payload or {}
            text = payload.get("text", "")
            if text:
                all_texts.append(text)
                all_ids.append(point.id)

        # 继续滚动获取更多
        if not next_page_offset:
            break
        points, next_page_offset = client.scroll(
            collection_name=COLLECTION_NAME,
            limit=1000,
            offset=next_page_offset,
            scroll_filter=scroll_filter,
            with_payload=True,
            with_vectors=False
        )

    if not all_texts:
        print("[BM25] 警告：当前可见范围内未找到任何文档")
        _bm25_caches[key] = None
        _bm25_corpus = []
        return None

    # 构建BM25索引
    tokenized_corpus = [_tokenize(text) for text in all_texts]
    bm25 = BM25Okapi(tokenized_corpus)

    _bm25_caches[key] = bm25
    _bm25_corpus = list(zip(all_ids, all_texts))

    print(f"[BM25] 索引构建完成（{key}），共 {len(all_texts)} 篇文档")
    return _bm25_caches[key]

# ============ 向量检索 ============
def semantic_search(query, top_k=TOP_K, collection_name=COLLECTION_NAME):
    """使用向量检索Top-K结果"""
    from sentence_transformers import SentenceTransformer
    
    client = QdrantClient(url=QDRANT_URL)
    model = SentenceTransformer(EMBEDDING_MODEL)
    
    # 编码查询
    query_vector = model.encode(query).tolist()
    
    # 向量检索
    from acl import search_allowed, to_qdrant_filter

    if not search_allowed():
        return []
    query_filter = to_qdrant_filter()
    if query_filter is None:
        raise RuntimeError("权限过滤器不可用（qdrant_client 未安装），已拒绝本次检索")

    results = client.query_points(
        collection_name=collection_name,
        query=query_vector,
        query_filter=query_filter,
        limit=top_k,
    ).points
    
    return results

# ============ BM25关键词检索 ============
def bm25_search(query, top_k=BM25_TOP_K):
    """使用BM25进行关键词检索"""
    bm25 = _init_bm25()
    if bm25 is None:
        return []
    
    tokenized_query = _tokenize(query)
    scores = bm25.get_scores(tokenized_query)
    
    # 获取Top-K
    top_indices = np.argsort(scores)[::-1][:top_k]
    
    hits = []
    for idx in top_indices:
        if scores[idx] > 0:
            doc_id, text = _bm25_corpus[idx]
            hits.append({
                "id": doc_id,
                "score": float(scores[idx]),
                "text": text
            })
    
    return hits

# ============ RRF融合 ============
def rrf_fusion(dense_hits, sparse_hits, k=RRF_K):
    """倒数排名融合 (Reciprocal Rank Fusion)
    dense_hits: 向量检索结果 [SearchResult(id, score, payload), ...]
    sparse_hits: BM25检索结果 [{"id", "score", "text"}, ...]
    """
    scores = {}
    
    # 处理向量检索结果
    for rank, hit in enumerate(dense_hits):
        doc_id = hit.id
        score = 1.0 / (k + rank + 1)
        scores[doc_id] = scores.get(doc_id, 0) + score
    
    # 处理BM25检索结果
    for rank, hit in enumerate(sparse_hits):
        doc_id = hit["id"]
        score = 1.0 / (k + rank + 1)
        scores[doc_id] = scores.get(doc_id, 0) + score
    
    # 排序
    sorted_ids = sorted(scores.keys(), key=lambda x: scores[x], reverse=True)
    return [(doc_id, scores[doc_id]) for doc_id in sorted_ids]

# ============ 混合检索 ============
def hybrid_search(query, top_k=TOP_K, alpha=0.7):
    """混合检索：结合向量检索和BM25
    alpha: 向量检索权重 (1-alpha)为BM25权重
    """
    # 并行执行两种检索
    dense_results = semantic_search(query, top_k * 2)
    sparse_results = bm25_search(query, BM25_TOP_K)
    
    # RRF融合
    fused = rrf_fusion(dense_results, sparse_results)
    
    # 获取完整文档信息
    client = QdrantClient(url=QDRANT_URL)
    final_results = []
    
    for doc_id, rrf_score in fused[:top_k]:
        # 从向量检索结果中获取payload
        hit = next((h for h in dense_results if h.id == doc_id), None)
        if hit:
            final_results.append({
                "id": doc_id,
                "rrf_score": rrf_score,
                "vector_score": hit.score,
                "payload": hit.payload
            })
        else:
            # 从BM25结果获取
            sparse_hit = next((h for h in sparse_results if h["id"] == doc_id), None)
            if sparse_hit:
                # 需要从Qdrant获取payload
                point = client.retrieve(
                    collection_name=COLLECTION_NAME,
                    ids=[doc_id]
                )[0]
                final_results.append({
                    "id": doc_id,
                    "rrf_score": rrf_score,
                    "vector_score": 0.0,
                    "payload": point.payload
                })
    
    return final_results

# ============ 上下文组装（带原文溯源） ============
def build_context(query, top_k=TOP_K, mode="hybrid"):
    """构建RAG上下文：检索 + 组装
    mode: "semantic" | "bm25" | "hybrid"
    返回：(context_text, sources_list, metadata)
    """
    if mode == "semantic":
        hits = semantic_search(query, top_k)
        results = [{"id": h.id, "score": h.score, "payload": h.payload} for h in hits]
    elif mode == "bm25":
        bm25_results = bm25_search(query, top_k)
        client = QdrantClient(url=QDRANT_URL)
        results = []
        for r in bm25_results:
            point = client.retrieve(collection_name=COLLECTION_NAME, ids=[r["id"]])[0]
            results.append({
                "id": r["id"],
                "score": r["score"],
                "payload": point.payload
            })
    else:  # hybrid
        results = hybrid_search(query, top_k)
    
    contexts = []
    sources = []
    seen_doc_titles = set()  # 按文档名去重
    
    for item in results:
        payload = item.get("payload") or {}
        raw_text = payload.get("text", "")[:500]
        text = filter_noisy_lines(raw_text)
        doc_title = payload.get("source", "未知文档")
        chunk_id = payload.get("chunk_id", 0)
        total_chunks = payload.get("total_chunks", 1)
        doc_path = payload.get("doc_path", "")
        page_num = payload.get("page_num", None)
        
        # 同一文档只保留首个chunk（避免重复来源）
        if doc_title in seen_doc_titles:
            continue
        seen_doc_titles.add(doc_title)
        
        # 溯源信息
        source_info = f"[文档] {doc_title}"
        if page_num:
            source_info += f" (第{page_num}页)"
        source_info += f" (Chunk #{chunk_id}/{total_chunks})"
        if doc_path:
            source_info += f"\n📁 {doc_path}"
        source_info += f"\n📊 相关度: {item.get('rrf_score', item.get('score', 0)):.4f}"
        
        contexts.append(f"{source_info}\n{text}")
        
        sources.append({
            "doc_title": doc_title,
            "chunk_id": chunk_id,
            "total_chunks": total_chunks,
            "page_num": page_num,
            "doc_path": doc_path,
            "vector_score": item.get("vector_score", item.get("score", 0)),
            "rrf_score": item.get("rrf_score", 0),
            "text": text,
            "id": item["id"]
        })
    
    metadata = {
        "mode": mode,
        "total_results": len(results),
        "query": query
    }
    
    return "\n---\n".join(contexts), sources, metadata

# ============ RAG生成 ============
def rag_generate(query, use_llm=True, mode="hybrid", top_k=TOP_K):
    """完整RAG流程：检索 + 生成
    mode: "semantic" | "bm25" | "hybrid"
    """
    context, sources, metadata = build_context(query, top_k, mode)
    
    if not use_llm:
        return {
            "answer": None,
            "context": context,
            "sources": sources,
            "metadata": metadata,
            "query": query
        }
    
    # 组装Prompt
    prompt = f"""基于以下上下文信息，用中文回答用户问题。如果上下文中没有相关信息，请说明"上下文信息不足，无法回答"。

【上下文】
{context}

【问题】
{query}

【回答要求】
1. 基于上下文中的信息进行回答
2. 如果涉及具体文档，请注明来源（文档名、Chunk编号）
3. 回答要准确、简洁、有条理
4. 如果多个文档都包含相关信息，请综合整理
"""
    
    # 调用Ollama
    response = ollama.generate(
        model=LLM_MODEL,
        prompt=prompt,
        options={
            "temperature": 0.3,
            "num_predict": 512,
        }
    )
    
    return {
        "answer": response['response'],
        "context": context,
        "sources": sources,
        "metadata": metadata,
        "query": query
    }

# ============ CLI测试 ============
if __name__ == "__main__":
    print("=" * 60)
    print("RAG检索流程 v0.2 - 交互测试")
    print("模式: 支持 semantic | bm25 | hybrid")
    print("=" * 60)
    
    while True:
        query = input("\n请输入查询（输入q退出）: ").strip()
        if query.lower() == 'q':
            break
        if not query:
            continue
        
        mode = input("检索模式 (1=semantic, 2=bm25, 3=hybrid, 默认hybrid): ").strip()
        mode_map = {"1": "semantic", "2": "bm25", "3": "hybrid"}
        mode = mode_map.get(mode, "hybrid")
        
        print(f"\n正在检索... (mode={mode})")
        result = rag_generate(query, mode=mode)
        
        if result["answer"]:
            print(f"\n【回答】\n{result['answer']}")
        
        print(f"\n【来源文档】（共{len(result['sources'])}条）")
        for i, src in enumerate(result["sources"], 1):
            rrf = src.get("rrf_score", 0) or src.get("score", 0)
            print(f"  {i}. {src['doc_title']} (Chunk #{src['chunk_id']}, 相似度:{src['vector_score']:.4f}, RRF:{rrf:.4f})")
            if src.get("page_num"):
                print(f"     页码: {src['page_num']}")
