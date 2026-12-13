"""
企业微信应用消息接收与回复模块 v1.2
方案A：企业微信应用回调模式（完整AES加解密实现）
文档：https://developer.work.weixin.qq.com/document/path/91716
"""
import os
import re
import time
import asyncio
import xml.etree.ElementTree as ET
from typing import Optional

from config import API_SELF_BASE
from concurrent.futures import ThreadPoolExecutor
import hashlib
import struct
import base64
from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import PlainTextResponse

import config

# ============ 消息去重缓存 ============
# Key: msg_id + from_user + content  hash
# Value: (timestamp, processed_flag)
_recent_messages: dict = {}
_MESSAGE_TTL = 300  # 5分钟内不重复处理

# ============ 配置 ============
WECOM_APP_ID = os.environ.get("WECOM_APP_ID", "ww4f3c3d5e2c9e7e5")
WECOM_CORP_ID = os.environ.get("WECOM_CORP_ID", "")  # 用于API调用，值为ww开头
WECOM_APP_SECRET = os.environ.get("WECOM_APP_SECRET", "")
WECOM_TOKEN = os.environ.get("WECOM_TOKEN", "")
WECOM_AES_KEY = os.environ.get("WECOM_AES_KEY", "")
WECOM_AGENT_ID = os.environ.get("WECOM_AGENT_ID", "")

# ============ 路由 ============
router = APIRouter(tags=["企业微信"])

