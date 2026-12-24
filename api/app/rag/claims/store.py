"""V2 · claim 落库：verify 产物 claims → 图谱节点/证据/关系（幂等 upsert）。

只持久化真实回答（bus 侧 gate：claims_graph 开关开、artifact_type=answer 且
thread_id 非空——不区分评测跑批与生产，run_tag 不参与判定）；去重两级：
- exact：id = sha1(text_norm|scope|polarity) 同 id 直接加 evidence；
- near：同极性 + 长度过滤 + difflib ≥0.90 → claim_aliases 记账（method=near0.90），
  证据挂到 canonical 节点（同一 claim 换三种问法 → 1 节点 + 3 条 evidence）。
关系：新节点与同论文池既有节点做规则判定（数量上限控成本），contradicts 回写
conflict_count。

向量只算一次（性能收口 2026-12-24）：近似比对的 embedding 落 claim_vectors，按引擎
型号隔离。此前每条未命中精确别名的 claim 都把同论文池（≤400 条）整池重嵌——嵌入量
K×(池子+2)/回答、随池子线性增长，且这段在回答关键路径上（responder 在 final 之前
同步 seal）；phase-d 全量轮实测 14 个回答池子到 66、单回答重嵌 72 个批次并打爆嵌入
配额。现在：新节点向量随节点同事务落库；池向量每次 upsert 每篇论文取一次，存量无
向量行首次触达时补嵌一次。
"""
from __future__ import annotations

import json
import time

from ...config import settings
from ...db import query, tx
from .extract import claim_id_for, normalize_claim_text, polarity_of, text_similarity
from .relations import rule_relation

_NEAR_SIM = 0.90          # 近似合并阈值（方案：embedding 0.90；difflib 兜底同阈）
_LEN_FILTER = 0.35        # 长度差超 35% 直接不比（控成本）
_RELATION_POOL = 50       # 新节点最多与同论文池既有节点做关系判定
_NEAR_POOL = 400          # 近似比对的同论文池上限：取最近见到的 400 条（上限沿用既往口径）


def _embed_texts_safe(texts: list[str]) -> list[list[float]] | None:
    """embedding 去重的生产路径（app 引擎可用时）；不可用/离线 → None 走 difflib 兜底。
    方针 V2：近似去重用 embedding 阈值 0.90，金标校准后再调。"""
    try:
        from ..indexing.embeddings import _embed_texts
        return _embed_texts(texts)
    except Exception:  # noqa: BLE001 —— embedding 不可用不是图谱阻断项
        return None


def _cosine(a: list[float], b: list[float]) -> float:
    import math
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def _near_similarity(norm_a: str, norm_b: str, emb_a: list[float] | None,
                     emb_b: list[float] | None) -> float:
    """near 合并相似度：embedding cosine 优先（抓语序改述），不可用退 difflib（保守）。"""
    if emb_a and emb_b:
        return _cosine(emb_a, emb_b)
    return text_similarity(norm_a, norm_b)


def _scope_of(claim: dict) -> str:
    """scope 抽取（V2：先留空——aspect/来源标注待抽取器升级后写入）。"""
    return ""


def upsert_claims(claims: list[dict], *, thread_id: str = "",
                  paper_ids: list[str] | None = None, artifact_id: str = "",
                  now: float | None = None) -> list[str]:
    """一批 verify 产物 claims → 图谱。返回每条 claim 对应的节点 id（含 near 合并）。"""
    ts = now if now is not None else time.time()
    pids = [p for p in (paper_ids or []) if p]
    # 近似合并的 embedding 路径：一批 claims 先算好向量（引擎不可用 → 全 None → difflib）
    norms = [normalize_claim_text(str(c.get("text") or "")) for c in claims
             if str(c.get("text") or "").strip()]
    embs: list[list[float] | None] = (_embed_texts_safe(norms)
                                      if norms else None) or [None] * len(norms)
    emb_by_norm = dict(zip(norms, embs))
    # 同论文池每批只加载一次（含已存向量），批内新节点即时并入——不再逐 claim 重嵌整池
    pools: dict[str, list[list]] = {}
    out: list[str] = []
    for c in claims:
        text = str(c.get("text") or "").strip()
        if not text:
            out.append("")
            continue
        norm = normalize_claim_text(text)
        pol = polarity_of(text)
        scope = _scope_of(c)
        cid = claim_id_for(norm, scope, pol, raw_text=text)
        support = (c.get("support") or [{}])[0]
        chunk_id = str(support.get("chunk_id") or support.get("eid") or "")
        sup_paper = str(support.get("paper_id") or (pids[0] if pids else ""))
        emb = emb_by_norm.get(norm)
        canonical = _resolve_canonical(cid, norm, pol, sup_paper or None, emb, pools)
        is_new = _upsert_one(canonical, cid, norm, pol, scope, sup_paper, chunk_id,
                             support, c, thread_id, artifact_id, ts, pids, emb=emb)
        if is_new:
            # 批内后续 claim 也要与它比对：同一回答里的改述必须能合并（带极性：F5 门控）
            _near_pool(pools, sup_paper or None).append([canonical, norm, emb, pol])
        out.append(canonical)
    return out


