# -*- coding: utf-8 -*-
"""企业微信回调通道自测。

这是系统唯一的外部消息入口，也是公开端点（签名在 handler 内校验），
所以两件事必须钉死：
1. **签名缺失或不匹配时不得处理消息**——否则任何人都能白嫖问答/摘要/生成；
2. **加解密必须真的能跑通**——依赖缺失时异常被吞掉，日志里只留一行
   "AES解密失败"，外部看起来像"企业微信没回消息"。
"""
import asyncio
import base64
import hashlib

import pytest

import channels.wecom_callback as W


TOKEN = "test-token"
AES_KEY = base64.b64encode(b"0" * 32).decode()  # 43 字符 base64


@pytest.fixture(autouse=True)
def _wecom_env(monkeypatch):
    monkeypatch.setattr(W, "WECOM_TOKEN", TOKEN, raising=False)
    monkeypatch.setattr(W, "WECOM_AES_KEY", AES_KEY, raising=False)
    monkeypatch.setattr(W, "WECOM_APP_ID", "wx-app-id", raising=False)
    monkeypatch.setattr(W, "_recent_messages", {}, raising=False)
    yield


def _async_return(value):
    async def _inner(*args, **kwargs):
        return value

    return _inner


# ---------- 签名 ----------

def test_sha1_matches_hashlib():
    expected = hashlib.new("sha1", b"abc").hexdigest()  # noqa: S324 — 与企业微信协议一致
    assert W.sha1_encrypt("abc") == expected


def test_js_signature_is_order_independent():
    a = W.get_js_signature(TOKEN, "123", "nonce")
    b = W.get_js_signature(TOKEN, "123", "nonce")
    assert a == b
    # 排序后再拼接，参数顺序不影响结果
    assert a == W.sha1_encrypt("".join(sorted([TOKEN, "123", "nonce", ""])))


def test_verify_url_signature_accepts_correct_signature():
    sig = W.get_js_signature(TOKEN, "123", "nonce")
    assert W.verify_url_signature(sig, TOKEN, "123", "nonce") is True


def test_verify_url_signature_rejects_wrong_signature():
    assert W.verify_url_signature("deadbeef", TOKEN, "123", "nonce") is False


def test_verify_url_signature_rejects_empty_inputs():
    assert W.verify_url_signature("", TOKEN, "123", "nonce") is False
    assert W.verify_url_signature("abc", "", "123", "nonce") is False


# ---------- PKCS7 与 AES ----------

def test_pkcs7_unpad_strips_padding():
    assert W.pkcs7_unpad(b"abcd" + bytes([4, 4, 4, 4])) == b"abcd"


def test_pkcs7_unpad_keeps_data_when_padding_invalid():
    data = b"abcd" + bytes([99])
    assert W.pkcs7_unpad(data) == data


def test_aes_encrypt_decrypt_roundtrip():
    payload = "<xml><Content>你好</Content></xml>"
    encrypted = W.aes_encrypt(payload, AES_KEY)
    assert encrypted
    raw = base64.b64decode(encrypted)
    assert W.aes_decrypt(raw, AES_KEY) == payload


def test_aes_encrypt_includes_appid_so_the_check_can_work():
    """加解密两端必须互为镜像：密文里要带 AppId，否则 AppId 校验形同虚设。"""
    encrypted = W.aes_encrypt("<xml/>", AES_KEY)
    raw = base64.b64decode(encrypted)
    from Crypto.Cipher import AES

    key = base64.b64decode(AES_KEY + "=")
    cipher = AES.new(key, AES.MODE_CBC, raw[:16])
    plain = cipher.decrypt(raw[16:])
    assert b"wx-app-id" in plain


def test_aes_decrypt_rejects_wrong_length_key():
    assert W.aes_decrypt(b"0" * 32, base64.b64encode(b"short").decode()) is None


def test_aes_encrypt_rejects_wrong_length_key():
    assert W.aes_encrypt("x", base64.b64encode(b"short").decode()) is None


