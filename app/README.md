# AI 知识库服务（跨平台版）

企业内部文档语义检索与问答服务。本目录是基于私有仓库 `ai-knowledge-base` 的**跨操作系统通用化**版本，可在 Windows / Linux / macOS 上以同一套命令运行。

## 一、与原版的差异

1. **零硬编码路径**：所有数据目录由 `AIKB_HOME` 决定，默认 `~/AIKnowledgeBase`；不再出现 `/Users/<name>/...`、`/opt/homebrew/...`、`/tmp/...`。
2. **配置全环境变量化**：`src/config.py` 只读取 `AIKB_*` / `QDRANT_URL` / `OLLAMA_HOST` 等变量，并带默认值。
3. **路径与编码工具层**：`src/paths.py` 统一处理文件名净化（Windows 保留字、非法字符、长度上限）、NFC 归一化、UTF-8 + LF 读写、原子写、跨平台路径比较。
4. **启动器改用 Python**：`manage.py` 取代 `start_service.sh` 与 launchd plist，三平台同一命令。
5. **容器配置去宿主化**：`deploy/docker-compose.yml` 使用命名卷与 `${VAR:-default}`，不再绑定宿主机缓存目录。
6. **依赖补全**：`requirements.txt` 补齐源码实际引用但原清单缺失的 8 个包（edge-tts、pymupdf、openpyxl、pillow、python-docx、python-pptx、jieba、numpy）。
7. **三平台 CI**：`.github/workflows/app-ci.yml` 在 ubuntu / windows / macos × Python 3.11 / 3.12 上运行单元测试与硬编码扫描。

## 二、快速开始

```bash
python manage.py init      # 建目录、生成 .env
pip install --require-hashes -r requirements.lock   # 生产/内网部署走哈希锁
# 开发机可用：pip install -r requirements.txt
python manage.py check     # 自检
python manage.py serve     # 启动，默认 8081
```

容器方式：

```bash
docker compose -f deploy/docker-compose.yml up -d
```

## 三、目录结构

```text
app/
├── manage.py              跨平台启动器
├── requirements.txt       直接依赖（含版本）
├── requirements.lock      全量依赖 + sha256 哈希（pip-compile 生成）
├── .env.example           环境变量模板
├── .dockerignore
├── src/
│   ├── config.py          环境变量驱动配置
│   ├── paths.py           路径与编码工具层
│   ├── api_server.py      FastAPI 入口
│   ├── routers/           API 路由
│   ├── services/          检索、文档、生成服务
│   ├── content_gen/       TTS / 信息图 / PPT 生成
│   └── channels/          企业微信接入
├── frontend/              静态前端
├── deploy/                Dockerfile、compose、nginx、logrotate
└── tests/                 单元测试（跨平台用例见 test_paths.py）
```

## 四、环境变量

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `AIKB_HOME` | `~/AIKnowledgeBase` | 数据根目录 |
| `API_HOST` | `0.0.0.0` | 监听地址 |
| `API_PORT` | `8081` | 监听端口 |
| `QDRANT_URL` | `http://localhost:6333` | 向量库地址 |
| `COLLECTION_NAME` | `ai_knowledge_base` | 集合名 |
| `AIKB_EMBEDDING_MODEL` | `moka-ai/m3e-base` | 嵌入模型，可指向本地路径 |
| `AIKB_LLM_MODEL` | `qwen2.5:1.5b` | 生成模型 |
| `OLLAMA_HOST` | `http://127.0.0.1:11434` | 推理服务 |
| `AIKB_TOP_K` | `5` | 召回条数 |

完整清单见 `.env.example`。

## 五、验证

```bash
python -m pytest tests/test_paths.py tests/test_config.py -v
```

`test_config.py::test_no_absolute_paths_in_source` 会对 `src/` 全量扫描，出现 `/Users/`、`/opt/homebrew`、`launchctl` 即失败——这是跨平台约束的自动守卫。

## 六、已知限制

1. TTS 依赖 edge-tts 联网；内网离线环境需预置语音模型或关闭该功能。
2. `sentence-transformers` 首次运行需下载权重，离线部署请把 `AIKB_EMBEDDING_MODEL` 指向本地目录。
3. macOS 特有 `say` 命令仅作为 edge-tts 失败后的兜底，Linux / Windows 上不可用。
4. 前端为静态页，未做构建流程，直接由 nginx 托管。
