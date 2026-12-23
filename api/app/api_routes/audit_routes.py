"""透明度中心 / 健康 / 回放路由（R4 自 routes.py 拆分）。"""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException

from .. import answer_cache, db, trace_store
from .. import sse as sse_mod
from ..config import settings
from ..llm import client as llm
from ..llm import prompts as prompts_mod

router = APIRouter()   # 前缀由 routes 门面统一携带（防双 /api）


@router.get("/audit/prompts")
def audit_prompts(limit: int = 50):
    # 下限必夹：SQLite 把负 LIMIT 当「不限」，?limit=-1 会倒出整张 qa_logs
    rows = db.query("SELECT * FROM qa_logs ORDER BY ts DESC LIMIT ?",
                    (max(1, min(limit, 200)),))
    versions = db.query(
        "SELECT COALESCE(NULLIF(prompt_version,''),'legacy') AS version, COUNT(*) AS n "
        "FROM qa_logs GROUP BY version ORDER BY n DESC")
    catalog = prompts_mod.catalog()
    return {"logs": [dict(r) for r in rows],
            "prompt_versions": [dict(r) for r in versions],
            "prompt_catalog": catalog,
            "prompt_variant": settings.prompt_variant,
            "llm_configured": bool(llm._endpoint()),
            # P7：只读端点一律走 available_cached（永不因探测挡请求）
            "llm_available": llm.available_cached()["available"],
            "dense_enabled": settings.dense_enabled,
            "daily_limit": settings.daily_llm_limit}


@router.get("/health")
def health():
    from ..envcheck import tempdir_ok
    ep = llm._endpoint()
    # P7（性能优化方针 12-23）第 3 条：读缓存 + 后台刷新，接口立即返回不挡请求。
    # 前端侧栏每 6s 轮询 /health；旧实现直接 llm.available()——缓存过期的瞬间每个轮询
    # 都同步等一轮探测（黑洞端点最坏 3×8s），把健康检查自己变成阻塞源。
    av = llm.available_cached()
    return {"status": "ok", "llm": {"configured": bool(ep),
                                    "available": av["available"],
                                    "available_age_s": av["age_s"],
                                    "available_stale": av["stale"],
                                    # P7#4：全局 + 分模块每日预算占用（告警配套观测面）
                                    # 修复一轮#5：probe=health_ping 真实调用计数（audit=False
                                    # 后 qa_logs 不再体现，不能用行数归零推断调用归零）
                                    "budget": {"daily": llm.daily_usage(),
                                               "bg": llm.bg_usage(),
                                               "probe": llm.probe_usage()},
                                    "provider": settings.llm_provider or "auto",
                                    "model": ep[2] if ep else ""},
            "dense": settings.dense_enabled,
            "tempdir": tempdir_ok(),
            # P6：答案级缓存观测面（enabled/entries/hits/misses/hit_rate）
            "answer_cache": answer_cache.stats(),
            # P9 动作2：chat worker 有界并发闸（limit/inflight/rejected；limit=0 表示关闭）
            "chat_gate": sse_mod.chat_gate_status(),
            "papers": db.query("SELECT COUNT(*) c FROM papers")[0]["c"]}


@router.get("/health-report")
def health_report():
    """结果健康评分卡（只读聚合 + 当日快照 upsert；口径与阈值见 docs/api.md）。

    聚合实现在 services/health.py（R4 前为 api_routes/health_report.py，保留
    re-export）；resolve_paper_data 以参数注入且在调用时解析 routes 全局名，
    测试 patch routes._resolve_paper_data 依旧生效。
    """
    from ..services.health import build_health_report
    from .routes import _resolve_paper_data  # 运行时解析：patch 点在 routes 全局名
    return build_health_report(_resolve_paper_data)


@router.get("/qa/recent")
def qa_recent(limit: int = 3):
    """最近问答轻列表（首页工作台左卡数据源，前端改造方案 v1.0 §3.3 唯一后端新增点，只读）。

    从 trace_events 取最近 N 条，逐条从 events 里的 final 事件聚合 ClaimTrace
    四态计数（supported/needs_check/unsupported/absent）。必须声明在
    /qa/{trace_id} 之前，否则 "recent" 会被当作 trace_id 吞并。
    """
    lim = max(1, min(limit, 10))
    rows = db.query(
        "SELECT thread_id, question, status, updated_at, events_json "
        "FROM trace_events ORDER BY updated_at DESC LIMIT ?", (lim,))
    # P10 追加式账本：base(events_json) + 未合并行 = 完整事件流
    extras = trace_store.load_extra_events([r["thread_id"] for r in rows])
    items = []
    for r in rows:
        try:
            events = json.loads(r["events_json"] or "[]")
        except ValueError:
            events = []
        events.extend(extras.get(r["thread_id"], []))
        # 事件形状 = {"kind": ..., "data": ...}（trace_store 落盘口径）；final 在最后
        final = next((e.get("data") or {} for e in reversed(events)
                      if isinstance(e, dict) and e.get("kind") == "final"), {})
        counts = {"supported": 0, "needs_check": 0, "unsupported": 0, "absent": 0}
        for c in final.get("claims") or []:
            k = c.get("status")
            if k in counts:
                counts[k] += 1
        items.append({"thread_id": r["thread_id"], "question": r["question"],
                      "status": r["status"], "ts": r["updated_at"],
                      "elapsed": final.get("elapsed"), "claims": counts})
    return {"items": items}


@router.get("/qa/{trace_id}")
def get_qa_trace(trace_id: str):
    """回放一次问答的完整事件流（trace_id = thread_id，含断点续跑并入的事件）。"""
    trace = trace_store.get_trace(trace_id)
    if trace is None:
        raise HTTPException(404, "trace 不存在")
    return trace
