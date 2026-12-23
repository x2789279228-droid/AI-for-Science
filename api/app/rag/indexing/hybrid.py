"""RRF 融合与混合检索（R7 自 indexing.py 逐字迁出）。"""
from __future__ import annotations

import re

from ... import db
from ...config import settings
from ...rag.cjk import cjk_bigram
from .. import indexing as _pkg
from .indexer import _row_to_hit

# ---------- 表块加权（标识符类问题） ----------

# 超参/维度类标识符（d_model、h_ff、d_ff 这类「名字_数字」式 token）
_IDENT_TOKEN = re.compile(r"[A-Za-z]+_[A-Za-z0-9]+")


def _boost_table_hits(hits: list[dict]) -> list[dict]:
    """标识符类问题 → 已命中的表格块加权（×2.5）后重排。

    数值参数主要住在表里（Table 1/3 的 d_model=512 一行）；RRF 均值化会稀释
    BM25 的表格强命中，导致「d_model=512」这类题 top-5 检索缺失（round3 实证：
    正文块 model/dimension 双词命中 BM25 ~7.3 分压过表格块 ~3.8 分）。
    只对已在结果内的 kind=table 命中加权（不引入表外块），非标识符问题零影响。
    """
    out: list[dict] = []
    for h in hits:
        if h.get("kind") == "table":
            key = "rrf" if h.get("rrf") is not None else "score"
            h = {**h, key: round(float(h[key] or 0.0) * 2.5, 6), "table_boosted": True}
        out.append(h)

    def _s(h: dict) -> float:
        return float(h.get("rrf") or h.get("score") or 0.0)

    return sorted(out, key=lambda h: -_s(h))


# ---------- RRF 融合 ----------

def rrf_fuse(*channel_lists: tuple[str, list[dict]], k: int = 60, top_k: int = 20,
             channel_weights: dict[str, float] | None = None) -> list[dict]:
    """Reciprocal Rank Fusion：多路检索结果按 rank 融合，保留元数据与来源通道。

    v2.3.0 多面归并：同一 chunk 被多个检索面分支命中时聚合 `aspects`（sorted 去重），
    `aspect` 保留首分支值向后兼容——修复「一块证据只归属一个检索面」造成的
    机械性覆盖误判（该块实际同时支撑两个面时，另一面被误记缺失）。

    channel_weights（检索层小改 §三）：通道分数权重，缺省全 1.0=旧版行为；
    仅评测扫描传入（dense 通道权重），生产不传。
    """
    scores: dict[str, float] = {}
    meta: dict[str, dict] = {}
    for channel, lst in channel_lists:
        w = (channel_weights or {}).get(channel, 1.0)
        for rank, hit in enumerate(lst):
            cid = hit["chunk_id"]
            scores[cid] = scores.get(cid, 0.0) + w * 1.0 / (k + rank + 1)
            if cid not in meta:
                meta[cid] = {**hit, "sources": []}
            else:
                # 多面归并：二次出现的同块聚合检索面标签（首分支 aspect 不变）
                prev = {a for a in (meta[cid].get("aspects")
                                    or [meta[cid].get("aspect")]) if a}
                cur = hit.get("aspect")
                if cur:
                    prev.add(cur)
                meta[cid]["aspects"] = sorted(prev)
            meta[cid]["sources"].append({"channel": channel, "rank": rank, "score": hit["score"]})
    fused = sorted(meta.values(), key=lambda h: -scores[h["chunk_id"]])[:top_k]
    for h in fused:
        h["rrf"] = round(scores[h["chunk_id"]], 6)
        if not h.get("aspects") and h.get("aspect"):
            h["aspects"] = [h["aspect"]]
    return fused


_TABLE_HINT_ZH = re.compile(r"层数|参数量|参数个数|模型大小|模型规模|隐藏层|维度|头数")
# 深挖工程 3.5：图/公式提示词（命中才加成；无提示词时图块正常参与竞争）
_FIGURE_HINT = re.compile(r"图|Figure|Fig\.|架构图|示意图|曲线")
_FORMULA_HINT = re.compile(r"公式|读法|怎么写|怎么定义|怎么表示|表达式|概率公式|幂律"
                           r"|式\s*\(|Equation|Eq\.|\frac|\sum|\alpha|\beta")


