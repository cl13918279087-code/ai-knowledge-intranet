"""
routers/generate.py — 内容生成（PPT / 信息图 / TTS / 音色列表）
POST /api/generate/ppt  ·  POST /api/generate/infographic  ·  POST /api/generate/tts
GET  /api/generate/task/{task_id}  ← 异步任务状态查询
"""
from fastapi import APIRouter, BackgroundTasks
from fastapi.responses import JSONResponse
from datetime import datetime
import os, re, json as _json, uuid

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

from config import LLM_MODEL, TTS_OUTPUT_DIR, GENERATED_FILES_DIR
from artifacts import owned_name, adopt
from schemas import (
    PPTGenerateRequest, InfographicGenerateRequest, TTSGenerateRequest,
    ollama_generate, task_put, task_update, task_get,
)
from routers.synthesize import _build_synth_context

router = APIRouter(prefix="", tags=["内容生成"])


def _get_sources(sources):
    return [
        {"doc_title": s[0], "chunk_id": s[1],
         "relevance_score": s[2], "text_excerpt": s[3]}
        for s in sources
    ]


# ── 异步任务状态查询 ─────────────────────────────────────────────────────
@router.get("/api/generate/task/{task_id}", name="查询任务状态")
def get_task_status(task_id: str):
    """轮询任务状态，返回 pending / running / ok / error"""
    t = task_get(task_id)
    if not t:
        return JSONResponse(status_code=404, content={"detail": "任务不存在"})
    return JSONResponse(content=t)


