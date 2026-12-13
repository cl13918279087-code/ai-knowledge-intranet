# -*- coding: utf-8 -*-
"""企业微信回调通道：token 缓存、密文校验、非阻塞发送三处修复的回归用例。"""
import asyncio
import base64
import json
import struct
import threading

import pytest

import channels.wecom_callback as W


# ---------- PKCS7 ----------

def test_unpad_empty_payload_does_not_raise():
    """空明文过去是 `data[-1]` → IndexError，畸形密文直接 500。"""
    assert W.pkcs7_unpad(b"") == b""


def test_unpad_strips_valid_padding():
    assert W.pkcs7_unpad(b"hello" + bytes([3, 3, 3])) == b"hello"
    assert W.pkcs7_unpad(b"x" + bytes([31]) * 31) == b"x"


def test_unpad_rejects_padding_longer_than_payload():
    """填充长度超过数据长度时不能静默剪成空串。"""
    data = b"ab" + bytes([9])
    assert W.pkcs7_unpad(data) == data


def test_unpad_rejects_inconsistent_padding_bytes():
    data = b"abc" + bytes([2, 3])
    assert W.pkcs7_unpad(data) == data


def test_unpad_rejects_zero_and_oversize_padding():
    assert W.pkcs7_unpad(b"abc" + b"\x00") == b"abc" + b"\x00"
    assert W.pkcs7_unpad(b"abc" + bytes([33])) == b"abc" + bytes([33])


# ---------- AES 格式校验 ----------

_KEY = base64.b64encode(b"0123456789abcdef0123456789abcdef").decode().rstrip("=")


@pytest.fixture
def aes_env(monkeypatch):
    monkeypatch.setattr(W, "WECOM_APP_ID", "wwtestapp")
    return _KEY


def _seal(plain: bytes) -> bytes:
    """用模块自己的加密函数产出密文，保证两端镜像。"""
    from Crypto.Cipher import AES
    key = base64.b64decode(_KEY + "=")
    iv = bytes(range(16))
    pad_len = 32 - len(plain) % 32
    body = plain + bytes([pad_len]) * pad_len
    return base64.b64encode(iv + AES.new(key, AES.MODE_CBC, iv).encrypt(body)).decode()


def test_aes_round_trip_keeps_appid(aes_env):
    """加密端写了 AppId，解密端才能校验——两端必须镜像。"""
    cipher = _seal(struct.pack(">I", 5) + b"hello" + struct.pack(">I", 9) + b"wwtestapp")
    assert W.aes_decrypt(base64.b64decode(cipher), _KEY) == "hello"


def test_aes_decrypt_rejects_too_short_cipher(monkeypatch):
    assert W.aes_decrypt(b"short", _KEY) is None


def test_aes_decrypt_rejects_non_block_multiple(monkeypatch):
    """CBC 密文必须是 16 的正整数倍，否则解密结果是垃圾。"""
    assert W.aes_decrypt(bytes(16) + b"x" * 17, _KEY) is None


def test_aes_decrypt_rejects_truncated_content(aes_env):
    """长度字段声称 100 字节，实际只有 3 字节 → 必须拒绝，不能返回半截。"""
    # 明文 = 长度 100 + 3 字节内容 + appid 长度 0
    plain = struct.pack(">I", 100) + b"abc" + struct.pack(">I", 0)
    assert W.aes_decrypt(base64.b64decode(_seal(plain)), _KEY) is None


def test_aes_decrypt_rejects_truncated_appid(aes_env):
    plain = struct.pack(">I", 2) + b"hi" + struct.pack(">I", 50) + b"ab"
    assert W.aes_decrypt(base64.b64decode(_seal(plain)), _KEY) is None


def test_aes_decrypt_rejects_foreign_appid(aes_env):
    plain = struct.pack(">I", 2) + b"hi" + struct.pack(">I", 4) + b"wwxx"
    assert W.aes_decrypt(base64.b64decode(_seal(plain)), _KEY) is None


def test_aes_decrypt_rejects_bad_key_length():
    short = base64.b64encode(b"1234").decode().rstrip("=")
    assert W.aes_decrypt(b"\x00" * 32, short) is None


def test_aes_decrypt_rejects_plain_shorter_than_header(aes_env):
    assert W.aes_decrypt(base64.b64decode(_seal(b"\x00\x00\x00\x01")), _KEY) is None


# ---------- access_token 缓存 ----------

