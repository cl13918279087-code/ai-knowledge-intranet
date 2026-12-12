"""
企业微信 Webhook 机器人发送模块
用于向企业微信群推送消息（无需自建应用，最快5分钟接入）
注意：使用 urllib 而非 requests，避免代理拦截问题
"""
import urllib.request
import json
from typing import Optional

import config

# ====== 配置 ======
WECOM_WEBHOOK_KEY = "YOUR_WEBHOOK_KEY_HERE"
WECOM_API_BASE = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key="


class WeComBot:
    """企业微信群机器人"""

    def __init__(self, webhook_key: str = WECOM_WEBHOOK_KEY):
        self.webhook_url = f"{WECOM_API_BASE}{webhook_key}"

    def send(self, payload: dict) -> bool:
        """发送消息到企微群"""
        try:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(  # noqa: S310
                self.webhook_url,
                data=data,
                headers={"Content-Type": "application/json; charset=utf-8"}
            )
            with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310
                resp = json.loads(r.read())
                if resp.get("errcode") == 0:
                    return True
                else:
                    print(f"WeCom Error: {resp}")
                    return False
        except Exception as e:
            print(f"WeCom send failed: {e}")
            return False

    def send_text(self, content: str, mentioned_list: list = None) -> bool:
        """发送文本消息"""
        payload = {
            "msgtype": "text",
            "text": {
                "content": content,
                "mentioned_list": mentioned_list or []
            }
        }
        return self.send(payload)

    def send_markdown(self, content: str) -> bool:
        """发送 Markdown 消息（支持部分Markdown语法）"""
        # 企业微信Markdown支持：标题、粗体、斜体、链接、代码、引用、列表
        payload = {
            "msgtype": "markdown",
            "markdown": {"content": content}
        }
        return self.send(payload)

    def send_news(self, articles: list) -> bool:
        """发送图文消息"""
        payload = {
            "msgtype": "news",
            "news": {
                "articles": articles
            }
        }
        return self.send(payload)

    def send_compact(self, title: str, content: str, url: str = "") -> bool:
        """发送紧凑的图文消息"""
        return self.send_news([{
            "title": title,
            "description": content[:50],
            "url": url or "https://example.com"
        }])

    def daily_report(self, phase: str, summary: str, metrics: dict) -> bool:
        """发送日/周报模板"""
        metrics_text = "\n".join([f"- {k}: **{v}**" for k, v in metrics.items()])
        md = f"""## {phase} 日报

### 完成情况
{summary}

### 核心指标
{metrics_text}

---
_由 AI知识库 系统自动推送_"""
        return self.send_markdown(md)


# 便捷函数
_default_bot: Optional[WeComBot] = None

def get_bot(webhook_key: str = None) -> WeComBot:
    """获取默认机器人实例，优先从 .env 读取 key"""
    global _default_bot
    if _default_bot is None:
        if WECOM_WEBHOOK_KEY == "YOUR_WEBHOOK_KEY_HERE":
            env_file = str(config.PROJECT_ROOT / ".env")
            try:
                with open(env_file, encoding="utf-8") as f:
                    for line in f:
                        if line.startswith("WECOM_WEBHOOK_KEY="):
                            key = line.strip().split("=", 1)[1].strip()
                            _default_bot = WeComBot(key)
                            break
            except FileNotFoundError:
                pass
        if _default_bot is None:
            _default_bot = WeComBot(webhook_key or WECOM_WEBHOOK_KEY)
    return _default_bot


if __name__ == "__main__":
    import os
    
    # 优先从环境变量读取 key
    key = os.environ.get("WECOM_WEBHOOK_KEY", WECOM_WEBHOOK_KEY)
    
    if key == "YOUR_WEBHOOK_KEY_HERE":
        print("⚠️  请先配置 WECOM_WEBHOOK_KEY")
        print("   1. 在企业微信群中添加群机器人")
        print("   2. 复制 Webhook URL 中的 key 部分")
        print("   3. 设置环境变量: export WECOM_WEBHOOK_KEY=你的key")
        exit(1)
    
    bot = get_bot(key)
    
    # 发送测试
    print("📤 发送测试消息...")
    ok = bot.send_text("🤖 AI知识库 Webhook 测试成功！")
    print("✅ 发送成功" if ok else "❌ 发送失败")
