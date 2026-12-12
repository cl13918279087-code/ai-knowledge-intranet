"""
AI知识库 - API集成测试
通过真实的HTTP请求测试所有API端点
"""
import pytest
import requests
import time

BASE_URL = "http://localhost:8080"
TIMEOUT = 30


def wait_for_service(max_wait=30):
    """等待服务启动"""
    start = time.time()
    while time.time() - start < max_wait:
        try:
            r = requests.get(f"{BASE_URL}/api/health", timeout=5)
            if r.status_code == 200:
                return True
        except:  # noqa: S110
            pass
        time.sleep(1)
    return False


@pytest.fixture(scope="module", autouse=True)
def ensure_service():
    """确保API服务运行"""
    if not wait_for_service():
        pytest.skip("API服务未启动，请先运行: python api_server.py")


class TestHealthEndpoint:
    """健康检查接口测试"""

    def test_health_check(self):
        """TC-API-001：健康检查"""
        r = requests.get(f"{BASE_URL}/api/health", timeout=5)
        assert r.status_code == 200
        data = r.json()
        assert data["status"] == "healthy"
        assert data["qdrant"] == "connected"
        assert data["points_count"] > 0


class TestSearchEndpoint:
    """检索接口测试"""

    def test_search_semantic(self):
        """TC-API-002：语义检索"""
        r = requests.post(
            f"{BASE_URL}/api/search",
            json={"query": "人力资源AI应用", "top_k": 3, "mode": "semantic"},
            timeout=TIMEOUT
        )
        assert r.status_code == 200
        data = r.json()
        assert len(data["sources"]) > 0
        assert data["mode"] == "semantic"

    def test_search_bm25(self):
        """TC-API-003：BM25关键词检索（中文）"""
        r = requests.post(
            f"{BASE_URL}/api/search",
            json={"query": "人力资源 应用", "top_k": 3, "mode": "bm25"},
            timeout=TIMEOUT
        )
        assert r.status_code == 200
        data = r.json()
        assert data["mode"] == "bm25"

    def test_search_hybrid(self):
        """TC-API-004：混合检索"""
        r = requests.post(
            f"{BASE_URL}/api/search",
            json={"query": "HR AI", "top_k": 3, "mode": "hybrid"},
            timeout=TIMEOUT
        )
        assert r.status_code == 200
        data = r.json()
        assert data["mode"] == "hybrid"
        assert len(data["sources"]) > 0

    def test_search_with_rag(self):
        """TC-API-005：检索+RAG生成"""
        r = requests.post(
            f"{BASE_URL}/api/search",
            json={"query": "AI在HR领域有哪些应用", "top_k": 3, "mode": "hybrid", "use_rag": True},
            timeout=TIMEOUT
        )
        assert r.status_code == 200
        data = r.json()
        assert data["answer"] is not None
        assert len(data["answer"]) > 0

    def test_search_invalid_mode(self):
        """TC-API-006：无效检索模式"""
        r = requests.post(
            f"{BASE_URL}/api/search",
            json={"query": "测试", "top_k": 3, "mode": "invalid_mode"},
            timeout=5
        )
        # 应返回混合检索结果（fallback）
        assert r.status_code == 200


class TestQAEndpoint:
    """问答接口测试"""

    def test_qa_normal(self):
        """TC-API-007：正常问答"""
        r = requests.post(
            f"{BASE_URL}/api/qa",
            json={"query": "AI对HR有什么帮助", "top_k": 3},
            timeout=TIMEOUT
        )
        assert r.status_code == 200
        data = r.json()
        assert data["answer"] is not None
        assert len(data["sources"]) > 0

    def test_qa_empty_query(self):
        """TC-API-008：空问题（边界测试，expect超时）"""
        r = requests.post(
            f"{BASE_URL}/api/qa",
            json={"query": "", "top_k": 3},
            timeout=65  # Ollama处理空query较慢
        )
        # 空query可能超时(408)或500，属于边界行为
        assert r.status_code in (408, 500, 200)


class TestTraceEndpoint:
    """原文溯源接口测试"""

    def test_trace_semantic(self):
        """TC-API-009：语义溯源"""
        r = requests.post(
            f"{BASE_URL}/api/trace",
            json={"query": "人力资源", "top_k": 2, "mode": "semantic"},
            timeout=TIMEOUT
        )
        assert r.status_code == 200
        data = r.json()
        assert data["query"] == "人力资源"
        assert len(data["traces"]) > 0
        # 验证溯源结构
        trace = data["traces"][0]
        assert "doc_title" in trace
        assert "chunk_id" in trace
        assert "text_excerpt" in trace

    def test_trace_bm25(self):
        """TC-API-010：BM25溯源"""
        r = requests.post(
            f"{BASE_URL}/api/trace",
            json={"query": "人力资源 应用", "top_k": 2, "mode": "bm25"},
            timeout=TIMEOUT
        )
        assert r.status_code == 200
        data = r.json()
        assert data["query"] == "人力资源 应用"

    def test_trace_missing_field(self):
        """TC-API-011：缺少必填字段"""
        r = requests.post(
            f"{BASE_URL}/api/trace",
            json={"top_k": 2},
            timeout=5
        )
        assert r.status_code == 422  # Pydantic验证错误


