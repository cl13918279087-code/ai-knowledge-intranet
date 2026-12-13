# -*- coding: utf-8 -*-
"""内容生成编排层自测。

这一层不画图、不合成语音，只做三件事：检索上下文 → 调生成器 → 拼响应。
它最容易犯的错是**把失败当成功**：生成器返回 error 时仍然凑一个 ok 响应，
用户拿到一个不存在的文件名。用例重点就钉在这里。
"""
from pathlib import Path

import services.content_gen as G


def _ctx(text="很长的知识库上下文。" * 10, sources=None):
    return (text, sources if sources is not None else [{"doc_title": "报表.pdf"}])


# ---------- 上下文 ----------

def test_get_context_for_generation_uses_hybrid_without_llm(monkeypatch):
    seen = {}

    def _build(query, top_k=5, mode="hybrid", use_llm=True):
        seen.update(query=query, top_k=top_k, mode=mode, use_llm=use_llm)
        return {"context": "上下文", "sources": [{"doc_title": "a.pdf"}]}

    monkeypatch.setattr(G, "build_context", _build, raising=False)

    context, sources = G.get_context_for_generation("季度经营", top_k=3)

    assert context == "上下文"
    assert sources == [{"doc_title": "a.pdf"}]
    # 生成场景只要原文，调用 LLM 会多一次几百毫秒的推理且结果被丢掉
    assert seen == {"query": "季度经营", "top_k": 3, "mode": "hybrid", "use_llm": False}


# ---------- PPT ----------

def test_create_ppt_refuses_when_context_too_short(monkeypatch):
    def _boom(*a, **k):
        raise AssertionError("上下文不足时不应该创建渲染器")

    monkeypatch.setattr(G, "get_context_for_generation", lambda q, top_k=5: ("太短", []), raising=False)
    monkeypatch.setattr(G, "PPTRenderer", _boom, raising=False)

    result = G.create_ppt("查询")
    assert "error" in result
    assert "检索内容过少" in result["error"]


def test_create_ppt_passes_topic_sources_and_output_dir(monkeypatch, tmp_path):
    captured = {}
    out = tmp_path / "deck.pptx"
    out.write_bytes(b"pptx")

    class _Renderer:
        def __init__(self, theme_name="classic"):
            captured["theme"] = theme_name

        def render_from_llm_text(self, llm_text, topic, sources, author, output_dir):
            captured.update(topic=topic, sources=sources, author=author, output_dir=output_dir,
                            llm_text=llm_text)
            return out

    monkeypatch.setattr(G, "get_context_for_generation", lambda q, top_k=5: _ctx(), raising=False)
    monkeypatch.setattr(G, "PPTRenderer", _Renderer, raising=False)
    monkeypatch.setattr(G, "TTS_OUTPUT_DIR", str(tmp_path), raising=False)

    result = G.create_ppt("查询词", title="季度汇报", theme="modern")

    assert result["filename"] == "deck.pptx"
    assert result["output_path"] == str(out)
    assert captured["theme"] == "modern"
    assert captured["topic"] == "季度汇报"
    assert captured["sources"] == [{"doc_title": "报表.pdf"}]


def test_create_ppt_reports_renderer_failure_instead_of_raising(monkeypatch, tmp_path):
    class _Renderer:
        def __init__(self, theme_name="classic"):
            pass

        def render_from_llm_text(self, **kwargs):
            raise RuntimeError("模板缺失")

    monkeypatch.setattr(G, "get_context_for_generation", lambda q, top_k=5: _ctx(), raising=False)
    monkeypatch.setattr(G, "PPTRenderer", _Renderer, raising=False)

    result = G.create_ppt("查询")
    assert result["error"].startswith("PPT 生成失败")
    assert "模板缺失" in result["error"]


# ---------- 信息图 ----------

def test_create_infographic_forwards_layout_style_and_text(monkeypatch, tmp_path):
    captured = {}
    out = tmp_path / "info.png"

    def _gen(topic, layout, style, llm_text):
        captured.update(topic=topic, layout=layout, style=style, llm_text=llm_text)
        return out

    monkeypatch.setattr(G, "get_context_for_generation", lambda q, top_k=5: _ctx(), raising=False)
    monkeypatch.setattr(G, "generate_infographic", _gen, raising=False)

    result = G.create_infographic("查询", layout="timeline", style="dark")
    assert result["filename"] == "info.png"
    assert captured["layout"] == "timeline"
    assert captured["style"] == "dark"
    assert captured["llm_text"].startswith("很长的知识库上下文")


# ---------- TTS ----------

def _tts_result(tmp_path, srt=True):
    mp3 = tmp_path / "out.mp3"
    mp3.write_bytes(b"ID3")
    result = {"mp3": str(mp3)}
    if srt:
        s = tmp_path / "out.srt"
        s.write_text("1\n00:00:00,000 --> 00:00:01,000\n你好\n", encoding="utf-8")
        result["srt"] = str(s)
    return result


