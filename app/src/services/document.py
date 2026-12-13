"""
services/document.py — 文档管理服务
文档上传、向量化、列表、删除
"""
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from config import QDRANT_URL, COLLECTION_NAME

from qdrant_client import QdrantClient
from qdrant_client.http import models
from vectorizer import vectorize_file

logger = logging.getLogger("document_service")

# ============ 文档列表 ============
def list_documents() -> list:
    """返回所有文档（按 source 分组）"""
    client = QdrantClient(url=QDRANT_URL)
    seen: dict[str, dict] = {}
    offset = None
    while True:
        results, offset = client.scroll(
            COLLECTION_NAME, limit=1000, offset=offset,
            with_payload=True, with_vectors=False,
        )
        for rec in results:
            payload = rec.payload or {}
            source = payload.get("source", "未知")
            if source in seen:
                seen[source]["count"] += 1
            else:
                seen[source] = {
                    "source": source,
                    "count": 1,
                    "doc_id": payload.get("doc_id"),
                }
        if offset is None or not results:
            break
    return list(seen.values())


# ============ 向量化单个文件 ============
def vectorize_document(
    file_path: Path,
    collection_name=COLLECTION_NAME,
    original_name: str | None = None,
    classification: str | None = None,
    owner: str | None = None,
) -> dict:
    """Vectorize a single file, return processing result.

    ``classification`` and ``owner`` are written onto every chunk so that
    retrieval can filter by clearance before searching.
    """
    logger.info(f"Vectorizing: {file_path} classification={classification} owner={owner}")
    result = vectorize_file(
        file_path.name,
        original_name=original_name,
        classification=classification,
        owner=owner,
    )
    # vectorize_file 返回的键是 "chunks"；原来取 "chunk_count" 永远取不到，
    # 于是每条向量化日志都写 "chunks: 0"，运维据此判断就是"没入库"。
    logger.info(f"Vectorized: {file_path}, chunks: {result.get('chunks', 0)}")
    return result


# ============ 更新文档 ============
def update_document_vectorized(file_path: Path) -> dict:
    """删除旧向量 + 重新向量化"""
    client = QdrantClient(url=QDRANT_URL)
    source = file_path.name
    payload = {"source": source}  # noqa: F841

    # 查找现有记录
    results, _ = client.scroll(
        COLLECTION_NAME, limit=100, offset=None,
        scroll_filter=models.Filter(
            must=[models.FieldCondition(key="source", match=models.MatchValue(value=source))]
        ),
        with_payload=True, with_vectors=False,
    )

    # 删除旧记录
    if results:
        point_ids = [r.id for r in results]
        client.delete(collection_name=COLLECTION_NAME, points_selector=point_ids)
        logger.info(f"已删除旧向量: {source}, 共 {len(point_ids)} 条")

    # 重新向量化
    return vectorize_file(file_path.name)


# ============ 删除文档 ============
def delete_document_vectors(source_name: str) -> int:
    """删除指定文档名的所有向量"""
    client = QdrantClient(url=QDRANT_URL)
    deleted_count = 0
    offset = None
    while True:
        results, offset = client.scroll(
            COLLECTION_NAME, limit=1000, offset=offset,
            scroll_filter=models.Filter(
                must=[models.FieldCondition(key="source", match=models.MatchValue(value=source_name))]
            ),
            with_payload=True, with_vectors=False,
        )
        if not results:
            break
        point_ids = [r.id for r in results]
        client.delete(collection_name=COLLECTION_NAME, points_selector=point_ids)
        deleted_count += len(point_ids)
        logger.info(f"删除向量: {source_name}, 本批 {len(point_ids)} 条")
        if offset is None:
            break
    return deleted_count