# ============ 配置加载 ============
def load_wecom_config():
    global WECOM_APP_ID, WECOM_CORP_ID, WECOM_APP_SECRET, WECOM_TOKEN, WECOM_AES_KEY, WECOM_AGENT_ID
    env_file = str(config.PROJECT_ROOT / ".env")
    if os.path.exists(env_file):
        with open(env_file, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" in line:
                    key, val = line.split("=", 1)
                    val = val.strip().strip('"').strip("'")
                    if key == "WECOM_APP_ID":
                        WECOM_APP_ID = val
                    elif key == "WECOM_CORP_ID":
                        WECOM_CORP_ID = val
                    elif key == "WECOM_APP_SECRET":
                        WECOM_APP_SECRET = val
                    elif key == "WECOM_TOKEN":
                        WECOM_TOKEN = val
                    elif key == "WECOM_AES_KEY":
                        WECOM_AES_KEY = val
                    elif key == "WECOM_AGENT_ID":
                        WECOM_AGENT_ID = val

load_wecom_config()

# ============ 企业微信加解密 ============

def sha1_encrypt(s: str) -> str:
    """SHA1哈希"""
    return hashlib.sha1(s.encode()).hexdigest()  # noqa: S324

def get_js_signature(token: str, timestamp: str, nonce: str, encrypt: str = "") -> str:
    """JS-SDK签名（用于URL验证）"""
    items = sorted([token, timestamp, nonce, encrypt])
    result = sha1_encrypt("".join(items))
    return result

def verify_url_signature(signature: str, token: str, timestamp: str, nonce: str, encrypt: str = "") -> bool:
    """验证企业微信回调签名（使用时序安全的比较）"""
    import hmac
    if not signature or not token:
        return False
    expected = get_js_signature(token, timestamp, nonce, encrypt)
    # 修复：使用 hmac.compare_digest 防时序攻击
    # 修复：不再打印完整 token 内容
    print(f"[WeCom] 签名验证: ts={timestamp} nonce={nonce} encrypt_len={len(encrypt)}")
    return hmac.compare_digest(expected, signature)

def pkcs7_unpad(data: bytes) -> bytes:
    """移除PKCS7填充。

    旧实现有三个问题：空输入 `data[-1]` 直接 IndexError；只检查 1..32 却不检查
    填充长度是否超过数据长度；也从不校验填充字节是否真的都是同一个值。
    于是畸形/被截断的密文会被「静默剪掉一段」当成合法明文继续解析，
    上层只能看到一条解析不出内容的空消息。
    """
    if not data:
        return data
    pad_len = data[-1]
    if pad_len < 1 or pad_len > 32 or pad_len > len(data):
        return data
    if data[-pad_len:] != bytes([pad_len]) * pad_len:
        return data
    return data[:-pad_len]

def aes_decrypt(encrypted: bytes, aes_key: str) -> Optional[str]:
    """
    解密企业微信回调消息
    encrypted: Base64解码后的密文（包含16字节IV + AES加密数据）
    aes_key: 43位Base64编码的AES-256密钥
    返回解密后的XML字符串
    """
    try:
        key = base64.b64decode(aes_key + "=")
        if len(key) != 32:
            return None

        # 前16字节是IV；密文必须是 16 字节的正整数倍，否则 CBC 解密必然出错
        if len(encrypted) <= 16:
            return None
        iv = encrypted[:16]
        cipher_text = encrypted[16:]
        if len(cipher_text) % 16 != 0:
            return None

        from Crypto.Cipher import AES
        cipher = AES.new(key, AES.MODE_CBC, iv)
        decrypted = pkcs7_unpad(cipher.decrypt(cipher_text))

        # 格式：4字节随机内容长度 + 内容 + 4字节应用AppId长度 + AppId
        #
        # 旧实现直接把长度字段当可信值去切片，从不检查是否越过缓冲区：
        # 密文被截断时 `decrypted[4:4+msg_len]` 会安静地返回半截内容并当作
        # 明文交给上层，解析出空 XML → 用户收到空回复，日志里却没有异常。
        # 长度越界必须直接判定解密失败。
        if len(decrypted) < 8:
            print("[WeCom] AES解密失败: 明文长度不足 8 字节")
            return None

        msg_len = struct.unpack(">I", decrypted[:4])[0]
        if 4 + msg_len + 4 > len(decrypted):
            print(f"[WeCom] AES解密失败: 内容长度越界(msg_len={msg_len})")
            return None
        from_bytes = decrypted[4:4 + msg_len].decode("utf-8", errors="replace")

        appid_len = struct.unpack(">I", decrypted[4 + msg_len:4 + msg_len + 4])[0]
        if 4 + msg_len + 4 + appid_len > len(decrypted):
            print(f"[WeCom] AES解密失败: AppId长度越界(appid_len={appid_len})")
            return None
        appid_bytes = decrypted[4 + msg_len + 4:4 + msg_len + 4 + appid_len]
        appid = appid_bytes.decode("utf-8", errors="replace")
        if appid and appid != WECOM_APP_ID:
            print(f"[WeCom] AppId 不匹配: 收到={appid}, 配置={WECOM_APP_ID}")
            return None  # AppId 不匹配，拒绝处理

        return from_bytes
    except Exception as e:
        print(f"[WeCom] AES解密失败: {e}")
        return None

def aes_encrypt(text: str, aes_key: str) -> Optional[str]:
    """加密返回给企业微信的消息"""
    try:
        import random
        key = base64.b64decode(aes_key + "=")
        if len(key) != 32:
            return None

        # 生成16字节随机IV
        iv = bytes([random.randint(0, 255) for _ in range(16)])

        # 明文格式必须与解密端一致：
        #   4 字节内容长度 + 内容 + 4 字节 AppId 长度 + AppId，然后整体 PKCS7 填充
        # 旧实现只写「长度 + 内容 + 填充」，把 AppId 漏掉了，
        # 于是自己加密的东西解出来没有 AppId，AppId 校验形同虚设，
        # 加解密两端也就不再互为镜像。
        text_bytes = text.encode("utf-8")
        appid_bytes = (WECOM_APP_ID or "").encode("utf-8")
        block_size = 32
        plain = (
            struct.pack(">I", len(text_bytes))
            + text_bytes
            + struct.pack(">I", len(appid_bytes))
            + appid_bytes
        )
        pad_len = block_size - len(plain) % block_size
        pad = bytes([pad_len] * pad_len)
        msg_with_len = plain + pad

        from Crypto.Cipher import AES
        cipher = AES.new(key, AES.MODE_CBC, iv)
        encrypted = iv + cipher.encrypt(msg_with_len)
        return base64.b64encode(encrypted).decode()
    except Exception as e:
        print(f"[WeCom] AES加密失败: {e}")
        return None

def parse_msg_xml(xml_str: str) -> dict:
    """解析消息XML"""
    try:
        root = ET.fromstring(xml_str)  # noqa: S314
        result = {}
        for child in root:
            result[child.tag] = child.text or ""
        return result
    except Exception:
        # XML 来自外部（企业微信或伪造请求），解析不了就当空消息；
        # 但不能用裸 except，否则 KeyboardInterrupt/SystemExit 也会被吞掉。
        return {}

# ============ 消息回复 ============

# access_token 缓存：企业微信的 token 有效期 7200 秒且属于「有配额的外部调用」，
# 旧实现每条回复都重新换一次，等于每条消息多一次 HTTPS 往返，消息量大时
# 还会撞上企业微信的频率限制，把回复整体变成"无 access_token，跳过回复"。
_token_cache: dict = {"token": None, "expires_at": 0.0}
_TOKEN_SAFETY_MARGIN = 300  # 提前 5 分钟过期，避免边界上用到刚失效的 token


def invalidate_access_token() -> None:
    """清空 token 缓存（换 secret、收到 40014 之类错误时调用）。"""
    _token_cache["token"] = None
    _token_cache["expires_at"] = 0.0


def get_access_token() -> Optional[str]:
    """获取应用 access_token（带缓存）"""
    if not WECOM_APP_ID or not WECOM_APP_SECRET:
        return None
    now = time.time()
    cached = _token_cache["token"]
    if cached and now < float(_token_cache["expires_at"]):
        return cached
    import urllib.request
    import json
    corp_id = WECOM_CORP_ID if WECOM_CORP_ID else WECOM_APP_ID
    url = f"https://qyapi.weixin.qq.com/cgi-bin/gettoken?corpid={corp_id}&corpsecret={WECOM_APP_SECRET}"
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            resp = json.loads(r.read())
            if resp.get("errcode") == 0:
                token = resp.get("access_token")
                if token:
                    expires_in = int(resp.get("expires_in") or 7200)
                    ttl = max(0, expires_in - _TOKEN_SAFETY_MARGIN)
                    _token_cache["token"] = token
                    _token_cache["expires_at"] = now + ttl
                return token
    except Exception as e:
        print(f"[WeCom] get_access_token failed: {e}")
    return None

def send_text_message(user_id: str, content: str, agent_id: str = None) -> bool:
    """通过应用消息接口发送文本"""
    print(f"[WeCom] send_text_message called: user_id={user_id}, content_len={len(content) if content else 0}")
    token = get_access_token()
    if not token:
        print("[WeCom] 无access_token，跳过回复")
        return False
    import urllib.request
    import json
    agent = agent_id or WECOM_AGENT_ID
    print(f"[WeCom] send_text_message: agent={agent}, user_id={user_id}")
    url = f"https://qyapi.weixin.qq.com/cgi-bin/message/send?access_token={token}"
    payload = {
        "touser": user_id,
        "msgtype": "text",
        "agentid": int(agent) if agent else 0,
        "text": {"content": content}
    }
    try:
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310
            resp = json.loads(r.read())
            print(f"[WeCom] send_text_message resp: {resp}")
            ok = resp.get("errcode") == 0
            if not ok:
                print(f"[WeCom] send failed: {resp}")
            return ok
    except Exception as e:
        print(f"[WeCom] send_text_message failed: {e}")
        return False

# ============ RAG处理（委托 services.retrieval）============

def _sync_rag_query(question: str) -> str:
    """同步RAG查询（在线程池中执行，避免阻塞uvicorn worker）"""
    try:
        import sys
        sys.path.insert(0, str(config.PROJECT_ROOT / "src"))
        from services.retrieval import rag_generate

        result = rag_generate(question, use_llm=True, mode="hybrid", top_k=3)
        if isinstance(result, dict):
            return result.get("answer", "").strip() or "抱歉，生成回答失败。"
        return str(result).strip() if result else "抱歉，生成回答失败。"
    except Exception as e:
        return f"抱歉，检索服务异常：{e}"

async def send_text_message_async(user_id: str, content: str, agent_id: str = None) -> bool:
    """在线程池里发送应用消息。

    `send_text_message` 内部是同步 `urllib.request.urlopen(timeout=10)`。
    回调处理函数是 `async`，直接调用会把 uvicorn worker 卡住最多 10 秒——
    这跟模块自己在 `_sync_rag_query` 里"避免阻塞 worker"的写法是矛盾的。
    """
    return await asyncio.to_thread(send_text_message, user_id, content, agent_id=agent_id)


async def rag_query(question: str, user_id: str = None) -> str:
    """调用本地 RAG 服务进行问答（线程池执行，避免阻塞）"""
    import asyncio
    _executor = ThreadPoolExecutor(max_workers=2)
    try:
        loop = asyncio.get_event_loop()
        answer = await loop.run_in_executor(_executor, _sync_rag_query, question)
        return answer
    finally:
        _executor.shutdown(wait=False)

async def summarize_text(text: str, level: str = "short") -> str:
    """调用本地 /api/summarize 生成摘要"""
    import httpx
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                f"{API_SELF_BASE}/api/summarize",
                json={"text": text, "level": level}
            )
            if resp.status_code == 200:
                data = resp.json()
                summary = data.get("summary", "")
                source_len = data.get("metadata", {}).get("source_length", 0)
                return f"📝 **摘要结果**（原文{source_len}字）\n\n{summary}"
            else:
                return f"抱歉，摘要服务异常（HTTP {resp.status_code}）"
    except Exception as e:
        return f"抱歉，摘要服务异常：{e}"