def _rescue_into_top5(hits: list[dict], rescued: list[dict], tag: str,
                      top_k: int) -> list[dict]:
    """保位计分插队（3.5）：给补入块略高于第 5 名的分数重排——补入必须落在
    top5 才算数（top-k 尾部对 top5 指标是空保位，3.7 实证）。"""
    seen = {h.get("chunk_id") for h in hits}
    fifth = float(hits[4].get("rrf") or hits[4].get("score") or 0.0) if len(hits) >= 5 else 0.0
    for i, r in enumerate(rescued):
        if r["chunk_id"] in seen:
            continue
        r = {**r, tag: True, "rrf": round(fifth + 0.001 * (len(rescued) - i), 6)}
        hits.append(r)
        seen.add(r["chunk_id"])
    hits = sorted(hits, key=lambda h: -float(h.get("rrf") or h.get("score") or 0.0))
    return hits[:top_k]


def _boost_kind_hits(hits: list[dict], kind: str = "", has_formula: bool = False,
                     factor: float = 2.0) -> list[dict]:
    """图块/公式块加权（×factor）后稳定重排（3.5，与表块加权同一套写法）。"""
    out: list[dict] = []
    for h in hits:
        hit = h
        if (kind and h.get("kind") == kind) or (has_formula and h.get("has_formula")):
            key = "rrf" if h.get("rrf") is not None else "score"
            hit = {**h, key: round(float(h[key] or 0.0) * factor, 6),
                   f"{kind or 'formula'}_boosted": True}
        out.append(hit)

    def _s(h: dict) -> float:
        return float(h.get("rrf") or h.get("score") or 0.0)

    return sorted(out, key=lambda h: -_s(h))


def _query_terms(q: str) -> set[str]:
    """查询词面单元（CJK 双字 + alnum 词 ≥2 + 数字/图号词元），保位打分用。"""
    terms = {t for t in "".join(ch if ch.isalnum() else " " for ch in cjk_bigram(q)).split()
             if len(t) >= 2}
    # 数字词元（"1.4"/"512" 这类）单独保留——图号/公式值定位靠它（1.4 只有 2 字符
    # 被上面的 ≥2 长度过滤放过，但 "1.4" 的 "." 会被分词拆成 1/4 两个单字符丢掉）
    terms.update(re.findall(r"\d+(?:\.\d+)*", q or ""))
    return terms


_FIG_NUM_HINT = re.compile(r"(?:图|Figure|Fig\.?)\s*(\d+(?:\.\d+)?)", re.IGNORECASE)


def _kind_only_search(paper_ids: list[str], q: str = "", kind: str = "",
                      has_formula: bool = False, top_k: int = 2) -> list[dict]:
    """保位注入（3.5）：top_k 内无该类命中时补入该类块。

    打分按查询词面命中数（图块看 text（含图注/模型描述）、公式块再并入 formula_reads
    的「读法」）——230+ 公式块按页序盲补抓不中金标（3.7 实证：formula recall 0.125）；
    词面全零时回退页序（与旧保位一致）。"""
    ph = ",".join("?" * len(paper_ids))
    if has_formula:
        rows = db.query(f"SELECT id AS chunk_id, paper_id, text, page, bbox_json, "
                        f"section_path, block_ids, kind, section_hier, pages_json, has_formula, "
                        f"block_ids AS _bids "
                        f"FROM chunks WHERE paper_id IN ({ph}) AND has_formula=1 "
                        f"ORDER BY page LIMIT 200", tuple(paper_ids))
    else:
        rows = db.query(f"SELECT id AS chunk_id, paper_id, text, page, bbox_json, "
                        f"section_path, block_ids, kind, section_hier, pages_json, has_formula, "
                        f"block_ids AS _bids "
                        f"FROM chunks WHERE paper_id IN ({ph}) AND kind=? "
                        f"ORDER BY page LIMIT 400", (*paper_ids, kind))
    terms = _query_terms(q) if q else set()
    readings: dict[str, str] = {}
    if has_formula and terms:
        for r2 in db.query(f'SELECT block_id, reading FROM formula_reads '
                           f'WHERE paper_id IN ({ph})', tuple(paper_ids)):
            readings[r2["block_id"]] = r2["reading"] or ""
    fig_num = ""
    if kind == "figure":
        m = _FIG_NUM_HINT.search(q or "")
        fig_num = m.group(1) if m else ""
    # IDF 加权：稀有词（生成器/掩码这类高频读数词会带偏打分——3.7 实证）权重高
    hays: list[str] = []
    for r in rows:
        hay = (r["text"] or "").lower()
        if has_formula:
            import json as _json
            for bid in _json.loads(r["_bids"] or "[]"):
                hay += " " + (readings.get(bid) or "").lower()
        hays.append(hay)
    n_cand = max(1, len(hays))
    df = {t2: 1 + sum(1 for hay in hays if t2 in hay) for t2 in terms}
    scored: list[tuple[float, dict]] = []
    for r, hay in zip(rows, hays):
        import math as _math
        # 空白剥离视图：MinerU 的 LaTeX 常把 "min" 写成 "m i n"——去空白后再配
        hay_ns = re.sub(r"\s+", "", hay)
        score = sum(1.0 + _math.log(n_cand / df[t2])
                    for t2 in terms if t2 in hay or t2 in hay_ns)
        if fig_num and f"[图 {fig_num} " in hay:
            score += 5.0   # 图号结构化命中（最强信号）
        scored.append((score, r))
    scored.sort(key=lambda x: (-x[0], x[1]["page"]))
    positive = [(s, r) for s, r in scored if s > 0][:top_k]
    if positive:
        return [_row_to_hit(r, score=0.5 + s) for s, r in positive]
    return [_row_to_hit(r, score=0.5) for s, r in scored[:top_k]]