class _Resp:
    def __init__(self, payload):
        self._payload = payload

    def read(self):
        return json.dumps(self._payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def token_env(monkeypatch):
    import urllib.request
    monkeypatch.setattr(W, "WECOM_APP_ID", "wwapp")
    monkeypatch.setattr(W, "WECOM_APP_SECRET", "secret")
    monkeypatch.setattr(W, "WECOM_CORP_ID", "")
    calls = []

    def fake_urlopen(url, timeout=None):
        calls.append(url)
        return _Resp({"errcode": 0, "access_token": "TOKEN", "expires_in": 7200})

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    W.invalidate_access_token()
    return calls


def test_token_is_cached_between_calls(token_env):
    """每条消息都换一次 token = 每条消息多一次外部往返 + 撞企业微信频控。"""
    assert W.get_access_token() == "TOKEN"
    assert W.get_access_token() == "TOKEN"
    assert len(token_env) == 1


def test_token_refetched_after_expiry(token_env):
    assert W.get_access_token() == "TOKEN"
    # 把缓存标记为已过期（不要 patch 全局 time.time，那是进程级共享状态）
    W._token_cache["expires_at"] = 0.0
    assert W.get_access_token() == "TOKEN"
    assert len(token_env) == 2


def test_token_not_cached_when_missing(token_env, monkeypatch):
    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda url, timeout=None: _Resp({"errcode": 0}))
    assert W.get_access_token() is None
    assert W._token_cache["token"] is None


def test_token_error_response_is_not_cached(token_env, monkeypatch):
    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda url, timeout=None: _Resp({"errcode": 40001, "errmsg": "bad"}))
    assert W.get_access_token() is None
    assert W._token_cache["token"] is None


def test_token_network_failure_is_not_cached(token_env, monkeypatch):
    import urllib.request

    def boom(url, timeout=None):
        raise OSError("network down")

    monkeypatch.setattr(urllib.request, "urlopen", boom)
    assert W.get_access_token() is None
    assert W._token_cache["token"] is None


def test_token_requires_app_id_and_secret(monkeypatch):
    monkeypatch.setattr(W, "WECOM_APP_ID", "wwapp")
    monkeypatch.setattr(W, "WECOM_APP_SECRET", "")
    assert W.get_access_token() is None


def test_invalidate_access_token_forces_refetch(token_env):
    assert W.get_access_token() == "TOKEN"
    W.invalidate_access_token()
    assert W.get_access_token() == "TOKEN"
    assert len(token_env) == 2


# ---------- 非阻塞发送 ----------

def test_send_text_message_async_runs_off_event_loop_thread(monkeypatch):
    """同步 urllib 调用不能在事件循环线程里跑，否则 worker 被卡 10 秒。"""
    seen = {}

    def fake_send(user_id, content, agent_id=None):
        seen["thread"] = threading.current_thread().name
        seen["args"] = (user_id, content, agent_id)
        return True

    monkeypatch.setattr(W, "send_text_message", fake_send)
    ok = asyncio.run(W.send_text_message_async("u1", "hi", agent_id="7"))
    assert ok is True
    assert seen["args"] == ("u1", "hi", "7")
    assert seen["thread"] != threading.main_thread().name


def test_send_text_message_returns_false_without_token(monkeypatch):
    monkeypatch.setattr(W, "get_access_token", lambda: None)
    assert W.send_text_message("u1", "hi") is False


def test_send_text_message_posts_and_reports_errcode(monkeypatch):
    import urllib.request
    monkeypatch.setattr(W, "get_access_token", lambda: "TOKEN")
    monkeypatch.setattr(W, "WECOM_AGENT_ID", "1000002")
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda req, timeout=None: _Resp({"errcode": 0}))
    assert W.send_text_message("u1", "hi") is True

    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda req, timeout=None: _Resp({"errcode": 40014, "errmsg": "bad token"}))
    assert W.send_text_message("u1", "hi") is False


# ---------- XML ----------

def test_parse_msg_xml_returns_fields():
    msg = W.parse_msg_xml("<xml><MsgType>text</MsgType><Content>hi</Content></xml>")
    assert msg == {"MsgType": "text", "Content": "hi"}


def test_parse_msg_xml_returns_empty_on_garbage():
    assert W.parse_msg_xml("<xml><broken") == {}
    assert W.parse_msg_xml("") == {}


# ---------- 签名 ----------

def test_verify_url_signature_rejects_missing_parts():
    assert W.verify_url_signature("", "tok", "1", "2") is False
    assert W.verify_url_signature("sig", "", "1", "2") is False


def test_verify_url_signature_accepts_correct_signature():
    expected = W.get_js_signature("tok", "1700000000", "nonce", "enc")
    assert W.verify_url_signature(expected, "tok", "1700000000", "nonce", "enc") is True
    assert W.verify_url_signature(expected, "tok", "1700000001", "nonce", "enc") is False
