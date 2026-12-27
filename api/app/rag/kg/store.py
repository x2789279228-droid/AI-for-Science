"""实体图的落库与查询（kg_entities / kg_mentions / kg_edges / kg_papers / graph_adj / kg_communities）。

写入是全量重写式：这些表都是「词表 + 块文本 + references」的派生数据，每次 build 在单事务里整表
重写（当前规模秒级，库 ≥100 篇时改按论文增量——见改造清单延后条件）。kg_communities 按成员签名
维护（成员没变的社区保留已生成的摘要）。
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

from ... import db

KG_TABLES = ("kg_entities", "kg_mentions", "kg_edges", "kg_papers", "graph_adj")


@dataclass
class BuiltGraph:
    """一次 build 的内存产物，persist 整体落库。"""
    entities: dict[str, dict] = field(default_factory=dict)    # eid → 行字段
    mentions: list[tuple] = field(default_factory=list)        # (eid, chunk_id, paper_id, page, n)
    edges: list[tuple] = field(default_factory=list)           # (src, dst, relation, weight, ev_json, source)
    papers: dict[str, dict] = field(default_factory=dict)      # paper_id → 账本行字段
    adj: list[tuple] = field(default_factory=list)             # (src, dst, kind, weight, ev_json)
    stats: dict = field(default_factory=dict)


def persist(bg: BuiltGraph, now: float | None = None) -> dict:
    """单事务整表重写实体图（社区表由 communities 维护，这里不动）。"""
    now = time.time() if now is None else now
    with db.tx() as c:
        for t in KG_TABLES:
            c.execute(f"DELETE FROM {t}")
        c.executemany(
            "INSERT OR REPLACE INTO kg_entities(id,name,type,aliases_json,description,source,paper_count,"
            "mention_count,degree,community) VALUES(?,?,?,?,?,?,?,?,?,?)",
            [(e["id"], e["name"], e["type"], json.dumps(e["aliases"], ensure_ascii=False),
              e.get("description", ""), e["source"], e["paper_count"], e["mention_count"],
              e["degree"], e.get("community", -1)) for e in bg.entities.values()])
        c.executemany(
            "INSERT OR REPLACE INTO kg_mentions(entity_id,chunk_id,paper_id,page,n) VALUES(?,?,?,?,?)",
            bg.mentions)
        c.executemany(
            "INSERT OR REPLACE INTO kg_edges(src,dst,relation,weight,evidence_json,source) "
            "VALUES(?,?,?,?,?,?)", bg.edges)
        c.executemany(
            "INSERT OR REPLACE INTO kg_papers(paper_id,card_sig,n_entities,n_mentions,llm_status,"
            "llm_json,model,prompt_version,built_at) VALUES(?,?,?,?,?,?,?,?,?)",
            [(p, r["card_sig"], r["n_entities"], r["n_mentions"], r["llm_status"], r["llm_json"],
              r["model"], r["prompt_version"], now) for p, r in bg.papers.items()])
        c.executemany(
            "INSERT OR REPLACE INTO graph_adj(src,dst,kind,weight,evidence_json) VALUES(?,?,?,?,?)",
            bg.adj)
    return bg.stats


# ---------- 查询（API 与图检索通道共用） ----------

def all_entities(types: set[str] | None = None) -> list[dict]:
    sql = ("SELECT id,name,type,aliases_json,description,source,paper_count,mention_count,degree,"
           "community FROM kg_entities")
    rows = [dict(r) for r in db.query(sql)]
    if types:
        rows = [r for r in rows if r["type"] in types]
    for r in rows:
        r["aliases"] = json.loads(r["aliases_json"] or "[]")
        r.pop("aliases_json", None)
    return rows


def entities_in_papers(paper_ids: list[str]) -> set[str]:
    if not paper_ids:
        return set()
    ph = ",".join("?" * len(paper_ids))
    return {r["entity_id"] for r in db.query(
        f"SELECT DISTINCT entity_id FROM kg_mentions WHERE paper_id IN ({ph})", tuple(paper_ids))}


def edges_among(eids: set[str], limit: int = 400) -> list[dict]:
    if not eids:
        return []
    ids = sorted(eids)
    ph = ",".join("?" * len(ids))
    rows = db.query(
        f"SELECT src,dst,relation,weight,evidence_json,source FROM kg_edges "
        f"WHERE src IN ({ph}) AND dst IN ({ph}) ORDER BY weight DESC LIMIT ?", (*ids, *ids, limit))
    out = []
    for r in rows:
        d = dict(r)
        d["evidence"] = json.loads(d.pop("evidence_json") or "[]")
        out.append(d)
    return out


def neighbors(entity_id: str, limit: int = 20) -> list[dict]:
    """相邻实体（共现 + 类型化关系），按边权降序。"""
    rows = db.query(
        "SELECT e.src AS a, e.dst AS b, e.relation, e.weight, e.evidence_json FROM kg_edges e "
        "WHERE e.src=? OR e.dst=? ORDER BY e.weight DESC LIMIT ?",
        (entity_id, entity_id, limit * 2))
    out: list[dict] = []
    for r in rows:
        other = r["b"] if r["a"] == entity_id else r["a"]
        ent = db.query("SELECT id,name,type,paper_count,mention_count FROM kg_entities WHERE id=?",
                       (other,))
        if not ent:
            continue
        d = dict(ent[0])
        d.update(relation=r["relation"], weight=r["weight"],
                 direction="out" if r["a"] == entity_id else "in",
                 evidence=json.loads(r["evidence_json"] or "[]"))
        out.append(d)
    return out[:limit]


_CHUNK_COLS = ("c.id AS chunk_id", "c.paper_id", "c.text", "c.page", "c.bbox_json", "c.section_path",
               "c.block_ids", "c.kind", "c.section_hier", "c.pages_json", "c.has_formula",
               "c.figure_id")


def mention_chunks(entity_ids: list[str], paper_ids: list[str] | None = None, limit: int = 200
                   ) -> list[dict]:
    """提及这些实体的块（按命中实体数、出现次数降序）；每条都是真实 chunk。"""
    if not entity_ids:
        return []
    ph = ",".join("?" * len(entity_ids))
    sql = (f"SELECT {', '.join(_CHUNK_COLS)}, SUM(m.n) AS n, COUNT(DISTINCT m.entity_id) AS n_ent "
           f"FROM kg_mentions m JOIN chunks c ON c.id=m.chunk_id WHERE m.entity_id IN ({ph})")
    params: list = list(entity_ids)
    if paper_ids:
        sql += f" AND c.paper_id IN ({','.join('?' * len(paper_ids))})"
        params += paper_ids
    sql += " GROUP BY c.id ORDER BY n_ent DESC, n DESC, c.page LIMIT ?"
    return [dict(r) for r in db.query(sql, (*params, limit))]


def mention_rows_for_chunks(chunk_ids: list[str]) -> dict[str, list[str]]:
    """chunk_id → 提及的实体 id 列表（证据块展示「因为哪些实体被召回」）。"""
    if not chunk_ids:
        return {}
    out: dict[str, list[str]] = {}
    for i in range(0, len(chunk_ids), 400):
        part = chunk_ids[i:i + 400]
        ph = ",".join("?" * len(part))
        for r in db.query(f"SELECT chunk_id, entity_id FROM kg_mentions WHERE chunk_id IN ({ph})",
                          tuple(part)):
            out.setdefault(r["chunk_id"], []).append(r["entity_id"])
    return out


def paper_neighbors(paper_id: str, kinds: tuple[str, ...] | None = None, limit: int = 10) -> list[dict]:
    sql = "SELECT src,dst,kind,weight,evidence_json FROM graph_adj WHERE (src=? OR dst=?)"
    params: list = [paper_id, paper_id]
    if kinds:
        sql += f" AND kind IN ({','.join('?' * len(kinds))})"
        params += list(kinds)
    sql += " ORDER BY weight DESC LIMIT ?"
    out = []
    for r in db.query(sql, (*params, limit * 3)):
        d = dict(r)
        d["other"] = r["dst"] if r["src"] == paper_id else r["src"]
        d["evidence"] = json.loads(d.pop("evidence_json") or "{}")
        out.append(d)
    return out[:limit]


def paper_ledger(paper_id: str) -> dict | None:
    rows = db.query("SELECT * FROM kg_papers WHERE paper_id=?", (paper_id,))
    return dict(rows[0]) if rows else None


def stats() -> dict:
    """图概况（API /health of KG；没有图时如实返回 zeros + built=False）。"""
    ent = db.query("SELECT COUNT(*) n, SUM(mention_count) m FROM kg_entities")[0]
    built = bool(ent["n"])
    src = {r["source"]: r["n"] for r in db.query(
        "SELECT source, COUNT(*) n FROM kg_entities GROUP BY source")}
    led = {r["llm_status"]: r["n"] for r in db.query(
        "SELECT llm_status, COUNT(*) n FROM kg_papers GROUP BY llm_status")}
    last = db.query("SELECT MAX(built_at) t FROM kg_papers")[0]["t"]
    comm = db.query("SELECT COUNT(*) n, SUM(summary_status='done') d FROM kg_communities")[0]
    return {
        "built": built,
        "entities": ent["n"] or 0, "mentions": ent["m"] or 0,
        "edges": db.query("SELECT COUNT(*) n FROM kg_edges")[0]["n"],
        "papers": db.query("SELECT COUNT(*) n FROM kg_papers")[0]["n"],
        "adjacency": {r["kind"]: r["n"] for r in db.query(
            "SELECT kind, COUNT(*) n FROM graph_adj GROUP BY kind")},
        "by_source": src, "by_type": {r["type"]: r["n"] for r in db.query(
            "SELECT type, COUNT(*) n FROM kg_entities GROUP BY type")},
        "llm_status": led, "communities": comm["n"] or 0, "communities_summarized": comm["d"] or 0,
        "built_at": last,
    }
