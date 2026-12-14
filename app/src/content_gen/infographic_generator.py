"""
信息图生成器 - 基于 Pillow
将知识库检索结果或 LLM 生成内容转化为信息图海报（PNG/JPG）
纯 Pillow 实现，无需 matplotlib，无需额外安装
"""
# PIL 是可选依赖：缺失时 HAS_PIL=False，但类体里的 Image.Image 注解不能因此崩溃，
# 所以注解一律惰性求值。
from __future__ import annotations

import os
import io
import textwrap
from typing import List, Dict, Tuple
from datetime import datetime
from artifacts import unique_stamp

import config
INFO_DIR = str(config.GENERATED_FILES_DIR / "infographics")

# 预检测 PIL
try:
    from PIL import Image, ImageDraw, ImageFont, ImageFilter  # noqa: F401
    HAS_PIL = True
except ImportError:
    HAS_PIL = False


class InfographicRenderer:
    """
    信息图渲染器 - 纯 Pillow 实现
    支持 4 种风格 × 4 种布局组合

    风格（STYLE）：
      modern   - 现代简约（蓝白主调）
      gradient - 渐变活力（紫蓝渐变）
      elegant  - 优雅商务（深色背景，金色点缀）
      fresh    - 清新自然（绿色主调）

    布局（LAYOUT）：
      timeline   - 时间线布局（适合事件序列）
      comparison - 对比布局（A vs B）
      stats      - 统计卡片（适合 KPI）
      article    - 文章卡片（适合观点呈现）
    """

    STYLE_COLORS = {
        "modern": {
            "primary": "#1F4E79", "secondary": "#2E75B6",
            "accent": "#5B9BD5", "bg": "#FFFFFF",
            "bg2": "#EEF3F8", "text": "#1F1F1F",
            "text2": "#555555", "divider": "#D0E4F5",
            "white": "#FFFFFF",
        },
        "gradient": {
            "primary": "#6C5CE7", "secondary": "#0984E3",
            "accent": "#00CEC9", "bg": "#FFFFFF",
            "bg2": "#F0EDFF", "text": "#2D3436",
            "text2": "#636E72", "divider": "#DFE6E9",
            "white": "#FFFFFF",
        },
        "elegant": {
            "primary": "#1A1A2E", "secondary": "#16213E",
            "accent": "#E2B93B", "bg": "#0F0F1A",
            "bg2": "#1A1A2E", "text": "#F0F0F0",
            "text2": "#AAAAAA", "divider": "#2A2A4A",
            "white": "#2A2A4A",
        },
        "fresh": {
            "primary": "#27AE60", "secondary": "#2ECC71",
            "accent": "#F39C12", "bg": "#FFFFFF",
            "bg2": "#E8F8F0", "text": "#1A3A2A",
            "text2": "#555555", "divider": "#C8F0D8",
            "white": "#FFFFFF",
        },
    }

    def __init__(self, style: str = "modern", layout: str = "article",
                 width_px: int = 1400, height_px: int = 800):
        if not HAS_PIL:
            raise RuntimeError("Pillow is required. Already installed: pillow 11.3.0")
        self.style = style
        self.layout = layout
        self.w = width_px
        self.h = height_px
        self.colors = self.STYLE_COLORS.get(style, self.STYLE_COLORS["modern"])
        self._font = None  # 延迟加载字体

    def _hex_to_rgb(self, h: str) -> Tuple[int, int, int]:
        h = h.lstrip("#")
        return tuple(int(h[i:i+2], 16) for i in (0, 2, 4))

    def _color(self, key: str) -> Tuple[int, int, int]:
        return self._hex_to_rgb(self.colors.get(key, "#FFFFFF"))

    def _load_font(self, size: int):
        """加载中文字体，macOS 优先用系统字体"""
        import os as _os
        # 只列 macOS 路径的话，Linux/Windows 服务器永远退化成默认位图字体，
        # 中文全是豆腐块。跨平台把常见中文字体路径都列上。
        font_paths = [
            "/System/Library/Fonts/PingFang.ttc",
            "/System/Library/Fonts/STHeiti Light.ttc",
            "/System/Library/Fonts/Helvetica.ttc",
            "/Library/Fonts/Arial Unicode.ttf",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
            "/usr/share/fonts/truetype/arphic/uming.ttc",
            "C:/Windows/Fonts/msyh.ttc",
            "C:/Windows/Fonts/simhei.ttf",
            "C:/Windows/Fonts/simsun.ttc",
        ]
        for p in font_paths:
            if _os.path.exists(p):
                try:
                    return ImageFont.truetype(p, size)
                except Exception:  # noqa: S110
                    pass
        # 兜底：Pillow 10.1+ 的 load_default 支持 size，渲染出的字号才正常；
        # 更老的 Pillow 不接受该参数，退回无参调用。
        try:
            return ImageFont.load_default(size=size)
        except TypeError:
            return ImageFont.load_default()

    @staticmethod
    def _today_label() -> str:
        """页眉日期标签。

        格式串里不能带中文：Windows 上 strftime 会把格式串按 locale 编码，
        cp1252 下遇到 "\u77e5" 直接 UnicodeEncodeError，
        信息图生成在 Windows 上 100% 失败。
        """
        return datetime.now().strftime("%Y-%m-%d") + " | AI知识库"

    def _create_base(self) -> Image.Image:
        """创建画布"""
        img = Image.new("RGB", (self.w, self.h), self._color("bg"))
        return img

    def _header_bar(self, draw: ImageDraw.Draw, title: str, subtitle: str = ""):
        """顶部色带标题栏"""
        bar_h = int(self.h * 0.12)
        draw.rectangle([(0, 0), (self.w, bar_h)], fill=self._color("primary"))

        title_font = self._load_font(max(28, int(self.h * 0.05)))
        draw.text((int(self.w * 0.03), int(bar_h * 0.25)), title,
                   font=title_font, fill=self._color("white"))

        if subtitle:
            sub_font = self._load_font(max(14, int(self.h * 0.02)))
            draw.text((int(self.w * 0.03), int(bar_h * 0.65)),
                      subtitle, font=sub_font, fill=self._color("accent"))

    def _card(self, draw: ImageDraw.Draw, x: int, y: int,
              w: int, h: int, radius: int = 12):
        """圆角矩形卡片（用椭圆模拟）"""
        # 简化：直接画矩形（macOS Pillow 版本可能不支持 rounded_rect）
        draw.rectangle([(x, y), (x + w, y + h)], fill=self._color("bg2"))

    def _save(self, img: Image.Image, topic: str) -> str:
        buf = io.BytesIO()
        img.save(buf, format="PNG", quality=95)
        buf.seek(0)

        out_dir = INFO_DIR
        os.makedirs(out_dir, exist_ok=True)
        safe = "".join(c for c in topic if c.isalnum() or c in " _-").strip()[:20]
        safe = safe or "infographic"
        # 秒级时间戳下，同一秒内两次生成会写进同一个文件，前一张被静默覆盖
        filename = f"info_{safe}_{unique_stamp()}.png"
        filepath = os.path.join(out_dir, filename)
        with open(filepath, "wb") as f:
            f.write(buf.read())
        return filepath

    # ── 布局构建 ────────────────────────────────────────────────

    def build_article(self, title: str, sections: List[Dict]) -> str:
        """
        文章卡片布局
        sections: [{"heading": "标题", "body": "正文", "icon": "💡"}]
        """
        img = self._create_base()
        draw = ImageDraw.Draw(img)
        body_top = int(self.h * 0.13)
        footer_y = int(self.h * 0.93)

        self._header_bar(draw, title,
                         self._today_label())

        n = len(sections) or 1
        card_h = int((footer_y - body_top - (n - 1) * 10) / n)
        card_w = int(self.w * 0.92)
        card_x = int(self.w * 0.04)

        heading_font = self._load_font(max(16, int(self.h * 0.028)))
        body_font = self._load_font(max(13, int(self.h * 0.022)))

        for i, sec in enumerate(sections):
            cy = body_top + i * (card_h + 10)
            # 卡片背景
            self._card(draw, card_x, cy, card_w, card_h)
            # 左侧色条
            draw.rectangle(
                [(card_x, cy), (card_x + 5, cy + card_h)],
                fill=self._color("primary")
            )
            # 图标 + 标题
            icon = sec.get("icon", "▶")
            heading = sec.get("heading", "")
            y_text = cy + 10
            draw.text((card_x + 20, y_text), f"{icon} {heading}",
                      font=heading_font, fill=self._color("primary"))
            # 正文（不截断，让textwrap处理换行）
            body = sec.get("body", "")
            wrapped = "\n".join(textwrap.wrap(body, width=50))
            draw.text((card_x + 20, y_text + int(self.h * 0.04)),
                      wrapped[:500], font=body_font, fill=self._color("text2"))

        # 底部装饰线
        draw.line([(int(self.w * 0.05), footer_y),
                   (int(self.w * 0.95), footer_y)],
                  fill=self._color("divider"), width=1)

        return self._save(img, title)

    def build_timeline(self, title: str, items: List[Dict]) -> str:
        """
        时间线布局
        items: [{"time": "时间", "headline": "标题", "body": "描述"}]
        """
        img = self._create_base()
        draw = ImageDraw.Draw(img)
        body_top = int(self.h * 0.14)
        footer_y = int(self.h * 0.93)

        self._header_bar(draw, title,
                         self._today_label())

        line_y = int((body_top + footer_y) / 2)
        n = max(len(items), 1)
        spacing = int((self.w * 0.82) / (n + 1))

        # 主线
        draw.line([(int(self.w * 0.09), line_y),
                   (int(self.w * 0.91), line_y)],
                  fill=self._color("accent"), width=3)

        time_font = self._load_font(max(12, int(self.h * 0.02)))
        head_font = self._load_font(max(14, int(self.h * 0.025)))
        body_font = self._load_font(max(12, int(self.h * 0.018)))

        for i, item in enumerate(items):
            cx = int(self.w * 0.10) + (i + 1) * spacing
            is_top = (i % 2 == 0)
            dot_y = line_y

            # 圆点
            r = 8
            draw.ellipse([(cx - r, dot_y - r), (cx + r, dot_y + r)],
                         fill=self._color("primary"))

            # 连接线
            if is_top:
                draw.line([(cx, dot_y - r), (cx, int(body_top + 0.04 * self.h))],
                         fill=self._color("divider"), width=2)
                card_y = body_top
            else:
                draw.line([(cx, dot_y + r), (cx, int(footer_y - 0.04 * self.h))],
                         fill=self._color("divider"), width=2)
                card_y = int(footer_y - int(self.h * 0.18))

            # 卡片
            card_w = int(self.w * 0.18)
            card_h = int(self.h * 0.18)
            card_x = max(int(self.w * 0.02), cx - card_w // 2)
            self._card(draw, card_x, card_y, card_w, card_h)

            # 内容
            time_str = item.get("time", "")
            if time_str:
                draw.text((card_x + 8, card_y + 6),
                          time_str, font=time_font, fill=self._color("accent"))
            headline = item.get("headline", "")[:25]
            draw.text((card_x + 8, card_y + int(self.h * 0.05)),
                      headline, font=head_font, fill=self._color("text"))
            body = textwrap.fill(item.get("body", "")[:80], width=28)
            draw.text((card_x + 8, card_y + int(self.h * 0.11)),
                      body, font=body_font, fill=self._color("text2"))

        return self._save(img, title)

    def build_comparison(self, title: str,
                         left_title: str = "优势",
                         right_title: str = "劣势",
                         left_items: List[str] = None,
                         right_items: List[str] = None,
                         conclusion: str = "") -> str:
        """
        对比布局
        """
        left_items = left_items or []
        right_items = right_items or []

        img = self._create_base()
        draw = ImageDraw.Draw(img)
        body_top = int(self.h * 0.14)
        footer_y = int(self.h * 0.93)

        self._header_bar(draw, title, "")

        # 中心线
        cx = self.w // 2
        draw.line([(cx, body_top), (cx, footer_y)],
                  fill=self._color("divider"), width=2)

        # VS 圆
        vs_r = 22
        draw.ellipse([(cx - vs_r, line_y - vs_r if (line_y := int((body_top + footer_y) / 2)) - vs_r > 0 else 0),
                       (cx + vs_r, line_y + vs_r)],
                     fill=self._color("primary"))
        vs_font = self._load_font(18)
        draw.text((cx - 15, line_y - 10), "VS",
                  font=vs_font, fill=self._color("white"))

        col_w = int(self.w * 0.44)
        head_font = self._load_font(max(18, int(self.h * 0.035)))
        item_font = self._load_font(max(14, int(self.h * 0.024)))

        # 左栏标题
        draw.rectangle([(int(self.w * 0.02), body_top),
                        (int(self.w * 0.02) + col_w, body_top + 45)],
                       fill=self._color("secondary"))
        draw.text((int(self.w * 0.04), body_top + 8),
                  left_title, font=head_font, fill=self._color("white"))

        # 右栏标题
        draw.rectangle([(int(self.w * 0.54), body_top),
                        (int(self.w * 0.54) + col_w, body_top + 45)],
                       fill=self._color("secondary"))
        draw.text((int(self.w * 0.56), body_top + 8),
                  right_title, font=head_font, fill=self._color("white"))

        # 左栏内容
        y = body_top + 60
        for item in left_items[:8]:
            self._card(draw, int(self.w * 0.02), y, col_w, 35)
            draw.text((int(self.w * 0.04), y + 8),
                      f"✓ {item[:35]}", font=item_font, fill=self._color("text"))
            y += 42

        # 右栏内容
        y = body_top + 60
        for item in right_items[:8]:
            self._card(draw, int(self.w * 0.54), y, col_w, 35)
            draw.text((int(self.w * 0.56), y + 8),
                      f"✗ {item[:35]}", font=item_font, fill=self._color("text"))
            y += 42

        # 结论
        if conclusion:
            cy = footer_y - 40
            draw.rectangle([(int(self.w * 0.10), cy),
                            (int(self.w * 0.90), footer_y)],
                           fill=self._color("primary"))
            draw.text((self.w // 2 - len(conclusion) * 5, cy + 10),
                      conclusion[:60], font=item_font, fill=self._color("white"))

        return self._save(img, title)

    def build_stats(self, title: str, metrics: List[Dict],
                    subtitle: str = "") -> str:
        """
        统计卡片布局
        metrics: [{"label": "指标名", "value": "数值", "desc": "说明"}]
        """
        metrics = metrics or []
        img = self._create_base()
        draw = ImageDraw.Draw(img)

        self._header_bar(draw, title, subtitle)

        n = len(metrics) or 4
        card_w = int(self.w * 0.20)
        gap = int((self.w - n * card_w) / (n + 1))
        card_colors = [self.colors["primary"], self.colors["secondary"],
                       self.colors["accent"], self.colors["primary"]]

        body_top = int(self.h * 0.18)
        card_h = int(self.h * 0.65)

        val_font = self._load_font(max(36, int(self.h * 0.10)))
        label_font = self._load_font(max(14, int(self.h * 0.028)))
        desc_font = self._load_font(max(12, int(self.h * 0.020)))

        for i, m in enumerate(metrics):
            cx = gap + i * (card_w + gap)
            # 卡片背景
            self._card(draw, cx, body_top, card_w, card_h)
            # 顶部色条
            draw.rectangle([(cx, body_top), (cx + card_w, body_top + 8)],
                          fill=self._hex_to_rgb(
                              card_colors[i % len(card_colors)]))

            # 数值
            value = m.get("value", "—")
            draw.text((cx + 10, body_top + 30),
                      value[:10], font=val_font,
                      fill=self._hex_to_rgb(card_colors[i % len(card_colors)]))

            # 指标名
            label = m.get("label", "")
            draw.text((cx + 10, body_top + int(self.h * 0.30)),
                      label[:15], font=label_font, fill=self._color("text"))

            # 描述
            desc = m.get("desc", "")
            if desc:
                draw.text((cx + 10, body_top + int(self.h * 0.40)),
                          textwrap.fill(desc[:40], 18),
                          font=desc_font, fill=self._color("text2"))

        return self._save(img, title)

    # ── 主入口 ────────────────────────────────────────────────

    def render(self, title: str, layout: str = None,
               style: str = None, **kwargs) -> str:
        layout = layout or self.layout
        style = style or self.style

        # 更新配色
        self.colors = self.STYLE_COLORS.get(style, self.STYLE_COLORS["modern"])

        if layout == "timeline":
            return self.build_timeline(title, kwargs.get("items", []))
        elif layout == "comparison":
            return self.build_comparison(
                title,
                kwargs.get("left_title", "A"),
                kwargs.get("right_title", "B"),
                kwargs.get("left_items", []),
                kwargs.get("right_items", []),
                kwargs.get("conclusion", "")
            )
        elif layout == "stats":
            return self.build_stats(title, kwargs.get("metrics", []),
                                    kwargs.get("subtitle", ""))
        else:
            return self.build_article(title, kwargs.get("sections", []))


def generate_infographic(topic: str, layout: str = "article",
                          style: str = "modern",
                          llm_text: str = None,
                          sections: List[Dict] = None,
                          output_dir: str = INFO_DIR,
                          **kwargs) -> str:
    """便捷入口"""
    import re
    renderer = InfographicRenderer(style=style, layout=layout)

    if sections is None and llm_text:
        sections = []
        current_heading = "概述"
        current_body = []
        for line in llm_text.split("\n"):
            line = line.strip()
            if not line:
                continue
            m = re.match(r"^(#{1,3})\s+(.+)$", line)
            if m:
                if current_body:
                    sections.append({"heading": current_heading,
                                     "body": " ".join(current_body)})
                    current_body = []
                current_heading = m.group(2).strip()
                continue
            if line.startswith(("- ", "• ")):
                line = line[2:]
            current_body.append(line)
        if current_body:
            sections.append({"heading": current_heading,
                            "body": " ".join(current_body)})

    return renderer.render(title=topic, sections=sections or [],
                           layout=layout, style=style, **kwargs)
