"""chunk 索引落库与 FTS 检索（R7 自 indexing.py 逐字迁出）。"""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from ... import cache, db
from ...config import settings
from ...log import logger
from ...rag.cjk import cjk_bigram
from .. import indexing as _pkg
from .embeddings import _pack


def index_chunks(paper_id: str, chunks: list[dict], with_context: bool = False) -> int:
    """落库 + 双索引（深挖工程 2.1）。

    展示文本 text 只管展示与引文核对；检索文本 text_index 按 chunk_context_mode
    组成（none=与 text 一致；title_section=「论文标题 › 层级章节」前缀；llm=再加
    LLM 上下文句——上下文句从 chunk_contexts 缓存取，缺失则该块不带句）。vec 照旧；
    vec_ctx 在档位不为 none 时一并算出。影子全文表 chunks_fts_ctx 始终与 chunks
    行数一致（验收线），none 档查询读 chunks_fts 不受影响。
    """
    from ..chunking import build_index_text, chunk_block_key

    title_row = db.query("SELECT title FROM papers WHERE id=?", (paper_id,))
    paper_title = (title_row[0]["title"] if title_row else "") or ""
    mode = settings.chunk_context_mode or "none"
    texts = [ch["text"] for ch in chunks]
    index_texts: list[str] = []
    ctx_rows = db.query("SELECT block_key, context FROM chunk_contexts WHERE paper_id=?",
                        (paper_id,)) if chunks else []
    ctx_map = {r["block_key"]: r["context"] for r in ctx_rows}
    # with_context=True：新旧两套一起建（2.4 三变体 A/B 切配置不重建）；
    # 否则按档位建（none 档与旧版逐字节一致）
    build_title = with_context or mode in ("title_section", "llm")
    build_llm = with_context or mode == "llm"
    llm_texts: list[str] = []
    for ch in chunks:
        hier = ch.get("section_hier") or ch.get("section_path") or ""
        llm_ctx = ctx_map.get(chunk_block_key(ch.get("block_ids") or [], ch["text"]), "") or ""
        extra = ch.get("index_extra") or ""
        index_texts.append(build_index_text(paper_title, hier, ch["text"], None, extra)
                           if build_title else ch["text"])
        # llm 档：title 前缀 + LLM 上下文句 + 正文（上下文句缺失时退化为 title 档文本）
        llm_texts.append(build_index_text(paper_title, hier, ch["text"], llm_ctx or None, extra))
    vecs = _pkg._embed_texts(texts) if chunks else None
    vecs_ctx = _pkg._embed_texts(index_texts) if (chunks and build_title) else None
    vecs_ctx_llm = _pkg._embed_texts(llm_texts) if (chunks and build_llm) else None

    def _vec_at(col_vecs, seq):
        """图块向量按 figure_vector_mode 合成（3.3）：image/fused 时用图像向量
        替换/融合文本向量；文本向量缺失而图向量可得时同样落库。"""
        if col_vecs is None:
            return _pkg._figure_vec(chunks[seq], None)
        # 逐批降级（S1-1）：失败批的位为 None → 按无文本向量处理（图向量仍可补位）
        v = col_vecs[seq] if seq < len(col_vecs) else None
        return _pkg._figure_vec(chunks[seq], v)
    with db.tx() as c:
        c.execute("DELETE FROM chunks WHERE paper_id=?", (paper_id,))
        c.execute("DELETE FROM chunks_fts WHERE paper_id=?", (paper_id,))
        c.execute("DELETE FROM chunks_fts_ctx WHERE paper_id=?", (paper_id,))
        c.execute("DELETE FROM chunks_fts_ctx_llm WHERE paper_id=?", (paper_id,))
        for seq, ch in enumerate(chunks):
            cid = db.new_id("c_")
            v0 = _vec_at(vecs, seq)
            v1 = _vec_at(vecs_ctx, seq) if vecs_ctx is not None else None
            v2 = _vec_at(vecs_ctx_llm, seq) if vecs_ctx_llm is not None else None
            vec_blob = _pack(v0) if v0 else None
            vec_ctx_blob = _pack(v1) if v1 else None
            vec_ctx_llm_blob = _pack(v2) if v2 else None
            c.execute(
                "INSERT INTO chunks(id,paper_id,seq,text,text_cjk,page,bbox_json,section_path,"
                "block_ids,kind,vec,text_index,section_hier,pages_json,vec_ctx,"
                "text_index_llm,vec_ctx_llm,figure_id,has_formula) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (cid, paper_id, seq, ch["text"], cjk_bigram(ch["text"]), ch["page"],
                 json.dumps(ch["bbox"]), ch["section_path"], json.dumps(ch["block_ids"]),
                 ch["kind"], vec_blob, index_texts[seq], ch.get("section_hier", ""),
                 json.dumps(ch.get("pages") or []), vec_ctx_blob,
                 llm_texts[seq] if build_llm else "", vec_ctx_llm_blob,
                 ch.get("figure_id", ""), int(bool(ch.get("has_formula")))),
            )
            c.execute("INSERT INTO chunks_fts(chunk_id,paper_id,text_cjk) VALUES(?,?,?)",
                      (cid, paper_id, cjk_bigram(ch["text"])))
            c.execute("INSERT INTO chunks_fts_ctx(chunk_id,paper_id,text_cjk) VALUES(?,?,?)",
                      (cid, paper_id, cjk_bigram(index_texts[seq])))
            c.execute("INSERT INTO chunks_fts_ctx_llm(chunk_id,paper_id,text_cjk) VALUES(?,?,?)",
                      (cid, paper_id, cjk_bigram(llm_texts[seq])))
    cache.bump_revision()   # 重索引即失效 dense 矩阵缓存（jobs 解析链路末尾另有一 bump）
    return len(chunks)


