"""混合检索包（R7）：indexing.py → indexing/ 包。

子模块：embeddings（本地模型/文本向量化）→ indexer（索引落库/FTS）→ dense →
rerank → media（图向量）→ hybrid（RRF 融合/混合检索）→ kg_channel / visual
（四通道检索的图通道与视觉通道：模块内延迟依赖 rag.kg，开关默认关）。
跨切缝调用经 `_pkg.<name>`（包属性）——`monkeypatch.setattr(indexing, "rerank_hits"...)`
等既有打桩语义不变。**全量 re-export**（含私有名与 R2 公开别名）。"""
from __future__ import annotations

# 旧单模块全局消费面（tests patch indexing.httpx / indexing.settings 等）
import httpx  # noqa: F401
import numpy as np  # noqa: F401

from ...config import settings  # noqa: F401 —— indexing.settings 即 config.settings 单例
from ...log import logger  # noqa: F401
from ...rag.cjk import cjk_bigram  # noqa: F401 —— indexing.cjk_bigram（旧单模块全局）
from . import dense, embeddings, hybrid, indexer, kg_channel, media, rerank, visual  # noqa: F401 —— 子模块 patch 面
from .dense import _paper_dense_block, _query_vector, dense_search, prefetch_query_vectors
from .embeddings import (
                     CHUNK_VEC_COLS,
                     _backend_mode,
                     _embed_texts,
                     _local_model,
                     _pack,
                     _unpack,
                     embedding_engine,
                     engine_dim,
                     engine_status,
                     engines_differ,
                     last_embed_error,
                     ledger_model,
                     record_ledger,
                     vision_available,
)
from .hybrid import (
                     _FIGURE_HINT,
                     _FORMULA_HINT,
                     _IDENT_TOKEN,
                     _TABLE_HINT_ZH,
                     _apply_summary_weight,
                     _boost_kind_hits,
                     _boost_table_hits,
                     _kind_only_search,
                     _query_terms,
                     _rescue_into_top5,
                     _table_only_search,
                     hybrid_search,
                     rrf_fuse,
)
from .indexer import (
                     _row_to_hit,
                     fts_search,
                     index_chunks,
                     index_chunks_range,
                     refresh_media_chunks,
)
from .kg_channel import kg_paper_prior, kg_search, rank_papers_with_prior
from .media import _figure_vec, embed_image
from .rerank import (
                     _RERANK_LAST_ERROR,
                     _paper_titles,
                     build_rerank_docs,
                     rerank_available,
                     rerank_hits,
)
from .visual import backfill_visual, index_visual, schedule_backfill, visual_search, visual_status

pack_vec = _pack          # R2 公开别名
unpack_vec = _unpack
query_vector = _query_vector


__all__ = [
                     "CHUNK_VEC_COLS",
                     "_FIGURE_HINT",
                     "_FORMULA_HINT",
                     "_IDENT_TOKEN",
                     "_RERANK_LAST_ERROR",
                     "_TABLE_HINT_ZH",
                     "_apply_summary_weight",
                     "_backend_mode",
                     "_boost_kind_hits",
                     "_boost_table_hits",
                     "_embed_texts",
                     "_figure_vec",
                     "_kind_only_search",
                     "_local_model",
                     "_pack",
                     "_paper_dense_block",
                     "_paper_titles",
                     "_query_terms",
                     "_query_vector",
                     "_rescue_into_top5",
                     "_row_to_hit",
                     "_table_only_search",
                     "_unpack",
                     "backfill_visual",
                     "build_rerank_docs",
                     "dense_search",
                     "embed_image",
                     "embedding_engine",
                     "engine_dim",
                     "engine_status",
                     "engines_differ",
                     "fts_search",
                     "hybrid_search",
                     "index_chunks",
                     "index_chunks_range",
                     "index_visual",
                     "kg_paper_prior",
                     "kg_search",
                     "last_embed_error",
                     "ledger_model",
                     "pack_vec",
                     "prefetch_query_vectors",
                     "query_vector",
                     "rank_papers_with_prior",
                     "record_ledger",
                     "refresh_media_chunks",
                     "rerank_available",
                     "rerank_hits",
                     "rrf_fuse",
                     "schedule_backfill",
                     "unpack_vec",
                     "vision_available",
                     "visual_search",
                     "visual_status",
]

