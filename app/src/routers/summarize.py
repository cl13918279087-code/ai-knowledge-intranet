"""
routers/summarize.py — 文档摘要
POST /api/summarize
"""
from fastapi import APIRouter, HTTPException
from datetime import datetime

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

from config import LLM_MODEL
from schemas import (
    SummarizeRequest, SummarizeResponse, SummarySource,
    get_qdrant_client, sanitize_prompt_input, ollama_generate,
)
from services.retrieval import build_sources

router = APIRouter(prefix="", tags=["摘要"])


@router.post("/api/summarize", response_model=SummarizeResponse)
async def summarize_document(request: SummarizeRequest):
    """文档摘要接口"""
    try:
        from config import COLLECTION_NAME
        if request.text:
            request.text = sanitize_prompt_input(request.text, max_length=5000)

        if request.doc_id:
            client = get_qdrant_client()
            point = client.retrieve(collection_name=COLLECTION_NAME, ids=[request.doc_id])[0]
            text = point.payload.get("text", "")
            doc_title = point.payload.get("source", "未知文档")
            chunk_id = point.payload.get("chunk_id", 0)
        elif request.text:
            text = request.text
            doc_title = "用户输入"
            chunk_id = None
        else:
            raise HTTPException(status_code=400, detail="必须提供 doc_id 或 text")

        if request.level == "one_sentence":
            prompt = f"""你是一个专业的文档摘要助手。请为以下文档生成一句话核心要点。

要求：
- 不超过25个字
- 必须准确反映文档核心主题
- 用中文回答，直接输出摘要，不要有前缀

【文档内容】
{text[:2000]}"""
            max_tokens = 50
        elif request.level == "short":
            prompt = f"""你是一个专业的文档摘要助手。请为以下文档生成一段简短摘要。

要求：
- 50-100字
- 包含核心主题和2-3个关键要点
- 用中文回答，直接输出摘要，不要有前缀
- 不要分段，用一段文字

【文档内容】
{text[:3000]}"""
            max_tokens = 150
        else:
            prompt = f"""你是一个专业的文档摘要助手。请为以下文档撰写详细摘要。

要求：
- 200-400字
- 包含：背景/目的、主要内容、关键结论
- 用中文回答
- 使用Markdown格式输出（标题+段落）
- 不要有前言或结语，直接开始摘要内容

【文档内容】
{text[:4000]}"""
            max_tokens = 600

        response = ollama_generate(
            model=LLM_MODEL, prompt=prompt,
            options={"temperature": 0.3, "num_predict": max_tokens}
        )
        summary = response["response"].strip()

        sources = []
        if request.include_source and request.doc_id:
            sources.append(SummarySource(doc_title=doc_title, chunk_id=chunk_id))

        return SummarizeResponse(
            summary=summary, level=request.level or "short",
            output={"markdown": summary},
            sources=sources,
            metadata={"doc_title": doc_title, "chunk_id": chunk_id}
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"摘要生成失败: {str(e)}")
