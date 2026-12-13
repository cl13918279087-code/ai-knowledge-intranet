# -*- coding: utf-8 -*-
"""TTS 生成器自测。

这一层的失败方式极其统一：**假装成功**。合成失败时返回一个"路径"，
上层据此回报 ok，用户下载才发现是空文件。所以用例重点是
"失败时必须报出来，而且不能凭空造出文件"。
"""
import os

import pytest

import content_gen.tts_generator as T


# ---------- 文本清洗 ----------

def test_clean_removes_relative_markdown_link_without_crashing():
    """旧实现的链接正则没有捕获组却在替换函数里取 group(1)，
    遇到相对路径链接直接抛 IndexError，整个 TTS 生成不可用。"""
    out = T.clean_text_for_speech("见 [文档](./local/path) 的说明")
    assert "文档" in out
    assert "./local/path" not in out
    assert "(" not in out


def test_clean_removes_image_markdown_completely():
    out = T.clean_text_for_speech("看图 ![架构图](http://example.com/y.png) 继续")
    assert "架构图" not in out
    assert "!(" not in out
    assert "继续" in out


def test_clean_keeps_link_text_and_drops_url():
    out = T.clean_text_for_speech("参考 [规范](https://example.com/spec) 内容")
    assert "规范" in out
    assert "https" not in out


def test_clean_removes_email_and_paths():
    out = T.clean_text_for_speech("联系 a.b@example.com 或看 /var/log/app/x.log")
    assert "a.b@example.com" not in out
    assert "/var/log/app/x.log" not in out


def test_clean_removes_markdown_emphasis_and_headings():
    out = T.clean_text_for_speech("## 标题\n**重点** 与 *次要*")
    assert "#" not in out
    assert "**" not in out
    assert "重点" in out and "次要" in out


def test_clean_collapses_blank_lines():
    out = T.clean_text_for_speech("第一段\n\n\n\n第二段")
    assert out == "第一段\n第二段"


def test_clean_of_plain_text_is_unchanged():
    assert T.clean_text_for_speech("普通的一句话。") == "普通的一句话。"


# ---------- 时长与时间码 ----------

def test_estimate_duration_has_a_floor_of_one_second():
    assert T.estimate_duration("短") == 1.0
    assert T.estimate_duration("一" * 50) == pytest.approx(10.0)


def test_format_time_codes():
    assert T._format_srt_time(0) == "00:00:00,000"
    assert T._format_srt_time(3661.5) == "01:01:01,500"
    assert T._format_vtt_time(3661.5) == "01:01:01.500"


# ---------- 字幕 ----------

def test_text_to_srt_splits_by_sentence():
    subs, srt = T.text_to_srt("第一句。第二句！第三句？")
    assert len(subs) == 3
    assert [s["index"] for s in subs] == [1, 2, 3]
    assert "第一句" in srt
    assert "-->" in srt


def test_text_to_srt_respects_start_offset():
    subs, _ = T.text_to_srt("一句话。", start_offset=5.0)
    assert subs[0]["start"] == "00:00:05,000"


def test_text_to_srt_empty_text_returns_nothing():
    assert T.text_to_srt("") == ([], "")


def test_script_to_srt_labels_speakers_and_skips_empty():
    subs, srt = T.script_to_srt([
        {"role": "host", "text": "大家好"},
        {"role": "guest", "text": "  "},
        {"role": "guest", "text": "很高兴来到这里"},
    ])
    assert len(subs) == 2
    assert subs[0]["text"].startswith("主持人：")
    assert subs[1]["text"].startswith("嘉宾：")
    assert "很高兴来到这里" in srt


def test_generate_subtitle_vtt_from_text():
    vtt = T.generate_subtitle_vtt(text="第一句。第二句。")
    assert vtt.startswith("WEBVTT")
    assert vtt.count("-->") == 2