# ── PPT 后台生成函数 ───────────────────────────────────────────────────
def _run_ppt(task_id: str, request: PPTGenerateRequest) -> None:
    task_update(task_id, "running", "正在生成 PPT…")
    try:
        from content_gen.ppt_generator import generate_pptx

        sources, llm_text = [], request.llm_text.strip()

        if not llm_text and request.query.strip():
            docs = _build_synth_context(request.query, request.top_k, "hybrid")
            if not docs:
                task_update(task_id, "error", f"未找到与「{request.query}」相关的文档")
                return
            context_text, raw = docs
            sources = _get_sources(raw)

            # 升级版 prompt：每条要点2-4句详细描述，多种版式
            prompt = f"""你是一个专业的PPT内容策划师。根据以下参考资料，为主题「{request.topic}」生成一份详实的PPT大纲，严格只输出JSON。

【参考资料】
{context_text[:5000]}

【编排要求】
- 每个 section 的 body 数组包含 2-6 条内容
- **【关键】body 数组的每个元素必须是字符串（string），不能是数组！例如：
  ✅ 正确："body": ["机器学习是人工智能的核心技术，通过数据驱动的方式实现智能决策。", "深度学习是机器学习的高级阶段，使用多层神经网络提取特征。"]
  ❌ 错误："body": [["机器学习", "通过数据驱动的方式..."], ["深度学习", "使用多层神经网络..."]]**
- section 类型："content"=标准内容页，"two_column"=双栏对比页，"quote"=重点引述页，"stats"=数据统计页，"conclusion"=结论建议页
- 推荐结构（至少6个章节）：
  1. 背景与现状（background）：介绍该主题的基本概念、行业背景、当前形势
  2. 核心问题（content）：指出存在的主要挑战或关键矛盾
  3. 深度分析（two_column）：多角度对比分析（如：传统方法 vs 新方法 / 优势 vs 劣势）
  4. 关键发现（content 或 stats）：列出3-5个核心洞察，最好有数据支撑
  5. 解决方案（content）：针对问题的具体对策或最佳实践
  6. 结论与建议（conclusion）：总结核心结论 + 3-5条可落地的行动建议
- 双栏页需要 left_title/left_items/right_title/right_items 字段，left_items 和 right_items 是字符串数组（每个元素是一句话），不是数组的数组
- 结论页的 body 为结论列表，suggestions 字段为建议列表（3-5条，每条15-40字）

【输出格式】严格只输出JSON，示例：
{{"title":"xxx","sections":[{{"heading":"章节标题","type":"content","body":["这是第一点的详细描述，包含具体内容和数据。","这是第二点的详细描述，说明具体方法和效果。"]}},{{"heading":"深度分析","type":"two_column","left_title":"传统方法","left_items":["方法A：具体步骤和特点","方法B：适用场景和局限"],"right_title":"新兴方法","right_items":["方法C：优势和创新点","方法D：实际应用效果"]}},{{"heading":"结论与建议","type":"conclusion","body":["结论1：经过分析，xxx是核心关键","结论2：数据表明xxx趋势明显"],"suggestions":["建议1：立即行动xxx","建议2：中长期规划xxx","建议3：资源投入重点在xxx"]}}]}}

只输出JSON，不要解释，不要markdown代码块。"""

            resp = ollama_generate(model=LLM_MODEL, prompt=prompt,
                                  options={"temperature": 0.3})
            llm_text = resp.get("response", "").strip()
            # 策略1：markdown 代码块
            m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", llm_text, re.DOTALL)
            json_str = None
            if m:
                json_str = m.group(1)
            else:
                # 策略2：从第一个 { 开始，向后找最大有效 JSON
                start = llm_text.find("{")
                if start != -1:
                    for end in range(len(llm_text), start, -1):
                        try:
                            candidate = llm_text[start:end]
                            _json.loads(candidate)
                            json_str = candidate
                            break
                        except Exception:  # noqa: S110
                            pass
            if not json_str:
                task_update(task_id, "error", "PPT生成失败（LLM未返回有效JSON），LLM原始输出：" + llm_text[:200])
                return
            try:
                data = _json.loads(json_str)
                title = data.get("title", request.topic)
                sections = data.get("sections", [])
            except Exception as e:
                task_update(task_id, "error", f"PPT生成失败（解析LLM输出异常）: {e}")
                return

            filepath = generate_pptx(
                topic=title, sections=sections,
                sources=sources, output_dir=_confined_output_dir(request.output_dir),
                theme=request.theme,
            )
            # 生成器不知道"谁在生成"，落盘后补上归属前缀；
            # 没有前缀的文件按无主处理，只有管理员能下载——用户会拿到 403。
            filepath = str(adopt(filepath))

        elif llm_text:
            filepath = generate_pptx(
                topic=request.topic, llm_text=llm_text,
                sources=sources, output_dir=_confined_output_dir(request.output_dir),
                theme=request.theme,
            )
            filepath = str(adopt(filepath))
        else:
            task_update(task_id, "error", "请提供 query 或 llm_text")
            return

        task_update(task_id, "ok", "PPT生成完成", result={
            "status": "ok", "type": "ppt",
            "filename": os.path.basename(filepath),
            "filepath": filepath, "sources": sources
        })

    except Exception:
        import traceback; traceback.print_exc()
        task_update(task_id, "error", f"PPT生成失败: {sys.exc_info()[1]}")


# ── PPT ────────────────────────────────────────────────────────────────
def _confined_output_dir(requested: str | None) -> str:
    """把请求里的 ``output_dir`` 收敛到生成目录之内。

    `PPTGenerateRequest.output_dir` 是请求体字段，默认 ``/tmp``，一路透传到
    ``prs.save(os.path.join(output_dir, filename))`` 并先 `os.makedirs`：
    任何已认证用户都能让服务在任意可写目录落一个 pptx（``/etc/cron.d``、
    ``~/Library/LaunchAgents``、应用静态目录……）。这里只接受生成目录及其子目录，
    其它一律回落到生成根目录，PPT 也才真的能被 `/api/download` 找到。
    """
    root = Path(GENERATED_FILES_DIR).resolve()
    if requested:
        try:
            cand = Path(requested).expanduser().resolve()
        # NUL 字节之类非法路径在 resolve() 里抛的是 ValueError，不是 OSError；
        # 漏掉它等于请求体一个字符就能让后台生成任务整段崩掉。
        except (OSError, RuntimeError, ValueError):
            cand = None
        if cand is not None and (cand == root or root in cand.parents):
            return str(cand)
    return str(root)


