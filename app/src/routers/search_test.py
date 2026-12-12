"""Temporary test router"""
from fastapi import APIRouter
from fastapi.responses import StreamingResponse
import asyncio

router = APIRouter(prefix="", tags=["测试"])

@router.post("/api/qa/stream")
async def qa_stream(request):
    async def eg():
        yield "event: sources\ndata: [{\"id\":\"test\"}]\n\n"
        yield "event: token\ndata: 你\n\n"
        yield "event: token\ndata: 好\n\n"
        await asyncio.sleep(2)  # simulate delay
        yield "event: done\ndata: {}\n\n"
    return StreamingResponse(eg(), media_type="text/event-stream")