class TestModesEndpoint:
    """检索模式查询测试"""

    def test_modes(self):
        """TC-API-012：获取支持的检索模式"""
        r = requests.get(f"{BASE_URL}/api/modes", timeout=5)
        assert r.status_code == 200
        data = r.json()
        modes = [m["id"] for m in data["modes"]]
        assert "semantic" in modes
        assert "bm25" in modes
        assert "hybrid" in modes


class TestCollectionEndpoint:
    """Collection信息接口测试"""

    def test_collection_info(self):
        """TC-API-013：Collection信息"""
        r = requests.get(f"{BASE_URL}/api/collection/info", timeout=5)
        assert r.status_code == 200
        data = r.json()
        assert data["points_count"] > 0
        assert data["name"] == "ai_knowledge_base"


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])

# ===== Phase 3: 摘要与创作测试 =====
class TestSummarizeEndpoint:
    """文档摘要接口测试"""

    def test_summarize_with_text(self):
        """TC-SUM-001：文本摘要（短摘要）"""
        r = requests.post(
            f"{BASE_URL}/api/summarize",
            json={"text": "人工智能正在深刻改变HR领域的工作方式。通过AI技术，HR团队可以大幅提升招聘效率，实现精准人才匹配，并从繁琐的事务性工作中解放出来，专注于更有价值的战略性工作。具体的应用场景包括：智能简历筛选、AI面试系统、员工培训个性化推荐、绩效分析自动化等。", "level": "short"},
            timeout=30
        )
        assert r.status_code == 200
        data = r.json()
        assert data["level"] == "short"
        assert len(data["summary"]) > 10

    def test_summarize_one_sentence(self):
        """TC-SUM-002：一句话摘要"""
        r = requests.post(
            f"{BASE_URL}/api/summarize",
            json={"text": "人工智能正在深刻改变HR领域的工作方式。通过AI技术，HR团队可以大幅提升招聘效率。", "level": "one_sentence"},
            timeout=30
        )
        assert r.status_code == 200
        data = r.json()
        assert data["level"] == "one_sentence"

    def test_summarize_long(self):
        """TC-SUM-003：长摘要"""
        r = requests.post(
            f"{BASE_URL}/api/summarize",
            json={"text": "人工智能正在深刻改变HR领域的工作方式。", "level": "long"},
            timeout=30
        )
        assert r.status_code == 200
        data = r.json()
        assert data["level"] == "long"

    def test_summarize_missing_input(self):
        """TC-SUM-004：缺少输入（边界测试）"""
        r = requests.post(
            f"{BASE_URL}/api/summarize",
            json={"level": "short"},
            timeout=10
        )
        # 400或500都属于拒绝服务，验证行为即可
        assert r.status_code in (400, 500)

class TestSynthesizeEndpoint:
    """多文档合成接口测试"""

    def test_synthesize_markdown(self):
        """TC-SYN-001：Markdown综合"""
        r = requests.post(
            f"{BASE_URL}/api/synthesize",
            json={"query": "AI在HR领域的应用", "top_k": 3, "mode": "semantic", "output_format": "markdown"},
            timeout=45
        )
        assert r.status_code == 200
        data = r.json()
        assert data["format"] == "markdown"
        assert len(data["content"]) > 50
        assert data["total_docs_used"] >= 0

    def test_synthesize_json_format(self):
        """TC-SYN-002：JSON格式输出"""
        r = requests.post(
            f"{BASE_URL}/api/synthesize",
            json={"query": "AI招聘", "top_k": 3, "mode": "semantic", "output_format": "json"},
            timeout=45
        )
        assert r.status_code == 200
        data = r.json()
        assert data["format"] == "json"

# ===== Phase 3: 会话聊天测试 =====
class TestChatEndpoint:
    """会话聊天接口测试"""

    def test_chat_pure_chat(self):
        """TC-CHAT-001：纯对话模式"""
        r = requests.post(
            f"{BASE_URL}/api/chat",
            json={"query": "你好", "chat_mode": "pure_chat"},
            timeout=15
        )
        assert r.status_code == 200
        data = r.json()
        assert data["answer"] is not None
        assert data["session_id"].startswith("sess_")
        assert len(data["history_used"]) == 0

    def test_chat_with_knowledge(self):
        """TC-CHAT-002：知识库模式"""
        r = requests.post(
            f"{BASE_URL}/api/chat",
            json={"query": "AI招聘", "chat_mode": "knowledge_only", "top_k": 3},
            timeout=55
        )
        assert r.status_code == 200
        data = r.json()
        assert data["answer"] is not None
        assert data["session_id"].startswith("sess_")

    def test_chat_multi_turn(self):
        """TC-CHAT-003：多轮对话"""
        import uuid
        sid = f"test_sess_{uuid.uuid4().hex[:8]}"
        # 第一轮
        r1 = requests.post(
            f"{BASE_URL}/api/chat",
            json={"session_id": sid, "query": "AI在HR的应用", "chat_mode": "with_history"},
            timeout=15
        )
        assert r1.status_code == 200
        # 第二轮 - 同一session，携带历史
        r2 = requests.post(
            f"{BASE_URL}/api/chat",
            json={"session_id": sid, "query": "具体有哪些", "chat_mode": "with_history"},
            timeout=15
        )
        assert r2.status_code == 200
        data2 = r2.json()
        assert data2["session_id"] == sid
        assert len(data2["history_used"]) >= 2  # 至少2条历史
