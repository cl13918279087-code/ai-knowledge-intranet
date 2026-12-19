"""
routers/search.py — 语义检索 / 问答 / 原文溯源
直接 import services，避免循环依赖
"""
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from datetime import datetime
import json, asyncio

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

from answer_policy import NO_SOURCE_ANSWER, NO_SOURCE_FLAG
from config import LLM_MODEL

# 直接从 services 层 import，避免 schemas.__getattr__ → api_server 的循环
from hit_normalizer import normalize_hits
from services.retrieval import (
    semantic_search, bm25_search, hybrid_search, build_sources,
)
from schemas import (
    SearchRequest, SearchResponse, QARequest,
    TraceRequest, SourceTraceResponse, SourceTrace,
    get_qdrant_client, sanitize_prompt_input, ollama_generate, ollama_generate_stream,
)
from config import COLLECTION_NAME

router = APIRouter(prefix="", tags=["检索"])


def _build_qa_prompt(query: str, sources: list) -> str:
    """构建 QA prompt"""
    context_parts = []
    for item in sources:
        doc_title = item.get("doc_title", "未知文档")
        text = item.get("text", "")[:400]
        chunk_id = item.get("chunk_id", 0)
        context_parts.append(f"【{doc_title} (Chunk #{chunk_id})】\n{text}")

    if context_parts:
        context_text = "\n\n---\n\n".join(context_parts)
        return (
            f"你是一个专业的知识库问答助手。请根据以下参考材料回答用户问题。\n\n"
            f"【参考材料】\n{context_text}\n\n"
            f"【用户问题】\n{query}\n\n"
            f"要求：1.结合参考材料回答 2.用中文 3.引用来源[来源：文档标题]"
        )
    else:
        return (
            f"你是一个专业的AI助手。请回答用户问题。\n\n"
            f"【用户问题】\n{query}\n\n"
            f"要求：用中文回答，回答简洁"
        )


@router.post("/api/search")
async def search_docs(request: SearchRequest):
    """语义检索接口"""
    try:
        request.query = sanitize_prompt_input(request.query)

        # use_rag 时 always 走 hybrid 检索（RAG 语义+全文）
        if request.use_rag:
            results = await asyncio.to_thread(hybrid_search, request.query, request.top_k, request.alpha)
            metadata = {"mode": "hybrid+rag", "alpha": request.alpha}
        elif request.mode == "semantic":
            hits = await asyncio.to_thread(semantic_search, request.query, request.top_k)
            results = [
                {"id": h.id, "score": h.score, "payload": h.payload, "vector_score": h.score}
                for h in hits
            ]
            metadata = {"mode": "semantic", "alpha": None}
        elif request.mode == "bm25":
            bm25_results = await asyncio.to_thread(bm25_search, request.query, request.top_k)
            results = []
            for r in bm25_results:
                client = get_qdrant_client()
                point = client.retrieve(collection_name=COLLECTION_NAME, ids=[r["id"]])[0]
                results.append({"id": r["id"], "score": r["score"], "payload": point.payload, "vector_score": 0.0})
            metadata = {"mode": "bm25", "alpha": None}
        else:
            results = await asyncio.to_thread(hybrid_search, request.query, request.top_k, request.alpha)
            metadata = {"mode": "hybrid", "alpha": request.alpha}

        sources_data = build_sources(results)
        metadata["total_results"] = len(results)

        return SearchResponse(
            answer=None, sources=sources_data, query=request.query,
            mode=request.mode or "hybrid", metadata=metadata,
            timestamp=datetime.now().isoformat()
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"检索失败: {str(e)}")  # noqa: B904


@router.post("/api/qa")
async def question_answer(request: QARequest):
    """问答接口（同步）"""
    try:
        request.query = sanitize_prompt_input(request.query)
        hits = await asyncio.to_thread(hybrid_search, request.query, request.top_k)
        sources_data = build_sources(hits)
        # 无来源就走固定答复：问答接口同样不能无据生成（ADR-009）。
        # 放在这里而不是靠 prompt 里写"没有依据请说不知道"——那只是请求模型配合。
        if not sources_data:
            return SearchResponse(
                answer=NO_SOURCE_ANSWER,
                sources=[],
                query=request.query,
                mode="no_source",
                metadata={"mode": "no_source", "answer_status": NO_SOURCE_FLAG},
                timestamp=datetime.now().isoformat()
            )
        prompt = _build_qa_prompt(request.query, sources_data)
        result = await asyncio.to_thread(
            ollama_generate, model=LLM_MODEL, prompt=prompt,
            options={"temperature": 0.3, "num_predict": 500}
        )
        return SearchResponse(
            answer=result.get("response"),
            sources=sources_data,
            query=request.query,
            mode="hybrid+rag",
            metadata={"mode": "hybrid+rag", "alpha": 0.7},
            timestamp=datetime.now().isoformat()
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"问答处理失败: {str(e)}")  # noqa: B904


