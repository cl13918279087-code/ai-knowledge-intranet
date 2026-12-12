#!/bin/bash
# AI知识库 - Docker 镜像构建脚本
# 用法: bash deploy/build.sh [镜像标签]
#
# 示例:
#   bash deploy/build.sh                        # 使用默认标签
#   bash deploy/build.sh v1.0                   # 指定版本
#   bash deploy/build.sh latest                 # latest 标签
#
set -e

cd "$(dirname "$0")/.."

# 默认镜像标签
TAG="${1:-ai-knowledge-base:latest}"

echo "========================================="
echo "  AI知识库 - Docker 镜像构建"
echo "========================================="
echo "  镜像标签: $TAG"
echo "  项目目录: $(pwd)"
echo "========================================="

# 检查 Docker 是否可用
if ! command -v docker &> /dev/null; then
    echo "❌ Docker 未安装或未启动"
    echo "   请先安装 Docker: https://docs.docker.com/get-docker/"
    exit 1
fi

# 检查 requirements.txt 是否存在
if [ ! -f "requirements.txt" ]; then
    echo "❌ requirements.txt 不存在"
    exit 1
fi

echo ""
echo "[1/3] 检查依赖..."
echo "   Python 包:"
grep -E "^[a-zA-Z]" requirements.txt | sed 's/^/     /'

echo ""
echo "[2/3] 构建 Docker 镜像 (这可能需要几分钟)..."
docker build \
    -t "$TAG" \
    -f deploy/Dockerfile \
    .

echo ""
echo "[3/3] 验证镜像..."
docker images "$TAG" --format "table {{.Repository}}\t{{.Tag}}\t{{.Size}}\t{{.CreatedAt}}"

echo ""
echo "========================================="
echo "✅ 构建完成！"
echo "========================================="
echo ""
echo "下一步:"
echo "  1. 启动 Ollama 服务 (宿主机上):"
echo "     ollama serve"
echo "     ollama pull qwen2.5:7b"
echo "     ollama pull moka-ai/m3e-base"
echo ""
echo "  2. 启动向量数据库 (首次):"
echo "     docker-compose up -d qdrant"
echo ""
echo "  3. 导入向量数据:"
echo "     python src/ingest_documents.py"
echo ""
echo "  4. 启动 API 服务:"
echo "     docker-compose up -d api"
echo ""
echo "  5. 访问前端:"
echo "     http://localhost:8890"
echo ""
echo "或使用 docker-compose 一次性启动所有服务:"
echo "  docker-compose -f deploy/docker-compose.yml up -d"
echo ""