def refresh_media_chunks(paper_id: str, docir: dict) -> int:
    """图描述/公式读法生成后的定向刷新（分级索引 S2）。

    此前本作业把整篇 chunk 推倒重建（index_chunks DELETE+INSERT 全表 + 三套向量
    重嵌）——与 parse 作业合计每篇 6 趟嵌入 pass（UDL 基线 75min 实证），是上传
    路径嵌入双倍成本的根因。现只对 kind='figure' 的块行做「文本有变才更新」：
    三列索引文本 + 三套向量重嵌 + 三张 FTS 影子行同步；向量嵌入失败（逐批降级
    的 None 位）保留旧向量、文本照常更新（FTS 已新、dense 短暂陈旧——诚实降级，
    backfill_embeddings 可补）。figure_id 对不上的新增/删除图沿用重解析全量链路，
    此处只计数不改行。
    返回更新的块数。
    """
    from ..chunking import build_index_text, chunk_block_key, chunk_docir

    descs = {r["figure_id"]: r["descr"] for r in db.query(
        "SELECT figure_id, descr FROM figure_descs WHERE paper_id=?", (paper_id,))}
    reads = {r["block_id"]: r["reading"] for r in db.query(
        "SELECT block_id, reading FROM formula_reads WHERE paper_id=?", (paper_id,))}
    ctx_map = {r["block_key"]: r["context"] for r in db.query(
        "SELECT block_key, context FROM chunk_contexts WHERE paper_id=?", (paper_id,))}
    trow = db.query("SELECT title FROM papers WHERE id=?", (paper_id,))
    title = (trow[0]["title"] if trow else "") or ""
    fresh = {c.get("figure_id"): c for c in
             chunk_docir(docir, figure_descs=descs, formula_reads=reads)
             if c.get("kind") == "figure" and c.get("figure_id")}
    old = db.query("SELECT id, text, text_index, text_index_llm, figure_id FROM chunks "
                   "WHERE paper_id=? AND kind='figure' AND figure_id != ''", (paper_id,))
    todo: list[tuple[str, list[str]]] = []
    for r in old:
        f = fresh.get(r["figure_id"])
        if not f:
            continue   # 新增图（重解析后）不在旧行集合：交给全量链路
        hier = f.get("section_hier") or f.get("section_path") or ""
        extra = f.get("index_extra") or ""
        ctx = ctx_map.get(chunk_block_key(f.get("block_ids") or [], f["text"])) or ""
        texts = [f["text"],
                 build_index_text(title, hier, f["text"], None, extra),
                 build_index_text(title, hier, f["text"], ctx or None, extra)]
        if texts[0] != r["text"] or texts[1] != r["text_index"] or texts[2] != r["text_index_llm"]:
            todo.append((r["id"], texts))
    if not todo:
        return 0
    vecs = _pkg._embed_texts([t[1][0] for t in todo])
    vecs_ctx = _pkg._embed_texts([t[1][1] for t in todo])
    vecs_llm = _pkg._embed_texts([t[1][2] for t in todo])
    updated = 0
    with db.tx() as c:
        for k, (cid, texts) in enumerate(todo):
            v0 = vecs[k] if vecs and k < len(vecs) else None
            v1 = vecs_ctx[k] if vecs_ctx and k < len(vecs_ctx) else None
            v2 = vecs_llm[k] if vecs_llm and k < len(vecs_llm) else None
            c.execute("UPDATE chunks SET text=?, text_cjk=?, text_index=?, text_index_llm=?,"
                      " vec=COALESCE(?, vec), vec_ctx=COALESCE(?, vec_ctx),"
                      " vec_ctx_llm=COALESCE(?, vec_ctx_llm) WHERE id=?",
                      (texts[0], cjk_bigram(texts[0]), texts[1], texts[2],
                       _pack(v0) if v0 else None, _pack(v1) if v1 else None,
                       _pack(v2) if v2 else None, cid))
            c.execute("UPDATE chunks_fts SET text_cjk=? WHERE chunk_id=?",
                      (cjk_bigram(texts[0]), cid))
            c.execute("UPDATE chunks_fts_ctx SET text_cjk=? WHERE chunk_id=?",
                      (cjk_bigram(texts[1]), cid))
            c.execute("UPDATE chunks_fts_ctx_llm SET text_cjk=? WHERE chunk_id=?",
                      (cjk_bigram(texts[2]), cid))
            updated += 1
    return updated


