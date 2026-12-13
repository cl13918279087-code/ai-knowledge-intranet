# -*- coding: utf-8 -*-
"""TTS 生成器：并发临时文件隔离、入参不被改写、音色列表过滤。"""
import ast
import os
import re

import pytest

import content_gen.tts_generator as T


def _fake_run_factory(fail_concat=False):
    """模拟 ffmpeg / edge-tts 子进程：把该产出的文件真的写出来。

    分段语音是 `python -c "...save('/path')"` 生成的，输出路径藏在代码串里，
    所以要从 `.save(...)` 的参数里取；ffmpeg 的输出路径就是最后一个参数。
    """
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(list(cmd))

        class R:
            returncode = 0

        target = None
        if cmd and cmd[0] == "ffmpeg":
            if not (fail_concat and "concat" in " ".join(cmd)):
                target = cmd[-1]
        elif cmd and ".save(" in cmd[-1]:
            m = re.search(r"\.save\((.+)\)\)\s*$", cmd[-1])
            if m:
                target = ast.literal_eval(m.group(1))
        if target:
            with open(target, "w", encoding="utf-8") as f:
                f.write("x")
        return R()

    fake_run.calls = calls
    return fake_run


# ---------- 并发隔离 ----------

def test_dialogue_uses_private_workdir_and_cleans_up(tmp_path, monkeypatch):
    """两个并发播客请求不能共用 TTS_DIR 下的固定文件名。"""
    monkeypatch.setattr(T, "TTS_DIR", str(tmp_path))
    monkeypatch.setattr(T, "HAVE_FFMPEG", True)
    monkeypatch.setattr(T, "subprocess", type("S", (), {"run": staticmethod(_fake_run_factory())}))

    seen_dirs = []

    def fake_mkdtemp(prefix="podcast_", dir=None):
        d = tmp_path / f"{prefix}{len(seen_dirs)}"
        d.mkdir()
        seen_dirs.append(str(d))
        return str(d)

    monkeypatch.setattr(T.tempfile, "mkdtemp", fake_mkdtemp)

    script = [{"role": "host", "text": "你好"}, {"role": "guest", "text": "你好啊"}]
    out = tmp_path / "out.mp3"
    T.TTSRenderer().synthesize_dialogue(script, str(out))

    assert len(seen_dirs) == 1
    # 中间文件都写进私有目录，且成功后整目录被回收
    assert not os.path.exists(seen_dirs[0])
    assert sorted(os.listdir(tmp_path)) == ["out.mp3"]


def test_two_dialogue_runs_do_not_share_temp_files(tmp_path, monkeypatch):
    monkeypatch.setattr(T, "TTS_DIR", str(tmp_path))
    monkeypatch.setattr(T, "HAVE_FFMPEG", True)
    monkeypatch.setattr(T, "subprocess", type("S", (), {"run": staticmethod(_fake_run_factory())}))

    dirs = []
    real_mkdtemp = T.tempfile.mkdtemp

    def spy(**kwargs):
        d = real_mkdtemp(**kwargs)
        dirs.append(d)
        return d

    monkeypatch.setattr(T.tempfile, "mkdtemp", spy)

    script = [{"role": "host", "text": "a"}]
    r = T.TTSRenderer()
    r.synthesize_dialogue(script, str(tmp_path / "a.mp3"))
    r.synthesize_dialogue(script, str(tmp_path / "b.mp3"))

    assert len(dirs) == 2
    assert dirs[0] != dirs[1]


def test_dialogue_cleans_workdir_on_failure(tmp_path, monkeypatch):
    """合成失败也必须清理私有目录，否则每次重试都在磁盘上留一堆残片。"""
    monkeypatch.setattr(T, "TTS_DIR", str(tmp_path))
    monkeypatch.setattr(T, "HAVE_FFMPEG", True)
    monkeypatch.setattr(T, "subprocess", type("S", (), {"run": staticmethod(_fake_run_factory(fail_concat=True))}))

    script = [{"role": "host", "text": "a"}]
    with pytest.raises(RuntimeError):
        T.TTSRenderer().synthesize_dialogue(script, str(tmp_path / "x.mp3"))
    # 只剩 tmp_path 本身，没有任何 podcast_* 目录
    assert os.listdir(tmp_path) == []


# ---------- 入参不被改写 ----------

def test_dialogue_does_not_mutate_caller_script(tmp_path, monkeypatch):
    monkeypatch.setattr(T, "TTS_DIR", str(tmp_path))
    monkeypatch.setattr(T, "HAVE_FFMPEG", True)
    monkeypatch.setattr(T, "subprocess", type("S", (), {"run": staticmethod(_fake_run_factory())}))

    script = [{"role": "host", "text": "**重点**：营收 [1]"}]
    T.TTSRenderer().synthesize_dialogue(script, str(tmp_path / "o.mp3"))
    assert script[0]["text"] == "**重点**：营收 [1]"