def test_aes_decrypt_rejects_foreign_appid(monkeypatch):
    """解密出来的 AppId 与配置不符必须拒绝（防中间人）。"""
    monkeypatch.setattr(W, "WECOM_APP_ID", "other-app", raising=False)
    tampered = W.aes_encrypt("<xml/>", AES_KEY)
    monkeypatch.setattr(W, "WECOM_APP_ID", "wx-app-id", raising=False)
    assert W.aes_decrypt(base64.b64decode(tampered), AES_KEY) is None


def test_aes_decrypt_returns_none_on_garbage():
    assert W.aes_decrypt(b"garbage-data-not-valid", AES_KEY) is None


# ---------- XML 解析 ----------

def test_parse_msg_xml_extracts_children():
    xml = "<xml><ToUserName>bot</ToUserName><Content>你好</Content></xml>"
    parsed = W.parse_msg_xml(xml)
    assert parsed["ToUserName"] == "bot"
    assert parsed["Content"] == "你好"


def test_parse_msg_xml_returns_empty_on_invalid_xml():
    assert W.parse_msg_xml("<not closed") == {}


def test_parse_msg_xml_handles_empty_content():
    assert W.parse_msg_xml("<xml><Content/></xml>")["Content"] == ""


# ---------- 回调鉴权 ----------

class _FakeRequest:
    def __init__(self, body=b"", query=None):
        self._body = body
        self.query_params = query or {}

    async def body(self):
        return self._body


def test_callback_rejects_missing_signature():
    """缺签名参数时必须 403，不能放行处理。"""
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        asyncio.run(W.wecom_callback(_FakeRequest(body=b"<xml><MsgType>text</MsgType></xml>", query={})))
    assert exc.value.status_code == 403


def test_callback_rejects_when_token_not_configured(monkeypatch):
    from fastapi import HTTPException

    monkeypatch.setattr(W, "WECOM_TOKEN", "", raising=False)
    sig = W.get_js_signature("", "1", "n")
    with pytest.raises(HTTPException) as exc:
        asyncio.run(W.wecom_callback(
            _FakeRequest(body=b"<xml/>", query={"msg_signature": sig, "timestamp": "1", "nonce": "n"})
        ))
    assert exc.value.status_code == 403


def test_callback_rejects_bad_signature():
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        asyncio.run(W.wecom_callback(
            _FakeRequest(body=b"<xml/>", query={"msg_signature": "bad", "timestamp": "1", "nonce": "n"})
        ))
    assert exc.value.status_code == 403


def test_callback_accepts_correct_signature_and_answers(monkeypatch):
    body = "<xml><MsgType>text</MsgType><Content>你好</Content><FromUserName>u1</FromUserName></xml>"
    sig = W.get_js_signature(TOKEN, "1", "n", encrypt=body)
    sent = {}
    monkeypatch.setattr(W, "send_text_message", lambda u, c, agent_id=None: sent.setdefault("msg", c) or True)
    monkeypatch.setattr(W, "rag_query", _async_return("回答"))

    response = asyncio.run(W.wecom_callback(
        _FakeRequest(body=body.encode(), query={"msg_signature": sig, "timestamp": "1", "nonce": "n"})
    ))
    assert response.body == b"success"
    assert "回答" in sent.get("msg", "")


# ---------- 消息去重 ----------

def test_duplicate_msgid_is_ignored(monkeypatch):
    body = (
        "<xml><MsgType>text</MsgType><Content>你好</Content>"
        "<FromUserName>u1</FromUserName><MsgId>mid-1</MsgId></xml>"
    )
    sig = W.get_js_signature(TOKEN, "1", "n", encrypt=body)
    sent = []
    monkeypatch.setattr(W, "send_text_message", lambda u, c, agent_id=None: sent.append(c) or True)
    monkeypatch.setattr(W, "rag_query", _async_return("回答"))

    query = {"msg_signature": sig, "timestamp": "1", "nonce": "n"}
    asyncio.run(W.wecom_callback(_FakeRequest(body=body.encode(), query=query)))
    before = len(sent)
    asyncio.run(W.wecom_callback(_FakeRequest(body=body.encode(), query=query)))
    # 第二次是微信重试推送，不应再通知用户
    assert len(sent) == before