async def synthesize_report(query: str, top_k: int = 5) -> str:
    """调用本地 /api/synthesize 生成综合报告（SSE流式接口，需解析SSE）"""
    import httpx
    try:
        async with httpx.AsyncClient(timeout=120.0) as client:
            full_content = []
            sources = []
            async with client.stream(
                "POST",
                f"{API_SELF_BASE}/api/synthesize",
                json={"query": query, "top_k": top_k, "mode": "hybrid", "include_sources": True}
            ) as resp:
                if resp.status_code != 200:
                    return f"抱歉，综合报告服务异常（HTTP {resp.status_code}）"
                import json
                event_type = None
                async for line in resp.aiter_lines():
                    if line.startswith("event:"):
                        event_type = line.split(":", 1)[1].strip()
                    elif line.startswith("data:") and event_type == "token":
                        content = line.split(":", 1)[1].strip()
                        full_content.append(content)
                    elif line.startswith("data:") and event_type == "sources":
                        data_str = line.split(":", 1)[1].strip()
                        sources = json.loads(data_str)
            answer = "".join(full_content)
            total_docs = len(sources)
            result = f"📋 **综合报告**（参考{total_docs}篇）\n\n{answer}"
            if sources:
                source_texts = "\n".join([
                    f"- {s.get('doc_title', '未知')}"
                    for s in sources[:5]
                ])
                result += f"\n\n📚 引用文档：\n{source_texts}"
            return result
    except Exception as e:
        return f"抱歉，综合报告服务异常：{e}"

