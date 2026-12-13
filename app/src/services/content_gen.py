"""
services/content_gen.py — 内容生成编排服务
PPT / 信息图 / TTS 生成，统一调用 content_gen/ 下各模块
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from config import TOP_K, TTS_OUTPUT_DIR

from services.retrieval import build_context
from content_gen.ppt_generator import PPTRenderer
from content_gen.infographic_generator import generate_infographic
from content_gen.tts_generator import (
    generate_tts,
    generate_subtitle_vtt,
    clean_text_for_speech,
)


# ============ 知识库上下文获取 ============
def get_context_for_generation(query: str, top_k: int = TOP_K) -> tuple:
    """
    为内容生成检索知识库上下文
    Returns: (context_text, sources_list)
    """
    info = build_context(query, top_k=top_k, mode="hybrid", use_llm=False)
    return info.get("context", ""), info.get("sources", [])


# ============ PPT 生成 ============
def create_ppt(query: str, title: str | None = None, top_k: int = TOP_K,
               theme: str = "classic") -> dict:
    """
    生成 PPT，从知识库检索内容后用 LLM 解析生成结构化 PPT。

    检索知识库 → 组织为 Markdown 格式 → render_from_llm_text 解析生成 PPT
    返回文件路径和来源列表。
    """
    context, sources = get_context_for_generation(query, top_k=top_k)

    if not context or len(context.strip()) < 50:
        return {"error": "检索内容过少，无法生成 PPT，请更换查询词"}

    renderer = PPTRenderer(theme_name=theme)

    try:
        output_path = renderer.render_from_llm_text(
            llm_text=context,
            topic=title or query,
            sources=sources,
            author="AI知识库",
            output_dir=str(TTS_OUTPUT_DIR),
        )
    except Exception as e:
        return {"error": f"PPT 生成失败: {str(e)}"}

    return {
        "output_path": str(output_path),
        "filename": Path(output_path).name,
        "sources": sources,
    }


# ============ 信息图生成 ============
def create_infographic(query: str, layout: str = "article", style: str = "modern",
                       top_k: int = TOP_K) -> dict:
    """生成信息图，返回文件路径"""
    context, sources = get_context_for_generation(query, top_k=top_k)
    output_path = generate_infographic(
        topic=query, layout=layout, style=style, llm_text=context
    )
    return {
        "output_path": str(output_path),
        "filename": Path(output_path).name,
        "sources": sources,
    }


# ============ TTS 生成 ============
def create_tts(query: str, text: str | None = None, voice: str = "zh-CN-XiaoxiaoNeural",
               with_subtitle: bool = True, top_k: int = TOP_K) -> dict:
    """
    生成 TTS 音频 + 字幕
    text 不为空时直接用 text；为空时从知识库检索
    """
    if not text:
        context, _ = get_context_for_generation(query, top_k=top_k)
        text = context[:3000]

    clean = clean_text_for_speech(text)
    if not clean:
        return {"error": "无法生成内容，请更换查询词"}

    result = generate_tts(
        text=clean,
        voice=voice,
        mode="single",
        output_dir=str(TTS_OUTPUT_DIR),
        with_subtitle=with_subtitle,
    )

    if "error" in result:
        return result

    mp3_path = result.get("mp3") or result.get("mp3_path", "")
    srt_path = result.get("srt", "")
    filename = Path(mp3_path).name if mp3_path else ""

    response = {
        "status": "ok",
        "type": "audio",
        "filename": filename,
        "filepath": mp3_path,
    }

    if srt_path and with_subtitle:
        vtt = generate_subtitle_vtt(text=clean)
        response["subtitle_file"] = Path(srt_path).name
        response["subtitle_path"] = f"/api/download/{Path(srt_path).name}"
        response["subtitle_vtt"] = vtt

    return response


# ============ 播客生成 ============
def create_podcast(query: str, script: list | None = None,
                   voice_host: str = "zh-CN-XiaoxiaoNeural",
                   voice_guest: str = "zh-CN-YunxiNeural",
                   with_subtitle: bool = True, top_k: int = TOP_K) -> dict:
    """
    生成双人播客音频 + 字幕
    """
    if not script:
        context, _ = get_context_for_generation(query, top_k=top_k)
        import re
        segments = re.split(r'\n{2,}', context)
        script = []
        for seg in [s.strip() for s in segments if s.strip()]:
            if len(seg) < 20:
                continue
            # 角色按"已入选的条目数"交替，不能按原始段落序号：短段被丢弃后
            # 仍占掉一个角色位，会连着出现两个主持人，听起来像自言自语。
            role = "host" if len(script) % 2 == 0 else "guest"
            script.append({"role": role, "text": seg[:500]})

    cleaned_script = []
    for entry in script:
        clean_text = clean_text_for_speech(entry.get("text", ""))
        if clean_text:
            cleaned_script.append({**entry, "text": clean_text})

    if not cleaned_script:
        return {"error": "无法生成播客内容，请更换查询词"}

    result = generate_tts(
        script=cleaned_script,
        mode="dialogue",
        output_dir=str(TTS_OUTPUT_DIR),
        with_subtitle=with_subtitle,
    )

    if "error" in result:
        return result

    mp3_path = result.get("mp3") or result.get("mp3_path", "")
    srt_path = result.get("srt", "")
    filename = Path(mp3_path).name if mp3_path else ""

    response = {
        "status": "ok",
        "type": "audio",
        "filename": filename,
        "filepath": mp3_path,
    }

    if srt_path and with_subtitle:
        vtt = generate_subtitle_vtt(script=cleaned_script)
        response["subtitle_file"] = Path(srt_path).name
        response["subtitle_path"] = f"/api/download/{Path(srt_path).name}"
        response["subtitle_vtt"] = vtt

    return response
