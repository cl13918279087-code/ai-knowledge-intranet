# -*- coding: utf-8 -*-
"""信息图与 PPT 渲染层自测。

这两个模块会真的落盘出 PNG / PPTX，所以用例直接检查**产物**：
文件存在、不是空壳、文件名安全、页数与内容符合预期。
渲染层的失败方式往往是"生成了，但是空的或错的"，只看返回值抓不住。
"""
import os
from pathlib import Path

import pytest

import content_gen.infographic_generator as I
import content_gen.ppt_generator as P


# ---------- 信息图 ----------

def test_article_layout_produces_a_real_png(tmp_path, monkeypatch):
    monkeypatch.setattr(I, "INFO_DIR", str(tmp_path), raising=False)
    path = I.generate_infographic(
        topic="季度经营",
        layout="article",
        llm_text="## 概览\n收入同比增长 12%\n\n- 成本下降\n- 效率提升",
        output_dir=str(tmp_path),
    )
    assert Path(path).exists()
    assert os.path.getsize(path) > 0
    with open(path, "rb") as f:
        assert f.read(4) == b"\x89PNG"


def test_date_label_uses_ascii_only_format_string():
    """格式串里带中文会在 Windows 上直接 UnicodeEncodeError。

    Windows 的 strftime 会把格式串按 locale 编码，cp1252 遇到中文字符即抛错，
    信息图生成在 Windows 上 100% 失败——所以格式串必须是纯 ASCII，
    中文部分只能做字符串拼接。
    """
    label = I.InfographicRenderer._today_label()
    assert label.startswith("AI知识库") or label.endswith("AI知识库")
    assert "|" in label
    # 再拼一次 ASCII 格式串，确认没有把中文塞进格式串
    import datetime as _dt

    assert _dt.datetime.now().strftime("%Y-%m-%d") in label


def test_all_layouts_render(tmp_path, monkeypatch):
    monkeypatch.setattr(I, "INFO_DIR", str(tmp_path), raising=False)
    renderer = I.InfographicRenderer(style="modern", layout="article")

    article = renderer.render(title="标题", sections=[{"heading": "小节", "body": "正文"}])
    timeline = renderer.render(title="标题", layout="timeline", items=[{"title": "第一步", "desc": "说明"}])
    comparison = renderer.render(title="标题", layout="comparison",
                                 left_title="方案A", right_title="方案B",
                                 left_items=["优点"], right_items=["缺点"])
    stats = renderer.render(title="标题", layout="stats",
                            metrics=[{"value": "98%", "label": "准确率"}])

    for path in (article, timeline, comparison, stats):
        assert Path(path).exists() and os.path.getsize(path) > 0


def test_unknown_layout_falls_back_to_article(tmp_path, monkeypatch):
    monkeypatch.setattr(I, "INFO_DIR", str(tmp_path), raising=False)
    renderer = I.InfographicRenderer(style="modern", layout="article")
    path = renderer.render(title="标题", layout="不存在的版式", sections=[{"heading": "h", "body": "b"}])
    assert Path(path).exists()


def test_filename_is_sanitized(tmp_path, monkeypatch):
    monkeypatch.setattr(I, "INFO_DIR", str(tmp_path), raising=False)
    path = I.generate_infographic(topic="报告/2024*Q1?", layout="article",
                                  llm_text="## 小节\n正文", output_dir=str(tmp_path))
    name = Path(path).name
    assert name.startswith("info_")
    for bad in ("/", "*", "?"):
        assert bad not in name


def test_llm_text_is_parsed_into_sections(tmp_path, monkeypatch):
    captured = {}

    def _fake_render(self, title, layout=None, style=None, **kwargs):
        captured.update(title=title, layout=layout, style=style, sections=kwargs.get("sections"))
        out = tmp_path / "x.png"
        out.write_bytes(b"\x89PNG")
        return str(out)

    monkeypatch.setattr(I.InfographicRenderer, "render", _fake_render)
    I.generate_infographic(
        topic="主题",
        layout="article",
        llm_text="# 大标题\n## 第一节\n正文一\n- 要点一\n## 第二节\n正文二",
    )

    sections = captured["sections"]
    headings = [s["heading"] for s in sections]
    assert "第一节" in headings and "第二节" in headings
    assert "要点一" in sections[0]["body"]


def test_explicit_sections_win_over_llm_text(tmp_path, monkeypatch):
    captured = {}

    def _fake_render(self, title, layout=None, style=None, **kwargs):
        captured.update(sections=kwargs.get("sections"))
        out = tmp_path / "y.png"
        out.write_bytes(b"\x89PNG")
        return str(out)

    monkeypatch.setattr(I.InfographicRenderer, "render", _fake_render)
    I.generate_infographic(topic="主题", llm_text="## 不该出现", sections=[{"heading": "给定", "body": "x"}])
    assert [s["heading"] for s in captured["sections"]] == ["给定"]


