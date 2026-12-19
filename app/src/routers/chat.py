"""
routers/chat.py — 多轮对话 / SSE流式
POST /api/chat  ·  POST /api/chat/stream
"""
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
import json, uuid

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

from config import LLM_MODEL
from schemas import (
    ChatRequest, ChatResponse, ChatMessage, ChatSource,
    get_qdrant_client,
    _get_or_create_session, _append_message,
    OutputFormatter, ollama_generate,
)
# 直接从 services.retrieval 取，不要经 schemas 转发：
# schemas 里那几个名字是 `= None` 的占位符，靠调用期懒装载，
# 静态检查会判定 "None" not callable，运行期也得先有人触发装载才行。
from answer_policy import NO_SOURCE_ANSWER, NO_SOURCE_FLAG
from hit_normalizer import normalize_hits
from services.retrieval import (
    semantic_search, bm25_search, hybrid_search,
)

router = APIRouter(prefix="", tags=["对话"])


@router.post("/api/chat", response_model=ChatResponse)
async def chat_session(request: ChatRequest):
    """多轮对话接口"""
    try:
        request.query = request.query.strip()
        if not request.session_id:
            request.session_id = f"sess_{uuid.uuid4().hex[:12]}"
        _get_or_create_session(request.session_id)

        context_parts, all_sources = [], []
        seen_titles = set()

        if request.chat_mode in ("knowledge_only", "with_history"):
            client = get_qdrant_client()
            if request.mode == "semantic":
                hits = semantic_search(request.query, request.top_k)
                results = [{"id": h.id, "score": h.score,
                            "payload": h.payload, "vector_score": h.score} for h in hits]
            elif request.mode == "bm25":
                from config import COLLECTION_NAME
                bm25_results = bm25_search(request.query, request.top_k)
                results = []
                for r in bm25_results:
                    pt = client.retrieve(collection_name=COLLECTION_NAME, ids=[r["id"]])[0]
                    results.append({"id": r["id"], "score": r["score"],
                                   "payload": pt.payload, "vector_score": 0.0})
            else:
                results = hybrid_search(request.query, request.top_k)

            for item in normalize_hits(results)[:request.top_k]:
                payload = item["payload"]
                doc_title = payload.get("source") or payload.get("doc_title") or "未知文档"
                if doc_title in seen_titles:
                    continue
                seen_titles.add(doc_title)
                text = str(payload.get("text", ""))[:400]
                chunk_id = payload.get("chunk_id", 0)
                context_parts.append(f"【{doc_title} (Chunk #{chunk_id})】\n{text}")
                all_sources.append(ChatSource(
                    doc_title=doc_title, chunk_id=chunk_id,
                    relevance_score=item["score"],
                    text_excerpt=text[:150]
                ))

        history_text = ""
        history_used = []
        if request.chat_mode == "with_history":
            session = _get_or_create_session(request.session_id)
            hist = session.get("messages", [])[-request.top_k_history * 2:] if request.top_k_history else []
            for msg in hist:
                role_label = "用户" if msg["role"] == "user" else "助手"
                history_text += f"\n{role_label}：{msg['content']}"
                history_used.append(ChatMessage(
                    role=msg["role"], content=msg["content"],
                    timestamp=msg.get("timestamp", "")
                ))

        # 知识库模式却一条来源都没有：明说找不到，不交给模型自由发挥。
        # 这是产品口径（ADR-009）——不设"拒答"，但绝不无据生成。
        if request.chat_mode in ("knowledge_only", "with_history") and not context_parts:
            answer = NO_SOURCE_ANSWER
            _append_message(request.session_id, "user", request.query)
            _append_message(request.session_id, "assistant", answer)
            chat_format = request.format or "markdown"
            meta = {
                "chat_mode": request.chat_mode,
                "history_turns": 0,
                "knowledge_sources": 0,
                "answer_status": NO_SOURCE_FLAG,
            }
            formatted = OutputFormatter.format_output(answer, chat_format, meta)
            return ChatResponse(
                answer=answer, format=chat_format,
                output=formatted if isinstance(formatted, dict) else {"markdown": answer},
                session_id=request.session_id,
                sources=[],
                history_used=[],
                metadata=meta,
            )

        if request.chat_mode == "pure_chat":
            prompt = f"你是一个专业的AI助手。请回答用户的问题。\n\n【用户问题】\n{request.query}\n\n要求：1.用中文回答 2.回答简洁"
        elif context_parts:
            context_text = "\n\n---\n\n".join(context_parts)
            hist_sec = f"\n\n【对话历史】\n{history_text}" if history_text else ""
            prompt = f"你是一个专业的知识库问答助手。请根据参考材料和对话历史回答。\n\n【对话历史】\n{history_text if history_text else '（无历史记录）'}\n\n【参考资料】\n{context_text}\n\n要求：1.结合参考资料回答 2.用中文 3.引用来源[来源：文档标题]"
        else:
            hist_sec = f"\n\n【对话历史】\n{history_text}" if history_text else ""  # noqa: F841
            prompt = f"你是一个专业的AI助手。请根据对话历史回答。\n\n【对话历史】\n{history_text if history_text else '（无历史记录）'}\n\n【用户问题】\n{request.query}\n\n要求：用中文回答"

        response = ollama_generate(
            model=LLM_MODEL, prompt=prompt,
            options={"temperature": 0.7, "num_predict": 500}
        )
        answer = response["response"].strip()

        _append_message(request.session_id, "user", request.query)
        _append_message(request.session_id, "assistant", answer)

        chat_format = request.format or "markdown"
        meta = {
            "chat_mode": request.chat_mode,
            "history_turns": len(history_used) // 2,
            "knowledge_sources": len(all_sources),
            "answer_status": "answered" if (all_sources or request.chat_mode == "pure_chat") else "ungrounded",
        }
        formatted = OutputFormatter.format_output(answer, chat_format, meta)

        return ChatResponse(
            answer=answer, format=chat_format,
            output=formatted if isinstance(formatted, dict) else {"markdown": answer},
            session_id=request.session_id,
            sources=all_sources if request.chat_mode in ("knowledge_only", "with_history") else [],
            history_used=history_used,
            metadata=meta
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"对话失败: {str(e)}")  # noqa: B904


