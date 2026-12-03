"""文献库用例编排（R4 自 api_routes/routes.py 逐字迁出）：族视图/列表/详情/改名/
恢复/重解析/去重决策/版本差异。

分层：路由文件只做 HTTP 适配（参数解析 + 状态码映射），本模块承载编排与聚合。
缓存实例随迁（键与 TTL 不变——它们是前端缓存协议的一部分）；热点 GET 的
ETag 出口仍在路由层（http.etag_json）。
"""
from __future__ import annotations

import json

from .. import cache, db, jobs
from ..config import DOCIR_DIR
from ..docir import load_docir

# ---- 热点只读载荷缓存（写路径 bump revision 整体失效，见 app/cache.py） ----
papers_cache = cache.TTLCache(maxsize=32, ttl=5.0)
paper_detail_cache = cache.TTLCache(maxsize=64, ttl=10.0)
families_cache = cache.TTLCache(maxsize=8, ttl=15.0)

# 双模式（paper=学术文献 | general=普通文档）
DOC_TYPES = ("paper", "general")


def doc_type_of(row) -> str:
    """行内 doc_type 安全读取（旧库迁移前列缺失或空值时归为 paper）。"""
    try:
        return row["doc_type"] if row["doc_type"] else "paper"
    except (IndexError, KeyError):
        return "paper"


def require_paper_doc(paper_id: str, action: str) -> None:
    """学术专属端点守卫：普通文档不参与版本治理/去重决策/软归档链。"""
    rows = db.query("SELECT doc_type FROM papers WHERE id=?", (paper_id,))
    if rows and doc_type_of(rows[0]) == "general":
        from fastapi import HTTPException
        raise HTTPException(400, f"普通文档不支持「{action}」——该能力仅对学术文献开放")


def build_families() -> dict:
    rows = db.query("SELECT id,title,version,arxiv_id,family_id,status,page_count,"
                    "created_at FROM papers WHERE family_id!=''")
    if not rows:
        return {"families": []}
    pids = [r["id"] for r in rows]
    qm = ",".join("?" * len(pids))
    pend: dict[str, int] = {}
    for a in db.query(f"SELECT new_paper_id, existing_paper_id FROM dedup_alerts "
                      f"WHERE status='pending' AND (new_paper_id IN ({qm}) "
                      f"OR existing_paper_id IN ({qm}))", (*pids, *pids)):
        for pid in {a["new_paper_id"], a["existing_paper_id"]} & set(pids):
            pend[pid] = pend.get(pid, 0) + 1
    groups: dict[str, list] = {}
    for r in rows:
        groups.setdefault(r["family_id"], []).append(dict(r))
    out = []
    for fid, members in groups.items():
        members.sort(key=lambda m: (jobs._ver_int(m), m["created_at"]))
        active = [m for m in members if m["status"] == "active"]
        canon = max(active or members, key=jobs._ver_int)
        out.append({
            "family_id": fid,
            "canonical_id": canon["id"],
            "canonical_title": canon["title"],
            "canonical_version": canon["version"] or "",
            "pending_alerts": sum(pend.get(m["id"], 0) for m in members),
            "versions": [{"id": m["id"], "title": m["title"],
                          "version": m["version"] or "", "arxiv_id": m["arxiv_id"],
                          "status": m["status"], "page_count": m["page_count"],
                          "pending_alerts": pend.get(m["id"], 0),
                          "created_at": m["created_at"]} for m in members],
        })
    out.sort(key=lambda f: -(f["versions"][-1]["created_at"] or 0))
    return {"families": out}


def pending_alert_map(paper_ids: list[str]) -> dict[str, list[dict]]:
    """双向 pending 去重预警 map：{paper_id: [alert...]}，带对方标题/版本与方向。"""
    if not paper_ids:
        return {}
    qm = ",".join("?" * len(paper_ids))
    rows = db.query(
        f"SELECT * FROM dedup_alerts WHERE status='pending' "
        f"AND (new_paper_id IN ({qm}) OR existing_paper_id IN ({qm})) "
        f"ORDER BY created_at DESC", (*paper_ids, *paper_ids))
    pmeta = {r["id"]: r for r in db.query("SELECT id,title,version,arxiv_id FROM papers")}
    out: dict[str, list[dict]] = {}
    for a in rows:
        try:
            breakdown = json.loads(a["breakdown_json"] or "{}")
        except ValueError:
            breakdown = {}
        is_new_side = a["new_paper_id"] in set(paper_ids)
        other_id = a["existing_paper_id"] if is_new_side else a["new_paper_id"]
        # 同一篇既是 alert 的新方又是旧方（对称补警）→ 归一为 new 侧语义
        other = pmeta.get(other_id)
        for pid in {a["new_paper_id"], a["existing_paper_id"]} & set(paper_ids):
            direction = "new" if pid == a["new_paper_id"] else "existing"
            out.setdefault(pid, []).append({
                "id": a["id"], "score": a["score"], "breakdown": breakdown,
                "reason": a["reason"], "direction": direction,
                "other_paper_id": other_id,
                "other_title": other["title"] if other else "",
                "other_version": other["version"] if other else "",
                # 旧口径别名（duplicate_of/title）：官方用例断言与既有前端兼容
                "duplicate_of": other_id,
                "title": other["title"] if other else "",
            })
    return out


