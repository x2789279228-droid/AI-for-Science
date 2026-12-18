"""上下文索引文本（R7 自 chunking.py 逐字迁出）：index/display 双套 + 护栏 + LLM 富化。"""
from __future__ import annotations

import hashlib
import json

from ...llm import client as llm
from .. import chunking as _pkg

# ---------- 深挖工程 2.3：上下文索引文本（纯函数 + 护栏 + LLM） ----------

def build_index_text(paper_title: str, section_hier: str, text: str,
                     llm_context: str | None = None, extra: str = "") -> str:
    """索引文本构造（2.3，纯函数）：
    - title_section 档：`{论文标题} › {层级章节}\n{正文}`
    - llm 档：`{论文标题} › {层级章节}\n{LLM 上下文}\n{正文}`
    - extra：公式「读法」等只进索引的补充行（3.4，追加在正文后）。
    上下文/读法只进索引，永远不作为证据展示（展示侧只用 text）。"""
    head = " › ".join(p for p in ((paper_title or "").strip(),
                                  (section_hier or "").strip()) if p)
    parts = [p for p in (head, (llm_context or "").strip(), text or "",
                         (extra or "").strip()) if p]
    return "\n".join(parts)


def chunk_block_key(block_ids: list[str], text: str) -> str:
    """chunk_contexts 的缓存键（2.3）：sha1(block_ids 与 text[:200])。"""
    raw = json.dumps(list(block_ids or []), ensure_ascii=False) + "|" + (text or "")[:200]
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def chunk_context_guard(context: str, text: str) -> tuple[str, bool]:
    """2.3 护栏（纯函数）：句中数字与型号（实体）必须出现在块文本里，否则整句丢弃。
    返回 (保留的上下文, 是否丢弃)。"""
    from ..verify import _ENTITY_RE, _NUM_RE
    ctx = (context or "").strip()
    if not ctx:
        return "", False
    hay = (text or "").lower()
    for tok in _NUM_RE.findall(ctx) + _ENTITY_RE.findall(ctx):
        if tok.lower() not in hay:
            return "", True
    return ctx, False


def chunk_context_llm(text: str, paper_title: str, section_hier: str) -> tuple[str, bool]:
    """2.3 LLM 上下文句：一句话说明该块在论文中的位置与作用（≤40 词），
    禁止引入块外事实；temperature=0、关思考。返回 (context, guard_dropped)。

    护栏：句中数字/型号不在块文本里 → 整句丢弃（guard_dropped=True）；
    LLM 不可用/契约失败 → ("", False)（可重试，不落库）。"""
    from ...llm.prompts import resolve as _resolve
    from ...llm.schemas import ChunkContext

    system, pv = _resolve(
        "chunking", "system_context",
        "你为检索块写一句上下文说明（≤40 词）：说明它在论文中的位置与作用，"
        "禁止引入块外事实、禁止出现块内没有的数字。输出 JSON：{\"context\":\"一句话\"}。")
    user = (f"<paper>{paper_title}</paper>\n<section>{section_hier}</section>\n"
            f"<chunk>{text[:1200]}</chunk>\n请输出 JSON。")
    data = llm.chat_json_validated(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        ChunkContext, retries=1, module="chunk_context", audit_prompt=(text or "")[:200],
        prompt_version=pv, temperature=0.0, thinking="disabled")
    if not data:
        return "", False
    return _pkg.chunk_context_guard(data.get("context") or "", text)