def _table_only_search(paper_ids: list[str], q: str = "", top_k: int = 3) -> list[dict]:
    """Round8：表块保位——直接查 kind=table 的 chunk（跳过 BM25/dense 正文竞争）。

    超参/数值类查询（层数/参数量/d_model…）的关键数据住在 Table 1/3 里，但
    「章节概览」summary 块与正文块在 RRF 融合中可整体挤掉表块（boost 只作用于
    已入 top_k 的命中，表块根本不在列表内时无物可加权——Q3 gold 0.67 实证）。
    S1-4：不再按页序盲取前 top_k 张——长书 18 张表按页序取前 2 张永远是最前面
    的附录表（与问题无关，分级索引 S0 实证）；改为按查询词面命中打分（IDF 同
    _kind_only_search），零命中不注入——诚实缺位，不拿无关表凑数。
    """
    ph = ",".join("?" * len(paper_ids))
    rows = db.query(f"SELECT id AS chunk_id, paper_id, text, page, bbox_json, "
                    f"section_path, block_ids, kind FROM chunks "
                    f"WHERE paper_id IN ({ph}) AND kind='table' LIMIT 400", tuple(paper_ids))
    terms = {t2.lower() for t2 in (_query_terms(q) if q else set())}   # hay 一律小写，词面同步归一
    if not terms:
        return []
    hays = [(r["text"] or "").lower() for r in rows]
    n_cand = max(1, len(hays))
    df = {t2: 1 + sum(1 for hay in hays if t2 in hay) for t2 in terms}
    import math as _math
    scored: list[tuple[float, dict]] = []
    for r, hay in zip(rows, hays):
        hay_ns = re.sub(r"\s+", "", hay)
        score = sum(1.0 + _math.log(n_cand / df[t2])
                    for t2 in terms if t2 in hay or t2 in hay_ns)
        if score > 0:
            scored.append((score, r))
    scored.sort(key=lambda x: (-x[0], x[1]["page"]))
    return [_row_to_hit(r, score=0.5 + s) for s, r in scored[:top_k]]


def _apply_summary_weight(hits: list[dict], weight: float) -> list[dict]:
    """章节概览块（kind=summary）与目录层块（kind=toc）融合后乘 weight 再稳定排序
    （§三.3 开关；S2 起目录层与概览同为「定位面」块，同等降权让位正文/表证据）。

    现象（_table_only_search 注释实证）：概览块在 RRF 均值化下挤掉真正含数据的
    表/正文块——降权让位。weight=1.0 时零行为变化；排序稳定（同分保持原相对序）。"""
    if weight == 1.0 or not hits:
        return hits
    scaled = []
    for h in hits:
        h = dict(h)
        if h.get("kind") in ("summary", "toc"):
            key = "rrf" if h.get("rrf") is not None else "score"
            h[key] = round(float(h[key] or 0.0) * weight, 6)
        scaled.append(h)
    return sorted(scaled, key=lambda h: -float(h.get("rrf") or h.get("score") or 0.0))


def _extra_channels(paper_ids: list[str], q: str, top_k: int) -> list[tuple[str, list[dict], float]]:
    """四通道检索的图 / 视觉通道（开关默认关：全关时返回空 → 融合路径与旧版逐字节一致）。
    通道无结果（库里没图 / 查询链接不到实体 / 无视觉向量 / 引擎不可用）时如实缺席，不占融合位。"""
    extra: list[tuple[str, list[dict], float]] = []
    if settings.kg_search_enabled:
        kg_hits = _pkg.kg_search(paper_ids, q, top_k)
        extra.append(("kg", kg_hits, settings.kg_channel_weight))
    if settings.visual_channel_enabled:
        vis = _pkg.visual_search(paper_ids, q, top_k)
        extra.append(("visual", vis, settings.visual_channel_weight))
    return extra