def test_dialogue_to_bytes_does_not_mutate_caller_script(tmp_path, monkeypatch):
    monkeypatch.setattr(T, "TTS_DIR", str(tmp_path))
    monkeypatch.setattr(T, "HAVE_FFMPEG", True)
    monkeypatch.setattr(T, "subprocess", type("S", (), {"run": staticmethod(_fake_run_factory())}))

    script = [{"role": "guest", "text": "**a**"}]
    T.TTSRenderer().synthesize_dialogue_to_bytes(script)
    assert script[0]["text"] == "**a**"


def test_dialogue_cleans_text_before_synthesis(tmp_path, monkeypatch):
    """清洗必须真的发生在合成用的副本上。"""
    monkeypatch.setattr(T, "TTS_DIR", str(tmp_path))
    monkeypatch.setattr(T, "HAVE_FFMPEG", True)

    spoken = []
    monkeypatch.setattr(T, "subprocess", type("S", (), {"run": staticmethod(_fake_run_factory())}))
    monkeypatch.setattr(T, "clean_text_for_speech", lambda t: spoken.append(t) or "CLEAN")

    T.TTSRenderer().synthesize_dialogue([{"role": "host", "text": "**原文**"}],
                                        str(tmp_path / "o.mp3"))
    assert spoken == ["**原文**"]


# ---------- 失败路径 ----------

def test_dialogue_without_ffmpeg_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(T, "TTS_DIR", str(tmp_path))
    monkeypatch.setattr(T, "HAVE_FFMPEG", False)
    with pytest.raises(RuntimeError, match="ffmpeg"):
        T.TTSRenderer().synthesize_dialogue([{"role": "host", "text": "a"}],
                                            str(tmp_path / "o.mp3"))


def test_dialogue_all_segments_failing_raises(tmp_path, monkeypatch):
    """没有任何片段合成成功时必须抛错，而不是返回一个空路径。"""
    monkeypatch.setattr(T, "TTS_DIR", str(tmp_path))
    monkeypatch.setattr(T, "HAVE_FFMPEG", True)
    monkeypatch.setattr(T, "HAVE_SAY", False)

    class S:
        @staticmethod
        def run(cmd, **kwargs):
            class R:
                returncode = 0

            return R()

    monkeypatch.setattr(T, "subprocess", S)
    # 不产出任何音频文件
    with pytest.raises(RuntimeError, match="片段"):
        T.TTSRenderer().synthesize_dialogue([{"role": "host", "text": "a"}],
                                           str(tmp_path / "o.mp3"))


# ---------- 音色列表 ----------

def test_list_voices_zh_default_has_no_english():
    voices = T.TTSRenderer.list_voices()
    assert voices
    assert all(v["locale"] == "zh-CN" for v in voices)
    assert {v["name"] for v in voices} >= {"zh-CN-Xiaoxiao", "zh-CN-Yunfei"}


def test_list_voices_en_returns_english_voices():
    """过去 `lang == "zh-CN" or lang == "zh-CN"` 让 en-US 恒为空。"""
    voices = T.TTSRenderer.list_voices("en-US")
    assert {v["name"] for v in voices} == {"en-US-Jenny", "en-US-Guy"}
    assert all(v["locale"] == "en-US" for v in voices)


def test_list_voices_reports_gender_consistently():
    by_name = {v["name"]: v for v in T.TTSRenderer.list_voices()}
    assert by_name["zh-CN-Xiaoxiao"]["gender"] == "Female"
    assert by_name["zh-CN-Yunfei"]["gender"] == "Male"


def test_list_voices_unknown_locale_is_empty():
    assert T.TTSRenderer.list_voices("ja-JP") == []


# ---------- 默认文件名唯一 ----------

def _touch_backend(text, voice, out, rate, pitch):
    with open(out, "w", encoding="utf-8") as f:
        f.write("x")
    return out


def test_synthesize_default_filename_is_unique(tmp_path, monkeypatch):
    monkeypatch.setattr(T, "TTS_DIR", str(tmp_path))
    monkeypatch.setattr(T, "_say_to_mp3", _touch_backend)

    r = T.TTSRenderer()
    a = r.synthesize("第一段")
    b = r.synthesize("第一段")
    assert a != b


def test_generate_tts_single_names_are_unique(tmp_path, monkeypatch):
    monkeypatch.setattr(T, "_say_to_mp3", _touch_backend)
    r1 = T.generate_tts(text="同一句话", output_dir=str(tmp_path))
    r2 = T.generate_tts(text="同一句话", output_dir=str(tmp_path))
    assert r1["mp3"] != r2["mp3"]


# ---------- 文本清洗补充边界 ----------

def test_clean_keeps_identifier_underscores():
    assert T.clean_text_for_speech("见 user_id 字段") == "见 user_id 字段"


def test_clean_removes_horizontal_rule_line():
    assert T.clean_text_for_speech("上文\n---\n下文") == "上文\n下文"


def test_clean_removes_bracket_citation_only():
    assert T.clean_text_for_speech("营收增长[1]明显") == "营收增长明显"