def test_generate_subtitle_vtt_from_script():
    vtt = T.generate_subtitle_vtt(script=[{"role": "host", "text": "开场"}, {"role": "guest", "text": "回应"}])
    assert "主持人：开场" in vtt
    assert "嘉宾：回应" in vtt


def test_generate_subtitle_vtt_without_input_is_empty():
    assert T.generate_subtitle_vtt() == "WEBVTT\n"


# ---------- 后端状态 ----------

def test_backend_status_reports_capabilities():
    status = T.tts_backend_status()
    for key in ("platform", "edge_tts", "system_say", "ffmpeg", "dialogue_supported"):
        assert key in status


# ---------- 声道分离 ----------

def test_stereo_pan_separates_host_and_guest():
    """嘉宾必须真的进右声道。两个分支返回同一个滤镜时，声道分离等于没做。"""
    host = T._stereo_pan_filter(True)
    guest = T._stereo_pan_filter(False)
    assert host != guest
    assert "c1=0" in host      # 主持人只保留左声道
    assert "c0=0" in guest     # 嘉宾只保留右声道


# ---------- 合成状态机（桩掉真实音频合成） ----------

def test_synthesize_writes_audio_and_subtitle(tmp_path, monkeypatch):
    out = tmp_path / "a.mp3"
    srt = tmp_path / "a.srt"

    def _fake(text, voice, output_path, rate="+0%", pitch="+0Hz"):
        with open(output_path, "wb") as f:
            f.write(b"ID3")
        return output_path

    monkeypatch.setattr(T, "_say_to_mp3", _fake, raising=False)
    path = T.TTSRenderer().synthesize("你好", str(out), srt_output_path=str(srt))

    assert path == str(out)
    assert out.exists()
    assert srt.exists() and srt.read_text(encoding="utf-8").strip()


def test_synthesize_raises_when_backend_produces_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(T, "_say_to_mp3", lambda *a, **k: None, raising=False)
    with pytest.raises(RuntimeError):
        T.TTSRenderer().synthesize("你好", str(tmp_path / "b.mp3"))


def test_synthesize_dialogue_without_ffmpeg_must_fail(tmp_path, monkeypatch):
    """缺 ffmpeg 时返回 None 会让上层报"成功"，必须是异常。"""
    monkeypatch.setattr(T, "HAVE_FFMPEG", False, raising=False)
    with pytest.raises(RuntimeError):
        T.TTSRenderer().synthesize_dialogue(
            [{"role": "host", "text": "开场"}], str(tmp_path / "p.mp3")
        )


def test_generate_tts_single_returns_error_instead_of_empty_path(tmp_path, monkeypatch):
    monkeypatch.setattr(T, "_say_to_mp3", lambda *a, **k: None, raising=False)
    result = T.generate_tts(text="你好", mode="single", output_dir=str(tmp_path))
    assert "error" in result
    assert "mp3" not in result


def test_generate_tts_single_success_includes_existing_file(tmp_path, monkeypatch):
    def _fake(text, voice, output_path, rate="+0%", pitch="+0Hz"):
        with open(output_path, "wb") as f:
            f.write(b"ID3")
        return output_path

    monkeypatch.setattr(T, "_say_to_mp3", _fake, raising=False)
    result = T.generate_tts(text="你好", mode="single", output_dir=str(tmp_path), with_subtitle=True)

    assert "error" not in result
    assert os.path.exists(result["mp3"])
    assert os.path.exists(result["srt"])


def test_generate_tts_dialogue_failure_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(T, "HAVE_FFMPEG", False, raising=False)
    result = T.generate_tts(
        script=[{"role": "host", "text": "开场"}], mode="dialogue", output_dir=str(tmp_path)
    )
    assert "error" in result
    assert "mp3" not in result


def test_generate_tts_requires_text_or_script(tmp_path):
    with pytest.raises(ValueError):
        T.generate_tts(mode="single", output_dir=str(tmp_path))
    with pytest.raises(ValueError):
        T.generate_tts(mode="dialogue", output_dir=str(tmp_path))
