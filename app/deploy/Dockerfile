# AI 知识库 — 跨平台运行镜像
# 构建: docker build -t ai-knowledge-base:0.6.0 -f deploy/Dockerfile .
# 说明: 不使用 curl | sh 方式安装构建工具，避免内网与供应链风险

FROM python:3.12-slim AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip==24.2 \
    && /opt/venv/bin/pip install -r requirements.txt

# ============ 运行阶段 ============
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/opt/venv/bin:$PATH" \
    API_PORT=8080 \
    QDRANT_URL=http://qdrant:6333

# libgomp1 为 torch/sentence-transformers 运行期依赖；curl 供健康检查使用
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 appuser

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
COPY --chown=appuser:appuser src/ ./src/
COPY --chown=appuser:appuser frontend/ ./frontend/
COPY --chown=appuser:appuser manage.py requirements.txt ./

USER appuser

# 数据目录固定为容器内路径，由 volume 挂载；不依赖宿主机绝对路径
ENV AIKB_HOME=/data
VOLUME ["/data"]

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 \
    CMD curl -sf http://localhost:8080/api/health || exit 1

CMD ["python", "-m", "uvicorn", "api_server:app", "--host", "0.0.0.0", "--port", "8080", "--app-dir", "src"]
