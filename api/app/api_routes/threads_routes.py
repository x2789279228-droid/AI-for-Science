"""断点续跑路由：会话线程查询 + 失败恢复执行（SSE，协议与 /api/chat 一致）+ 会话管理。"""
from __future__ import annotations

import queue as queue_mod

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import sse as sse_mod
from .. import threads_store, trace_store
from ..agents import cancel, runner

router = APIRouter(prefix="/api")


# ---------- 线程查询 ----------

@router.get("/threads")
def list_threads(conversation_id: str = "", status: str = "", limit: int = 50):
    return {"threads": threads_store.list_threads(conversation_id.strip(), status.strip(), limit)}


@router.get("/threads/{thread_id}")
def get_thread(thread_id: str):
    row = threads_store.get_thread(thread_id)
    if row is None:
        raise HTTPException(404, "not found")
    # checkpoint 视角：崩溃/失败时下一个待执行节点（断点位置）
    row["pending"] = _pending_nodes(thread_id)
    return row


def _pending_nodes(thread_id: str) -> list[str]:
    try:
        snap = runner.get_graph().get_state({"configurable": {"thread_id": thread_id}})
        return [str(n) for n in (snap.next or ())]
    except Exception:  # noqa: BLE001 —— 状态查询失败不阻塞详情返回
        return []


# ---------- 停止生成（协作式取消） ----------

@router.post("/chat/{thread_id}/stop")
def stop_chat(thread_id: str):
    """停止生成：置位取消标志，responder 流式循环逐 piece 检查后中断，
    以已生成部分收尾（guardrail=user_stopped）。幂等；线程不存在 404。"""
    if threads_store.get_thread(thread_id) is None:
        raise HTTPException(404, "线程不存在")
    return {"stopped": cancel.cancel(thread_id)}


# ---------- 恢复执行（SSE） ----------

@router.post("/chat/{thread_id}/resume")
def resume_chat(thread_id: str):
    row = threads_store.get_thread(thread_id)
    if row is None:
        raise HTTPException(404, "not found")
    if row["status"] == "done":
        raise HTTPException(409, "该轮已完成，无需恢复")
    if row["status"] == "running":
        raise HTTPException(409, "该轮仍在执行中（崩溃遗留线程由服务启动时自动恢复）")
    if row["resume_attempts"] >= threads_store.MAX_RESUME_ATTEMPTS:
        raise HTTPException(409, f"该轮已超出恢复预算（{threads_store.MAX_RESUME_ATTEMPTS} 次）")

    # 原子占位：状态检查（上面）与 worker 真正开跑（下面的 mark_resume）之间有窗口——双击 /
    # 并发两个 resume 都读到 failed、双双放行，两个线程对同一 checkpoint 线程并发 invoke：
    # 剩余节点重复执行、LLM 花两份、事件分叉到两条 SSE。条件 UPDATE 在写事务里串行化，
    # 只有一个请求能把状态翻成 running，另一个按「执行中」409。
    if not threads_store.claim_resume(thread_id):
        raise HTTPException(409, "该轮已在恢复中")

    q: queue_mod.Queue = sse_mod.new_queue()
    cancel.register(thread_id)   # 续跑同样可被停止
    started = sse_mod.spawn_chat(runner.resume_stream, args=(thread_id, q))
    if not started:
        # P9 动作2：续跑同样受 chat worker 闸约束。满闸则回滚 claim_resume 置的 running
        # （改回 failed，可再次恢复），撤销停止注册，返回 429 + Retry-After。
        cancel.pop(thread_id)
        threads_store.finish_thread(thread_id, "failed", error="chat_saturated")
        return sse_mod.saturated_response()
    # R2：SSE 样板统一至 app/sse.py（超时 final+done 兜底逐字节同基线）
    return sse_mod.sse_response(q, timeout_s=300, on_timeout="chat")


# ---------- 会话管理（ChatGLM 式会话侧栏数据源） ----------

@router.get("/conversations")
def list_conversations(limit: int = 50, doc_mode: str = ""):
    """会话列表：轮数/最后活跃/标题（自定义标题优先，首问兜底），按最后活跃倒序。
    doc_mode=paper|general 按模式过滤（legacy 空标记历史两种模式均可见）；空 = 全量。"""
    return {"conversations": threads_store.list_conversations(limit, doc_mode.strip())}


@router.get("/conversations/{conversation_id}/turns")
def conversation_turns(conversation_id: str):
    """会话内全部轮次（turn 升序）；完整 final 元数据由前端按 thread_id 调 /qa/{trace_id} 还原。"""
    return {"turns": threads_store.conversation_turns(conversation_id)}


class _RenameBody(BaseModel):
    title: str


@router.patch("/conversations/{conversation_id}")
def rename_conversation(conversation_id: str, body: _RenameBody):
    title = body.title.strip()
    if not title:
        raise HTTPException(400, "标题不能为空")
    threads_store.set_title(conversation_id, title)
    return {"ok": True, "title": title[:80]}


@router.delete("/conversations/{conversation_id}")
def delete_conversation(conversation_id: str):
    """删除会话：线程账本+标题行硬删；回放账本随删，checkpoint 逐线程 best-effort 清（孤儿无害）。

    仍在执行的轮次先取消：否则 worker 收尾时 append_trace 的 UPSERT 会给已删会话重新插回
    一条孤儿 trace 行。"""
    rows = threads_store.list_threads(conversation_id, limit=500)
    for t in rows:
        if t.get("status") == "running":
            cancel.cancel(t["thread_id"])   # 协作式：responder 逐段检查后以已生成部分收尾
    thread_ids = [r["thread_id"] for r in rows]
    n = threads_store.delete_conversation(conversation_id)
    if n == 0:
        raise HTTPException(404, "会话不存在")
    trace_store.delete_traces_by_conversation(conversation_id)
    for tid in thread_ids:
        try:
            from ..agents.checkpointer import get_saver
            get_saver().delete_thread(tid)
        except Exception:  # noqa: BLE001, S110 —— checkpoint 清理失败不阻塞删除（孤儿无害）
            pass
    return {"ok": True, "removed": n}
