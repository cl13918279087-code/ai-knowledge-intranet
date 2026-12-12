"""
services — 业务逻辑层
统一入口，禁止在 routers 层直接调用底层模块（vectorizer / rag_retriever 等）
"""
from services.retrieval import (
    semantic_search, bm25_search, hybrid_search,
    build_context, build_sources, rag_generate,
    filter_noisy_lines,
)
from services.document import (
    list_documents, vectorize_document,
    update_document_vectorized, delete_document_vectors,
)
from services.content_gen import (
    create_ppt, create_infographic, create_tts, create_podcast,
)