@router.post("/api/generate/ppt", name="生成PPT")
def generate_ppt(request: PPTGenerateRequest, bg: BackgroundTasks):
    """提交 PPT 生成任务，立即返回 task_id"""
    task_id = str(uuid.uuid4())[:8]
    task_put(task_id, "ppt")
    bg.add_task(_run_ppt, task_id, request)
    return JSONResponse(content={"task_id": task_id, "status": "pending",
                                 "message": "PPT 生成任务已提交，请轮询 /api/generate/task/{task_id} 查询状态"})


# 新的 _run_infographic 完整实现
def _run_infographic(task_id: str, request: InfographicGenerateRequest) -> None:
    task_update(task_id, "running", "正在生成信息图…")
    try:
        from content_gen.infographic_generator import generate_infographic

        sources, sections = [], []
        llm_text = request.llm_text.strip()

        if not llm_text and request.query.strip():
            docs = _build_synth_context(request.query, request.top_k, "hybrid")
            if not docs:
                task_update(task_id, "error", "未找到与「%s」相关的文档" % request.query)
                return
            context_text, raw = docs
            sources = _get_sources(raw)

            context = context_text[:8000]

            # ── 各布局的详细 prompt，内容丰富，示例具体 ──
            if request.layout == "stats":
                prompt = (
                    "\n【参考资料】\n" + context + "\n\n"
                    "请生成4-6个与该主题高度相关的统计数据或指标，每个指标包含："
                    "label（指标名称，10字内）、value（具体数值或关键词，15字内）、"
                    "desc（指标说明，40字内，描述这个指标的意义或背后的原因）。\n\n"
                    '示例：[{"label":"市场规模","value":"2.3万亿","desc":"2025年中国AI市场规模较2020年增长近5倍"}]\n\n'
                    "严格只输出JSON数组，不要其他内容。"
                )

            elif request.layout == "timeline":
                prompt = (
                    "\n【参考资料】\n" + context + "\n\n"
                    "请提取或推断4-6个与该主题相关的里程碑事件，每个事件包含："
                    "time（时间点或阶段，如'2015年'、'萌芽期'等，15字内）、"
                    "headline（事件名称，20字内）、"
                    "body（事件意义或关键内容，60-100字）。\n\n"
                    '示例：[{"time":"2015年","headline":"深度学习突破","body":"AlphaGo击败李世石引发全球对深度学习的关注，资本开始涌入AI领域"}]\n\n'
                    "严格只输出JSON数组，不要其他内容。"
                )

            elif request.layout == "comparison":
                prompt = (
                    "\n【参考资料】\n" + context + "\n\n"
                    "请从参考资料中提取内容，生成对比信息图的左侧（优势/传统方案）"
                    "和右侧（劣势/新方案），每侧3-6条，每条15-40字。\n\n"
                    '示例：{"left_title":"传统方法优势","left_items":["技术成熟度低","初期投入成本低"],"right_title":"新兴方法优势","right_items":["处理效率提升80%","数据驱动决策更精准"]}\n\n'
                    "严格只输出JSON，不要其他内容。"
                )

            else:  # article
                prompt = (
                    "\n【参考资料】\n" + context + "\n\n"
                    "请提取5-8个核心知识点，每个知识点包含："
                    "heading（小节标题，15字内）、"
                    "body（核心内容，100-200字，阐述清楚该知识点的概念、意义、案例或数据支撑）、"
                    'icon（图标emoji，1个字符，推荐用 💡 📊 🔍 ⚡ 🚀 🎯 💬 🔧）。\n\n'
                    '示例：[{"heading":"技术原理","body":"机器学习通过让计算机从大量数据中自动提取模式和规律，实现无需人工编程的智能决策。","icon":"💡"}]\n\n'
                    "严格只输出JSON数组，不要其他内容。"
                )

            resp = ollama_generate(model=LLM_MODEL, prompt=prompt,
                                  options={"temperature": 0.3})
            raw_resp = resp.get("response", "").strip()

            # ── JSON 解析 ──
            json_str = None
            m = re.search(r"```(?:json)?\s*(\{.*\}|\[.*\])\s*```", raw_resp, re.DOTALL)
            if m:
                json_str = m.group(1)
            else:
                for start_char in ["[", "{"]:
                    start = raw_resp.find(start_char)
                    if start == -1:
                        continue
                    for end in range(len(raw_resp), start, -1):
                        try:
                            candidate = raw_resp[start:end]
                            _json.loads(candidate)
                            json_str = candidate
                            break
                        except Exception:  # noqa: S110
                            pass
                    if json_str:
                        break

            if not json_str:
                task_update(task_id, "error",
                            "信息图生成失败（LLM未返回有效JSON），"
                            "原始输出前200字：" + raw_resp[:200])
                return

            data = _json.loads(json_str)

            # ── 渲染 ──
            if isinstance(data, dict):
                filepath = generate_infographic(
                    topic=request.topic, layout="comparison",
                    style=request.style,
                    left_title=data.get("left_title", "A"),
                    right_title=data.get("right_title", "B"),
                    left_items=data.get("left_items", []),
                    right_items=data.get("right_items", []),
                    conclusion=data.get("conclusion", "")
                )
                filepath = str(adopt(filepath))
            else:
                sections = data
                filepath = generate_infographic(
                    topic=request.topic, layout=request.layout,
                    style=request.style, sections=sections
                )
                filepath = str(adopt(filepath))

        elif llm_text:
            filepath = generate_infographic(
                topic=request.topic, layout=request.layout,
                style=request.style, llm_text=llm_text
            )
            filepath = str(adopt(filepath))
        else:
            task_update(task_id, "error", "请提供 query 或 llm_text")
            return

        task_update(task_id, "ok", "信息图生成完成", result={
            "status": "ok", "type": "infographic",
            "filename": os.path.basename(filepath),
            "filepath": filepath, "sources": sources
        })

    except Exception:
        import traceback; traceback.print_exc()
        task_update(task_id, "error", "信息图生成失败: " + str(sys.exc_info()[1]))