def hybrid_search(paper_ids: list[str], q: str, top_k: int = 20, *,
                  rrf_k: int = 60, dense_weight: float = 1.0,
                  summary_weight: float | None = None) -> dict:
    """混合检索入口：BM25 +（可选）Dense → RRF。返回 hits + 诊断信息。

    四通道检索（2026-12-22）：开关 kg_search_enabled / visual_channel_enabled 打开时，图通道（kg）
    与视觉通道（visual）各自作为独立列表进同一次 RRF（权重 kg_channel_weight /
    visual_channel_weight）；返回值追加 kg_count / visual_count。开关全关 = 旧版行为逐字节一致。

    rrf_k / dense_weight / summary_weight 仅评测扫描用（scripts/eval_rerank_ab.py）；
    缺省与旧版逐序一致，生产调用不传即行为不变。"""
    bm25 = _pkg.fts_search(paper_ids, q, top_k)
    dense = _pkg.dense_search(paper_ids, q, top_k) if settings.dense_enabled else []
    channels = ["bm25"] + (["dense"] if dense else [])
    extra = _extra_channels(paper_ids, q, top_k)
    counts = {f"{name}_count": len(lst) for name, lst, _w in extra}     # 开关打开的通道才带计数
    extra = [tup for tup in extra if tup[1]]                             # 无结果的通道不占融合位
    if extra:
        lists = [("bm25", bm25), ("dense", dense), *((name, lst) for name, lst, _w in extra)]
        weights = {name: w for name, _lst, w in extra}
        if dense_weight != 1.0:
            weights["dense"] = dense_weight
        hits = rrf_fuse(*lists, k=rrf_k, top_k=top_k, channel_weights=weights)
        channels += [name for name, _lst, _w in extra]
    elif dense:
        hits = rrf_fuse(("bm25", bm25), ("dense", dense), k=rrf_k, top_k=top_k,
                        channel_weights={"dense": dense_weight} if dense_weight != 1.0 else None)
    else:
        hits = bm25
    sw = settings.summary_rrf_weight if summary_weight is None else summary_weight
    if sw != 1.0:
        hits = _apply_summary_weight(hits, sw)[:top_k]
    # Round5：中文超参词（层数/参数量…）与 d_model 类标识符同触发表块加权——
    # 「模型层数与参数量」维度此前 dense 泛相似正文块压过 Table 1（eval 实证）
    is_table_query = bool(_IDENT_TOKEN.search(q or "") or _TABLE_HINT_ZH.search(q or ""))
    if is_table_query:
        hits = _boost_table_hits(hits)[:top_k]
        # Round8 表块保位：若 top_k 内无 kind=table 命中（被 summary/正文块挤掉），
        # 注入词面命中的最优表块（S1-4：不再页序盲取）——超参数值的唯一可靠来源
        # 是表格；零词面命中则诚实缺位
        if not any(h.get("kind") == "table" for h in hits):
            rescued = _table_only_search(paper_ids, q=q, top_k=2)
            if rescued:
                seen = {h.get("chunk_id") for h in hits}
                for r in rescued:
                    r = {**r, "table_rescued": True}
                    if r["chunk_id"] not in seen:
                        hits = hits[:-1] + [r] if len(hits) >= top_k else hits + [r]
                channels = sorted(set(channels + ["table_rescue"]))
    # 深挖工程 3.5：图提示词 → 图块 ×2.0 + 保位注入（与表块同套写法；保位按
    # 计分插队进 top5——只挂在 top-k 尾部（第 10 位）对 top5 指标是空保位）
    if settings.figure_index_enabled and _FIGURE_HINT.search(q or ""):
        hits = _boost_kind_hits(hits, kind="figure", factor=2.0)[:top_k]
        rescued = _kind_only_search(paper_ids, q=q, kind="figure", top_k=3)
        if rescued:
            hits = _rescue_into_top5(hits, rescued, "figure_rescued", top_k)
            channels = sorted(set(channels + ["figure_rescue"]))
    # 深挖工程 3.4/3.5：公式提示词 → 含公式块 ×2.0 + 保位注入（同上）
    if settings.formula_read_enabled and _FORMULA_HINT.search(q or ""):
        hits = _boost_kind_hits(hits, has_formula=True, factor=2.0)[:top_k]
        rescued = _kind_only_search(paper_ids, q=q, has_formula=True, top_k=3)
        if rescued:
            hits = _rescue_into_top5(hits, rescued, "formula_rescued", top_k)
            channels = sorted(set(channels + ["formula_rescue"]))
    return {"hits": hits, "channels": channels, "bm25_count": len(bm25), "dense_count": len(dense),
            **counts}