def build_papers(include_archived: bool, doc_type: str | None) -> dict:
    conds = []
    if not include_archived:
        conds.append("status='active'")
    if doc_type is not None:
        conds.append("COALESCE(doc_type,'paper')=?")
    where = ("WHERE " + " AND ".join(conds)) if conds else ""
    params = (doc_type,) if doc_type is not None else ()
    rows = db.query("SELECT id,title,arxiv_id,page_count,version,supersedes,superseded_by,"
                    "family_id,status,created_at,docir_path,abstract,authors_json,meta_source,"
                    "COALESCE(doc_type,'paper') AS doc_type"
                    f" FROM papers {where} ORDER BY created_at DESC", params)
    alerts = pending_alert_map([r["id"] for r in rows])
    out = []
    for r in rows:
        d = dict(r)
        d["parsed"] = bool(r["docir_path"])
        try:
            d["authors"] = json.loads(d.pop("authors_json") or "[]")
        except ValueError:
            d["authors"] = []
        lst = alerts.get(r["id"], [])
        if lst:
            d["dedup_alerts"] = lst
            d["dedup_alert"] = lst[0]   # 兼容旧前端单数口径
        out.append(d)
    return {"papers": out}


def build_paper_detail(paper_id: str) -> dict | None:
    rows = db.query("SELECT * FROM papers WHERE id=?", (paper_id,))
    if not rows:
        return None
    p = dict(rows[0])
    p.pop("meta_json", None)
    p.pop("content_sig", None)   # BLOB 不入 JSON（bytes 无法被 jsonable_encoder 编码）
    p.pop("paper_vec", None)
    refs = db.query('SELECT idx,title,arxiv_id,doi FROM "references" WHERE paper_id=? ORDER BY idx',
                    (paper_id,))
    p["references_count"] = len(refs)
    try:
        p["authors"] = json.loads(p.pop("authors_json") or "[]")
    except ValueError:
        p["authors"] = []
    alerts = pending_alert_map([paper_id]).get(paper_id, [])
    if alerts:
        p["dedup_alerts"] = alerts
        p["dedup_alert"] = alerts[0]
    return p