@router.post("/api/generate/infographic", name="生成信息图")
def generate_infographic(request: InfographicGenerateRequest, bg: BackgroundTasks):
    """提交信息图生成任务，立即返回 task_id"""
    task_id = str(uuid.uuid4())[:8]
    task_put(task_id, "infographic")
    bg.add_task(_run_infographic, task_id, request)
    return JSONResponse(content={"task_id": task_id, "status": "pending",
                                 "message": "信息图生成任务已提交，请轮询查询状态"})


# ── TTS 后台生成函数 ──────────────────────────────────────────────────
def _run_tts(task_id: str, request: TTSGenerateRequest) -> None:
    task_update(task_id, "running", "正在生成语音…")
    try:
        from content_gen.tts_generator import (
            TTSRenderer, generate_tts, generate_subtitle_vtt,
        )

        os.makedirs(str(TTS_OUTPUT_DIR), exist_ok=True)
        ts = datetime.now().strftime('%H%M%S')

        if request.mode == "dialogue":
            script = request.script
            if not script and request.text.strip():
                renderer = TTSRenderer(voice=request.voice)
                script = renderer.generate_dialogue_with_llm(request.text)
            elif not script:
                task_update(task_id, "error", "dialogue 模式需要提供 script 或 text")
                return

            result = generate_tts(
                script=script, mode="dialogue",
                voice=request.voice,
                output_dir=str(TTS_OUTPUT_DIR),
                with_subtitle=request.with_subtitle
            )
            # 生成器失败时返回 {"error": ...}（不再返回空路径假装成功）
            if "error" in result:
                task_update(task_id, "error", result["error"])
                return
            # 生成器内部自行命名，落盘后补上归属前缀，避免产生无主文件
            mp3_path = str(adopt(result["mp3"]))
            srt_path: Path | None = adopt(result["srt"]) if result.get("srt") else None
            response = {
                "status": "ok", "type": "audio",
                "filepath": mp3_path,
                "filename": os.path.basename(mp3_path),
                "format": "audio/mp3"
            }
            if srt_path:
                response["subtitle_file"] = os.path.basename(srt_path)
                response["subtitle_path"] = f"/api/download/{os.path.basename(srt_path)}"
                try:
                    with open(srt_path, 'r', encoding='utf-8') as f:
                        response["subtitle_vtt"] = generate_subtitle_vtt(text=f.read())
                except Exception:  # noqa: S110
                    pass
            task_update(task_id, "ok", "语音生成完成", result=response)
            return

        # single mode
        text = request.text.strip()
        if not text and request.query.strip():
            docs = _build_synth_context(request.query, request.top_k, "hybrid")
            if not docs:
                task_update(task_id, "error", f"未找到与「{request.query}」相关的文档")
                return
            text = docs[0][:3000]

        if not text:
            task_update(task_id, "error", "请提供 text 或 query")
            return

        mp3_name = owned_name(f"tts_{ts}.mp3")
        mp3_out = TTS_OUTPUT_DIR / mp3_name
        srt_out: Path | None = TTS_OUTPUT_DIR / owned_name(f"tts_{ts}.srt") if request.with_subtitle else None

        renderer = TTSRenderer(voice=request.voice)
        renderer.synthesize(
            text, str(mp3_out),
            srt_output_path=str(srt_out) if srt_out else None
        )

        # 单条模式落盘的是 mp3_out/srt_out；这里曾误用 dialogue 分支的
        # mp3_path/srt_path（未赋值），导致单条模式必然抛 UnboundLocalError，
        # 表现成"每次生成语音都失败"。
        response = {
            "status": "ok", "type": "audio",
            "filepath": str(mp3_out),
            "filename": mp3_name,
            "format": "audio/mp3"
        }
        srt_path = srt_out
        if srt_path and srt_path.exists():
            response["subtitle_file"] = srt_path.name
            response["subtitle_path"] = f"/api/download/{srt_path.name}"
            try:
                response["subtitle_vtt"] = generate_subtitle_vtt(text=srt_path.read_text(encoding='utf-8'))
            except Exception:  # noqa: S110
                pass
        task_update(task_id, "ok", "语音生成完成", result=response)

    except Exception:
        import traceback; traceback.print_exc()
        task_update(task_id, "error", f"TTS生成失败: {sys.exc_info()[1]}")


# ── TTS ────────────────────────────────────────────────────────────────
@router.post("/api/generate/tts", name="生成语音/播客")
def generate_tts(request: TTSGenerateRequest, bg: BackgroundTasks):
    """提交 TTS/播客生成任务，立即返回 task_id"""
    task_id = str(uuid.uuid4())[:8]
    task_put(task_id, "tts")
    bg.add_task(_run_tts, task_id, request)
    return JSONResponse(content={"task_id": task_id, "status": "pending",
                                 "message": "语音生成任务已提交，请轮询查询状态"})


@router.get("/api/generate/voices", name="TTS音色列表")
def list_tts_voices():
    """列出 Edge TTS 支持的中文音色"""
    try:
        from content_gen.tts_generator import TTSRenderer
        voices = TTSRenderer.list_voices(lang="zh-CN")
        return JSONResponse(content={"voices": voices[:20]})
    except Exception:
        return JSONResponse(status_code=500, content={"detail": str(sys.exc_info()[1])})