def _near_pool(pools: dict[str, list[list]], paper_id: str | None) -> list[list]:
    """本次 upsert 内按论文记忆的近似比对池：[claim_id, text_norm, vec|None, polarity]。
    首次触达时取已存向量（claim_vectors，同引擎型号）；存量行没有向量的补嵌一次。
    F5：极性随池携带——近似合并前先比极性（否定句绝不合并）。"""
    if paper_id is None:
        return []
    if paper_id not in pools:
        # ORDER BY last_seen DESC：此前无排序，同论文 claims 超过上限时取到的是最早入库的
        # 那批（行序），后来者从不参与近似比对，对它们的改述静默长成重复节点。改为与
        # _relate_new_claim 同口径取最近的（idx_claims_paper 覆盖 paper_id + last_seen，
        # 不引入排序）。上限保持 400：逐对比对是纯 Python 余弦，这段仍在回答关键路径上。
        pool = [[str(r["id"]), str(r["text_norm"] or ""), None,
                 str(r["polarity"] or "positive")]
                for r in query("SELECT id, text_norm, polarity FROM claims WHERE paper_id = ?"
                               " ORDER BY last_seen DESC LIMIT ?", (paper_id, _NEAR_POOL))]
        if pool:
            _load_pool_vectors(pool)
        pools[paper_id] = pool
    return pools[paper_id]


def _load_pool_vectors(pool: list[list]) -> None:
    """池向量：先用 claim_vectors 里同引擎型号的已存向量；缺的一次性补嵌并落库。
    引擎不可用（补嵌返回 None）→ 向量留空 → 该行比对走 difflib 兜底。"""
    from ..indexing import pack_vec, unpack_vec
    model = settings.embedding_model
    ids = [p[0] for p in pool]
    stored = {str(r["claim_id"]): unpack_vec(r["vec"]).tolist() for r in query(
        "SELECT claim_id, vec FROM claim_vectors WHERE model = ? AND claim_id IN "
        f"({','.join('?' * len(ids))})", (model, *ids))}
    missing = [p for p in pool if p[0] not in stored]
    if missing:
        vecs = _embed_texts_safe([p[1] for p in missing]) or [None] * len(missing)
        rows = [(p[0], model, pack_vec(v)) for p, v in zip(missing, vecs) if v]
        if rows:
            with tx() as conn:
                conn.executemany("INSERT OR REPLACE INTO claim_vectors(claim_id, model, vec)"
                                 " VALUES (?,?,?)", rows)
        for p, v in zip(missing, vecs):
            if v:
                stored[p[0]] = v
    for p in pool:
        p[2] = stored.get(p[0])


def _resolve_canonical(cid: str, norm: str, pol: str,
                       paper_id: str | None, emb: list[float] | None,
                       pools: dict[str, list[list]]) -> str:
    """exact id 未命中时的近似合并查询：alias 账本 → 同论文池 near 匹配 → 新节点。
    池内向量取自已存的 claim_vectors（见 _near_pool），本函数不发嵌入请求。
    F5：极性不同的池项直接跳过——否定句绝不合并（硬性要求）；同极性改述照旧合并。"""
    hit = query("SELECT claim_id FROM claim_aliases WHERE alias_hash = ?", (cid,))
    if hit:
        return str(dict(hit[0])["claim_id"])
    for cid_other, other, e_other, pol_other in _near_pool(pools, paper_id):
        if pol_other != pol:
            continue   # 极性不同绝不合并（即便向量余弦 ≥0.90）
        if abs(len(other) - len(norm)) / max(1, max(len(other), len(norm))) > _LEN_FILTER:
            continue
        if _near_similarity(other, norm, e_other, emb) >= _NEAR_SIM:
            with tx() as conn:
                conn.execute("INSERT OR IGNORE INTO claim_aliases(alias_hash, claim_id,"
                             " method, created_at) VALUES (?,?,?,?)",
                             (cid, cid_other, "near0.90", time.time()))
            return str(cid_other)
    return cid


