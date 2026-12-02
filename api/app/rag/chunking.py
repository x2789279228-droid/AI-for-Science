"""Section-aware 切块（方案 §4.2）：按标题层级切，~900 字符，重叠 100，
每块携带溯源锚点 (paper_id, section_path, page, bbox)。

深挖工程 2.2/2.3：hierarchical_path（层级章节路径）与 build_index_text /
chunk_context_llm（上下文索引文本）——索引文本与展示文本分离的纯函数侧。"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

TARGET = 900
OVERLAP = 100
MIN_LEN = 40
ENUM_MIN = 8     # v2.3.0 枚举项成块下限（低于此与相邻项合并）

# v2.3.0 枚举/SOP 拆项：完整【】注记（残缺首尾括号留在 core）
_BRACKET = re.compile(r"【[^】]{2,80}】")
# 步骤边界：句界（全角标点/换行）后跟 1-2 位编号 + [.、)）]——英文半角句号不在
# 句界集内，英文正文（"model. 2. We…"）不误切；1400W/（1-2）/版本号无编号标点不触发
_STEP_BOUND = re.compile(r"(?<=[。；！？\n])[ \t]*(?=\d{1,2}[.、)）])")


def _enum_items(text: str) -> list[str]:
    """枚举/SOP 块拆项（v2.3.0）：①≥2 条完整【】注记逐条抽出；②"句界+编号"步骤逐条切。

    背景：茶饮 SOP 类文档的"底放冰块隔冰打奶盖"这类关键句原先被并进 ~900 字大块，
    与反复出现列名的配方表竞争 BM25 时词面重合被稀释——逐项成块后短句自身即
    高密度检索单元。<2 项视为普通段落（返回空，走原缓冲合并路径）。
    """
    items: list[str] = []
    core = text
    brackets = _BRACKET.findall(text)
    if len(brackets) >= 2:
        core = _BRACKET.sub(" ", text)
        items.extend(b.strip() for b in brackets)
    core = core.strip()
    if _STEP_BOUND.search(core):
        items.extend(s.strip(" \t；;") for s in _STEP_BOUND.split(core) if s.strip(" \t；;"))
    elif len(core) >= 4:
        items.append(core)   # 残缺括号的首尾片段常是关键句（解析丢括号），保留
    # 过短项并入相邻项（<ENUM_MIN 的孤立短语与邻项合并，保检索词面密度）
    merged: list[str] = []
    for it in items:
        it = it.strip()
        if not it:
            continue
        if merged and (len(it) < ENUM_MIN or len(merged[-1]) < ENUM_MIN):
            merged[-1] = f"{merged[-1]} {it}"
        else:
            merged.append(it)
    return merged if len(merged) >= 2 else []


FIGURE_CAP = 150        # 3.1：每篇图块上限（UDL 403 张图的规模护栏）
FIGURE_MIN_PX = 200     # 3.1：短边 <200px 的图不索引

_FIG_NUM = re.compile(r"^(?:Figure|Fig\.?|图)\s*(\d+(?:\.\d+)?)", re.IGNORECASE)


def _figure_pixel_size(path: str) -> tuple[int, int] | None:
    """图片像素尺寸（PIL 惰性）；文件/库不可用返回 None（不跳过，如实索引）。"""
    try:
        from PIL import Image
        with Image.open(path) as im:
            return im.size
    except Exception:  # noqa: BLE001 —— 尺寸未知不构成跳过理由
        return None


def _caption_block_ids(docir: dict, caption: str) -> list[str]:
    """图注 → 块 id（图注前 40 字归一子串匹配；找不到留空）。"""
    key = re.sub(r"\s+", "", (caption or "")[:40]).lower()
    if not key:
        return []
    for b in docir.get("blocks") or []:
        txt = re.sub(r"\s+", "", (b.get("text") or "")).lower()
        if key and key in txt and b.get("id"):
            return [b["id"]]
    return []


def chunk_docir(docir: dict[str, Any], figure_descs: dict[str, str] | None = None,
                formula_reads: dict[str, str] | None = None) -> list[dict]:
    """DocIR blocks → chunks。摘要级（level-1 标题下的首段）标记 kind=summary 供章节概览。

    深挖工程 3.1/3.4：figures → kind="figure" 图块（展示文本带图注与模型描述；
    描述缺失只出图注行）；含公式块的 chunk 标 has_formula 并把「读法」行注入
    index_extra（只进索引，展示不变）。figure_descs/formula_reads 由调用方从
    figure_descs / formula_reads 表取（键：figure_id / block_id）。"""
    blocks = docir.get("blocks", [])
    # 无 blocks 也继续：图块/表块/公式段各自独立（3.1 纯图版面也应出图块）
    # 按 section 分组，保持阅读顺序
    sections: dict[str, list[dict]] = {}
    order: list[str] = []
    for blk in blocks:
        sp = blk.get("section_path") or "_front"
        if sp not in sections:
            sections[sp] = []
            order.append(sp)
        sections[sp].append(blk)

    chunks: list[dict] = []
    last_real_id = ""   # Round6：上一 flush 的最后真实块 id（重叠尾巴的锚）
    for sp in order:
        sec_blocks = sections[sp]
        buf: list[dict] = []
        buf_len = 0

        def flush(section: str = sp) -> None:
            nonlocal buf, buf_len, last_real_id
            if not buf:
                return
            text = "\n".join(b["text"] for b in buf).strip()
            if len(text) >= MIN_LEN:
                pages = sorted({b["page"] for b in buf})
                chunks.append({
                    "text": text,
                    "page": pages[0],
                    "pages": pages,
                    "bbox": buf[0]["bbox"],
                    "section_path": section,
                    "section_hier": _chunk_section_hier(docir, buf, section),
                    "block_ids": list(dict.fromkeys(b["id"] for b in buf if b.get("id"))),
                    "kind": "detail",
                })
                # Round6：记最后真实块 id——下一块的重叠尾巴文本出自它。取上一
                # chunk 的 block_ids[-1] 会漏锚（其 ids 可能为空，如标题后首块）
                last_real_id = next((b["id"] for b in reversed(buf) if b.get("id")),
                                    last_real_id)
            buf, buf_len = [], 0

        for blk in sec_blocks:
            if blk["type"] == "heading":
                continue
            text = blk["text"]
            # v2.3.0 枚举/SOP 拆项：步骤/【】注记逐条成块（先清缓冲，不与散文混并）
            items = _enum_items(text)
            if items:
                flush()
                for it in items:
                    chunks.append({
                        "text": it,
                        "page": blk["page"],
                        "pages": [blk["page"]],
                        "bbox": blk["bbox"],
                        "section_path": sp,
                        "section_hier": _chunk_section_hier(docir, [blk], sp),
                        "block_ids": [blk["id"]] if blk.get("id") else [],
                        "kind": "detail",
                    })
                continue
            # 超长段内切（句子边界）
            for piece in _split_long(text):
                if buf_len + len(piece) > TARGET and buf_len > MIN_LEN:
                    n_before = len(chunks)
                    flush()
                    # 重叠：把上一块尾部 100 字符带入（挂 last_real_id——重叠文本
                    # 出自该块）。Round6 守卫：仅当本次 flush **真正产出**才带重叠
                    # （短文本被丢弃时 chunks[-1] 指向旧块，尾巴来源错位使该 chunk
                    # 的块锚覆盖系统性 <0.85——Attention 5/73 实证）
                    if len(chunks) > n_before:
                        tail = chunks[-1]["text"][-OVERLAP:]
                        buf.append({"id": last_real_id,
                                    "text": tail, "page": chunks[-1]["page"],
                                    "bbox": chunks[-1]["bbox"]})
                        buf_len = len(tail)
                buf.append(blk if piece is text else {**blk, "text": piece})
                buf_len += len(piece)
        flush()

    # 表格块：每表一个 chunk（markdown 原文），数值/超参类问题靠它被 BM25 精确命中
    # v2.3.0：表头行带编号/标题/所属章节 + 同页上文——纯表格块反复出现列名（如
    # "冰块/g"）会抢占 BM25 却回答不了"作用/场景"类问题；带上下文让"该表在讲什么"
    # 可被语义检索命中，也帮助 rerank/judge 正确判其可答范围
    for t in docir.get("tables", []):
        md = (t.get("markdown") or "").strip()
        if len(md) < MIN_LEN:
            continue
        sec = _table_section(docir, t)
        cap = " · ".join(x for x in [str(t["number"]) if t.get("number") else "",
                                     (t.get("title") or "").strip()] if x)
        head = f"[表格 {t.get('id', '')}" + (f" · {cap}" if cap else "") + f" · §{sec}]"
        prev = _table_prev_text(docir, t)
        body = head + (f"\n上文：{prev}" if prev else "") + f"\n{md[:4000]}"
        chunks.append({
            "text": body,
            "page": t.get("page", 0),
            "pages": [t.get("page", 0)],
            "bbox": t.get("bbox") or [],
            "section_path": sec,
            "section_hier": _table_section_hier(docir, t) or sec,
            "block_ids": [t.get("id", "")] if t.get("id") else [],
            "kind": "table",
        })

    # 章节摘要块：每个 level-1 章节生成一条概览（页范围）
    for t in docir.get("toc", []):
        if t.get("level") != 1:
            continue
        sec_chunks = [c for c in chunks if c["section_path"] == t["title"]]
        if sec_chunks:
            # Round6：概览块回填该章块 id 并集（cap 8）——概览 text 取自首块正文，
            # 空 block_ids 使其命中时溯源无锚（round5 cell_quote 残余之一）
            _ids: list[str] = []
            for c0 in sec_chunks:
                for b0 in c0["block_ids"]:
                    if b0 not in _ids:
                        _ids.append(b0)
                    if len(_ids) >= 8:
                        break
                if len(_ids) >= 8:
                    break
            chunks.append({"text": f"[章节概览] {t['title']}（pp.{sec_chunks[0]['page']}-{sec_chunks[-1]['page']}）："
                                   + sec_chunks[0]["text"][:300],
                           "page": t["page"], "pages": [t["page"]],
                           "bbox": sec_chunks[0]["bbox"], "section_path": t["title"],
                           "section_hier": (t.get("title") or ""),
                           "block_ids": _ids, "kind": "summary"})

    # ---- 3.4 公式：含公式块的 chunk 标 has_formula，读法行只进索引（index_extra）----
    reads = formula_reads or {}
    blocks_by_id = {b.get("id"): b for b in docir.get("blocks") or []}

    def _formula_reads_of(block_ids: list[str]) -> list[str]:
        out = []
        for bid in block_ids:
            b = blocks_by_id.get(bid) or {}
            latex = (b.get("latex") or "").strip()
            if latex and latex.lower() != "none" and reads.get(bid):
                out.append(f"读法: {reads[bid]}")
        return out

    for ch in chunks:
        freads = _formula_reads_of(ch.get("block_ids") or [])
        has_f = any(((blocks_by_id.get(bid) or {}).get("latex") or "").strip().lower()
                    not in ("", "none") for bid in (ch.get("block_ids") or []))
        ch["has_formula"] = bool(has_f)
        if freads:
            ch["index_extra"] = "\n".join(freads)

    # ---- 3.1 图块：figures → kind="figure"（短边 <200px 不索引；每篇上限 150）----
    descs = figure_descs or {}
    figs = sorted(docir.get("figures") or [], key=lambda f: (f.get("page", 0), str(f.get("id"))))
    added = 0
    for f in figs:
        if added >= FIGURE_CAP:
            break
        path = f.get("image_path") or ""
        size = _figure_pixel_size(path) if path else None
        caption_txt = (f.get("caption") or "").strip()
        # 短边 <200px 的**无图注**小图不索引（图标噪声）；带图注的小线图要索引——
        # UDL 实测 297 张小图中 139 张带图注（3.7 金标正是它们；图注即文本价值）
        if size and min(size) < FIGURE_MIN_PX and not caption_txt:
            continue
        fid = f.get("id") or ""
        caption = (f.get("caption") or "").strip()
        m = _FIG_NUM.match(caption)
        num = m.group(1) if m else ""
        sec = _table_section(docir, {"page": f.get("page", 0)}) or "前言"
        head = f"[图 {num or fid} · p{f.get('page', 0)} · §{sec}]"
        body = head + (" " + caption if caption else " （无图注）")
        desc = descs.get(fid)
        if desc:
            body += f"\n图说明（模型生成）：{desc}"
        prev = _table_prev_text(docir, {"page": f.get("page", 0)})
        bids = _caption_block_ids(docir, caption)
        chunks.append({
            "text": body,
            "page": f.get("page", 0),
            "pages": [f.get("page", 0)],
            "bbox": f.get("bbox") or [],
            "section_path": sec,
            "section_hier": _table_section_hier(docir, {"page": f.get("page", 0)}) or sec,
            "block_ids": bids,
            "kind": "figure",
            "figure_id": fid,
            "image_path": path,
            "has_formula": False,
            "index_extra": (f"上文：{prev}" if prev else ""),
        })
        added += 1
    return chunks


_SENT = re.compile(r"(?<=[.!?。！？；;])\s+")


def _chunk_section_hier(docir: dict[str, Any], blocks: list[dict], fallback: str) -> str:
    """块组的层级章节路径：取首个带 section_id 的块上溯；否则回退 section_path。"""
    for b in blocks:
        if b.get("section_id"):
            hp = hierarchical_path(docir, b)
            if hp:
                return " › ".join(hp)
    return (fallback or "").strip()


def _table_section_hier(docir: dict[str, Any], table: dict[str, Any]) -> str:
    """表格的层级章节路径：取阅读顺序中最后一个页码不晚于表格的带 section_id 块。"""
    page = table.get("page", 0)
    last = None
    for blk in docir.get("blocks", []):
        if blk.get("page", 0) > page:
            break
        if blk.get("section_id"):
            last = blk
    if last:
        hp = hierarchical_path(docir, last)
        if hp:
            return " › ".join(hp)
    return ""


def _table_section(docir: dict[str, Any], table: dict[str, Any]) -> str:
    """表格归属章节：取阅读顺序中最后一个页码不晚于表格所在页的 block 的 section_path。"""
    page = table.get("page", 0)
    sec = ""
    for blk in docir.get("blocks", []):
        if blk.get("page", 0) > page:
            break
        if blk.get("section_path"):
            sec = blk["section_path"]
    return sec or "前言"


def _table_prev_text(docir: dict[str, Any], table: dict[str, Any], limit: int = 120) -> str:
    """表格上文（v2.3.0）：阅读顺序中表格前最后一个正文块的尾部（≤120 字）。

    给表格块补"它在讲什么"的叙述语境——配方表/超参表的上文常是操作说明或
    实验设置，语义检索与 rerank 据此才能把表与"作用/场景"类问题正确关联或排除。
    """
    page = table.get("page", 0)
    prev = ""
    for blk in docir.get("blocks", []):
        if blk.get("page", 0) > page:
            break
        if blk.get("type") not in ("heading", "table"):
            t = (blk.get("text") or "").strip()
            if len(t) >= 4:
                prev = t
    return prev[-limit:].strip()


def _split_long(text: str, max_len: int = TARGET) -> list[str]:
    if len(text) <= max_len:
        return [text]
    parts, cur = [], ""
    for sent in _SENT.split(text):
        while len(sent) > max_len:
            if cur:
                parts.append(cur)
                cur = ""
            parts.append(sent[:max_len])
            sent = sent[max_len:]
        if len(cur) + len(sent) > max_len and cur:
            parts.append(cur)
            cur = sent
        else:
            cur = (cur + " " + sent).strip()
    if cur:
        parts.append(cur)
    return parts


# ---------- 深挖工程 2.2：层级章节路径 ----------

# 噪声 toc 条目（作者行 / arXiv 横幅 / 邮箱 / 页眉脚残片）——23 份 DocIR 里
# 平铺 toc 的实测噪声形态
_NOISE_TOC_RE = re.compile(r"arxiv|@|https?://|correspondence", re.IGNORECASE)


def _is_noise_toc(title: str) -> bool:
    from ..rag.citation_match import looks_like_authors
    t = (title or "").strip()
    if not t or len(t) < 3:
        return True
    if _NOISE_TOC_RE.search(t):
        return True
    return looks_like_authors(t)


def hierarchical_path(docir: dict, block: dict | None) -> list[str]:
    """2.2 层级章节路径（纯函数）：block.section_id 沿 toc 的 parent_id 上溯。

    - 噪声条目（作者行/arXiv 横幅/邮箱）跳过；
    - 没有任何块归属、且无在链后代的 toc 条目跳过；
    - 缺 section_id 或 toc 无命中 → 回退现有 section_path（单元素列表）。
    结果按「根 → 叶」排序；调用方用 " › " 连接。
    """
    toc_list = docir.get("toc") or []
    toc = {t.get("id"): t for t in toc_list if t.get("id")}
    used = {b.get("section_id") for b in (docir.get("blocks") or []) if b.get("section_id")}
    children: dict[str, list[str]] = {}
    for t in toc_list:
        children.setdefault(t.get("parent_id") or "", []).append(t.get("id"))

    def _descendants(tid: str) -> set[str]:
        out: set[str] = set()
        stack = [tid]
        while stack:
            cur = stack.pop()
            for ch in children.get(cur, []):
                if ch not in out:
                    out.add(ch)
                    stack.append(ch)
        return out

    sid = (block or {}).get("section_id") or ""
    chain: list[str] = []
    seen: set[str] = set()
    cur = toc.get(sid)
    while cur and cur.get("id") not in seen:
        tid = cur.get("id")
        seen.add(tid)
        title = (cur.get("title") or "").strip()
        owns = tid in used or (used & _descendants(tid))
        if title and not _is_noise_toc(title) and owns:
            chain.append(title)
        cur = toc.get(cur.get("parent_id") or "")
    chain.reverse()
    if chain:
        return chain
    sp = ((block or {}).get("section_path") or "").strip()
    return [sp] if sp else []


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
    from .verify import _ENTITY_RE, _NUM_RE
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
    from ..llm import client as llm
    from ..llm.prompts import resolve as _resolve
    from ..llm.schemas import ChunkContext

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
    return chunk_context_guard(data.get("context") or "", text)