def fts_search(paper_ids: list[str], q: str, top_k: int = 20) -> list[dict]:
    """BM25 检索。查询先过 CJK bigram（中文可命中），英文词安全转义；多词 OR 提高召回。"""
    if not paper_ids:
        return []
    terms = [t for t in "".join(ch if ch.isalnum() else " " for ch in cjk_bigram(q)).split() if t][:16]
    if not terms:
        return []
    match = " OR ".join(f'"{t}"' for t in terms)
    ph = ",".join("?" * len(paper_ids))
    # 2.1：按档位选全文表（none 与旧版逐字节一致；title/llm 读对应影子表）
    fts_table = {"title_section": "chunks_fts_ctx", "llm": "chunks_fts_ctx_llm"}.get(
        settings.chunk_context_mode or "none", "chunks_fts")
    try:
        rows = db.query(
            f"SELECT f.chunk_id, f.paper_id, bm25({fts_table}) AS score, c.text, c.page,"
            f" c.bbox_json, c.section_path, c.block_ids, c.kind, c.section_hier, c.pages_json,"
            f" c.has_formula, c.figure_id"
            f" FROM {fts_table} f JOIN chunks c ON c.id=f.chunk_id"
            f" WHERE {fts_table} MATCH ? AND f.paper_id IN ({ph})"
            f" ORDER BY score LIMIT ?",
            (match, *paper_ids, top_k),
        )
    except sqlite3.OperationalError as e:
        # 审查批 #1：FTS 故障一律返回空集（调用方契约不变），但不再静默——
        # 此前 except Exception 吞掉锁/缺表/损坏等数据库级错误，Q&A 会把
        # 「检索坏了」伪装成「库里没有」，用户只看到不知所以的「未找到」。
        msg = str(e).lower()
        if "fts5" in msg or "syntax" in msg:
            # MATCH 语法问题（查询串由用户输入构造）= 查询侧降级，预期内
            logger.warning(f"FTS 查询语法问题，按空集降级: {type(e).__name__}: {e}",
                           module="indexer")
        else:
            # 数据库级故障（锁超时/缺表/损坏）：同样降级为空集，但必须大声留痕
            logger.warning(f"FTS 检索数据库错误（空集降级，需排查）: {type(e).__name__}: {e}",
                           module="indexer")
        return []
    except sqlite3.Error as e:  # 连接/事务等其它 SQLite 错误：同上，降级但留痕
        logger.warning(f"FTS 检索数据库错误（空集降级，需排查）: {type(e).__name__}: {e}",
                       module="indexer")
        return []
    return [_row_to_hit(r, score=-r["score"]) for r in rows]


def _row_to_hit(r: Any, score: float) -> dict:
    hit = {"chunk_id": r["chunk_id"], "paper_id": r["paper_id"], "text": r["text"],
           "page": r["page"], "bbox": json.loads(r["bbox_json"] or "[]"),
           "section_path": r["section_path"], "block_ids": json.loads(r["block_ids"] or "[]"),
           "kind": r["kind"], "score": round(float(score), 4)}
    # 2.1：层级章节路径与页集只增不改（旧消费者不感知）
    keys = r.keys() if hasattr(r, "keys") else []
    if "section_hier" in keys:
        hit["section_hier"] = r["section_hier"] or ""
    if "pages_json" in keys:
        hit["pages"] = json.loads(r["pages_json"] or "[]")
    if "has_formula" in keys:
        hit["has_formula"] = bool(r["has_formula"])
    if "figure_id" in keys:
        hit["figure_id"] = r["figure_id"] or ""
    return hit