def rename_paper(paper_id: str, title: str) -> dict:
    """改名（CRUD）：papers.title 同步 DocIR meta.title；family 归一重算。"""
    from fastapi import HTTPException

    from ..rag import fingerprint
    if not title:
        raise HTTPException(400, "标题不能为空")
    if not db.query("SELECT id FROM papers WHERE id=?", (paper_id,)):
        raise HTTPException(404, "not found")
    row = db.query("SELECT arxiv_id,doc_type FROM papers WHERE id=?", (paper_id,))[0]
    fam = ""
    if doc_type_of(row) == "paper":
        # 普通文档无版本族概念：只改名，不参与 family 归一
        fam = fingerprint.family_id((row["arxiv_id"] or "").split("v")[0], title)
        with db.tx() as c:
            c.execute("UPDATE papers SET title=?, family_id=? WHERE id=?", (title, fam, paper_id))
    else:
        with db.tx() as c:
            c.execute("UPDATE papers SET title=? WHERE id=?", (title, paper_id))
    cache.bump_revision()   # 列表/详情缓存失效
    data = resolve_paper_data(paper_id)
    if data is not None:
        data.setdefault("meta", {})["title"] = title
        (DOCIR_DIR / f"{paper_id}.json").write_text(
            json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return {"id": paper_id, "title": title, "family_id": fam}


def restore_paper(paper_id: str) -> dict:
    """归档恢复：archived → active（保留 supersedes/superseded_by 供版本链展示）。"""
    from fastapi import HTTPException
    if not db.query("SELECT id FROM papers WHERE id=?", (paper_id,)):
        raise HTTPException(404, "not found")
    require_paper_doc(paper_id, "归档恢复（版本链）")
    with db.tx() as c:
        c.execute("UPDATE papers SET status='active', superseded_by='' WHERE id=?", (paper_id,))
    cache.bump_revision()
    return {"id": paper_id, "status": "active"}


def reparse_paper(paper_id: str) -> dict:
    """重新解析（CRUD）：同篇已有排队/运行中任务则 409；旧 chunks/references 由解析流程自清。"""
    from fastapi import HTTPException
    if not db.query("SELECT id,docir_path FROM papers WHERE id=?", (paper_id,)):
        raise HTTPException(404, "not found")
    running = db.query("SELECT id FROM jobs WHERE paper_id=? AND status IN ('queued','running',"
                       "'cancel_requested')", (paper_id,))
    if running:
        raise HTTPException(409, "该文献已有进行中的任务，请先取消或等待完成")
    job_id = jobs.submit_parse(paper_id)
    return {"paper_id": paper_id, "job_id": job_id}


def dedup_decision(paper_id: str, target_id: str, decision: str) -> dict:
    """去重三态决策（覆盖/保留/并存，软归档语义）。

    cover=旧 archived+superseded_by→新；keep=新 archived（「仅归档 v1」）；
    coexist=双方 active+family 关联。幂等；决策后双向 pending alert 落终态。
    """
    from fastapi import HTTPException
    require_paper_doc(paper_id, "去重三态决策")
    require_paper_doc(target_id, "去重三态决策")
    try:
        result = jobs.apply_dedup_decision(paper_id, target_id, decision)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    except LookupError:
        raise HTTPException(404, "not found") from None
    result["diff_available"] = bool(
        db.query("SELECT id FROM papers WHERE docir_path!='' AND id IN (?,?)",
                 (paper_id, target_id)))
    return result


def start_version_diff(paper_id: str, base_id: str) -> dict:
    """DiffLens：对 target（本文）与 base（旧版）跑差异总结任务（job 轮询取进度）。"""
    from fastapi import HTTPException
    if not db.query("SELECT id,docir_path FROM papers WHERE id=?", (paper_id,)):
        raise HTTPException(404, "target not found")
    if not db.query("SELECT id,docir_path FROM papers WHERE id=?", (base_id,)):
        raise HTTPException(404, "base not found")
    require_paper_doc(paper_id, "版本差异（DiffLens）")
    require_paper_doc(base_id, "版本差异（DiffLens）")
    cached = db.get_version_diff(base_id, paper_id)
    if cached:
        return {"cached": True, "diff_id": cached["id"], "job_id": None,
                "stats": cached["stats"]}
    job_id = jobs.submit_version_diff(base_id, paper_id)
    return {"cached": False, "job_id": job_id}


def get_version_diff(paper_id: str, base_id: str) -> dict:
    from fastapi import HTTPException
    cached = db.get_version_diff(base_id, paper_id)
    if not cached:
        raise HTTPException(404, "暂无缓存差异结果（先 POST 启动任务）")
    return {"diff_id": cached["id"], "stats": cached["stats"], "payload": cached["payload"]}


def resolve_paper_data(paper_id: str) -> dict | None:
    """P1-1：按 DB docir_path 定位 DocIR，容器内宿主绝对路径不存在时回退数据目录。

    R2 收敛至 app/docir.py；R4 本函数是路由层的稳定 patch 点
    （test_api_cache / test_health_report 经 routes 全局名解析——由 routes.py
    的同名别名保证）。缓存按 (路径, mtime_ns, size) 键；返回值视为只读。
    """
    return load_docir(paper_id, source="db_then_dir_strict", use_cache=True)


def paper_pdf_path(paper_id: str):
    """原文 PDF 定位（PdfAnchored 画布 + bbox 高亮的取件源）。

    DB 存的是上传时的宿主绝对路径——容器内该路径不存在，按数据目录幂等回退
    （uploads/{paper_id}.pdf 是 upload_pdf 的确定落点），保证镜像化部署可用。
    返回 Path 或 None（调用方 404）。"""
    from pathlib import Path

    from ..config import UPLOAD_DIR
    rows = db.query("SELECT file_path FROM papers WHERE id=?", (paper_id,))
    if not rows:
        return None
    path = Path(rows[0]["file_path"] or "")
    if not path.exists():
        path = UPLOAD_DIR / f"{paper_id}.pdf"
    return path if path.exists() else None