# ---------- 命令路由 ----------

def test_short_summary_command_is_handled_as_summary(monkeypatch):
    """短文本摘要必须走摘要命令。

    旧实现要求正文超过 100 字才算摘要，于是"摘要：把这段话总结一下"
    这种最常见的请求被当成普通问答去检索知识库了。
    """
    body = (
        "<xml><MsgType>text</MsgType><Content>摘要：请总结这段内容</Content>"
        "<FromUserName>u1</FromUserName></xml>"
    )
    sig = W.get_js_signature(TOKEN, "1", "n", encrypt=body)
    calls = []
    monkeypatch.setattr(W, "send_text_message", lambda u, c, agent_id=None: calls.append(c) or True)

    async def _summarize(text, level="short"):
        calls.append(f"level={level}")
        return "摘要结果"

    monkeypatch.setattr(W, "summarize_text", _summarize)
    monkeypatch.setattr(W, "rag_query", _async_return("不该走问答"))

    asyncio.run(W.wecom_callback(
        _FakeRequest(body=body.encode(), query={"msg_signature": sig, "timestamp": "1", "nonce": "n"})
    ))
    assert "level=short" in calls
    assert not any("不该走问答" in c for c in calls)


def test_long_summary_command_uses_long_level(monkeypatch):
    body = (
        "<xml><MsgType>text</MsgType><Content>长摘要：请详细总结</Content>"
        "<FromUserName>u1</FromUserName></xml>"
    )
    sig = W.get_js_signature(TOKEN, "1", "n", encrypt=body)
    calls = []
    monkeypatch.setattr(W, "send_text_message", lambda u, c, agent_id=None: calls.append(c) or True)

    async def _summarize(text, level="short"):
        calls.append(f"level={level}")
        return "长摘要结果"

    monkeypatch.setattr(W, "summarize_text", _summarize)

    asyncio.run(W.wecom_callback(
        _FakeRequest(body=body.encode(), query={"msg_signature": sig, "timestamp": "1", "nonce": "n"})
    ))
    assert "level=long" in calls


def test_command_without_payload_replies_with_usage(monkeypatch):
    body = "<xml><MsgType>text</MsgType><Content>摘要：</Content><FromUserName>u1</FromUserName></xml>"
    sig = W.get_js_signature(TOKEN, "1", "n", encrypt=body)
    sent = []
    monkeypatch.setattr(W, "send_text_message", lambda u, c, agent_id=None: sent.append(c) or True)
    monkeypatch.setattr(W, "summarize_text", _async_return("不该被调用"))

    asyncio.run(W.wecom_callback(
        _FakeRequest(body=body.encode(), query={"msg_signature": sig, "timestamp": "1", "nonce": "n"})
    ))
    assert sent and "请提供" in sent[0]


def test_search_command_uses_search_knowledge(monkeypatch):
    body = (
        "<xml><MsgType>text</MsgType><Content>检索：人力资源</Content>"
        "<FromUserName>u1</FromUserName></xml>"
    )
    sig = W.get_js_signature(TOKEN, "1", "n", encrypt=body)
    sent = []
    monkeypatch.setattr(W, "send_text_message", lambda u, c, agent_id=None: sent.append(c) or True)

    async def _search(query, top_k=5):
        return f"检索结果:{query}"

    monkeypatch.setattr(W, "search_knowledge", _search)

    asyncio.run(W.wecom_callback(
        _FakeRequest(body=body.encode(), query={"msg_signature": sig, "timestamp": "1", "nonce": "n"})
    ))
    assert any("检索结果:人力资源" in s for s in sent)
