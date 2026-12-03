"""记录操作（R9 自 db.py 逐字迁出）：jobs / dedup_alerts / version_diffs /
qa_logs 审计 / terminology CRUD。"""
from __future__ import annotations

import json
from typing import Any

from ._runtime import new_id, now, query, tx
from .migrations import qa_doc_mode, qa_run_tag

# ---------- jobs ----------

def create_job(kind: str, paper_id: str = "", payload: dict | None = None) -> str:
    job_id = new_id("job_")
    with tx() as c:
        c.execute(
            "INSERT INTO jobs(id,paper_id,kind,status,payload,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
            (job_id, paper_id, kind, "queued", json.dumps(payload or {}, ensure_ascii=False), now(), now()),
        )
    return job_id


def update_job(job_id: str, **fields: Any) -> None:
    fields["updated_at"] = now()
    cols = ",".join(f"{k}=?" for k in fields)
    with tx() as c:
        c.execute(f"UPDATE jobs SET {cols} WHERE id=?", (*fields.values(), job_id))


def get_job(job_id: str) -> dict | None:
    row = query("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not row:
        return None
    d = dict(row[0])
    d["payload"] = json.loads(d["payload"] or "{}")
    return d


def job_cancel_requested(job_id: str) -> bool:
    """协作式取消探测：解析阶段边界轮询（SQLite 读，开销可忽略）。"""
    rows = query("SELECT status FROM jobs WHERE id=?", (job_id,))
    return bool(rows) and rows[0]["status"] == "cancel_requested"


# ---------- dedup_alerts（模块一 P0：三态去重决策） ----------

def create_dedup_alert(new_paper_id: str, existing_paper_id: str, score: float,
                       breakdown: dict, reason: str) -> str | None:
    """幂等插入：同 (new, existing) 对已有 pending alert 时复用其 id。"""
    alert_id = new_id("da_")
    with tx() as c:
        row = c.execute(
            "SELECT id FROM dedup_alerts WHERE new_paper_id=? AND existing_paper_id=? "
            "AND status='pending'", (new_paper_id, existing_paper_id)).fetchone()
        if row:
            return row["id"]
        c.execute(
            "INSERT INTO dedup_alerts(id,new_paper_id,existing_paper_id,score,breakdown_json,"
            "reason,status,created_at) VALUES(?,?,?,?,?,?,'pending',?)",
            (alert_id, new_paper_id, existing_paper_id, score,
             json.dumps(breakdown, ensure_ascii=False), reason, now()))
    return alert_id


def pending_alerts_for(paper_id: str) -> list[dict]:
    """某篇论文相关的全部 pending 预警（双向：它是新上传方或既有方）。"""
    rows = query(
        "SELECT * FROM dedup_alerts WHERE status='pending' "
        "AND (new_paper_id=? OR existing_paper_id=?) ORDER BY created_at DESC",
        (paper_id, paper_id))
    return [dict(r) | {"breakdown": json.loads(r["breakdown_json"] or "{}")} for r in rows]


def delete_pending_alert_pair(id_a: str, id_b: str) -> int:
    """删除双向 pending 预警（L7 LLM 复核重写前置步骤；已决策的终态不受影响）。"""
    with tx() as c:
        cur = c.execute(
            "DELETE FROM dedup_alerts WHERE status='pending' AND "
            "((new_paper_id=? AND existing_paper_id=?) OR "
            "(new_paper_id=? AND existing_paper_id=?))",
            (id_a, id_b, id_b, id_a))
        return cur.rowcount


def get_dedup_alert(alert_id: str) -> dict | None:
    rows = query("SELECT * FROM dedup_alerts WHERE id=?", (alert_id,))
    if not rows:
        return None
    d = dict(rows[0])
    d["breakdown"] = json.loads(d["breakdown_json"] or "{}")
    return d


# ---------- version_diffs（模块一 P0：DiffLens） ----------

def save_version_diff(base_id: str, target_id: str, stats: dict, payload: dict) -> str:
    with tx() as c:
        row = c.execute("SELECT id FROM version_diffs WHERE base_id=? AND target_id=?",
                        (base_id, target_id)).fetchone()
        if row:
            c.execute("UPDATE version_diffs SET stats_json=?, payload_json=?, created_at=? "
                      "WHERE id=?",
                      (json.dumps(stats, ensure_ascii=False),
                       json.dumps(payload, ensure_ascii=False), now(), row["id"]))
            return row["id"]
        did = new_id("vd_")
        c.execute(
            "INSERT INTO version_diffs(id,base_id,target_id,stats_json,payload_json,created_at) "
            "VALUES(?,?,?,?,?,?)",
            (did, base_id, target_id, json.dumps(stats, ensure_ascii=False),
             json.dumps(payload, ensure_ascii=False), now()))
        return did


def get_version_diff(base_id: str, target_id: str) -> dict | None:
    rows = query("SELECT * FROM version_diffs WHERE base_id=? AND target_id=?",
                 (base_id, target_id))
    if not rows:
        return None
    d = dict(rows[0])
    d["stats"] = json.loads(d["stats_json"] or "{}")
    d["payload"] = json.loads(d["payload_json"] or "{}")
    return d


# ---------- 审计日志 ----------

def log_qa(module: str, model: str = "", question: str = "", prompt: str = "",
           answer: str = "", prompt_tokens: int = 0, completion_tokens: int = 0,
           latency_ms: int = 0, guardrail: str = "", prompt_version: str = "") -> None:
    with tx() as c:
        c.execute(
            "INSERT INTO qa_logs(ts,module,model,question,prompt,answer,prompt_tokens,"
            "completion_tokens,latency_ms,guardrail,prompt_version,doc_mode,run_tag) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (now(), module, model, question, prompt[:4000], answer[:8000],
             prompt_tokens, completion_tokens, latency_ms, guardrail, prompt_version,
             qa_doc_mode.get(""), qa_run_tag.get("")),
        )


# ---------- 术语表（4.7 翻译） ----------

def list_terminology() -> list[dict]:
    return [dict(r) for r in query("SELECT id, term, translation, source FROM terminology ORDER BY term")]


def upsert_terminology(term: str, translation: str, source: str = "manual") -> None:
    with tx() as c:
        c.execute(
            "INSERT INTO terminology(term, translation, source, created_at) VALUES(?,?,?,?) "
            "ON CONFLICT(term) DO UPDATE SET translation=excluded.translation, "
            "source=excluded.source",
            (term.strip(), translation.strip(), source, now()))


def delete_terminology(term: str) -> None:
    with tx() as c:
        c.execute("DELETE FROM terminology WHERE term=?", (term.strip(),))
