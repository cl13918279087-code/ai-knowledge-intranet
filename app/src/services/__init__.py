"""
services — 业务逻辑层
统一入口，禁止在 routers 层直接调用底层模块（vectorizer / rag_retriever 等）
"""
from services.retrieval import (
    semantic_search, bm25_search, hybrid_search,  # noqa: F401
    build_context, build_sources, rag_generate,  # noqa: F401
    filter_noisy_lines,  # noqa: F401
)
from services.document import (
    list_documents, vectorize_document,  # noqa: F401
    update_document_vectorized, delete_document_vectors,  # noqa: F401
)
from services.content_gen import (
    create_ppt, create_infographic, create_tts, create_podcast,  # noqa: F401
)
