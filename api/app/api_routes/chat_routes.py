"""溯源问答路由（R4 自 routes.py 拆分）：SSE 出口留在路由层，前置规则在 services/chat。"""
from __future__ import annotations

from fastapi import APIRouter

from .. import sse as sse_mod
from ..agents import cancel as cancel_mod
from ..agents import runner
from ..services.chat import ChatBody, prepare_chat

router = APIRouter()   # 前缀由 routes 门面统一携带（防双 /api）


@router.post("/chat")
def chat(body: ChatBody):
    q, thread_id, conv, question, paper_ids, turn, cache_key, hit = prepare_chat(body)
    if hit is not None:
        # P6 缓存命中：prepare_chat 已把 meta/cache_hit/final/done 塞进队列，直接出流
        return sse_mod.sse_response(q, timeout_s=300, on_timeout="chat")
    started = sse_mod.spawn_chat(
        runner.run_stream,
        args=(question, paper_ids, q),
        kwargs={"thread_id": thread_id, "conversation_id": conv, "turn": turn,
                "forced_agent": body.agent, "doc_mode": body.doc_mode,
                "thinking": body.thinking,
                # P2：四态档位（auto/off/low/deep）；旧前端不传时由 bool 迁移推导
                "thinking_effort": body.resolved_thinking_effort(),
                "use_memory": body.use_memory,
                "eval_run": body.eval_run,
                "cache_key": cache_key})
    if not started:
        # 满闸回退：撤销本请求的线程登记与停止注册（不留下永远不跑的 running 线程）
        cancel_mod.pop(thread_id)
        try:
            from .. import threads_store
            threads_store.finish_thread(thread_id, "failed", error="chat_saturated")
        except Exception:  # noqa: BLE001, S110 —— 回退记账尽力而为
            pass
        return sse_mod.saturated_response()
    # R2：SSE 样板统一至 app/sse.py（超时 final+done 兜底逐字节同基线）
    return sse_mod.sse_response(q, timeout_s=300, on_timeout="chat")
