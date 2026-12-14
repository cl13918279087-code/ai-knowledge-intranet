"""
PPT Generator v2.0 - Professional multi-theme, multi-layout PPTX generator
"""
import os, re
from typing import List, Dict
from datetime import datetime
from artifacts import unique_stamp


# ══════════════════════════════════════════════════════════════
# Color Theme Classes
# ══════════════════════════════════════════════════════════════
class Theme:
    """Base color theme"""
    BG_DEEP    = "1F4E79"
    BG_LIGHT   = "FFFFFF"
    BG_MID     = "F0F6FC"
    ACCENT     = "2E75B6"
    ACCENT2    = "5B9BD5"
    ACCENT3    = "BDD7EE"
    TEXT_DARK  = "1F1F1F"
    TEXT_MID   = "404040"
    TEXT_LIGHT = "FFFFFF"
    TEXT_SUB   = "7F7F7F"
    DIVIDER    = "D6E4F0"
    DANGER     = "C00000"
    SUCCESS    = "375623"
    WARNING    = "ED7D31"
    GOLD       = "BF9000"
    PURPLE     = "7030A0"


class ThemeExecutive(Theme):
    """Deep blue executive style"""
    BG_DEEP    = "1A2B4A"
    BG_LIGHT   = "FFFFFF"
    BG_MID     = "F4F7FA"
    ACCENT     = "2E75B6"
    ACCENT2    = "5B9BD5"
    ACCENT3    = "D6E4F0"
    TEXT_DARK  = "1A1A1A"
    TEXT_MID   = "404040"
    TEXT_LIGHT = "FFFFFF"
    TEXT_SUB   = "808080"
    DIVIDER    = "C8D6E5"
    GOLD       = "D4A017"


class ThemeFresh(Theme):
    """Fresh green style"""
    BG_DEEP    = "2D6A4F"
    BG_LIGHT   = "FFFFFF"
    BG_MID     = "F0F7F4"
    ACCENT     = "40916C"
    ACCENT2    = "52B788"
    ACCENT3    = "95D5B2"
    TEXT_DARK  = "1B4332"
    TEXT_MID   = "2D6A4F"
    TEXT_LIGHT = "FFFFFF"
    TEXT_SUB   = "74C69D"
    DIVIDER    = "D8F3DC"
    SUCCESS    = "2D6A4F"
    GOLD       = "B08B00"


class ThemeWarm(Theme):
    """Warm orange business style"""
    BG_DEEP    = "8B3A00"
    BG_LIGHT   = "FFFFFF"
    BG_MID     = "FFF5EE"
    ACCENT     = "C55A11"
    ACCENT2    = "ED7D31"
    ACCENT3    = "F4B183"
    TEXT_DARK  = "3D2B1F"
    TEXT_MID   = "5A3E2B"
    TEXT_LIGHT = "FFFFFF"
    TEXT_SUB   = "A0674A"
    DIVIDER    = "F8CBB8"
    WARNING    = "C55A11"
    GOLD       = "BF8B00"


class ThemePurple(Theme):
    """Tech purple style"""
    BG_DEEP    = "3D2066"
    BG_LIGHT   = "FFFFFF"
    BG_MID     = "F5F0FF"
    ACCENT     = "5B3F9C"
    ACCENT2    = "8064D0"
    ACCENT3    = "C5B8E8"
    TEXT_DARK  = "2D1F4A"
    TEXT_MID   = "4A3475"
    TEXT_LIGHT = "FFFFFF"
    TEXT_SUB   = "9B8FC7"
    DIVIDER    = "E0D4F5"
    PURPLE     = "7030A0"
    GOLD       = "C0920A"


THEMES = {
    "classic":   Theme,
    "executive": ThemeExecutive,
    "fresh":     ThemeFresh,
    "warm":      ThemeWarm,
    "purple":    ThemePurple,
}
DEFAULT_THEME = "classic"


