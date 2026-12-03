"""溯源问答路由（R4 自 routes.py 拆分）：SSE 出口留在路由层，前置规则在 services/chat。"""
from __future__ import annotations

from fastapi import APIRouter

from .. import sse as sse_mod
from ..agents import runner
from ..services.chat import ChatBody, prepare_chat

router = APIRouter()   # 前缀由 routes 门面统一携带（防双 /api）


@router.post("/chat")
def chat(body: ChatBody):
    q, thread_id, conv, question, paper_ids, turn = prepare_chat(body)
    sse_mod.spawn(runner.run_stream,
                  args=(question, paper_ids, q),
                  kwargs={"thread_id": thread_id, "conversation_id": conv, "turn": turn,
                          "forced_agent": body.agent, "doc_mode": body.doc_mode,
                          "thinking": body.thinking, "use_memory": body.use_memory})
    # R2：SSE 样板统一至 app/sse.py（超时 final+done 兜底逐字节同基线）
    return sse_mod.sse_response(q, timeout_s=300, on_timeout="chat")
