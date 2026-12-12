"""
routers/synthesize.py — 多文档合成（SSE流式）
POST /api/synthesize  ·  POST /api/synthesize/stream
"""
from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse
import json, time as _time, re

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

from config import LLM_MODEL
from schemas import (
    SynthesizeRequest, SynthesizeResponse, SynthesizeSource,
    get_qdrant_client, ollama_generate, ollama_generate_stream,
)
from hit_normalizer import normalize_hits
from services.retrieval import (
    semantic_search, bm25_search, hybrid_search, filter_noisy_lines,
)

router = APIRouter(prefix="", tags=["合成"])


def _build_synth_context(query: str, top_k: int | None, mode: str | None):
    # 两个参数在请求模型里是可选的，取默认值与下游语义保持一致
    top_k = top_k or 5
    mode = mode or "hybrid"
    """构建合成上下文"""
    client = get_qdrant_client()
    if mode == "semantic":
        hits = semantic_search(query, top_k)
        results = [
            {"id": h.id, "score": h.score, "payload": h.payload,
             "vector_score": h.score} for h in hits
        ]
    elif mode == "bm25":
        from config import COLLECTION_NAME
        bm25_results = bm25_search(query, top_k)
        results = []
        for r in bm25_results:
            point = client.retrieve(collection_name=COLLECTION_NAME, ids=[r["id"]])[0]
            results.append({"id": r["id"], "score": r["score"], "payload": point.payload, "vector_score": 0.0})
    else:
        results = hybrid_search(query, top_k)

    if not results:
        return None

    context_parts, sources, seen_titles = [], [], set()
    for item in normalize_hits(results)[:top_k]:
        payload = item["payload"]
        doc_title = payload.get("source") or payload.get("doc_title") or "未知文档"
        if doc_title in seen_titles:
            continue
        seen_titles.add(doc_title)
        text = re.sub(r'\n{3,}', '\n\n', str(payload.get("text", ""))[:500])
        text = filter_noisy_lines(text)
        chunk_id = payload.get("chunk_id", 0)
        context_parts.append(f"【{doc_title} (Chunk #{chunk_id})】\n{text}")
        sources.append((
            doc_title, chunk_id,
            item["score"],
            text[:200]
        ))

    return "\n\n---\n\n".join(context_parts), sources


@router.post("/api/synthesize")
def synthesize_documents(request: SynthesizeRequest):
    """多文档合成接口（流式）"""
    try:
        docs = _build_synth_context(request.query, request.top_k, request.mode)
        if not docs:
            return JSONResponse(status_code=404, content={"detail": "未找到相关文档"})

        context_text, sources = docs

        if request.output_format == "json":
            prompt = f"""你是一个专业的知识综合分析师。根据以下参考资料，以JSON格式输出结构化报告。

【参考资料】
{context_text}

【输出要求】
1. 仅输出有效JSON，不要任何其他内容
2. JSON包含字段：title（报告标题，20字以内）、sections（章节数组，每个包含heading和content）、conclusion（结论，100字以内）
3. 基于参考资料综合整理，不要编造
4. 用中文回答"""
        elif request.output_format == "text":
            prompt = f"""你是一个专业的知识综合分析师。根据以下参考资料，以纯文本格式输出综合报告。

【参考资料】
{context_text}

【输出要求】
1. 使用以下固定格式：
## 报告主题：[自动提取]
## 一、核心发现（列出3-5个关键点，每个20字以内）
## 二、详细分析（每个关键点展开说明，50-100字）
## 三、结论与建议（总结要点，100字以内）
2. 基于参考资料综合整理，不要编造
3. 用中文回答"""
        else:
            prompt = f"""你是一个专业的知识综合分析师。根据以下参考资料，以Markdown格式输出一份结构清晰的综合报告。

【参考资料】
{context_text}

【严格输出格式】（必须按此格式输出，不要偏离）
## 报告：[用户查询主题]

### 一、核心发现
请列出3-5个关键发现，每个用【要点】+ 简短说明格式

### 二、详细分析
对每个核心发现展开分析，每个100-150字

### 三、结论与建议
总结主要结论，给出2-3条具体建议

### 参考来源
列出参考的文档名称

【重要约束】
- 基于参考资料综合整理，不要编造
- 用中文回答
- 保持Markdown格式清晰"""

        sources_data = [
            {"doc_title": s[0], "chunk_id": s[1],
             "relevance_score": s[2], "text_excerpt": s[3]}
            for s in sources
        ]

        async def generate():
            yield f"event: sources\ndata: {json.dumps(sources_data, ensure_ascii=False)}\n\n"
            last_heartbeat = _time.time()
            try:
                stream = ollama_generate_stream(
                    model=LLM_MODEL, prompt=prompt,
                    options={"temperature": 0.3}
                )
                async for chunk in stream:
                    now = _time.time()
                    if now - last_heartbeat > 15:
                        yield ": heartbeat\n\n"
                        last_heartbeat = now
                    token = chunk.get("response", "")
                    if token:
                        yield f"event: token\ndata: {token}\n\n"
                    if chunk.get("done"):
                        break
                yield ": heartbeat\n\n"
            except Exception:
                import traceback
                traceback.print_exc()
                yield "event: error\ndata: 流式生成失败，请稍后重试\n\n"
            yield "event: done\ndata: done\n\n"

        return StreamingResponse(generate(), media_type="text/event-stream")

    except Exception:
        import traceback; traceback.print_exc()
        return JSONResponse(status_code=500, content={"detail": "文档合成失败，请稍后重试"})


# 同步版本（返回完整内容）
@router.post("/api/synthesize/sync", response_model=SynthesizeResponse)
def synthesize_sync(request: SynthesizeRequest):
    """同步版本的多文档合成（返回完整内容）"""
    try:
        docs = _build_synth_context(request.query, request.top_k, request.mode)
        if not docs:
            return JSONResponse(status_code=404, content={"detail": "未找到相关文档"})

        context_text, sources = docs

        if request.output_format == "json":
            prompt = f"基于以下参考资料，以JSON格式输出结构化报告。参考资料：{context_text}"
        else:
            prompt = f"基于以下参考资料，以Markdown格式输出综合报告。参考资料：{context_text}"

        resp = ollama_generate(model=LLM_MODEL, prompt=prompt,
                               options={"temperature": 0.3})
        content = resp.get("response", "").strip()

        return SynthesizeResponse(
            content=content, format=request.output_format or "markdown",
            output={"markdown": content, "text": content, "json": content},
            sources=[SynthesizeSource(
                doc_title=s[0], chunk_id=s[1],
                relevance_score=s[2], text_excerpt=s[3]
            ) for s in sources],
            total_docs_used=len(sources),
            metadata={"query": request.query, "mode": request.mode}
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"文档合成失败: {str(e)}")  # noqa: B904