# ══════════════════════════════════════════════════════════════
# PPT Renderer
# ══════════════════════════════════════════════════════════════
class PPTRenderer:
    """Professional PPT renderer with multiple themes and layouts"""

    def __init__(self, theme_name: str = DEFAULT_THEME):
        from pptx import Presentation
        from pptx.util import Inches, Pt
        from pptx.dml.color import RGBColor
        from pptx.enum.text import PP_ALIGN
        self.Presentation = Presentation
        self.Inches = Inches
        self.Pt = Pt
        self.RGBColor = RGBColor
        self.PP_ALIGN = PP_ALIGN
        self.theme = THEMES.get(theme_name, Theme)()

    def _rgb(self, h: str):
        h = h.lstrip("#")
        return self.RGBColor(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))

    def _rect(self, slide, l, t, w, h, fill=None, line=None, lw=0.75):
        s = slide.shapes.add_shape(
            1, self.Inches(l), self.Inches(t), self.Inches(w), self.Inches(h)
        )
        if fill:
            s.fill.solid()
            s.fill.fore_color.rgb = self._rgb(fill)
        else:
            s.fill.background()
        if line:
            s.line.color.rgb = self._rgb(line)
            s.line.width = self.Pt(lw)
        else:
            s.line.fill.background()
        return s

    def _tb(self, slide, l, t, w, h, text,
            size=16, bold=False, italic=False, color=None,
            align="left", wrap=True, font="Arial"):
        color = color or self.theme.TEXT_DARK
        tb = slide.shapes.add_textbox(
            self.Inches(l), self.Inches(t), self.Inches(w), self.Inches(h)
        )
        tf = tb.text_frame
        tf.word_wrap = wrap
        p = tf.paragraphs[0]
        p.alignment = (
            self.PP_ALIGN.LEFT if align == "left" else
            self.PP_ALIGN.CENTER if align == "center" else
            self.PP_ALIGN.RIGHT
        )
        run = p.add_run()
        run.text = text
        run.font.size = self.Pt(size)
        run.font.bold = bold
        run.font.italic = italic
        run.font.color.rgb = self._rgb(color)
        run.font.name = font
        return tb

    def _para(self, tf, text, size=14, bold=False, color=None,
               align="left", sb=4, sa=4, font="Arial"):
        color = color or self.theme.TEXT_DARK
        p = tf.add_paragraph()
        p.alignment = (
            self.PP_ALIGN.LEFT if align == "left" else
            self.PP_ALIGN.CENTER if align == "center" else
            self.PP_ALIGN.RIGHT
        )
        p.space_before = self.Pt(sb)
        p.space_after = self.Pt(sa)
        run = p.add_run()
        run.text = text
        run.font.size = self.Pt(size)
        run.font.bold = bold
        run.font.color.rgb = self._rgb(color)
        run.font.name = font
        return p

    def _blank(self, prs):
        return prs.slides.add_slide(prs.slide_layouts[6])

    def _header(self, slide, title: str, footer: str = ""):
        self._rect(slide, 0, 0, 13.33, 0.75, self.theme.BG_DEEP)
        self._tb(slide, 0.4, 0.16, 12, 0.45, title,
                 size=22, bold=True, color=self.theme.TEXT_LIGHT)
        self._rect(slide, 0, 0.75, 13.33, 0.04, self.theme.ACCENT)
        if footer:
            self._tb(slide, 0.4, 7.2, 12, 0.25, footer,
                     size=9, color=self.theme.TEXT_SUB, align="right")

    def _accent_bar(self, slide):
        self._rect(slide, 0, 0.79, 0.12, 6.46, self.theme.ACCENT)

    # ── 1. Cover ──────────────────────────────────────────────
    def add_cover(self, prs, title: str, subtitle: str = "",
                  author: str = "", date: str = "", tag: str = ""):
        t = self.theme
        s = self._blank(prs)
        self._rect(s, 0, 0, 13.33, 7.5, t.BG_DEEP)
        self._rect(s, 0, 0, 5.2, 7.5, t.ACCENT)
        self._rect(s, 3.5, -0.8, 3.5, 3.5, t.ACCENT2)
        circ = s.shapes.add_shape(9, self.Inches(0.5), self.Inches(4.5),
                                   self.Inches(3.8), self.Inches(3.8))
        circ.fill.solid()
        circ.fill.fore_color.rgb = self._rgb(t.ACCENT2)
        circ.line.fill.background()
        self._tb(s, 5.6, 1.6, 7.3, 2.0, title,
                 size=36, bold=True, color=t.TEXT_LIGHT, align="left", wrap=True)
        self._rect(s, 5.6, 3.55, 3.5, 0.07, t.ACCENT3)
        if subtitle:
            self._tb(s, 5.6, 3.75, 7.3, 1.2, subtitle,
                     size=18, color=t.ACCENT3, align="left", wrap=True)
        if tag:
            self._rect(s, 5.6, 5.1, 1.5, 0.35, t.ACCENT2)
            self._tb(s, 5.6, 5.1, 1.5, 0.35, tag,
                     size=11, color=t.TEXT_LIGHT, align="center")
        parts = [d for d in [author, date] if d]
        if parts:
            self._tb(s, 5.6, 6.3, 7, 0.4, "  |  ".join(parts),
                     size=12, color=t.ACCENT3, align="left")
        return s

    # ── 2. Table of Contents ──────────────────────────────────
    def add_toc(self, prs, items: List[str]):
        t = self.theme
        s = self._blank(prs)
        self._rect(s, 0, 0, 13.33, 7.5, t.BG_LIGHT)
        self._header(s, "CONTENTS")
        self._accent_bar(s)
        col_w = 5.8
        for i, item in enumerate(items):
            col = i % 2
            row = i // 2
            x = 0.55 + col * (col_w + 0.6)
            y = 1.1 + row * 1.4
            nb = s.shapes.add_shape(
                9, self.Inches(x), self.Inches(y), self.Inches(0.6), self.Inches(0.6)
            )
            nb.fill.solid()
            nb.fill.fore_color.rgb = self._rgb(t.ACCENT)
            nb.line.fill.background()
            tf = nb.text_frame
            p = tf.paragraphs[0]
            p.alignment = self.PP_ALIGN.CENTER
            run = p.add_run()
            run.text = str(i + 1)
            run.font.size = self.Pt(18)
            run.font.bold = True
            run.font.color.rgb = self._rgb(t.TEXT_LIGHT)
            self._tb(s, x + 0.75, y + 0.1, 4.8, 0.45, item,
                     size=17, color=t.TEXT_DARK)
            self._rect(s, x + 0.75, y + 0.58, 4.8, 0.025, t.DIVIDER)
        return s

    # ── 3. Section Divider ────────────────────────────────────
    def add_section_divider(self, prs, section_title: str,
                             section_num: str = "", subtitle: str = ""):
        t = self.theme
        s = self._blank(prs)
        self._rect(s, 0, 0, 13.33, 7.5, t.BG_DEEP)
        circ = s.shapes.add_shape(9, self.Inches(9.5), self.Inches(-1.5),
                                   self.Inches(5), self.Inches(5))
        circ.fill.solid()
        circ.fill.fore_color.rgb = self._rgb(t.ACCENT)
        circ.line.fill.background()
        self._rect(s, -0.5, 5.8, 4, 3, t.ACCENT2)
        if section_num:
            self._tb(s, 0.8, 1.0, 4, 2.5, section_num,
                     size=120, bold=True, color=t.ACCENT2, align="center")
        self._tb(s, 1.0, 3.2, 10, 1.5, section_title,
                 size=38, bold=True, color=t.TEXT_LIGHT, align="left", wrap=True)
        if subtitle:
            self._tb(s, 1.0, 5.0, 9, 0.6, subtitle,
                     size=16, color=t.ACCENT3, align="left")
        self._rect(s, 1.0, 5.6, 4, 0.08, t.ACCENT3)
        return s

    # ── 4. Standard Content Slide ─────────────────────────────
    def add_content_slide(self, prs, title: str, body_items: List[str],
                          footer: str = "", highlight_index: int = None):
        t = self.theme
        s = self._blank(prs)
        self._rect(s, 0, 0, 13.33, 7.5, t.BG_LIGHT)
        self._header(s, title, footer)
        self._accent_bar(s)
        if not body_items:
            return s
        for i, item in enumerate(body_items):
            # 防御：LLM可能返回list的list，展平成字符串
            if isinstance(item, list):
                item = " / ".join(str(x) for x in item)
            item = str(item) if item is not None else ""
            y = 1.05 + i * 1.08
            is_hl = (highlight_index is not None and i == highlight_index)
            dot_color = t.ACCENT if not is_hl else t.WARNING
            dot = s.shapes.add_shape(
                9, self.Inches(0.55), self.Inches(y + 0.18),
                self.Inches(0.18), self.Inches(0.18)
            )
            dot.fill.solid()
            dot.fill.fore_color.rgb = self._rgb(dot_color)
            dot.line.fill.background()
            if is_hl:
                self._rect(s, 0.85, y - 0.05, 12.1, 1.0, t.BG_MID)
            self._tb(s, 0.9, y, 11.8, 0.95, item,
                     size=15, color=t.TEXT_DARK, wrap=True)
        return s

    # ── 5. Two-Column Slide ───────────────────────────────────
    def add_two_column_slide(self, prs, title: str,
                              left_title: str, left_items: List[str],
                              right_title: str, right_items: List[str],
                              footer: str = ""):
        t = self.theme
        s = self._blank(prs)
        self._rect(s, 0, 0, 13.33, 7.5, t.BG_LIGHT)
        self._header(s, title, footer)
        self._accent_bar(s)
        self._rect(s, 0.4, 0.95, 5.8, 0.45, t.ACCENT)
        self._tb(s, 0.55, 0.97, 5.5, 0.4, left_title,
                 size=15, bold=True, color=t.TEXT_LIGHT)
        for i, item in enumerate(left_items):
            if isinstance(item, list):
                item = " / ".join(str(x) for x in item)
            item = str(item) if item is not None else ""
            y = 1.55 + i * 1.0
            self._rect(s, 0.55, y + 0.15, 0.12, 0.12, t.ACCENT)
            self._tb(s, 0.82, y, 5.3, 0.9, item, size=13, color=t.TEXT_DARK, wrap=True)
        self._rect(s, 6.6, 1.0, 0.04, 5.8, t.DIVIDER)
        self._rect(s, 7.0, 0.95, 5.8, 0.45, t.ACCENT2)
        self._tb(s, 7.15, 0.97, 5.5, 0.4, right_title,
                 size=15, bold=True, color=t.TEXT_LIGHT)
        for i, item in enumerate(right_items):
            if isinstance(item, list):
                item = " / ".join(str(x) for x in item)
            item = str(item) if item is not None else ""
            y = 1.55 + i * 1.0
            self._rect(s, 7.15, y + 0.15, 0.12, 0.12, t.ACCENT2)
            self._tb(s, 7.42, y, 5.3, 0.9, item, size=13, color=t.TEXT_DARK, wrap=True)
        return s

    # ── 6. Quote / Key Point Slide ────────────────────────────
    def add_quote_slide(self, prs, quote: str, attribution: str = "",
                         footer: str = ""):
        t = self.theme
        s = self._blank(prs)
        self._rect(s, 0, 0, 13.33, 7.5, t.BG_LIGHT)
        self._header(s, "KEY INSIGHTS", footer)
        self._accent_bar(s)
        self._tb(s, 0.5, 1.2, 2, 2, '"',
                 size=100, bold=True, color=t.ACCENT3, align="center")
        self._tb(s, 1.2, 2.0, 10.5, 3.5, quote,
                 size=24, color=t.TEXT_DARK, align="left", wrap=True)
        if attribution:
            self._rect(s, 1.2, 5.7, 4, 0.05, t.ACCENT)
            self._tb(s, 1.2, 5.85, 8, 0.5, f"- {attribution}",
                     size=14, italic=True, color=t.TEXT_SUB)
        return s

    # ── 7. Stats Slide ────────────────────────────────────────
    def add_stats_slide(self, prs, title: str, stats: List[Dict],
                         footer: str = ""):
        t = self.theme
        s = self._blank(prs)
        self._rect(s, 0, 0, 13.33, 7.5, t.BG_LIGHT)
        self._header(s, title, footer)
        self._accent_bar(s)
        n = len(stats)
        card_w = min(3.5, 12.0 / n) if n > 0 else 3.5
        gap = (13.33 - n * card_w) / (n + 1) if n > 0 else 0.5
        for i, stat in enumerate(stats):
            x = gap + i * (card_w + gap)
            self._rect(s, x, 1.4, card_w, 3.8, t.BG_MID)
            self._rect(s, x, 1.4, card_w, 0.08, t.ACCENT)
            self._tb(s, x, 2.2, card_w, 1.2, stat.get("value", ""),
                     size=48, bold=True, color=t.ACCENT, align="center")
            self._tb(s, x + 0.2, 3.5, card_w - 0.4, 0.8, stat.get("label", ""),
                     size=15, bold=True, color=t.TEXT_DARK, align="center")
            if stat.get("sub"):
                self._tb(s, x + 0.2, 4.4, card_w - 0.4, 0.8, stat.get("sub", ""),
                         size=11, color=t.TEXT_SUB, align="center")
        return s

    # ── 8. Conclusion & Suggestions ───────────────────────────
    def add_conclusion(self, prs, conclusions: List[str],
                        suggestions: List[str] = None,
                        footer: str = ""):
        t = self.theme
        s = self._blank(prs)
        self._rect(s, 0, 0, 13.33, 7.5, t.BG_LIGHT)
        self._header(s, "CONCLUSIONS & RECOMMENDATIONS", footer)
        self._accent_bar(s)
        self._rect(s, 0.4, 0.95, 5.8, 0.45, t.ACCENT)
        self._tb(s, 0.55, 0.97, 5.5, 0.4, "  Key Conclusions",
                 size=14, bold=True, color=t.TEXT_LIGHT)
        y = 1.55
        for item in conclusions:
            if isinstance(item, list):
                item = " / ".join(str(x) for x in item)
            item = str(item) if item is not None else ""
            self._rect(s, 0.55, y + 0.18, 0.14, 0.14, t.ACCENT)
            self._tb(s, 0.85, y, 5.3, 0.85, item, size=13, color=t.TEXT_DARK, wrap=True)
            y += 1.0
        self._rect(s, 6.6, 1.0, 0.04, 5.8, t.DIVIDER)
        self._rect(s, 7.0, 0.95, 5.8, 0.45, t.ACCENT2)
        self._tb(s, 7.15, 0.97, 5.5, 0.4, "  Action Items",
                 size=14, bold=True, color=t.TEXT_LIGHT)
        y = 1.55
        for item in (suggestions or []):
            if isinstance(item, list):
                item = " / ".join(str(x) for x in item)
            item = str(item) if item is not None else ""
            self._rect(s, 7.15, y + 0.18, 0.14, 0.14, t.ACCENT2)
            self._tb(s, 7.45, y, 5.3, 0.85, item, size=13, color=t.TEXT_DARK, wrap=True)
            y += 1.0
        return s

    # ── 9. Sources ────────────────────────────────────────────
    def add_sources(self, prs, sources: List[Dict]):
        t = self.theme
        s = self._blank(prs)
        self._rect(s, 0, 0, 13.33, 7.5, t.BG_LIGHT)
        self._header(s, "REFERENCES")
        self._accent_bar(s)
        y = 1.05
        for i, src in enumerate(sources[:8]):
            doc_title = src.get("doc_title", src.get("source", "Unknown"))
            score = src.get("relevance_score", src.get("score", 0))
            excerpt = (src.get("text_excerpt", "") or src.get("text", ""))[:100]
            self._tb(s, 0.5, y, 0.4, 0.35, f"{i + 1}.",
                     size=13, bold=True, color=t.ACCENT)
            self._tb(s, 1.0, y, 9, 0.35, doc_title,
                     size=13, bold=True, color=t.TEXT_DARK)
            if score:
                self._rect(s, 10.5, y + 0.03, 1.8, 0.3, t.ACCENT3)
                self._tb(s, 10.5, y + 0.03, 1.8, 0.3,
                         f"Match {score:.0%}",
                         size=10, color=t.ACCENT, align="center")
            y += 0.45
            if excerpt:
                self._tb(s, 1.0, y, 11.5, 0.35, f'"{excerpt}..."',
                         size=10, color=t.TEXT_SUB)
                y += 0.45
            y += 0.15
        return s

    # ── 10. Ending Slide ──────────────────────────────────────
    def add_ending(self, prs, title: str = "Thank You", sub: str = ""):
        t = self.theme
        s = self._blank(prs)
        self._rect(s, 0, 0, 13.33, 7.5, t.BG_DEEP)
        circ = s.shapes.add_shape(9, self.Inches(10), self.Inches(4.5),
                                   self.Inches(4.5), self.Inches(4.5))
        circ.fill.solid()
        circ.fill.fore_color.rgb = self._rgb(t.ACCENT)
        circ.line.fill.background()
        self._tb(s, 0, 2.5, 13.33, 1.5, title,
                 size=52, bold=True, color=t.TEXT_LIGHT, align="center")
        if sub:
            self._rect(s, 5.5, 4.3, 2.5, 0.06, t.ACCENT3)
            self._tb(s, 0, 4.6, 13.33, 0.8, sub,
                     size=18, color=t.ACCENT3, align="center")
        return s

    # ── Main render entry ─────────────────────────────────────
    def render(self, title: str, sections: List[Dict],
               sources: List[Dict] = None, author: str = "",
               output_dir: str = "/tmp") -> str:  # noqa: S108
        """
        Render PPTX from structured sections data.

        Section format:
          heading, body, type (content/two_column/quote/stats/conclusion)
          two_column: left_title, left_items, right_title, right_items
          quote: quote, attribution
          stats: stats [{"value","label","sub"}]
          conclusion: body (conclusions), suggestions
        """
        prs = self.Presentation()
        prs.slide_width = self.Inches(13.33)
        prs.slide_height = self.Inches(7.5)
        date_str = datetime.now().strftime("%Y-%m-%d")
        self.add_cover(prs, title, author=author, date=date_str)

        toc_items = [s.get("heading", "Section") for s in sections]
        if sources:
            toc_items.append("参考资料")
        if toc_items:
            self.add_toc(prs, toc_items)

        for i, section in enumerate(sections):
            heading = section.get("heading", "")
            sec_type = section.get("type", "content")
            if heading:
                self.add_section_divider(prs, heading, section_num=f"0{i + 1}")

            if sec_type == "two_column":
                self.add_two_column_slide(
                    prs, heading,
                    section.get("left_title", ""), section.get("left_items", []),
                    section.get("right_title", ""), section.get("right_items", [])
                )
            elif sec_type == "quote":
                self.add_quote_slide(prs, section.get("quote", ""),
                                      section.get("attribution", ""))
            elif sec_type == "stats":
                self.add_stats_slide(prs, heading, section.get("stats", []))
            elif sec_type == "conclusion":
                self.add_conclusion(prs, section.get("body", []),
                                     suggestions=section.get("suggestions", []))
            else:
                self.add_content_slide(prs, heading or title, section.get("body", []))

        if sources:
            self.add_sources(prs, sources)
        self.add_ending(prs, "谢谢观看", title)

        os.makedirs(output_dir, exist_ok=True)
        safe = "".join(c for c in title if c.isalnum() or c in " _-").strip()[:30]
        # 同上：秒级时间戳会让同秒的两次生成互相覆盖
        filename = f"{safe}_{unique_stamp()}.pptx"
        filepath = os.path.join(output_dir, filename)
        prs.save(filepath)
        return filepath

    # ── LLM text parsing mode ─────────────────────────────────
    def render_from_llm_text(self, llm_text: str, topic: str,
                              sources: List[Dict] = None,
                              author: str = "", output_dir: str = "/tmp") -> str:  # noqa: S108
        """
        Parse LLM-generated Markdown/Text and render into PPTX.
        Supports: ## headings, - bullet points, numbered lists.
        Auto-detects section type from heading keywords.
        """
        def strip_prefix(line):
            # 这个正则必须有捕获组：原来写的是 `^[-*]\s+`（无捕获）却取
            # m.group(1)，遇到任何以 "- " 开头的条目就抛
            # IndexError: no such group——LLM 输出里最常见的列表写法，
            # 会让整份 PPT 直接生成失败。
            m = re.match(r"^[-*]\s+(.*)$", line.strip())
            return m.group(1).strip() if m else line.strip()

        sections, current, current_body = [], None, []
        lines = llm_text.split("\n")
        i = 0
        while i < len(lines):
            line = lines[i].strip()
            if not line:
                i += 1
                continue
            if re.match(r"^#\s+", line) and not sections:
                i += 1
                continue
            m = re.match(r"^(#{1,3})\s+(.+)$", line)
            if m:
                depth, heading = len(m.group(1)), m.group(2).strip()  # noqa: F841
                if current:
                    current["body"] = _collapse(current_body)
                    sections.append(current)
                lw = heading.lower()
                sec_type = "content"
                # 关键词必须同时覆盖中英文：本系统的 LLM 输出是中文，
                # 只认英文词会让"## 总结""## 对比分析"永远退化成普通正文页，
                # 结论页与对比页实际上永远不会被生成。
                if any(k in lw for k in ["conclusion", "recommend", "summary", "outlook",
                                        "总结", "结论", "展望", "建议", "小结"]):
                    sec_type = "conclusion"
                elif any(k in lw for k in ["compare", "contrast", "vs",
                                          "对比", "比较", "相比"]):
                    sec_type = "two_column"
                current = {"heading": heading, "body": [], "type": sec_type}
                current_body = []
                i += 1
                continue
            m = re.match(r"^[-*]\s+(.+)$", line)
            if m:
                current_body.append(strip_prefix(line))
                i += 1
                continue
            m = re.match(r"^\d+\.\s+(.+)$", line)
            if m:
                current_body.append(m.group(1).strip())
                i += 1
                continue
            if line.startswith(">"):
                current_body.append(strip_prefix(line[1:].strip()))
                i += 1
                continue
            if current_body:
                current_body[-1] += " " + line
            elif line:
                current_body.append(line)
            i += 1
        if current:
            current["body"] = _collapse(current_body)
            sections.append(current)
        if not sections:
            sections = [{"heading": topic, "body": _collapse(current_body), "type": "content"}]
        return self.render(
            title=topic, sections=sections, sources=sources,
            author=author, output_dir=output_dir
        )


def _collapse(body: List[str]) -> List[str]:
    result = []
    for item in body:
        item = item.strip()
        if not item:
            continue
        if result and len(item) < 60 and len(result[-1]) < 200:
            result[-1] += "  " + item
        else:
            result.append(item)
    return result


# ── Convenience entry point ──────────────────────────────────
def generate_pptx(
    topic: str,
    llm_text: str = None,
    sections: List[Dict] = None,
    sources: List[Dict] = None,
    author: str = "AI Knowledge Base",
    output_dir: str = "/tmp",  # noqa: S108
    theme: str = DEFAULT_THEME,
) -> str:
    """
    Generate PPTX from structured sections or LLM text.
    theme: classic | executive | fresh | warm | purple
    """
    renderer = PPTRenderer(theme_name=theme)
    if sections:
        return renderer.render(
            title=topic, sections=sections, sources=sources,
            author=author, output_dir=output_dir
        )
    elif llm_text:
        return renderer.render_from_llm_text(
            llm_text=llm_text, topic=topic, sources=sources,
            author=author, output_dir=output_dir
        )
    else:
        raise ValueError("Must provide sections or llm_text")
