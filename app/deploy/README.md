# 构建与运行

## 一、本地运行（三平台一致）

要求：Python 3.10+、可选 Docker（用于 Qdrant）。

```bash
python manage.py init     # 创建数据目录与 .env
python manage.py check    # 环境自检（依赖、编码、中文文件名）
pip install -r requirements.txt
python manage.py serve    # 前台启动，默认 8081
```

Windows PowerShell 使用同样的命令，无需 `bash`：

```powershell
python manage.py init
python manage.py serve
```

## 二、容器运行

```bash
docker compose -f deploy/docker-compose.yml up -d
docker compose -f deploy/docker-compose.yml logs -f api
```

三个容器：`aikb_qdrant`（向量库）、`aikb_api`（服务）、`aikb_frontend`（静态页，8890）。

## 三、数据目录

由 `AIKB_HOME` 决定，默认 `~/AIKnowledgeBase`：

```text
$AIKB_HOME/
├── documents/   原始文档
├── uploads/     上传暂存
├── models/      模型缓存
├── data/        持久化状态
├── logs/        运行日志
├── generated/   生成物（信息图等）
├── tts/         语音产物
└── runtime/     进程 PID 与临时状态
```

## 四、平台差异说明

| 项 | Windows | Linux | macOS |
| --- | --- | --- | --- |
| 启动 | `python manage.py serve` | 同左 | 同左 |
| 后台运行 | `python manage.py start` | 同左 | 同左 |
| 日志轮转 | 需外部方案 | `logrotate.conf` | 需外部方案 |
| 语音合成 | edge-tts | edge-tts | edge-tts 或 `say` |
| 路径分隔符 | 由 `pathlib` 处理 | 同左 | 同左 |

## 五、常见问题

1. 端口被占用：改 `API_PORT`。
2. 中文文件名乱码：确认未使用 `open()` 默认编码，统一走 `paths.write_text`。
3. Windows 上安装 `sentence-transformers` 失败：先装 Visual C++ Build Tools，或改用容器运行。
