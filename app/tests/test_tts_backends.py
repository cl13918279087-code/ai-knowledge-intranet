"""TTS 平台适配（整改第 25 项）。

`say` 只在 macOS 存在，`ffmpeg` 视安装情况而定。以前这些命令是裸调，
非 macOS 上要么抛 FileNotFoundError，要么静默产出空文件。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR / "src"))


@pytest.fixture()
def tts():
    import content_gen.tts_generator as mod

    return mod


def test_backend_status_shape(tts):
    status = tts.tts_backend_status()
    assert status["edge_tts"] is True
    assert isinstance(status["system_say"], bool)
    assert isinstance(status["ffmpeg"], bool)
    assert status["dialogue_supported"] == status["ffmpeg"]


def test_status_reports_platform(tts):
    import platform

    assert tts.tts_backend_status()["platform"] == platform.system()


def test_say_fallback_disabled_without_say(tts, monkeypatch, tmp_path):
    # 让 edge-tts 主路径必定失败，确认随后不会去调用 say
    monkeypatch.setattr(tts.asyncio, "run", lambda coro: (_ for _ in ()).throw(RuntimeError("no net")))
    monkeypatch.setattr(tts, "HAVE_SAY", False)
    monkeypatch.setattr(tts, "HAVE_FFMPEG", True)

    called = []
    monkeypatch.setattr(tts.subprocess, "run", lambda *a, **k: called.append(a))

    out = tmp_path / "x.mp3"
    assert tts._say_to_mp3("hello", "Meijia", str(out)) is None
    assert called == []


def test_say_fallback_disabled_without_ffmpeg(tts, monkeypatch, tmp_path):
    monkeypatch.setattr(tts.asyncio, "run", lambda coro: (_ for _ in ()).throw(RuntimeError("no net")))
    monkeypatch.setattr(tts, "HAVE_SAY", True)
    monkeypatch.setattr(tts, "HAVE_FFMPEG", False)

    called = []
    monkeypatch.setattr(tts.subprocess, "run", lambda *a, **k: called.append(a))

    assert tts._say_to_mp3("hello", "Meijia", str(tmp_path / "x.mp3")) is None
    assert called == []


def test_dialogue_requires_ffmpeg(tts, monkeypatch):
    """缺 ffmpeg 时必须明确失败。

    旧断言是"返回 None"——那等于把"没有文件"交给上层，而上层会据此回报
    成功，用户点下载才发现是空的。现在改成抛 RuntimeError。
    """
    monkeypatch.setattr(tts, "HAVE_FFMPEG", False)
    renderer = tts.TTSRenderer()
    with pytest.raises(RuntimeError) as excinfo:
        renderer.synthesize_dialogue(
            script=[{"role": "host", "text": "测试"}],
            output_path=str(Path("/tmp") / "nope.mp3"),
        )
    assert "ffmpeg" in str(excinfo.value)


def test_health_reports_tts_backend():
    from routers.system import _tts_backend_status

    status = _tts_backend_status()
    assert "edge_tts" in status
