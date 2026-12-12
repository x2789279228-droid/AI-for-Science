"""族聚类（R3 自 jobs.py 逐字迁出）：union-find 连通分量 = 论文族。"""
from __future__ import annotations

from .. import db
from ..rag import fingerprint
from ..textutil import split_arxiv as _split_arxiv
from .versions import _norm_doi

# dedup_alerts 的人工决策终态：决策落库写的是决策名（cover/keep/coexist，见
# apply_dedup_decision），建表注释与旧版族重建只认 covered/kept/coexisted——两套写法并存，
# 只认一套会让「仅靠人工决策成簇」的论文对在下一次族重建时被拆开
_FINAL_ALERT_STATUSES = ("covered", "kept", "coexisted", "cover", "keep", "coexist")


def rebuild_families() -> dict:
    """全库族重建：边 = 确定性同源（arXiv 基/DOI 相同）∪ 人工已决策对
    （covered/kept/coexisted）。pending 分数对**不入边**——防一处错配经闭包传播
    （标准做法明示的局限，用「人工确认后才成簇」化解）。根选择：族内有 arXiv 基者
    取字典序最小（版本链的天然锚），否则按最早成员的标题重算 t_hash 键。仅写变化行。"""
    rows = db.query("SELECT id,title,arxiv_id,doi,family_id,created_at FROM papers "
                    "WHERE COALESCE(doc_type,'paper')='paper'")  # 普通文档不入版本族
    if not rows:
        return {"papers": 0, "changed": 0, "families": 0}
    parent: dict[str, str] = {r["id"]: r["id"] for r in rows}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    base_of: dict[str, str] = {}
    doi_of: dict[str, str] = {}
    for r in rows:
        b, _ = _split_arxiv(r["arxiv_id"] or "")
        if b:
            if b in base_of:
                union(base_of[b], r["id"])
            else:
                base_of[b] = r["id"]
        d = _norm_doi(r["doi"])
        if d:
            if d in doi_of:
                union(doi_of[d], r["id"])
            else:
                doi_of[d] = r["id"]
    for a in db.query("SELECT new_paper_id, existing_paper_id FROM dedup_alerts "
                      f"WHERE status IN ({','.join('?' * len(_FINAL_ALERT_STATUSES))})",
                      _FINAL_ALERT_STATUSES):
        if a["new_paper_id"] in parent and a["existing_paper_id"] in parent:
            union(a["new_paper_id"], a["existing_paper_id"])

    groups: dict[str, list] = {}
    for r in rows:
        groups.setdefault(find(r["id"]), []).append(r)
    changed = 0
    with db.tx() as c:
        for members in groups.values():
            bases = sorted({_split_arxiv(m["arxiv_id"] or "")[0] for m in members
                            if _split_arxiv(m["arxiv_id"] or "")[0]})
            root = bases[0] if bases else ""
            if not root:
                earliest = min(members, key=lambda m: (m["created_at"], m["id"]))
                root = fingerprint.family_id("", earliest["title"] or "")
            if not root:
                continue
            for m in members:
                if m["family_id"] != root:
                    c.execute("UPDATE papers SET family_id=? WHERE id=?", (root, m["id"]))
                    changed += 1
    return {"papers": len(rows), "changed": changed, "families": len(groups)}
