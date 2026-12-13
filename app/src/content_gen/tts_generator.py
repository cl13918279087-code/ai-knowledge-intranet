"""
TTS / 播客生成器 - 基于 macOS say（100% 本地，无网络依赖）
将文本转化为语音音频（MP3），支持双人对话播客风格
"""
import asyncio
import json
import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
from config import OLLAMA_HOST, TTS_OUTPUT_DIR
TTS_DIR = str(TTS_OUTPUT_DIR)
OLLAMA_API_BASE = OLLAMA_HOST
import platform
import re
import shutil
import subprocess
import tempfile
import edge_tts
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Tuple

# ── 平台能力探测 ─────────────────────────────────────────────────────
# 主路径是 edge-tts（纯 Python，三平台一致）。macOS 的 `say` 只是离线兜底，
# Windows/Linux 上并不存在；`ffmpeg` 视安装情况而定。以前这些命令是裸调，
# 在非 macOS 上只会抛 FileNotFoundError 或静默产出空文件。
IS_DARWIN = platform.system() == "Darwin"
HAVE_SAY = IS_DARWIN and shutil.which("say") is not None  # env-scan-allow: 平台探测本身，就是要判断有没有 say
HAVE_FFMPEG = shutil.which("ffmpeg") is not None


def tts_backend_status() -> Dict[str, object]:
    """返回当前平台可用的 TTS 后端，供 /api/health 与排障使用。"""
    return {
        "platform": platform.system(),
        "edge_tts": True,  # 模块导入成功即视为可用（纯 Python 实现）
        "system_say": HAVE_SAY,
        "ffmpeg": HAVE_FFMPEG,
        "dialogue_supported": HAVE_FFMPEG,
    }


# 估算速度：中文约 5 字/秒
CHARS_PER_SECOND = 5.0

# macOS 内置中文音色（100% 本地）
NATIVE_VOICES = {
    # 女声
    "zh-CN-Xiaoxiao": "Meijia",      # 美佳，清晰自然（推荐女声）
    "zh-CN-Xiaoyi":   "Sandy",       # 桑迪，年轻女声
    "zh-CN-Yunxi":    "Tingting",    # 婷婷，女声（台湾）
    # 男声
    "zh-CN-Yunfei":   "Yu",          # 于，男声
    "zh-CN-Yunyang":  "Wang",        # 王，新闻男声
    # 英文（备用）
    "en-US-Jenny":    "Jenny",
    "en-US-Guy":      "Guy",
}

# 双人播客音色映射
HOST_VOICE  = "Meijia"    # 主持人（女声）
GUEST_VOICE = "Yu"       # 嘉宾（男声）


def clean_text_for_speech(text: str) -> str:
    """
    清洗文本：移除链接、Markdown格式、引用标记、邮箱、文件路径等
    仅保留适合朗读的自然语言内容
    """
    # 移除 URL（http/https 链接）
    # 右括号必须排除在 URL 字符集之外：否则 "![图](http://x/y.png)" 里的 ")"
    # 被当成 URL 的一部分吞掉，图片引用只剩一个光秃秃的 "!("。
    text = re.sub(r'https?://[^\s，。！？；、：（）()\[\]【】<>]+', '', text)
    # 先移除图片引用 ![xxx](url)，再移除普通链接：
    # 顺序反了的话，图片的 "![alt](url)" 会先被链接规则吃掉成 "alt"，留下 "!"。
    text = re.sub(r'!\[[^\]]*\]\([^)]*\)', '', text)
    # 移除 Markdown 链接文字 [xxx](url) → xxx
    # 这个正则必须有捕获组：原来写的是 \([^)]+\)（无捕获）却在替换函数里取
    # m.group(1)，遇到相对路径链接（如 [文档](./local/path)）会抛
    # IndexError: no such group，整个 TTS 生成直接失败。
    text = re.sub(r'\[([^\]]*)\]\([^)]*\)', lambda m: m.group(1), text)
    # 移除引用标记 [1] [2] [来源] 等
    text = re.sub(r'\[[^\]]{1,20}\]', '', text)
    # 移除邮箱地址
    text = re.sub(r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}', '', text)
    # 移除文件路径 /xxx/yyy/zzz
    text = re.sub(r'(?:/[a-zA-Z0-9_\-\.]+){2,}', '', text)
    # 移除 Windows 路径 C:\xxx
    text = re.sub(r'[A-Z]:\\(?:[^\n]{3,})', '', text)
    # 移除 Markdown 标题符号 ## ###
    text = re.sub(r'^#{1,6}\s+', '', text, flags=re.MULTILINE)
    # 移除 Markdown 加粗/斜体 **xxx** *xxx*
    text = re.sub(r'\*{1,3}([^*]+)\*{1,3}', r'\1', text)
    # 移除分隔线 ---
    text = re.sub(r'^---+$', '', text, flags=re.MULTILINE)
    # 移除多余的空白行（保留段落结构）
    text = re.sub(r'\n{3,}', '\n\n', text)
    # 清理行首行尾空白
    lines = [line.strip() for line in text.split('\n')]
    text = '\n'.join(line for line in lines if line)
    return text