async def search_knowledge(query: str, top_k: int = 5) -> str:
    """调用本地 /api/search 进行纯检索（无LLM生成）"""
    import httpx
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{API_SELF_BASE}/api/search",
                json={"query": query, "top_k": top_k, "mode": "hybrid"}
            )
            if resp.status_code == 200:
                data = resp.json()
                results = data.get("sources", [])
                if not results:
                    return "未找到相关文档。"
                lines = [f"🔍 **检索结果**（{len(results)}条）\n"]
                for i, r in enumerate(results, 1):
                    score = r.get("vector_score", r.get("score", 0))
                    title = r.get("doc_title", "未知文档")
                    chunk_id = r.get("chunk_id", 0)
                    text = r.get("text", "")[:200]
                    lines.append(f"\n**{i}. {title}**（Chunk #{chunk_id} 匹配度:{score:.2f}）")
                    lines.append(f"   {text}...")
                return "\n".join(lines)
            else:
                return f"抱歉，检索服务异常（HTTP {resp.status_code}）"
    except Exception as e:
        return f"抱歉，检索服务异常：{e}"


async def generate_ppt_content(topic: str, top_k: int = 3) -> str:
    """调用本地 /api/generate/ppt 生成 PPT，返回文件路径或错误信息"""
    import httpx
    try:
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(
                f"{API_SELF_BASE}/api/generate/ppt",
                json={"topic": topic, "query": topic, "top_k": top_k}
            )
            if resp.status_code == 200:
                data = resp.json()
                if data.get("status") == "ok":
                    filepath = data.get("filepath", "")
                    filename = data.get("filename", "")
                    return f"✅ PPT已生成：{filename}\n📁 路径：{filepath}"
                else:
                    return f"抱歉，PPT生成失败：{data.get('detail', '未知错误')}"
            else:
                body = resp.text
                return f"抱歉，PPT服务异常（HTTP {resp.status_code}）：{body[:100]}"
    except Exception as e:
        return f"抱歉，PPT生成异常：{e}"


