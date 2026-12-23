"""记录操作（R9 自 db.py 逐字迁出）：jobs / dedup_alerts / version_diffs /
qa_logs 审计 / terminology CRUD。"""
from __future__ import annotations

import json
from typing import Any

from ..config import DATA_DIR, ROOT
from ..textutil import scrub_paths
from ._runtime import new_id, now, query, tx
from .migrations import qa_doc_mode, qa_run_tag

# ---------- jobs ----------

# update_job 允许的列白名单（审查批 #10：列名此前直接由 kwarg 插值进 SQL——
# 拼写错误会以 OperationalError 在写事务深处爆炸，恶意/越权字段则会静默进 SQL）
_JOB_COLUMNS = frozenset({"status", "progress", "message", "payload", "paper_id"})


def create_job(kind: str, paper_id: str = "", payload: dict | None = None) -> str:
    job_id = new_id("job_")
    with tx() as c:
        c.execute(
            "INSERT INTO jobs(id,paper_id,kind,status,payload,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
            (job_id, paper_id, kind, "queued", json.dumps(payload or {}, ensure_ascii=False), now(), now()),
        )
    return job_id


def update_job(job_id: str, **fields: Any) -> None:
    unknown = set(fields) - _JOB_COLUMNS
    if unknown:
        raise ValueError(
            f"update_job 非法列：{sorted(unknown)}（允许：{sorted(_JOB_COLUMNS)}）")
    fields["updated_at"] = now()
    if "message" in fields:
        # 解析异常文本常带 MinerU 输出目录 / 文件绝对路径，而 message 会经 /api/jobs 与
        # 文献列表原样返回——落库前脱敏，完整信息仍在日志里
        fields["message"] = scrub_paths(str(fields["message"] or ""),
                                        {str(DATA_DIR): "<data>", str(ROOT): "<root>"})
    cols = ",".join(f"{k}=?" for k in fields)
    with tx() as c:
        c.execute(f"UPDATE jobs SET {cols} WHERE id=?", (*fields.values(), job_id))


def get_job(job_id: str) -> dict | None:
    row = query("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not row:
        return None
    d = dict(row[0])
    try:
        d["payload"] = json.loads(d["payload"] or "{}")
    except ValueError:   # 半截 / 旧格式 payload：任务状态照常可读，负载按空处理
        d["payload"] = {}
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
            (now(), module, model, question[:2000], prompt[:4000], answer[:8000],
             prompt_tokens, completion_tokens, latency_ms, guardrail, prompt_version,
             qa_doc_mode.get(""), qa_run_tag.get("")),
        )


# ---------- 数据保鲜（审查批 #18：保守的保留/孤儿清理，worker tick / 启动可调） ----------

def prune_qa_logs(days: int = 90) -> int:
    """删除超龄 qa_logs 审计行，返回删除条数。days<=0 = 永久保留（直接返回 0）。
    调用方（worker/启动钩子）建议读 env QA_LOG_RETENTION_DAYS（未设=0=不清理，
    默认行为与既往完全一致；显式设为正整数才启用）。"""
    if days <= 0:
        return 0
    cutoff = now() - int(days) * 86400.0
    with tx() as c:
        cur = c.execute("DELETE FROM qa_logs WHERE ts < ?", (cutoff,))
        return cur.rowcount


def prune_orphan_feedback() -> int:
    """清理 recommend_feedback 孤儿行（rec_id 已不在 recommendations——推荐流水
    过期清理后遗留的赞/踩），返回删除条数。幂等；无孤儿时零写入。

    NOT EXISTS 而非 NOT IN：SQLite 的 TEXT PRIMARY KEY 不隐含 NOT NULL，列表里只要
    混进一个 NULL，`x NOT IN (...)` 整体就为假——清理会静默地一行都删不掉。"""
    with tx() as c:
        cur = c.execute("DELETE FROM recommend_feedback WHERE NOT EXISTS "
                        "(SELECT 1 FROM recommendations r WHERE r.id = recommend_feedback.rec_id)")
        return cur.rowcount


def prune_traces(days: int) -> int:
    """删除超龄的 Trace 回放账本（trace_events），返回删除条数。
    days<=0 = 永久保留（直接返回 0）。与 prune_qa_logs 同口径（TRACE_RETENTION_DAYS，
    默认 0 = 不清理）。单轮问答的空闲上限是 5 分钟，最后更新早于保留窗的账本不可能还在
    执行中——不额外看 status。trace_events 表由 trace_store 首次使用时建，可能还不存在。"""
    if days <= 0:
        return 0
    cutoff = now() - int(days) * 86400.0
    with tx() as c:
        has = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='trace_events'"
                        ).fetchone()
        if not has:
            return 0
        cur = c.execute("DELETE FROM trace_events WHERE updated_at < ?", (cutoff,))
        # P10 追加式行表：随主表删除后清孤儿行（表可能尚未建——trace_store 首用才建）
        has_rows = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                             "AND name='trace_event_rows'").fetchone()
        if has_rows:
            c.execute("DELETE FROM trace_event_rows WHERE thread_id NOT IN "
                      "(SELECT thread_id FROM trace_events)")
        return cur.rowcount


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