def estimate_duration(text: str) -> float:
    """根据字符数估算朗读时长（秒）"""
    return max(1.0, len(text) / CHARS_PER_SECOND)


def text_to_srt(text: str, start_offset: float = 0.0) -> Tuple[List[Dict], str]:
    """
    将纯文本转换为 SRT 字幕数据

    策略：按句子（。！？）分割，每句为一条字幕
    估算每句时长，均等分配起始时间
    """
    # 按句子分割
    import re
    parts = re.split(r'(?<=[。！？；\n])', text)
    parts = [p.strip() for p in parts if p.strip()]

    if not parts:
        return [], ""

    total_duration = estimate_duration(text)
    per_part = total_duration / len(parts) if parts else 1.0

    subs = []
    for i, part in enumerate(parts):
        start = start_offset + i * per_part
        end = start + per_part + 0.1  # 加 100ms 缓冲
        subs.append({
            "index": i + 1,
            "start": _format_srt_time(start),
            "end": _format_srt_time(end),
            "text": part,
        })

    # 生成 SRT 文本
    srt_lines = []
    for s in subs:
        srt_lines.append(f"{s['index']}")
        srt_lines.append(f"{s['start']} --> {s['end']}")
        srt_lines.append(s['text'])
        srt_lines.append("")

    return subs, "\n".join(srt_lines)


def script_to_srt(script: List[Dict], start_offset: float = 0.0) -> Tuple[List[Dict], str]:
    """双人对话脚本 → SRT 字幕"""
    subs = []
    t = start_offset

    for line in script:
        role = line.get("role", "host")
        text = line.get("text", "")
        speaker = "主持人" if role == "host" else "嘉宾"

        if not text.strip():
            continue

        dur = estimate_duration(text)
        subs.append({
            "index": len(subs) + 1,
            "start": _format_srt_time(t),
            "end": _format_srt_time(t + dur + 0.1),
            "text": f"{speaker}：{text}",
        })
        t += dur + 0.3  # 300ms 停顿

    srt_lines = []
    for s in subs:
        srt_lines.append(str(s["index"]))
        srt_lines.append(f"{s['start']} --> {s['end']}")
        srt_lines.append(s['text'])
        srt_lines.append("")

    return subs, "\n".join(srt_lines)