async def generate_infographic_content(topic: str, layout: str = "article",
                                       style: str = "modern", top_k: int = 3) -> str:
    """调用本地 /api/generate/infographic 生成信息图，返回文件路径或错误信息"""
    import httpx
    try:
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(
                f"{API_SELF_BASE}/api/generate/infographic",
                json={"topic": topic, "query": topic, "layout": layout,
                      "style": style, "top_k": top_k}
            )
            if resp.status_code == 200:
                data = resp.json()
                if data.get("status") == "ok":
                    filepath = data.get("filepath", "")
                    filename = data.get("filename", "")
                    return f"✅ 信息图已生成：{filename}\n📁 路径：{filepath}"
                else:
                    return f"抱歉，信息图生成失败：{data.get('detail', '未知错误')}"
            else:
                return f"抱歉，信息图服务异常（HTTP {resp.status_code}）"
    except Exception as e:
        return f"抱歉，信息图生成异常：{e}"


async def generate_tts_content(topic: str, mode: str = "single", top_k: int = 3) -> str:
    """调用本地 /api/generate/tts 生成 TTS 音频，返回文件路径或错误信息"""
    import httpx
    try:
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(
                f"{API_SELF_BASE}/api/generate/tts",
                json={"query": topic, "mode": mode, "use_knowledge": True, "top_k": top_k}
            )
            if resp.status_code == 200:
                data = resp.json()
                if data.get("status") == "ok":
                    filepath = data.get("filepath", "")
                    filename = data.get("filename", "")
                    return f"✅ 语音已生成：{filename}\n📁 路径：{filepath}"
                else:
                    return f"抱歉，语音生成失败：{data.get('detail', '未知错误')}"
            else:
                return f"抱歉，语音服务异常（HTTP {resp.status_code}）"
    except Exception as e:
        return f"抱歉，语音生成异常：{e}"

# ============ 回调端点 ============

@router.get("/wecom/receive")
async def wecom_verify(request: Request):
    """企业微信后台配置验证URL（GET请求）"""
    params = dict(request.query_params)
    signature = params.get("msg_signature", "")
    timestamp = params.get("timestamp", "")
    nonce = params.get("nonce", "")
    echostr_encoded = params.get("echostr", "")

    print(f"[WeCom GET] sig={signature[:8] if signature else 'N/A'}... ts={timestamp} nonce={nonce}")
    print(f"[WeCom GET] echostr_encoded={echostr_encoded[:30] if echostr_encoded else 'N/A'}...")

    # 企业微信URL验证：签名用 token+timestamp+nonce+encrypt 计算
    # 其中 encrypt = Base64(encrypted_bytes) 的原始字节（非base64字符串）
    # echostr_encoded 是URL解码后的base64字符串，需要先base64解码为原始字节
    if not signature or not timestamp or not nonce:
        print("[WeCom] GET参数不完整，签名验证失败")
        raise HTTPException(status_code=403, detail="签名验证失败")
    if not WECOM_TOKEN:
        # 未配置 Token 时无法验证签名，必须拒绝（否则等于公开的验证接口）
        print("[WeCom] 未配置 WECOM_TOKEN，无法验证签名")
        raise HTTPException(status_code=403, detail="签名验证失败")

    try:
        # 将base64字符串解码为原始字节，再用 latin-1 解码为字符串（保持字节值）
        echostr_bytes = base64.b64decode(echostr_encoded + '==')
        echostr_raw = echostr_bytes.decode('latin-1')
        print(f"[WeCom] echostr解码成功: len={len(echostr_raw)}")
    except Exception as e:
        print(f"[WeCom] echostr解码失败: {e}，使用原始字符串")
        echostr_raw = echostr_encoded

    if not verify_url_signature(signature, WECOM_TOKEN, timestamp, nonce, echostr_raw):
        print("[WeCom] URL验证签名失败")
        raise HTTPException(status_code=403, detail="签名验证失败")

    # 签名验证通过后，解密并返回echostr
    if echostr_encoded and WECOM_AES_KEY:
        try:
            encrypted = base64.b64decode(echostr_encoded + '==')
            decrypted = aes_decrypt(encrypted, WECOM_AES_KEY)
            print(f"[WeCom] echostr解密成功: {decrypted[:50]}...")
            return PlainTextResponse(decrypted)
        except Exception as e:
            print(f"[WeCom] echostr解密失败: {e}")
            return PlainTextResponse(echostr_encoded)

    return PlainTextResponse(echostr_encoded)


