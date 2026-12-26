"""chunk 索引落库与 FTS 检索（R7 自 indexing.py 逐字迁出）。"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from ... import cache, db
from ...config import settings
from ...log import logger
from ...rag.cjk import cjk_bigram
from .. import indexing as _pkg
from .embeddings import _pack


def _prepare_texts(paper_id: str, chunks: list[dict],
                   with_context: bool = False) -> tuple[list[str], list[str], list[str], bool, bool]:
    """三套索引文本（展示 / title_section / llm 档）——index_chunks 与
    index_chunks_range 共用（2.1 检索文本口径不变）。"""
    from ..chunking import build_index_text, chunk_block_key

    title_row = db.query("SELECT title FROM papers WHERE id=?", (paper_id,))
    paper_title = (title_row[0]["title"] if title_row else "") or ""
    mode = settings.chunk_context_mode or "none"
    texts = [ch["text"] for ch in chunks]
    ctx_rows = db.query("SELECT block_key, context FROM chunk_contexts WHERE paper_id=?",
                        (paper_id,)) if chunks else []
    ctx_map = {r["block_key"]: r["context"] for r in ctx_rows}
    # with_context=True：新旧两套一起建（2.4 三变体 A/B 切配置不重建）；
    # 否则按档位建（none 档与旧版逐字节一致）
    build_title = with_context or mode in ("title_section", "llm")
    build_llm = with_context or mode == "llm"
    index_texts: list[str] = []
    llm_texts: list[str] = []
    for ch in chunks:
        hier = ch.get("section_hier") or ch.get("section_path") or ""
        llm_ctx = ctx_map.get(chunk_block_key(ch.get("block_ids") or [], ch["text"]), "") or ""
        extra = ch.get("index_extra") or ""
        index_texts.append(build_index_text(paper_title, hier, ch["text"], None, extra)
                           if build_title else ch["text"])
        # llm 档：title 前缀 + LLM 上下文句 + 正文（上下文句缺失时退化为 title 档文本）
        llm_texts.append(build_index_text(paper_title, hier, ch["text"], llm_ctx or None, extra))
    return texts, index_texts, llm_texts, build_title, build_llm


def _vec_at(chunks: list[dict], seq: int, col_vecs) -> list[float] | None:
    """图块向量按 figure_vector_mode 合成（3.3）：image/fused 时用图像向量
    替换/融合文本向量；文本向量缺失而图向量可得时同样落库。"""
    if col_vecs is None:
        return _pkg._figure_vec(chunks[seq], None)
    # 逐批降级（S1-1）：失败批的位为 None → 按无文本向量处理（图向量仍可补位）
    v = col_vecs[seq] if seq < len(col_vecs) else None
    return _pkg._figure_vec(chunks[seq], v)


def _chunk_id(paper_id: str, ch: dict, text: str,
              taken: set[str] | None = None, seq: int = 0) -> str:
    """P10#1（性能优化方针 12-23）：chunk 主键生成。

    flag 关（默认）= 既往 `c_+uuid` 逐字不变；flag 开 = **稳定键**
    `c_ + sha1(paper_id ‖ sorted(block_ids) ‖ sha1(text))[:20]`——同输入重索引 id
    不漂，这是方针②增量 upsert 与锚点/翻译/批注跨重建复用的前提（方针风险条明示
    「没有稳定键就做增量，锚点会漂」；开启默认前须在 541 页库副本验证锚点不漂，
    本仓无该副本基线 → 编码先行、默认留关）。

    同批重复键（真重复块：同 block 集合同文本）以 `#{seq}` 后缀确定性消歧防撞主键；
    相同输入重跑得到相同消歧结果，不破坏稳定性。
    """
    if not settings.stable_chunk_keys_enabled:
        return db.new_id("c_")
    blocks = "|".join(sorted(str(b) for b in (ch.get("block_ids") or [])))
    th = hashlib.sha1((text or "").encode("utf-8")).hexdigest()
    raw = f"{paper_id}\x00{blocks}\x00{th}"
    cid = "c_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]
    if taken is not None:
        if cid in taken:
            cid = f"{cid}#{seq}"
        taken.add(cid)
    return cid


def _chunk_ids(paper_id: str, chunks: list[dict], seq0: int = 0) -> list[str]:
    """整表稳定键（与 _insert_rows 完全同序同消歧口径，P10② diff 与插入共用）。"""
    taken: set[str] = set()
    return [_chunk_id(paper_id, ch, ch["text"], taken, seq0 + i)
            for i, ch in enumerate(chunks)]


def _insert_rows(c, paper_id: str, chunks: list[dict], texts: list[str],
                 index_texts: list[str], llm_texts: list[str], build_llm: bool,
                 vecs, vecs_ctx, vecs_ctx_llm, seq0: int = 0,
                 cids: list[str] | None = None, seqs: list[int] | None = None) -> None:
    """chunks 行 + 三张 FTS 影子行落库（index_chunks 全量 / index_chunks_range 页窗共用）。

    P10②：增量路径传入预计算 `cids`/`seqs`（与 chunks 对齐）；缺省仍按旧口径现场生成
    （随机 uuid / seq0 连续），flag 关闭时行为逐字不变。"""
    taken_ids: set[str] = set()
    for i, ch in enumerate(chunks):
        seq = (seqs[i] if seqs is not None else seq0 + i)
        # 增量路径传入显式 seqs 时，texts/index_texts/llm_texts 与 chunks 同下标对齐；
        # 旧路径（seq0 连续）保持 seq - seq0 口径不变
        j = i if seqs is not None else seq - seq0
        cid = (cids[i] if cids is not None
               else _chunk_id(paper_id, ch, ch["text"], taken_ids, seq))
        v0 = _vec_at(chunks, i, vecs)
        v1 = _vec_at(chunks, i, vecs_ctx) if vecs_ctx is not None else None
        v2 = _vec_at(chunks, i, vecs_ctx_llm) if vecs_ctx_llm is not None else None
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
             ch["kind"], vec_blob, index_texts[j], ch.get("section_hier", ""),
             json.dumps(ch.get("pages") or []), vec_ctx_blob,
             llm_texts[i] if build_llm else "", vec_ctx_llm_blob,
             ch.get("figure_id", ""), int(bool(ch.get("has_formula")))),
        )
        c.execute("INSERT INTO chunks_fts(chunk_id,paper_id,text_cjk) VALUES(?,?,?)",
                  (cid, paper_id, cjk_bigram(ch["text"])))
        c.execute("INSERT INTO chunks_fts_ctx(chunk_id,paper_id,text_cjk) VALUES(?,?,?)",
                  (cid, paper_id, cjk_bigram(index_texts[i])))
        c.execute("INSERT INTO chunks_fts_ctx_llm(chunk_id,paper_id,text_cjk) VALUES(?,?,?)",
                  (cid, paper_id, cjk_bigram(llm_texts[i])))


def _embed_segmented(texts: list[str], *, seg: int = 200,
                     progress=None, cancel_cb=None) -> list:
    """分段子嵌入（S3）：每 seg 条一段调 _embed_texts（内部分批 8 + 限流退避），
    段间上报 progress(0..1) 与 cancel_cb()——后段百页一次性调用会让 index_tail
    作业百分钟无进度、不可取消。返回与 texts 等长的列表（失败段为 None 洞）。"""
    out: list = [None] * len(texts)
    if not texts:
        return out
    for s in range(0, len(texts), seg):
        if cancel_cb is not None:
            cancel_cb()
        part = _pkg._embed_texts(texts[s:s + seg])
        out[s:s + seg] = part if part else [None] * len(texts[s:s + seg])
        if progress is not None:
            progress(min((s + seg) / len(texts), 1.0))
    return out


def _embed_columns(texts: list[str], index_texts: list[str], llm_texts: list[str],
                   build_title: bool, build_llm: bool, progress=None):
    """P10#3（性能优化方针 12-23）：三列嵌入跨列去重。flag 关 = 既往逐列独立调用
    （逐字不变）；flag 开 = text/text_index/llm_text 三列相同文本只嵌一次再映射回各列。

    嵌入是文本的纯函数（同 text 同模型同向量），去重无损；none 档三列大量同文，收益
    最大。后端整体不可用（`_embed_texts` 返回 None）时三列一致回 None（与旧口径同）。
    progress(done, total)：可选（同步段建索引进度；三列合计口径）。
    """
    if not texts:
        return None, None, None

    def _embed(lst: list[str], cb=None):
        # 兼容既有测试 stub（_embed_texts(texts) 单参）：不走进度时保持既不传额外 kwarg
        return _pkg._embed_texts(lst, progress=cb) if cb is not None else _pkg._embed_texts(lst)

    if not settings.embed_dedup_enabled:
        seq = [(texts, True), (index_texts, build_title), (llm_texts, build_llm)]
        total = sum(len(lst) for lst, on in seq if on)
        base = 0
        out: list = []
        for lst, on in seq:
            if not on:
                out.append(None)
                continue
            start = base

            def _cb(done: int, _n: int, start=start) -> None:
                if progress is not None:
                    progress(min(start + done, total), total)

            out.append(_embed(lst, _cb if progress is not None else None))
            base += len(lst)
        return out[0], out[1], out[2]
    cols: list[list[str]] = [texts] + ([index_texts] if build_title else []) \
        + ([llm_texts] if build_llm else [])
    uniq = list(dict.fromkeys(x for lst in cols for x in lst if x))
    if not uniq:
        return None, None, None
    res = _embed(uniq, progress)
    if res is None:   # 后端不可用：与旧口径一致整体 None（洞由 backfill 补）
        return None, None, None
    vmap = dict(zip(uniq, res))
    vecs = [vmap.get(x) for x in texts]
    vecs_ctx = [vmap.get(x) for x in index_texts] if build_title else None
    vecs_ctx_llm = [vmap.get(x) for x in llm_texts] if build_llm else None
    return vecs, vecs_ctx, vecs_ctx_llm


def index_chunks(paper_id: str, chunks: list[dict], with_context: bool = False,
                 progress=None) -> int:
    """落库 + 双索引（深挖工程 2.1）。progress(done,total) 可选：嵌入进度（同步段进度可见）。

    展示文本 text 只管展示与引文核对；检索文本 text_index 按 chunk_context_mode
    组成（none=与 text 一致；title_section=「论文标题 › 层级章节」前缀；llm=再加
    LLM 上下文句——上下文句从 chunk_contexts 缓存取，缺失则该块不带句）。vec 照旧；
    vec_ctx 在档位不为 none 时一并算出。影子全文表 chunks_fts_ctx 始终与 chunks
    行数一致（验收线），none 档查询读 chunks_fts 不受影响。

    P10②（性能优化方针 12-23）：`STABLE_CHUNK_KEYS_ENABLED=1` 时走**增量 upsert**
    （按稳定键「不变块保留向量不重嵌 + 变更/新增重嵌 + 消失 key 删除」）；
    默认关 = 既往「全删全插」逐字不变。
    """
    if settings.stable_chunk_keys_enabled:
        return _index_chunks_incremental(paper_id, chunks, with_context, progress=progress)
    return _index_chunks_full(paper_id, chunks, with_context, progress=progress)


def _index_chunks_full(paper_id: str, chunks: list[dict], with_context: bool,
                       progress=None) -> int:
    """既往全量口径（flag 关时的行为；增量路径的引擎不一致回退也走这里）。"""
    texts, index_texts, llm_texts, build_title, build_llm = (
        _prepare_texts(paper_id, chunks, with_context))
    vecs, vecs_ctx, vecs_ctx_llm = _embed_columns(
        texts, index_texts, llm_texts, build_title, build_llm, progress=progress) if chunks \
        else (None, None, None)
    with db.tx() as c:
        c.execute("DELETE FROM chunks WHERE paper_id=?", (paper_id,))
        c.execute("DELETE FROM chunks_fts WHERE paper_id=?", (paper_id,))
        c.execute("DELETE FROM chunks_fts_ctx WHERE paper_id=?", (paper_id,))
        c.execute("DELETE FROM chunks_fts_ctx_llm WHERE paper_id=?", (paper_id,))
        _insert_rows(c, paper_id, chunks, texts, index_texts, llm_texts, build_llm,
                     vecs, vecs_ctx, vecs_ctx_llm)
    cache.bump_revision()   # 重索引即失效 dense 矩阵缓存（jobs 解析链路末尾另有一 bump）
    _pkg.record_ledger(paper_id)   # 向量引擎账本：这几列由当前文本引擎产出
    return len(chunks)


def _index_chunks_incremental(paper_id: str, chunks: list[dict], with_context: bool,
                              progress=None) -> int:
    """P10②：按稳定键增量 upsert（方针：「index_chunks 从全删全插改成按 key upsert +
    删除消失的 key」）。核心收益：541 页书重索引时未变块**不重嵌**（嵌入是限速大头）、
    锚点/翻译/批注所依赖的 chunk id 不漂。

    keep 判定 = 稳定键命中且三列检索文本（text/text_index/text_index_llm）全部一致；
    仅当三者相同才复用 vec（嵌入输入完全一致）。page/bbox/seq 等**元数据**变化不触发
    重嵌，走轻量 UPDATE 校正。引擎不一致（账本 vec 型号 ≠ 当前配置）→ 整体回退全量
    重建（跨引擎向量不可比，复用会污染 dense 检索面）。
    """
    texts, index_texts, llm_texts, build_title, build_llm = (
        _prepare_texts(paper_id, chunks, with_context))
    ids = _chunk_ids(paper_id, chunks)

    # 引擎闸门：账本记录的 vec 引擎与当前配置不同 → 全量重建（复用旧向量会混引擎）
    lm = _pkg.ledger_model(paper_id, "vec")
    if lm and lm != settings.embedding_model:
        return _index_chunks_full(paper_id, chunks, with_context)

    old = {r["id"]: r for r in db.query(
        "SELECT id, seq, text, text_index, text_index_llm FROM chunks WHERE paper_id=?",
        (paper_id,))}
    keep_ids: set[str] = set()
    for i, cid in enumerate(ids):
        r = old.get(cid)
        # 与 _insert_rows 的落库值对齐：text_index 恒写；text_index_llm 非 llm 档存空串
        if (r is not None and r["text"] == texts[i]
                and (r["text_index"] or "") == index_texts[i]
                and (r["text_index_llm"] or "") == (llm_texts[i] if build_llm else "")):
            keep_ids.add(cid)
    keep_idx = {ids[i]: i for i in range(len(ids)) if ids[i] in keep_ids}
    ins_idx = [i for i in range(len(ids)) if ids[i] not in keep_ids]
    drop_ids = set(old) - keep_ids

    # 仅对 delta 嵌入（P10#3 去重同样适用三列相同文本）
    def _sub(seq_list: list[str]) -> list[str]:
        return [seq_list[i] for i in ins_idx]
    if ins_idx:
        vecs, vecs_ctx, vecs_ctx_llm = _embed_columns(
            _sub(texts), _sub(index_texts), _sub(llm_texts), build_title, build_llm,
            progress=progress)
    else:
        vecs = vecs_ctx = vecs_ctx_llm = None

    with db.tx() as c:
        if drop_ids:
            qm = ",".join("?" * len(drop_ids))
            dd = tuple(drop_ids)
            for tbl in ("chunks_fts", "chunks_fts_ctx", "chunks_fts_ctx_llm"):
                c.execute(f"DELETE FROM {tbl} WHERE chunk_id IN ({qm})", dd)
            c.execute(f"DELETE FROM chunks WHERE id IN ({qm})", dd)
        if ins_idx:
            _insert_rows(
                c, paper_id, [chunks[i] for i in ins_idx],
                _sub(texts), _sub(index_texts), _sub(llm_texts), build_llm,
                vecs, vecs_ctx, vecs_ctx_llm,
                cids=[ids[i] for i in ins_idx], seqs=[i for i in ins_idx])
        # keep 行：不碰 vec/FTS（检索内容未变），只校正 seq 与展示元数据（轻量 UPDATE）
        for cid, i in keep_idx.items():
            ch = chunks[i]
            c.execute(
                "UPDATE chunks SET seq=?, page=?, bbox_json=?, section_path=?, block_ids=?,"
                " kind=?, section_hier=?, pages_json=?, figure_id=?, has_formula=? WHERE id=?",
                (i, ch["page"], json.dumps(ch["bbox"]), ch["section_path"],
                 json.dumps(ch["block_ids"]), ch["kind"],
                 ch.get("section_hier", ""), json.dumps(ch.get("pages") or []),
                 ch.get("figure_id", ""), int(bool(ch.get("has_formula"))), cid))
    cache.bump_revision()
    _pkg.record_ledger(paper_id)
    return len(chunks)


def index_papers_parallel(items: list[tuple[str, list[dict]]],
                          with_context: bool = False) -> dict[str, int]:
    """P10#4（性能优化方针 12-23）：**论文级**并行索引（flag 默认关 = 串行逐篇，既往
    逐字一致）。方针口径：并行度只放论文级（PAPER_PARALLEL_WORKERS 钳 1–4），
    **不放 chunk 级**——每篇的 chunks + 三张 FTS 影子行删插仍由其 `index_chunks`
    自己的单写事务完成（全局写锁串行化，原子性与每篇事务边界不变）；并行收益点在
    网络受限的嵌入段（API 批间隔 0.3s 的等待被多篇重叠摊薄）。

    单篇失败原样抛出（与串行语义一致——调用方 jobs 层的失败标记不变）。
    返回 {paper_id: 落库块数}。
    """
    if not settings.paper_parallel_index_enabled or len(items) <= 1:
        return {pid: index_chunks(pid, ch, with_context) for pid, ch in items}
    workers = max(1, min(int(settings.paper_parallel_workers or 2), len(items), 4))
    out: dict[str, int] = {}
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="idxpaper") as pool:
        futs = {pool.submit(index_chunks, pid, ch, with_context): pid for pid, ch in items}
        for fu in as_completed(futs):
            out[futs[fu]] = fu.result()
    return out


def index_chunks_range(paper_id: str, chunks: list[dict], *, page_lo: int,
                       page_hi: int = 0, progress=None, cancel_cb=None,
                       embed_seg: int = 200) -> int:
    """页窗追加索引（分级索引 S3）：只替换 [page_lo, page_hi) 的块行（hi<=0=开区间）。

    上传同步段只建前 N 页（嵌入限流 ~6.2 批/min 实测，同步做后段会把上传卡一个多
    小时），后段由 index_tail 作业分窗补齐。幂等 = 页窗删旧插新（含三张 FTS 影子
    行，先按 chunk_id 子查询清 FTS 再删块行），seq 接现有最大值续排。嵌入按
    embed_seg 条分段（默认 200），段间上报 progress(0..1)（三列合计口径）与
    cancel_cb()（可抛异常中断，已入库的完整段保留）。
    返回落库块数。
    """
    if not chunks:
        return 0
    texts, index_texts, llm_texts, build_title, build_llm = _prepare_texts(paper_id, chunks)
    columns = [True, build_title, build_llm]
    total_steps = sum(1 for f in columns if f)
    done_steps = 0

    def _report(frac: float) -> None:
        if progress is not None:
            progress(min((done_steps + frac) / max(total_steps, 1), 0.99))

    vecs = _embed_segmented(texts, seg=embed_seg, progress=_report, cancel_cb=cancel_cb)
    done_steps += 1
    vecs_ctx = (_embed_segmented(index_texts, seg=embed_seg, progress=_report,
                                 cancel_cb=cancel_cb) if build_title else None)
    done_steps += 1
    vecs_llm = (_embed_segmented(llm_texts, seg=embed_seg, progress=_report,
                                 cancel_cb=cancel_cb) if build_llm else None)
    max_seq = db.query("SELECT COALESCE(MAX(seq), -1) AS m FROM chunks WHERE paper_id=?",
                       (paper_id,))[0]["m"]
    with db.tx() as c:
        rng = "AND page>=? AND (?<=0 OR page<?)"
        for tbl in ("chunks_fts", "chunks_fts_ctx", "chunks_fts_ctx_llm"):
            c.execute(f"DELETE FROM {tbl} WHERE chunk_id IN "
                      f"(SELECT id FROM chunks WHERE paper_id=? {rng})",
                      (paper_id, page_lo, page_hi, page_hi))
        c.execute(f"DELETE FROM chunks WHERE paper_id=? {rng}",
                  (paper_id, page_lo, page_hi, page_hi))
        _insert_rows(c, paper_id, chunks, texts, index_texts, llm_texts, build_llm,
                     vecs, vecs_ctx, vecs_llm, seq0=max_seq + 1)
    cache.bump_revision()
    _pkg.record_ledger(paper_id, cols=_pkg.CHUNK_VEC_COLS)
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
    if updated:
        _pkg.record_ledger(paper_id, cols=_pkg.CHUNK_VEC_COLS)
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
