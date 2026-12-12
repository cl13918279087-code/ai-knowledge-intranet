# AI知识库 - 测试执行指南

## 目录结构

```
tests/
├── conftest.py              # Pytest配置和夹具
├── test_rag_retriever.py    # RAG检索模块单元测试
├── test_api_server.py      # API接口测试
├── 测试用例文档.md           # 完整测试用例文档
└── requirements-test.txt    # 测试依赖
```

## 快速开始

### 1. 安装测试依赖

```bash
pip install -r requirements-test.txt
```

### 2. 运行所有测试

```bash
cd /Users/clzxr/AI知识库/project/tests
pytest -v
```

### 3. 运行特定测试

```bash
# 仅运行检索模块测试
pytest test_rag_retriever.py -v

# 仅运行API测试
pytest test_api_server.py -v

# 仅运行RRF融合测试
pytest test_rag_retriever.py::TestRRFFusion -v
```

### 4. 生成覆盖率报告

```bash
pytest --cov=../src --cov-report=html
```

## 测试用例覆盖

| 用例ID | 描述 | 对应测试 |
|--------|------|----------|
| TC-RET-001~007 | 语义检索 | TestSemanticSearch |
| TC-RRF-001~005 | RRF融合 | TestRRFFusion |
| TC-CTX-001~003 | 上下文组装 | TestBuildContext |
| TC-RAG-001~005 | RAG生成 | TestRAGGenerate |
| TC-API-001~006 | 检索API | TestSearchAPI |
| TC-API-HEALTH-001~002 | 健康检查 | TestHealthAPI |
| TC-API-INFO-001 | Collection信息 | TestCollectionInfoAPI |
| TC-PERF-001~005 | 性能测试 | TestAPIPerformance |

## Mock策略

测试使用Mock隔离外部依赖：
- **Qdrant**: Mock `QdrantClient`，不连接真实数据库
- **Embedding模型**: Mock `SentenceTransformer`
- **Ollama LLM**: Mock `ollama.generate`

如需运行集成测试（连接真实服务）：
```bash
pytest -v --integration
```

## 预期测试结果

- **P0用例**: 应100%通过
- **P1用例**: 通过率 ≥ 90%
- **P2用例**: 通过率 ≥ 70%