def _upsert_one(canonical: str, cid: str, norm: str, pol: str, scope: str,
                sup_paper: str, chunk_id: str, support: dict, claim: dict,
                thread_id: str, artifact_id: str, ts: float,
                paper_ids: list[str], emb: list[float] | None = None) -> bool:
    """落一个节点 + 一条 evidence；返回该节点是否为本次新建。"""
    status = str(claim.get("status") or "")
    is_new = not query("SELECT id FROM claims WHERE id = ?", (canonical,))
    with tx() as conn:
        if is_new:
            conn.execute(
                "INSERT INTO claims(id, text_norm, text_hash, scope, polarity, paper_id,"
                " first_seen, last_seen, support_count, conflict_count, artifact_id,"
                " thread_id) VALUES (?,?,?,?,?,?,?,? ,1,0,?,?)",
                (canonical, norm, canonical, scope, pol, sup_paper, ts, ts,
                 artifact_id, thread_id or ""))
            if canonical != cid:
                # 新节点本身也记一笔 exact alias（id 含极性，跨极性天然分离）
                conn.execute("INSERT OR IGNORE INTO claim_aliases(alias_hash, claim_id,"
                             " method, created_at) VALUES (?,?,?,?)",
                             (cid, canonical, "exact", ts))
        else:
            conn.execute("UPDATE claims SET last_seen = ?, support_count = support_count + 1"
                         " WHERE id = ?", (ts, canonical))
        conn.execute(
            "INSERT INTO claim_evidence(claim_id, chunk_id, paper_id, page, quote,"
            " quote_sha256, status, artifact_id, seen_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (canonical, chunk_id, sup_paper, support.get("page"),
             str(support.get("quote") or ""), "", status, artifact_id or "", ts))
        if is_new and emb:
            # 向量与节点同一事务落库：此后近似比对直接取已存向量，不再重嵌
            from ..indexing import pack_vec
            conn.execute("INSERT OR REPLACE INTO claim_vectors(claim_id, model, vec)"
                         " VALUES (?,?,?)", (canonical, settings.embedding_model, pack_vec(emb)))
    if is_new and paper_ids:
        _relate_new_claim(canonical, norm, sup_paper, ts)
    return is_new


def _relate_new_claim(canonical: str, norm: str, paper_id: str, ts: float) -> None:
    """新节点 vs 同论文池既有节点的关系判定（规则口径，池上限控成本）。"""
    pool = query("SELECT id, text_norm FROM claims WHERE paper_id = ? AND id != ?"
                 " ORDER BY last_seen DESC LIMIT ?", (paper_id, canonical, _RELATION_POOL))
    edges: list[tuple] = []
    for r in pool:
        row = dict(r)
        rel = rule_relation(norm, str(row["text_norm"] or ""))
        if rel is None:
            continue
        edges.append((canonical, str(row["id"]), rel["relation"], rel["confidence"],
                      rel["relation_source"], json.dumps(rel.get("evidence", {}),
                                                          ensure_ascii=False), ts))
    if not edges:
        return
    with tx() as conn:
        for src, dst, rel, conf, source, ev, t in edges:
            conn.execute("INSERT OR IGNORE INTO claim_edges(src_claim_id, dst_claim_id,"
                         " relation, confidence, relation_source, evidence_json,"
                         " created_at) VALUES (?,?,?,?,?,?,?)",
                         (src, dst, rel, conf, source, ev, t))
            if rel == "contradicts":
                conn.execute("UPDATE claims SET conflict_count = conflict_count + 1"
                             " WHERE id IN (?, ?)", (src, dst))