def test_create_tts_with_explicit_text_skips_retrieval(monkeypatch, tmp_path):
    def _boom(*a, **k):
        raise AssertionError("已经给了正文，不该再检索知识库")

    monkeypatch.setattr(G, "get_context_for_generation", _boom, raising=False)
    monkeypatch.setattr(G, "generate_tts", lambda **k: _tts_result(tmp_path), raising=False)
    monkeypatch.setattr(G, "generate_subtitle_vtt", lambda **k: "WEBVTT", raising=False)
    monkeypatch.setattr(G, "TTS_OUTPUT_DIR", str(tmp_path), raising=False)

    result = G.create_tts("任意", text="**你好**，世界。")
    assert result["status"] == "ok"
    assert result["filename"] == "out.mp3"
    assert result["subtitle_file"] == "out.srt"
    assert result["subtitle_vtt"] == "WEBVTT"


def test_create_tts_omits_subtitle_when_not_requested(monkeypatch, tmp_path):
    calls = {}
    monkeypatch.setattr(G, "generate_tts", lambda **k: calls.update(k) or _tts_result(tmp_path), raising=False)
    monkeypatch.setattr(G, "generate_subtitle_vtt", lambda **k: "WEBVTT", raising=False)

    result = G.create_tts("任意", text="你好", with_subtitle=False)

    assert "subtitle_file" not in result
    assert calls["with_subtitle"] is False
    assert calls["mode"] == "single"


def test_create_tts_rejects_blank_content(monkeypatch):
    def _boom(**k):
        raise AssertionError("正文为空时不该调用合成器")

    monkeypatch.setattr(G, "generate_tts", _boom, raising=False)
    result = G.create_tts("任意", text="   \n\t ")
    assert "error" in result


def test_create_tts_passes_generator_error_through(monkeypatch, tmp_path):
    monkeypatch.setattr(G, "generate_tts", lambda **k: {"error": "edge-tts 不可用"}, raising=False)
    result = G.create_tts("任意", text="你好")
    assert result == {"error": "edge-tts 不可用"}


# ---------- 播客 ----------

def test_create_podcast_builds_alternating_script_from_context(monkeypatch, tmp_path):
    long_a = "主持人开场白" * 20
    long_b = "嘉宾回应" * 20
    context = f"{long_a}\n\n太短\n\n{long_b}"
    captured = {}

    def _gen(**kwargs):
        captured.update(kwargs)
        return _tts_result(tmp_path)

    monkeypatch.setattr(G, "get_context_for_generation", lambda q, top_k=5: (context, []), raising=False)
    monkeypatch.setattr(G, "generate_tts", _gen, raising=False)
    monkeypatch.setattr(G, "generate_subtitle_vtt", lambda **k: "WEBVTT", raising=False)

    result = G.create_podcast("季度经营")

    script = captured["script"]
    assert [s["role"] for s in script] == ["host", "guest"]  # 过短的段落被丢弃，不占角色位
    assert all(len(s["text"]) <= 500 for s in script)
    assert captured["mode"] == "dialogue"
    assert result["subtitle_vtt"] == "WEBVTT"


def test_create_podcast_rejects_empty_script(monkeypatch):
    def _boom(**k):
        raise AssertionError("脚本为空时不该调用合成器")

    monkeypatch.setattr(G, "generate_tts", _boom, raising=False)
    result = G.create_podcast("任意", script=[{"role": "host", "text": "  "}])
    assert "error" in result


def test_create_podcast_uses_given_script_and_cleans_it(monkeypatch, tmp_path):
    captured = {}
    monkeypatch.setattr(G, "generate_tts", lambda **k: captured.update(k) or _tts_result(tmp_path), raising=False)
    monkeypatch.setattr(G, "generate_subtitle_vtt", lambda **k: "WEBVTT", raising=False)

    result = G.create_podcast(
        "任意",
        script=[{"role": "host", "text": "**开场**：大家好"}, {"role": "guest", "text": ""}],
    )

    script = captured["script"]
    assert len(script) == 1  # 清洗后为空的条目必须剔除
    assert script[0]["text"] == "开场：大家好"
    assert result["filename"] == "out.mp3"


def test_create_podcast_passes_generator_error_through(monkeypatch):
    monkeypatch.setattr(G, "generate_tts", lambda **k: {"error": "合成失败"}, raising=False)
    result = G.create_podcast("任意", script=[{"role": "host", "text": "正文"}])
    assert result == {"error": "合成失败"}


def test_create_podcast_subtitle_path_is_downloadable(monkeypatch, tmp_path):
    monkeypatch.setattr(G, "generate_tts", lambda **k: _tts_result(tmp_path), raising=False)
    monkeypatch.setattr(G, "generate_subtitle_vtt", lambda **k: "WEBVTT", raising=False)

    result = G.create_podcast("任意", script=[{"role": "host", "text": "正文"}])
    assert result["subtitle_path"] == "/api/download/out.srt"
    assert Path(result["filepath"]).name == "out.mp3"