@router.post("/api/chat/stream")
def chat_stream(request: ChatRequest):
    """流式对话接口（SSE）"""
    request.query = request.query.strip()

    async def event_generator():
        try:
            session_id = request.session_id or f"sess_{uuid.uuid4().hex[:12]}"
            _get_or_create_session(session_id)

            context_parts, all_sources = [], []
            seen_titles = set()

            if request.chat_mode in ("knowledge_only", "with_history"):
                client = get_qdrant_client()
                if request.mode == "semantic":
                    hits = semantic_search(request.query, request.top_k)
                    results = [{"id": h.id, "score": h.score,
                                "payload": h.payload, "vector_score": h.score} for h in hits]
                elif request.mode == "bm25":
                    from config import COLLECTION_NAME
                    bm25_results = bm25_search(request.query, request.top_k)
                    results = []
                    for r in bm25_results:
                        pt = client.retrieve(collection_name=COLLECTION_NAME, ids=[r["id"]])[0]
                        results.append({"id": r["id"], "score": r["score"],
                                       "payload": pt.payload, "vector_score": 0.0})
                else:
                    results = hybrid_search(request.query, request.top_k)

                for item in normalize_hits(results)[:request.top_k]:
                    payload = item["payload"]
                    doc_title = payload.get("source") or payload.get("doc_title") or "未知文档"
                    if doc_title in seen_titles:
                        continue
                    seen_titles.add(doc_title)
                    text = str(payload.get("text", ""))[:400]
                    chunk_id = payload.get("chunk_id", 0)
                    context_parts.append(f"【{doc_title} (Chunk #{chunk_id})】\n{text}")
                    all_sources.append({
                        "doc_title": doc_title, "chunk_id": chunk_id,
                        "score": item["vector_score"] or item["score"]
                    })

            session = _get_or_create_session(session_id)
            history_text = ""
            if request.chat_mode == "with_history":
                hist = session.get("messages", [])[-request.top_k_history * 2:] if request.top_k_history else []
                for msg in hist:
                    role_label = "用户" if msg["role"] == "user" else "助手"
                    history_text += f"\n{role_label}：{msg['content']}"

            if request.chat_mode == "pure_chat":
                prompt = f"你是一个专业的AI助手。请回答用户的问题。\n\n【用户问题】\n{request.query}\n\n要求：1.用中文回答 2.回答简洁"
            elif context_parts:
                context_text = "\n\n---\n\n".join(context_parts)
                prompt = f"你是一个专业的知识库问答助手。请根据参考材料和对话历史回答。\n\n【对话历史】\n{history_text if history_text else '（无）'}\n\n【参考资料】\n{context_text}\n\n要求：1.结合参考回答 2.用中文 3.引用来源[来源：文档标题]"
            else:
                prompt = f"你是一个专业的AI助手。请根据对话历史回答。\n\n【对话历史】\n{history_text if history_text else '（无）'}\n\n【用户问题】\n{request.query}\n\n要求：用中文回答"

            yield f"event: session_id\ndata: {session_id}\n\n"

            # 知识库模式无来源：直接给出固定答复，不启动生成。
            # 流式接口也要守同一条口径，否则前端换个入口就能拿到无据回答。
            if request.chat_mode in ("knowledge_only", "with_history") and not context_parts:
                _append_message(session_id, "user", request.query)
                _append_message(session_id, "assistant", NO_SOURCE_ANSWER)
                yield f"event: token\ndata: {NO_SOURCE_ANSWER}\n\n"
                yield (
                    "event: done\ndata: "
                    + json.dumps(
                        {
                            "chat_mode": request.chat_mode,
                            "sources": [],
                            "history_turns": 0,
                            "answer_status": NO_SOURCE_FLAG,
                        },
                        ensure_ascii=False,
                    )
                    + "\n\n"
                )
                return

            from schemas import ollama_generate_stream
            full_answer = ""
            stream = ollama_generate_stream(
                model=LLM_MODEL, prompt=prompt,
                options={"temperature": 0.7, "num_predict": 500}
            )
            async for chunk in stream:
                token = chunk.get("response", "")
                if token:
                    full_answer += token
                    yield f"event: token\ndata: {token}\n\n"

            _append_message(session_id, "user", request.query)
            _append_message(session_id, "assistant", full_answer)

            metadata = json.dumps({
                "chat_mode": request.chat_mode,
                "sources": all_sources if request.chat_mode in ("knowledge_only", "with_history") else [],
                "history_turns": len([m for m in session.get("messages", []) if m["role"] == "user"]),
                "answer_status": "answered" if (all_sources or request.chat_mode == "pure_chat") else "ungrounded",
            }, ensure_ascii=False)
            yield f"event: done\ndata: {metadata}\n\n"

        except Exception as e:
            import traceback
            traceback.print_exc()
            yield f"event: error\ndata: {str(e)}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")
