"""CJK bigram 文本变换：让 FTS5(unicode61) 能命中中文。

R2：实现迁至 app/textutil.py（db 迁移与 rag/memory 共用、消除 db→rag 惰性导入）。
本模块保留 re-export——`from app.rag.cjk import cjk_bigram` 的既有导入面不变。
"""
from __future__ import annotations

from ..textutil import cjk_bigram

__all__ = ["cjk_bigram"]
