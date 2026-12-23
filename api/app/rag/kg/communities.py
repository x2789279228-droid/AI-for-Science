"""实体社区（GraphRAG 层 3）：实体图上的 Louvain 社区 + 规则标签 + 摘要状态。

- 划分用 kg_edges 的共现权重（louvain，seed=42 可复现）；门槛不足时单社区并如实标 insufficient。
- label = 加权度 top-3 实体名（规则，立即可用，不依赖 LLM）。
- 每个社区按「成员集合签名」落 kg_communities：成员没变的社区保留已生成的摘要（summary_status
  不回退），新签名的社区从 pending 起步；不在当前签名里的旧行删除。
- 摘要正文由 summaries 模块生成（ClaimTrace 链），这里只管划分与账目。
"""
from __future__ import annotations

import hashlib
import json
import time

from ... import db
from . import litgraph

MIN_COMMUNITY_MEMBERS = 2      # 单成员的划分是孤立实体，不是社区


def community_sig(members: list[str]) -> str:
    return hashlib.sha1(",".join(sorted(members)).encode("utf-8")).hexdigest()[:16]


def build_communities(entities: dict[str, dict], edges: list[tuple], paper_years: dict[str, int | None]
                      ) -> tuple[list[dict], float | None, bool]:
    """→ (社区列表, 模块度, insufficient)。entities: eid → 实体行（需 name/degree/paper 关系走 mentions）。"""
    eids = sorted(entities)
    weighted = [(s, t, float(w)) for s, t, _rel, w, _ev, _src in edges if s in entities and t in entities
                and s != t and w > 0]
    comm_of, modularity, insufficient = litgraph.louvain(eids, weighted)
    members: dict[int, list[str]] = {}
    for eid, cid in comm_of.items():
        members.setdefault(cid, []).append(eid)

    papers_of: dict[str, set[str]] = {}
    for r in db.query("SELECT DISTINCT entity_id, paper_id FROM kg_mentions"):
        papers_of.setdefault(r["entity_id"], set()).add(r["paper_id"])

    out: list[dict] = []
    for cid in sorted(members):
        mem = sorted(members[cid], key=lambda e: (-entities[e].get("degree", 0), entities[e]["name"]))
        if len(mem) < MIN_COMMUNITY_MEMBERS:
            continue   # 孤立实体不成社区（community 留 -1 = 未分配）
        pids = sorted({p for e in mem for p in papers_of.get(e, set())})
        years = [y for p in pids if (y := paper_years.get(p)) is not None]
        out.append({
            "sig": community_sig(mem), "community_id": cid, "members": mem,
            "label": " / ".join(entities[e]["name"] for e in mem[:3]),
            "member_count": len(mem), "paper_ids": pids,
            "year_span": [min(years), max(years)] if years else [],
            "types": {t: sum(1 for e in mem if entities[e]["type"] == t) for t in sorted(
                {entities[e]["type"] for e in mem})},
        })
    return out, modularity, insufficient


def persist(communities: list[dict], now: float | None = None) -> dict:
    """按签名 upsert 社区行（已有同签名同 id 的行保留摘要与状态），回写 kg_entities.community。"""
    now = time.time() if now is None else now
    keep: set[tuple[str, int]] = set()
    kept_summaries = 0
    with db.tx() as c:
        for cm in communities:
            key = (cm["sig"], cm["community_id"])
            keep.add(key)
            row = c.execute("SELECT summary_status FROM kg_communities WHERE sig=? AND community_id=?",
                            key).fetchone()
            if row and row["summary_status"] in ("done",):
                kept_summaries += 1
            c.execute(
                "INSERT INTO kg_communities(sig,community_id,member_json,label,member_count,paper_ids_json,"
                "year_span_json,summary_status,updated_at) VALUES(?,?,?,?,?,?,?,'pending',?) "
                "ON CONFLICT(sig,community_id) DO UPDATE SET member_json=excluded.member_json,"
                "label=excluded.label, member_count=excluded.member_count,"
                "paper_ids_json=excluded.paper_ids_json, year_span_json=excluded.year_span_json,"
                "updated_at=excluded.updated_at",
                (cm["sig"], cm["community_id"], json.dumps(cm["members"]), cm["label"],
                 cm["member_count"], json.dumps(cm["paper_ids"]), json.dumps(cm["year_span"]), now))
            c.executemany("UPDATE kg_entities SET community=? WHERE id=?",
                          [(cm["community_id"], e) for e in cm["members"]])
        # 不成社区的孤立实体（单成员划分）：如实归「未分配」，不冒充社区
        assigned = {e for cm in communities for e in cm["members"]}
        for row in c.execute("SELECT id FROM kg_entities WHERE community >= 0").fetchall():
            if row["id"] not in assigned:
                c.execute("UPDATE kg_entities SET community=-1 WHERE id=?", (row["id"],))
        for row in c.execute("SELECT sig, community_id FROM kg_communities").fetchall():
            if (row["sig"], row["community_id"]) not in keep:
                c.execute("DELETE FROM kg_communities WHERE sig=? AND community_id=?",
                          (row["sig"], row["community_id"]))
    return {"communities": len(communities), "summaries_kept": kept_summaries}


_JSON_KEYS = (("member_json", "members"), ("paper_ids_json", "paper_ids"), ("year_span_json", "year_span"),
              ("claims_json", "claims"), ("guardrails_json", "guardrails"), ("anchors_json", "anchors"))


def list_communities() -> list[dict]:
    """当前社区（含摘要状态），按规模降序。*_json 列展开成 lists / dict（键名去掉 _json 后缀）。"""
    out = []
    for r in db.query("SELECT * FROM kg_communities ORDER BY member_count DESC, community_id"):
        d = dict(r)
        for src, dst in _JSON_KEYS:
            d[dst] = json.loads(d.pop(src) or ("{}" if src == "anchors_json" else "[]"))
        out.append(d)
    return out


def scoped_communities(paper_ids: list[str] | None = None, limit: int = 8) -> list[dict]:
    """与所选论文有交集的实体社区（规模降序，最多 limit 个）；paper_ids 为空 = 全部。"""
    sel = set(paper_ids or [])
    out = []
    for c in list_communities():
        if sel and not (set(c["paper_ids"]) & sel):
            continue
        out.append(c)
        if len(out) >= limit:
            break
    return out


def facts_text(comms: list[dict]) -> str:
    """实体社区的计算事实（零 LLM）：标签 / 规模 / 涉及论文数 / 年份跨度——综述「方法族」小节的
    客观输入。只给算得出来的事实：LLM 生成的社区摘要正文不进综述 prompt。"""
    lines: list[str] = []
    for c in comms:
        span = c.get("year_span") or []
        lines.append(f"- {c['label']}：{c['member_count']} 个实体，涉及论文 {len(c.get('paper_ids') or [])} 篇"
                     + (f"，年份 {span[0]}-{span[1]}" if len(span) == 2 else ""))
    if not lines:
        return ""
    return "【实体社区（按实体共现划分，计算结果）】\n" + "\n".join(lines)