def _format_vtt_time(seconds: float) -> str:
    """将秒数格式化为 VTT 时间码 HH:MM:SS.mmm"""
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int((seconds % 1) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def _format_srt_time(seconds: float) -> str:
    """将秒数格式化为 SRT 时间码 HH:MM:SS,mmm"""
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int((seconds % 1) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def generate_subtitle_vtt(text: str = None, script: list = None) -> str:
    """
    生成 WebVTT 字幕文件内容

    Args:
        text: 纯文本（单人说）
        script: 对话脚本 list[dict]（双人播客）

    Returns:
        VTT 格式字符串
    """
    lines = ["WEBVTT", ""]
    t = 0.0

    if text is not None:
        clean = clean_text_for_speech(text)
        parts = re.split(r'(?<=[。！？；\n])', clean)
        parts = [p.strip() for p in parts if p.strip()]
        dur = estimate_duration(clean)
        per_part = dur / len(parts) if parts else 1.0
        for part in parts:
            start = _format_vtt_time(t)
            end = _format_vtt_time(t + per_part + 0.1)
            lines.append(f"{start} --> {end}")
            lines.append(part)
            lines.append("")
            t += per_part + 0.3

    elif script is not None:
        for line in script:
            role = line.get("role", "host")
            speaker = "主持人" if role == "host" else "嘉宾"
            txt = line.get("text", "").strip()
            if not txt:
                continue
            dur_d = estimate_duration(txt)
            start = _format_vtt_time(t)
            end = _format_vtt_time(t + dur_d + 0.1)
            lines.append(f"{start} --> {end}")
            lines.append(f"{speaker}：{txt}")
            lines.append("")
            t += dur_d + 0.3

    return "\n".join(lines)


def _stereo_pan_filter(is_host: bool) -> str:
    """单声道转双声道时的声道滤镜。

    主持人只进左声道、嘉宾只进右声道——这是"双声道播客"的核心。
    旧实现两个分支返回同一个滤镜（都是 c0=c0|c1=c0），嘉宾被复制到正中间，
    听感上两个人挤在一起，声道分离等于没做。
    """
    vol = 0.9 if is_host else 0.8
    if is_host:
        return f"volume={vol},pan=stereo|c0=c0|c1=0"
    return f"volume={vol},pan=stereo|c0=0|c1=c0"


def _say_to_mp3(text: str, voice: str, output_path: str,
                rate: str = "+0%", pitch: str = "+0Hz") -> str:
    """
    Uses edge-tts (Microsoft neural network TTS) to convert text to MP3.
    Falls back to macOS say if edge-tts fails.
    """
    if os.path.exists(output_path):
        os.remove(output_path)

    # macOS voice name -> edge-tts actual voice
    EDGE_VOICE_MAP = {
        "Meijia":  "zh-CN-XiaoxiaoNeural",
        "Sandy":   "zh-CN-XiaoyiNeural",
        "Tingting":"zh-CN-YunjianNeural",
        "Yu":      "zh-CN-YunxiNeural",
        "Wang":    "zh-CN-YunyangNeural",
        "Zhiyu":   "zh-CN-YunxiaNeural",
        "Jenny":   "en-US-JennyNeural",
        "Guy":     "en-US-GuyNeural",
    }
    edge_voice = EDGE_VOICE_MAP.get(voice, "zh-CN-XiaoxiaoNeural")

    # Try edge-tts first (neural network, much more natural)
    try:
        asyncio.run(
            edge_tts.Communicate(text, edge_voice, rate=rate, pitch=pitch)
            .save(output_path)
        )
        if os.path.exists(output_path):
            return output_path
    except Exception:  # noqa: S110
        pass

    # Fallback: macOS say (AIFF -> MP3)
    # 非 macOS 没有 `say`，直接放弃兜底而不是抛 FileNotFoundError；
    # 没有 ffmpeg 也无法从 AIFF 转 MP3，同样视为不可用。
    if not (HAVE_SAY and HAVE_FFMPEG):
        return None
    aiff_path = output_path + ".aiff"
    for p in [aiff_path, output_path]:
        if os.path.exists(p):
            os.remove(p)
    cmd = ["say", "-v", voice, "-o", aiff_path, "--", text]  # env-scan-allow: macOS 专属兜底，调用前已由 HAVE_SAY 守卫
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=60)
        if r.returncode == 0 and os.path.exists(aiff_path):
            r2 = subprocess.run([
                "ffmpeg", "-y", "-i", aiff_path,
                "-codec:a", "libmp3lame", "-b:a", "128k", output_path
            ], capture_output=True, timeout=30)
            if os.path.exists(aiff_path):
                os.remove(aiff_path)
            if r2.returncode == 0:
                return output_path
    except Exception:  # noqa: S110
        pass
    return None




class TTSRenderer:
    """
    TTS 渲染器，使用 macOS say（100% 本地，无网络）

    支持：
    - 单人播报（TTS 单流）
    - 双人对话播客（两路 TTS，模拟 NotebookLM 播客风格）
    - 直接文本或结构化对话脚本
    """

    VOICES = {
        # 兼容 edge-tts 音色名 → macOS 本地音色
        "zh-CN-Xiaoxiao":  "Meijia",
        "zh-CN-Xiaoyi":    "Sandy",
        "zh-CN-Yunxi":     "Tingting",
        "zh-CN-Yunyang":   "Wang",
        "zh-CN-Yunfei":    "Yu",
        "zh-CN-Yunxia":    "Zhiyu",
        "en-US-Jenny":     "Jenny",
        "en-US-Guy":       "Guy",
    }

    def __init__(self, voice: str = "Meijia",
                 rate: str = "+0%", pitch: str = "+0Hz",
                 volume: str = "+0%"):
        # 兼容 edge-tts 音色名
        self.voice = self.VOICES.get(voice, voice)
        self.rate = rate
        self.pitch = pitch
        self.volume = volume

    def synthesize(self, text: str, output_path: str | None = None,
                   voice: str | None = None,
                   srt_output_path: str | None = None) -> str:
        """
        同步入口：文本 → MP3 文件 + 可选 SRT 字幕
        """
        if output_path is None:
            os.makedirs(TTS_DIR, exist_ok=True)
            # 秒级时间戳会让同一秒内的两次合写进同一个文件（后一个覆盖前一个），
             # 用户拿到的第一条音频变成第二条内容。
            safe = f"tts_{datetime.now().strftime('%H%M%S_%f')}.mp3"
            output_path = os.path.join(TTS_DIR, safe)

        # 清洗文本
        clean = clean_text_for_speech(text)

        resolved_voice = self.VOICES.get(voice, voice) if voice else self.voice
        result = _say_to_mp3(clean, resolved_voice, output_path,
                             self.rate, self.pitch)

        if result is None:
            raise RuntimeError(f"TTS 合成失败（voice={resolved_voice}）")

        # 生成字幕
        if srt_output_path:
            _, srt_content = text_to_srt(clean)
            with open(srt_output_path, 'w', encoding='utf-8') as f:
                f.write(srt_content)

        return output_path

    def synthesize_to_bytes(self, text: str, voice: str | None = None) -> bytes:
        """文本 → MP3 字节流"""
        clean = clean_text_for_speech(text)
        resolved_voice = self.VOICES.get(voice, voice) if voice else self.voice

        # 写入临时文件再读回来
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f:
            tmp_path = f.name

        try:
            result = _say_to_mp3(clean, resolved_voice, tmp_path,
                                 self.rate, self.pitch)
            if result is None:
                raise RuntimeError("TTS 合成失败")
            with open(tmp_path, "rb") as f:
                return f.read()
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    # ── 双人播客生成 ──────────────────────────────────────────

    def synthesize_dialogue(self, script: List[Dict],
                             output_path: str | None = None,
                             srt_output_path: str | None = None) -> str:
        """
        Generates a stereo podcast MP3: host on LEFT channel, guest on RIGHT channel.
        Uses edge-tts for natural prosody. Falls back to macOS say on failure.
        """
        if output_path is None:
            os.makedirs(TTS_DIR, exist_ok=True)
            output_path = f"{TTS_DIR}/podcast_{datetime.now().strftime('%H%M%S_%f')}.mp3"

        # 不许原地改调用方传进来的 script：`synthesize_dialogue_to_bytes` 之后
        # 调用方再拿 script 去生成字幕/日志，看到的是被清洗过的文本，
        # 而且第二次调用会二次清洗（把残留符号再削一遍）。
        script = [
            {**line, "text": clean_text_for_speech(line["text"])} if "text" in line else dict(line)
            for line in script
        ]

        EDGE_MAP = {
            HOST_VOICE:  "zh-CN-XiaoxiaoNeural",
            GUEST_VOICE: "zh-CN-YunxiNeural",
        }
        # 后续的声道分离/拼接/响度归一化全部依赖 ffmpeg；
        # Windows/Linux 未安装时应在入口就说清楚，而不是生成半截文件。
        if not HAVE_FFMPEG:
            # 声道分离/拼接/响度归一化全都依赖 ffmpeg。缺依赖时必须明确失败：
            # 原来这里 return None，调用方会拿到一个"成功但没有文件"的响应。
            raise RuntimeError("未安装 ffmpeg，无法生成双人播客（需要 ffmpeg 做声道分离与拼接）")
        left_voice  = EDGE_MAP.get(HOST_VOICE,  "zh-CN-XiaoxiaoNeural")
        right_voice = EDGE_MAP.get(GUEST_VOICE, "zh-CN-YunxiNeural")
        PYTHON_BIN = os.environ.get("AIKB_PYTHON", sys.executable)

        # 中间文件放在本次调用私有的临时目录里。
        # 旧实现用 TTS_DIR 下的固定名（tts_s_0.mp3 / tts_w_0.wav / tts_concat.txt），
        # 两个用户同时点"生成播客"就会互相覆盖对方的片段：
        # 拼出来的音频里前半段是 A 的内容、后半段是 B 的，而且两边都"成功"。
        os.makedirs(TTS_DIR, exist_ok=True)
        work_dir = tempfile.mkdtemp(prefix="podcast_", dir=TTS_DIR)

        def mk_voice(text, voice, out_path):
            code = f"import asyncio,edge_tts; asyncio.run(edge_tts.Communicate({repr(text)},{repr(voice)}).save({repr(out_path)}))"
            r = subprocess.run([PYTHON_BIN, "-c", code], capture_output=True, timeout=30)  # noqa: F841
            return os.path.exists(out_path)

        try:
            # Generate each segment as mono MP3
            segs = []
            for i, line in enumerate(script):
                role = line.get("role", "host")
                text = line.get("text", "").strip()
                if not text:
                    continue
                voice = left_voice if role == "host" else right_voice
                mp3   = os.path.join(work_dir, f"seg_{i}.mp3")
                ok    = mk_voice(text, voice, mp3)
                if not ok and HAVE_SAY and HAVE_FFMPEG:
                    aiff = os.path.join(work_dir, f"seg_{i}.aiff")
                    rv   = HOST_VOICE if role == "host" else GUEST_VOICE
                    subprocess.run(["say", "-v", rv, "-o", aiff, "--", text],  # env-scan-allow: 同上，已由 HAVE_SAY 守卫
                                   capture_output=True, timeout=60)
                    if os.path.exists(aiff):
                        subprocess.run(["ffmpeg", "-y", "-i", aiff,
                                       "-codec:a", "libmp3lame", "-b:a", "128k", mp3],
                                       capture_output=True, timeout=30)
                        os.remove(aiff)
                if os.path.exists(mp3):
                    segs.append((i, role, mp3))

            if not segs:
                raise RuntimeError("所有语音片段均合成失败，未生成音频")

            # Convert each mono MP3 → stereo WAV (48kHz), with volume + stereo pan
            # host→left only, guest→right only (zero the opposite channel)
            stereo_wavs = []
            for i, role, mp3 in sorted(segs):
                wav = os.path.join(work_dir, f"stereo_{i}.wav")
                # mono input → stereo output
                # host: pan left, guest: pan right
                is_host = role == "host"
                filter_str = _stereo_pan_filter(is_host)
                r = subprocess.run([  # noqa: F841
                    "ffmpeg", "-y", "-i", mp3,
                    "-af", filter_str,
                    "-ar", "48000", "-ac", "2", wav
                ], capture_output=True, timeout=30)
                if os.path.exists(wav):
                    stereo_wavs.append((role, wav))

            if not stereo_wavs:
                raise RuntimeError("语音片段转双声道失败，未生成音频")

            # Concatenate all stereo WAVs
            concat_list = os.path.join(work_dir, "concat.txt")
            with open(concat_list, "w", encoding="utf-8") as f:
                for _, wav in stereo_wavs:
                    f.write(f"file '{wav}'\n")

            concat_wav = os.path.join(work_dir, "concat.wav")
            subprocess.run([
                "ffmpeg", "-y", "-f", "concat", "-safe", "0",
                "-i", concat_list,
                "-ar", "48000", "-ac", "2", concat_wav
            ], capture_output=True, timeout=60)

            # Normalize loudness and encode as MP3
            if os.path.exists(concat_wav):
                subprocess.run([
                    "ffmpeg", "-y", "-i", concat_wav,
                    "-af", "loudnorm=I=-16:LRA=11:TP=-1.5",
                    "-codec:a", "libmp3lame", "-b:a", "128k",
                    output_path
                ], capture_output=True, timeout=60)
                os.remove(concat_wav)

            if not os.path.exists(output_path):
                raise RuntimeError("音频编码失败，未生成文件")

            if srt_output_path:
                _, srt_content = script_to_srt(script)
                with open(srt_output_path, 'w', encoding='utf-8') as f:
                    f.write(srt_content)

            return output_path
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    def synthesize_dialogue_to_bytes(self, script: List[Dict]) -> bytes:
        """双人对话脚本 → MP3 字节流（不修改入参）"""
        # 清洗交给 synthesize_dialogue 内部处理，这里不要动调用方的 list。

        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f:
            tmp_path = f.name

        try:
            self.synthesize_dialogue(script, tmp_path)
            with open(tmp_path, "rb") as f:
                return f.read()
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    # ── 从 LLM 文本生成播客脚本 ──────────────────────────────

    def script_from_text(self, llm_text: str,
                           host_name: str = "主持人",
                           guest_name: str = "专家",
                           num_turns: int = 6) -> List[Dict]:
        """
        将 LLM 生成的长文本自动转换为双人对话脚本
        """
        paragraphs = re.split(r"\n(?=##?\s)", llm_text)
        paragraphs = [p.strip() for p in paragraphs if p.strip()]

        script = []
        role_cycle = ["host", "guest", "guest", "host"]

        script.append({
            "role": "host",
            "text": f"{guest_name}你好，很高兴今天和你一起探讨这个话题。"
        })

        for i, para in enumerate(paragraphs[:num_turns * 2]):
            role = role_cycle[i % len(role_cycle)]
            speaker = host_name if role == "host" else guest_name  # noqa: F841

            text = para.strip()
            if len(text) > 300:
                for j in range(len(text) - 1, 200, -1):
                    if text[j] in "。！？；":
                        text = text[:j + 1]
                        break

            script.append({"role": role, "text": text})

        script.append({
            "role": "host",
            "text": f"好的，感谢{guest_name}的分享，今天的讨论就到这里。各位听众，我们下期再见。"
        })

        return script

    # ── 获取可用音色列表 ────────────────────────────────────

    def generate_dialogue_with_llm(self, llm_text: str,
                                    host_name: str = "主持人",
                                    guest_name: str = "专家",
                                    num_turns: int = 6) -> List[Dict]:
        """
        Uses LLM to generate a genuine debate-style dialogue with deep discussion.
        Fallback: structured template-based script if LLM fails.
        """
        import urllib.error

        # ── Stage 1: generate debate outline ─────────────────────
        outline_prompt = f"""你是一个专业金融科技研究员。请根据以下内容，找出3个最具争议性的话题点。

内容：
{llm_text[:3000]}

请以JSON数组格式输出（严格JSON，不要解释）：
[
  {{"angle": "话题角度名称", "controversy": "争议焦点描述", "viewpoint": "专家的核心观点（要有数据或具体案例支撑）"}},
  ...共3条
]
严格只输出JSON数组。"""

        outline_payload = json.dumps({
            "model": "qwen2.5:1.5b",
            "prompt": outline_prompt,
            "options": {"temperature": 0.8}
        }).encode()
        req = urllib.request.Request(  # noqa: S310
            OLLAMA_API_BASE + "/api/generate",
            data=outline_payload,
            headers={"Content-Type": "application/json"}
        )

        angles = None
        with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310
            body = r.read().decode()
            parts = []
            for line in body.split("\n"):
                if line.strip():
                    try:
                        p = json.loads(line).get("response", "")
                        if p:
                            parts.append(p)
                    except Exception:  # noqa: S110
                        pass
            raw_outline = "".join(parts).strip()

        # Parse outline
        m = re.search(r"\[[\s\S]*?\]", raw_outline)
        if m:
            try:
                angles = json.loads(m.group(0))
                if not isinstance(angles, list):
                    angles = None
            except Exception:
                angles = None

        # ── Stage 2: generate full dialogue ──────────────────────
        dialogue_prompt = f"""你是一个专业播客策划，擅长设计有深度、有观点碰撞的双人对话脚本。

## 话题背景
{llm_text[:4000]}

## 辩论角度（已生成）
{json.dumps(angles[:3], ensure_ascii=False, indent=2) if angles else "无预设角度，请自由发挥"}

## 对话结构要求
请生成一段精彩的{num_turns}轮辩论对话，共12-16条发言。

每轮格式：
  第1步：主持人提出一个有深度的问题（追问、质疑或不同角度）（80-200字）
  第2步：专家给出有数据/案例支撑的观点，观点鲜明，有时与主流相反（100-250字）
  第3步：主持人追问或提出反驳（50-150字）
  第4步：专家进一步阐述或反转观点（80-200字）

## 重要规则
1. 禁止空洞的"这个问题很好"这类客套话
2. 每条发言必须包含具体信息：数据、案例、机制原理或真实争议
3. 专家要敢于提出与常识不同的观点，并给出逻辑支撑
4. 对话要有真正的观点碰撞和思想交锋，不是简单的一问一答
5. 最后一条必须是主持人总结，收尾有力

## 输出格式（严格JSON数组）
[
  {{"role": "host", "text": "第1条发言内容"}},
  {{"role": "guest", "text": "第2条发言内容"}},
  ...共12-16条
]
严格只输出JSON数组，不要任何其他内容。"""

        dialogue_payload = json.dumps({
            "model": "qwen2.5:1.5b",
            "prompt": dialogue_prompt,
            "options": {"temperature": 0.85}
        }).encode()
        req2 = urllib.request.Request(  # noqa: S310
            OLLAMA_API_BASE + "/api/generate",
            data=dialogue_payload,
            headers={"Content-Type": "application/json"}
        )

        with urllib.request.urlopen(req2, timeout=120) as r:  # noqa: S310
            body = r.read().decode()
            parts = []
            for line in body.split("\n"):
                if line.strip():
                    try:
                        p = json.loads(line).get("response", "")
                        if p:
                            parts.append(p)
                    except Exception:  # noqa: S110
                        pass
            raw = "".join(parts).strip()

        script = None
        m = re.search(r"\[[\s\S]*?\]\s*```", raw)
        if m:
            try:
                script = json.loads(m.group(0))
            except Exception:  # noqa: S110
                pass

        # Fallback: iterative parse
        if not script:
            for start_idx in range(len(raw)):
                if raw[start_idx] == "[":
                    for end_idx in range(len(raw), start_idx, -1):
                        try:
                            data = json.loads(raw[start_idx:end_idx])
                            if isinstance(data, list) and len(data) >= 6:
                                script = data
                                break
                        except Exception:  # noqa: S110
                            pass
                    if script:
                        break

        # Fallback: structured template if all parsing fails
        if not script or not isinstance(script, list) or len(script) < 6:
            script = self._fallback_script(llm_text, host_name, guest_name, num_turns)

        # Clean and validate
        cleaned = []
        for entry in script:
            if isinstance(entry, dict) and entry.get("role") in ("host", "guest") and entry.get("text"):
                entry["text"] = clean_text_for_speech(entry["text"])
                cleaned.append(entry)

        return cleaned if len(cleaned) >= 6 else self._fallback_script(
            llm_text, host_name, guest_name, num_turns)

    def _fallback_script(self, llm_text: str,
                         host_name: str, guest_name: str,
                         num_turns: int) -> List[Dict]:
        """Structured fallback when LLM fails"""
        import urllib.error

        prompt = f"""根据以下内容，设计一段{min(num_turns, 6)}轮深度对话。

内容：{llm_text[:4000]}

要求：
1. 每轮包含：主持人问题（80-150字）+ 专家回答（100-200字）
2. 专家回答要有具体数据、案例或机制原理
3. 禁止客套话，每句话都有信息量
4. 最后主持人总结

输出JSON数组格式：
[
  {{"role": "host", "text": "..."}},
  {{"role": "guest", "text": "..."}},
  ...共{min(num_turns*2, 12)}条以上
]
严格只输出JSON。"""

        payload = json.dumps({
            "model": "qwen2.5:1.5b",
            "prompt": prompt,
            "options": {"temperature": 0.7}
        }).encode()
        req = urllib.request.Request(  # noqa: S310
            OLLAMA_API_BASE + "/api/generate",
            data=payload,
            headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=90) as r:  # noqa: S310
            body = r.read().decode()
            parts = []
            for line in body.split("\n"):
                if line.strip():
                    try:
                        p = json.loads(line).get("response", "")
                        if p:
                            parts.append(p)
                    except Exception:  # noqa: S110
                        pass
            raw = "".join(parts).strip()

        script = None
        m = re.search(r"\[[\s\S]*?\]\s*```", raw)
        if m:
            try:
                script = json.loads(m.group(0))
            except Exception:  # noqa: S110
                pass

        if not script:
            for s in range(len(raw)):
                if raw[s] == "[":
                    for e in range(len(raw), s, -1):
                        try:
                            data = json.loads(raw[s:e])
                            if isinstance(data, list) and len(data) >= 4:
                                script = data
                                break
                        except Exception:  # noqa: S110
                            pass
                    if script:
                        break

        if not script or len(script) < 4:
            # Last resort: split text into sentences
            import re as re2
            sents = re2.split(r"[。！？]", llm_text)
            sents = [s.strip() for s in sents if len(s.strip()) > 10][:8]
            script = []
            for i, s in enumerate(sents):
                role = "host" if i % 2 == 0 else "guest"
                script.append({"role": role, "text": s + "。"})

        cleaned = []
        for entry in script:
            if isinstance(entry, dict) and entry.get("role") in ("host", "guest") and entry.get("text"):
                entry["text"] = clean_text_for_speech(entry["text"])
                cleaned.append(entry)

        return cleaned if len(cleaned) >= 4 else [
            {"role": "host", "text": f"大家好，今天我们讨论：{llm_text[:50]}"},
            {"role": "guest", "text": llm_text[:200]},
            {"role": "host", "text": "这个问题怎么看？"},
            {"role": "guest", "text": llm_text[200:400] if len(llm_text) > 200 else llm_text},
        ]


    @staticmethod
    def list_voices(lang: str = "zh-CN") -> List[Dict]:
        """列出支持的所有本地音色"""
        # 旧实现把同一个条件写了两遍（`lang == "zh-CN" or lang == "zh-CN"`），
        # 于是 `list_voices("en-US")` 恒返回空列表——尽管 VOICES 里明明有英文音色，
        # 前端切到英文就只剩一个空下拉框。这里按 locale 前缀过滤。
        prefix = (lang or "zh-CN").split("-")[0]
        female = {"Meijia", "Sandy", "Tingting"}
        all_voices = []
        for edge_name, macos_name in TTSRenderer.VOICES.items():
            if not edge_name.startswith(prefix + "-"):
                continue
            all_voices.append({
                "name": edge_name,
                "short_name": edge_name,
                "gender": "Female" if macos_name in female else "Male",
                "locale": edge_name.rsplit("-", 1)[0],
                "local": True,
            })
        return all_voices


def generate_tts(text: str = None, script: List[Dict] = None,
                  mode: str = "single",
                  voice: str = "Meijia",
                  output_dir: str = TTS_DIR,
                  with_subtitle: bool = False) -> Dict:
    """
    便捷入口
    """
    os.makedirs(output_dir, exist_ok=True)
    renderer = TTSRenderer(voice=voice)
    ts = datetime.now().strftime('%H%M%S_%f')

    if mode == "dialogue" and script:
        mp3_name = f"podcast_{ts}.mp3"
        mp3_path = os.path.join(output_dir, mp3_name)
        srt_path = None
        if with_subtitle:
            srt_path = os.path.join(output_dir, f"podcast_{ts}.srt")
        # 合成失败必须以 error 形式返回：返回空路径会让上层把"没有文件"
        # 当成成功，用户点下载才发现是空的。
        try:
            mp3_result = renderer.synthesize_dialogue(
                script, mp3_path, srt_output_path=srt_path)
        except Exception as exc:  # noqa: BLE001
            return {"error": f"TTS 合成失败: {exc}"}
        if not mp3_result or not os.path.exists(mp3_result):
            return {"error": "TTS 合成失败：未生成音频文件"}
        result = {"mp3": mp3_result}
        if srt_path and os.path.exists(srt_path):
            result["srt"] = srt_path
        return result

    elif mode == "single" and text:
        mp3_name = f"tts_{ts}.mp3"
        mp3_path = os.path.join(output_dir, mp3_name)
        srt_path = None
        if with_subtitle:
            srt_path = os.path.join(output_dir, f"tts_{ts}.srt")
        try:
            mp3_result = renderer.synthesize(text, mp3_path, srt_output_path=srt_path)
        except Exception as exc:  # noqa: BLE001
            return {"error": f"TTS 合成失败: {exc}"}
        if not mp3_result or not os.path.exists(mp3_result):
            return {"error": "TTS 合成失败：未生成音频文件"}
        result = {"mp3": mp3_result}
        if srt_path and os.path.exists(srt_path):
            result["srt"] = srt_path
        return result

    else:
        raise ValueError("必须提供 text（mode=single）或 script（mode=dialogue）")