@router.post("/wecom/receive")
async def wecom_callback(request: Request):
    """
    接收企业微信应用消息回调（POST请求）
    """
    body = await request.body()
    xml_str = body.decode("utf-8")

    # 获取URL参数
    signature = ""
    timestamp = ""
    nonce = ""
    msg_signature = ""  # noqa: F841

    # 从URL解析（POST body是加密的XML）
    query_params = dict(request.query_params)
    signature = query_params.get("msg_signature", "")
    timestamp = query_params.get("timestamp", "")
    nonce = query_params.get("nonce", "")

    print(f"[WeCom POST] type=callback sig={signature[:8] if signature else 'N/A'}... ts={timestamp} nonce={nonce}")
    print(f"[WeCom POST] body_preview={xml_str[:200]}")

    # 验证签名：POST消息用Encrypt字段内容计算签名
    # 先尝试完整XML，再尝试单独Encrypt字段
    #
    # 安全要求（曾经的漏洞）：签名缺失时**不能**跳过校验直接处理。
    # 这个回调是公开端点（签名在 handler 内校验），缺参数就放行等于
    # 任何人都能伪造消息触发问答/摘要/生成任务，白白消耗算力并把
    # 知识库内容吐给攻击者。
    if not signature or not timestamp or not nonce:
        print("[WeCom] 缺少签名参数，拒绝处理")
        raise HTTPException(status_code=403, detail="签名验证失败")
    if not WECOM_TOKEN:
        # 没有配置 Token 就无法验证签名，此时必须拒绝，而不是"放行"
        print("[WeCom] 未配置 WECOM_TOKEN，无法验证签名，拒绝处理")
        raise HTTPException(status_code=403, detail="签名验证失败")

    encrypt_for_verify = None
    # 方法1：用完整XML字符串验证
    if verify_url_signature(signature, WECOM_TOKEN, timestamp, nonce, encrypt=xml_str):
        encrypt_for_verify = xml_str
    else:
        # 方法2：用Encrypt字段内容验证
        try:
            root = ET.fromstring(xml_str)  # noqa: S314
            encrypt_val = root.find("Encrypt").text or ""
            if encrypt_val and verify_url_signature(signature, WECOM_TOKEN, timestamp, nonce, encrypt=encrypt_val):
                encrypt_for_verify = encrypt_val
                print("[WeCom] 使用Encrypt字段内容验证签名")
        except Exception as e:
            print(f"[WeCom] XML解析/验证失败: {e}")

    if encrypt_for_verify is None:
        print("[WeCom] 消息签名验证失败，拒绝处理")
        raise HTTPException(status_code=403, detail="签名验证失败")

    # 解密消息（如果启用了AES加密）
    if WECOM_AES_KEY and encrypt_for_verify:
        try:
            # 用Encrypt字段的Base64内容解密
            encrypted_data = base64.b64decode(encrypt_for_verify)
            decrypted_xml = aes_decrypt(encrypted_data, WECOM_AES_KEY)
            if decrypted_xml is None:
                print("[WeCom] 消息解密失败（AppId验证不通过或其他原因）")
                return PlainTextResponse("success")
            xml_str = decrypted_xml
            print(f"[WeCom] 解密后消息: {xml_str[:200]}")
        except Exception as e:
            print(f"[WeCom] 消息解密失败: {e}")

    msg = parse_msg_xml(xml_str)
    msg_type = msg.get("MsgType", "")
    from_user = msg.get("FromUserName", "")
    agent_id = msg.get("AgentID", "")

    print(f"[WeCom] type={msg_type} from={from_user}")

    # ============ 消息去重（优先用 MsgId 屏蔽重试推送，次用内容hash） ============
    now = time.time()  # 统一时间戳（if/else都要用）
    msg_id = msg.get("MsgId", "")
    if msg_id:
        # 有 MsgId 的消息：只用 MsgId 做去重（屏蔽微信重试推送，不通知用户）
        msg_key = f"id:{msg_id}"
        if msg_key in _recent_messages:
            last_time, _ = _recent_messages[msg_key]
            if now - last_time < _MESSAGE_TTL:
                print(f"[WeCom] 消息去重（MsgId={msg_id}，微信重试推送），静默忽略")
                return PlainTextResponse("success")
        _recent_messages[msg_key] = (now, True)
        # 清理过期条目
        expired_keys = [k for k, v in _recent_messages.items() if now - v[0] >= _MESSAGE_TTL]
        for k in expired_keys:
            del _recent_messages[k]
    else:
        # 无 MsgId 的消息（如事件回调）：用内容 hash 去重（需要通知用户）
        msg_key = f"{from_user}:{msg_type}:{msg.get('Content', '')}:{msg.get('Event', '')}"
        if msg_key in _recent_messages:
            last_time, _ = _recent_messages[msg_key]
            if now - last_time < _MESSAGE_TTL:
                remaining = int(_MESSAGE_TTL - (now - last_time))
                print(f"[WeCom] 消息去重（内容hash={msg_key[:50]}...），忽略重复推送，剩余TTL={remaining}s")
                await send_text_message_async(from_user, f"⚠️ 检测到重复内容，请稍后再试或修改表述。\n\n剩余等待时间：约 {remaining} 秒", agent_id=agent_id)
                return PlainTextResponse("success")
        _recent_messages[msg_key] = (now, True)
        # 清理过期条目
        expired_keys = [k for k, v in _recent_messages.items() if now - v[0] >= _MESSAGE_TTL]
        for k in expired_keys:
            del _recent_messages[k]

    # ============ 处理文本消息 ============
    if msg_type == "text":
        content = msg.get("Content", "").strip()
        if content:
            # 去掉 @机器人 的前缀
            content = re.sub(r"@[^：:\s]+", "", content).strip()

        if not content:
            return PlainTextResponse("success")

        print(f"[WeCom] 处理消息: {content}")

        # ============ 命令路由 ============
        # 格式：命令[:] 内容（命令和内容之间用冒号分隔，命令不区分大小写）
        # 支持的命令：
        #   摘要: / 摘要 ：文本      → /api/summarize（短摘要）
        #   长摘要: / 长摘要 ：文本  → /api/summarize（长摘要）
        #   报告: / 报告 ：主题      → /api/synthesize（综合报告）
        #   检索: / 检索 ：关键词    → /api/search（纯检索）
        #   问答: / 问答 ：问题      → /api/qa（RAG问答）
        #   无命令前缀              → 默认识别为RAG问答

        cmd_pattern = re.match(r"^([\u4e00-\u9fa5a-zA-Z]+)[:：]\s*(.*)$", content)
        if cmd_pattern:
            cmd = cmd_pattern.group(1).lower()
            payload = cmd_pattern.group(2).strip()
            print(f"[WeCom] 命令解析: cmd={cmd}, payload_len={len(payload)}, content_len={len(content)}")
        else:
            # 无命令前缀，根据内容自动识别
            cmd = None
            payload = content
            print(f"[WeCom] 无命令前缀, content_len={len(content)}")

        # ============ 命令路由 ============
        # 支持的命令：
        #   摘要: / 摘要 ：文本      → /api/summarize（短摘要）
        #   长摘要: / 长摘要 ：文本  → /api/summarize（长摘要）
        #   报告: / 报告 ：主题      → /api/synthesize（综合报告）
        #   检索: / 检索 ：关键词    → /api/search（纯检索）
        #   问答: / 问答 ：问题      → /api/qa（RAG问答）
        #   ppt: / ppt ：主题        → PPT生成（/api/generate/ppt）
        #   信息图: / 信息图 ：主题  → 信息图生成（/api/generate/infographic）
        #   语音/播客:              → TTS语音生成（/api/generate/tts）
        #   无命令前缀              → 默认识别为RAG问答

        # 判断是否为摘要类命令
        is_summary_cmd = cmd in ("摘要", "summary", "summarize")
        is_long_summary_cmd = cmd in ("长摘要", "详细摘要", "long_summary")

        # 摘要命令必须无条件生效。
        # 旧实现写的是 `is_summary_cmd and content_too_long`（正文超过 100 字才算摘要），
        # 于是"摘要：把这段话总结一下"这种最常见的短文本请求被当成普通问答，
        # 直接去检索知识库回答——命令形同不存在。
        if is_long_summary_cmd or is_summary_cmd:
            if not payload:
                await send_text_message_async(from_user, "📝 请提供要摘要的文本，例如：\n摘要：这里是被摘要的文本内容...", agent_id=agent_id)
            else:
                level = "long" if is_long_summary_cmd else "short"
                answer = await summarize_text(payload, level=level)
                await send_text_message_async(from_user, answer, agent_id=agent_id)

        elif cmd == "报告" or cmd == "综合报告":
            if not payload:
                await send_text_message_async(from_user, "📋 请提供报告主题，例如：\n报告：AI在银行业的应用趋势", agent_id=agent_id)
            else:
                answer = await synthesize_report(payload, top_k=5)
                await send_text_message_async(from_user, answer, agent_id=agent_id)

        elif cmd == "检索" or cmd == "search":
            if not payload:
                await send_text_message_async(from_user, "🔍 请提供检索关键词，例如：\n检索：人力资源管理", agent_id=agent_id)
            else:
                answer = await search_knowledge(payload, top_k=5)
                await send_text_message_async(from_user, answer, agent_id=agent_id)

        elif cmd == "ppt" or cmd == "幻灯" or cmd == "slide":
            if not payload:
                await send_text_message_async(from_user, "📊 请提供PPT主题，例如：\nppt：银行业数字化转型", agent_id=agent_id)
            else:
                await asyncio.sleep(0.1)  # 让出事件循环
                await send_text_message_async(from_user, f"⏳ 正在为「{payload}」生成PPT，请稍候（约30秒）...", agent_id=agent_id)
                answer = await generate_ppt_content(payload, top_k=3)
                await send_text_message_async(from_user, answer, agent_id=agent_id)

        elif cmd == "信息图" or cmd == "infographic" or cmd == "图":
            if not payload:
                await send_text_message_async(from_user, "🖼️ 请提供信息图主题，例如：\n信息图：银行业数字化转型\n\n布局可选：article(默认)/timeline/comparison/stats\n风格可选：modern(默认)/gradient/elegant/fresh", agent_id=agent_id)
            else:
                # 支持「信息图：主题 / 布局 / 风格」格式
                parts = [p.strip() for p in payload.split("/")]
                topic = parts[0]
                layout = parts[1] if len(parts) > 1 else "article"
                style = parts[2] if len(parts) > 2 else "modern"
                await send_text_message_async(from_user, f"⏳ 正在为「{topic}」生成信息图，请稍候...", agent_id=agent_id)
                answer = await generate_infographic_content(topic, layout=layout, style=style, top_k=3)
                await send_text_message_async(from_user, answer, agent_id=agent_id)

        elif cmd == "语音" or cmd == "tts" or cmd == "播客" or cmd == "podcast" or cmd == "音频":
            if not payload:
                await send_text_message_async(from_user, "🎙️ 请提供语音主题，例如：\n语音：银行业数字化转型趋势\n播客：AI技术发展前景\n\n说明：「语音」为单人播报，「播客」为双人对话风格", agent_id=agent_id)
            else:
                is_podcast = cmd in ("播客", "podcast")
                mode = "dialogue" if is_podcast else "single"
                label = "双人播客" if is_podcast else "语音"
                await send_text_message_async(from_user, f"⏳ 正在生成{label}，请稍候...", agent_id=agent_id)
                answer = await generate_tts_content(payload, mode=mode, top_k=3)
                await send_text_message_async(from_user, answer, agent_id=agent_id)

        elif cmd == "问答" or cmd == "qa":
            if not payload:
                await send_text_message_async(from_user, "❓ 请提供问题，例如：\n问答：绩效考核的最佳实践是什么？", agent_id=agent_id)
            else:
                answer = await rag_query(payload, user_id=from_user)
                await send_text_message_async(from_user, answer, agent_id=agent_id)

        elif len(content) > 200 and not cmd:
            # 长文本且无有效命令前缀，提示用户使用浏览器
            await send_text_message_async(from_user, "📎 收到较长文本（超过200字），企业微信暂不支持长文本摘要功能。\n\n请使用浏览器访问 AI知识库（https://ai.chenli.uk/），在「文档摘要」功能中粘贴长文本进行摘要。", agent_id=agent_id)

        else:
            # 默认走 RAG 问答
            answer = await rag_query(content, user_id=from_user)
            print(f"[WeCom] rag_query完成, answer_len={len(answer) if answer else 0}")
            send_ok = await send_text_message_async(from_user, answer, agent_id=agent_id)
            print(f"[WeCom] send_text_message结果: {send_ok}")

        return PlainTextResponse("success")

    # ============ 处理进入会话事件 ============
    elif msg_type == "event":
        event = msg.get("Event", "")
        if event == "enter_agent":
            welcome = "👋 您好！我是 AI 知识库助手。请直接发送问题，我来帮您检索相关内容。"
            await send_text_message_async(from_user, welcome, agent_id=agent_id)
        return PlainTextResponse("success")

    # ============ 其他消息类型 ============
    else:
        print(f"[WeCom] 未处理: {msg_type}")
        return PlainTextResponse("success")