@router.post("/api/qa/stream")
async def qa_stream(request: QARequest):
    """问答流式接口（SSE）"""
    request.query = sanitize_prompt_input(request.query)

    async def event_generator():
        try:
            # 检索
            try:
                results = await asyncio.to_thread(hybrid_search, request.query, request.top_k)
            except Exception as e:
                yield f"event: error\ndata: 检索失败: {str(e)}\n\n"
                return

            # 发 sources
            sources_data = build_sources(results)
            try:
                sources_json = json.dumps(sources_data, ensure_ascii=False)
                yield f"event: sources\ndata: {sources_json}\n\n"
            except Exception:  # noqa: S110
                pass

            # 无来源：发出固定答复后结束，不启动生成（ADR-009）。
            if not sources_data:
                yield f"event: token\ndata: {NO_SOURCE_ANSWER}\n\n"
                yield (
                    "event: done\ndata: "
                    + json.dumps(
                        {"sources_count": 0, "answer_status": NO_SOURCE_FLAG},
                        ensure_ascii=False,
                    )
                    + "\n\n"
                )
                return

            # 构建 prompt + LLM 生成
            prompt = _build_qa_prompt(request.query, sources_data)
            import sys, time as _time
            print(f"[qa_stream] prompt len={len(prompt)}, 开始生成...", flush=True)
            _t0 = _time.time()
            full_answer = ""
            try:
                # 改用 ollama_generate_stream，直接流式 yield，不等全部完成
                stream_gen = ollama_generate_stream(
                    model=LLM_MODEL, prompt=prompt,
                    options={"temperature": 0.3, "num_predict": 300}
                )
                accumulated = ""
                async for chunk in stream_gen:
                    tok = chunk.get("response", "")
                    if tok:
                        accumulated += tok
                        print(f"[qa_stream] token at {_time.time()-_t0:.2f}s: {repr(tok[:20])}", flush=True)
                        yield f"event: token\ndata: {tok}\n\n"
                    if chunk.get("done"):
                        full_answer = accumulated
                        break
                print(f"[qa_stream] 生成完成，耗时 {_time.time()-_t0:.1f}s，answer_len={len(full_answer)}", flush=True)
            except Exception as e:
                import traceback
                traceback.print_exc(file=sys.stderr)
                yield f"event: error\ndata: 生成失败: {str(e)}\n\n"
                return

            metadata = {"sources_count": len(sources_data), "answer_length": len(full_answer) if full_answer else 0,
                        "answer_status": "answered"}
            yield f"event: done\ndata: {json.dumps(metadata, ensure_ascii=False)}\n\n"

        except Exception as e:
            import traceback
            traceback.print_exc()
            yield f"event: error\ndata: {str(e)}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@router.post("/api/trace", response_model=SourceTraceResponse)
async def trace_source(request: TraceRequest):
    """原文溯源接口"""
    try:
        request.query = sanitize_prompt_input(request.query)

        if request.mode == "semantic":
            hits = await asyncio.to_thread(semantic_search, request.query, request.top_k)
            results = [
                {"id": h.id, "score": h.score, "payload": h.payload, "vector_score": h.score}
                for h in hits
            ]
        elif request.mode == "bm25":
            bm25_results = await asyncio.to_thread(bm25_search, request.query, request.top_k)
            results = []
            for r in bm25_results:
                client = get_qdrant_client()
                point = client.retrieve(collection_name=COLLECTION_NAME, ids=[r["id"]])[0]
                results.append({"id": r["id"], "score": r["score"], "payload": point.payload, "vector_score": 0.0})
        else:
            results = await asyncio.to_thread(hybrid_search, request.query, request.top_k)

        traces = []
        for item in normalize_hits(results):
            payload = item["payload"]
            full_text = str(payload.get("text", ""))
            keywords = request.query.split()[:3]
            excerpt = full_text[:500]
            for kw in keywords:
                if len(kw) >= 2 and kw.lower() in full_text.lower():
                    idx = full_text.lower().index(kw.lower())
                    excerpt = full_text[max(0, idx-50):idx+150]
                    break
            traces.append(SourceTrace(
                id=str(item["id"]),
                doc_title=str(payload.get("source") or payload.get("doc_title") or "未知文档"),
                chunk_id=int(payload.get("chunk_id") or 0),
                page_num=payload.get("page_num"),
                doc_path=payload.get("doc_path"),
                position=payload.get("position") or {},
                text_excerpt=excerpt,
                score=float(item["vector_score"] or item["score"]),
            ))

        return SourceTraceResponse(
            query=request.query,
            traces=traces,
            total_traces=len(traces),
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"溯源失败: {str(e)}")  # noqa: B904