def test_font_loading_survives_missing_system_fonts(monkeypatch):
    monkeypatch.setattr("os.path.exists", lambda path: False)
    renderer = I.InfographicRenderer(style="modern", layout="article")
    font = renderer._load_font(24)
    assert font is not None


def test_unknown_style_keeps_default_palette():
    renderer = I.InfographicRenderer(style="不存在的风格", layout="article")
    default = I.InfographicRenderer(style="modern", layout="article")
    assert renderer.colors == default.colors


def test_hex_to_rgb():
    renderer = I.InfographicRenderer(style="modern", layout="article")
    assert renderer._hex_to_rgb("#FF8000") == (255, 128, 0)


# ---------- PPT ----------

def _capture_sections(monkeypatch):
    captured = {}

    def _fake_render(self, title, sections, sources=None, author="", output_dir="/tmp"):
        captured.update(sections=sections, sources=sources, title=title)
        out = Path(output_dir) / "captured.pptx"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"PPTX")
        return str(out)

    monkeypatch.setattr(P.PPTRenderer, "render", _fake_render)
    return captured


def test_chinese_conclusion_heading_is_recognized(monkeypatch):
    captured = _capture_sections(monkeypatch)
    P.PPTRenderer().render_from_llm_text(
        llm_text="## 总结与展望\n- 收入增长\n- 成本下降",
        topic="经营分析",
        output_dir="/tmp",
    )
    assert captured["sections"][0]["type"] == "conclusion"


def test_chinese_comparison_heading_is_recognized(monkeypatch):
    captured = _capture_sections(monkeypatch)
    P.PPTRenderer().render_from_llm_text(
        llm_text="## 对比分析\n- A 方案\n- B 方案",
        topic="方案对比",
        output_dir="/tmp",
    )
    assert captured["sections"][0]["type"] == "two_column"


def test_plain_heading_stays_content(monkeypatch):
    captured = _capture_sections(monkeypatch)
    P.PPTRenderer().render_from_llm_text(
        llm_text="## 经营情况\n- 收入增长",
        topic="经营分析",
        output_dir="/tmp",
    )
    assert captured["sections"][0]["type"] == "content"


def test_render_produces_a_real_pptx(tmp_path):
    path = P.PPTRenderer().render(
        title="季度经营分析",
        sections=[
            {"heading": "经营情况", "body": ["收入同比增长 12%"], "type": "content"},
            {"heading": "总结", "body": ["持续增长"], "type": "conclusion"},
        ],
        sources=[{"doc_title": "报表.pdf", "text": "摘要"}],
        output_dir=str(tmp_path),
    )
    assert Path(path).exists() and os.path.getsize(path) > 0
    with open(path, "rb") as f:
        assert f.read(2) == b"PK"  # pptx 是 zip


def test_render_slide_count_grows_with_sections(tmp_path):
    renderer = P.PPTRenderer()
    # 标题不同：输出文件名是「标题_时间戳」，同标题同秒会互相覆盖
    one = renderer.render(title="单节", sections=[{"heading": "A", "body": ["x"], "type": "content"}],
                          output_dir=str(tmp_path))
    two = renderer.render(title="双节", sections=[{"heading": "A", "body": ["x"], "type": "content"},
                                                 {"heading": "B", "body": ["y"], "type": "content"}],
                          output_dir=str(tmp_path))
    from pptx import Presentation

    assert len(Presentation(two).slides) > len(Presentation(one).slides)


def test_sources_add_a_reference_slide(tmp_path):
    renderer = P.PPTRenderer()
    without = renderer.render(title="无来源", sections=[{"heading": "A", "body": ["x"], "type": "content"}],
                              output_dir=str(tmp_path))
    with_src = renderer.render(title="有来源", sections=[{"heading": "A", "body": ["x"], "type": "content"}],
                               sources=[{"doc_title": "报表.pdf", "text": "摘要"}],
                               output_dir=str(tmp_path))
    from pptx import Presentation

    assert len(Presentation(with_src).slides) > len(Presentation(without).slides)


def test_collapse_merges_short_lines():
    assert P._collapse(["短句", "另一句"]) == ["短句  另一句"]
    assert P._collapse(["  ", "有效"]) == ["有效"]


def test_generate_pptx_requires_content():
    with pytest.raises(ValueError):
        P.generate_pptx(topic="空")


def test_generate_pptx_with_llm_text(tmp_path):
    path = P.generate_pptx(topic="经营分析", llm_text="## 经营情况\n- 收入增长", output_dir=str(tmp_path))
    assert Path(path).exists()
