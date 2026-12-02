"""SSE 桥：在工作线程里 invoke 状态图，节点卡片/流式增量经线程安全队列交给路由层。

事件序列（协议向后兼容，trace 为新增）：
  trace*(节点卡，live) → delta*(仅生成式) → retrieval → final(含 trace 全量) → done
  协议 v1.1 增量：plan / tool_call / tool_result / evidence / verifier（Trace 时间线）。
事件流经 _TeeQueue 记账落盘 trace_events——thread_id 即 trace_id，GET /api/qa/{trace_id} 回放。

断点续跑（SqliteSaver）：每次执行携带 thread_id（"{conversation_id}#{turn}"），checkpoint
落盘 checkpoints.db；图级异常时线程标记 failed，resume_stream() 以 invoke(None) 从最近
checkpoint 续跑——已完成节点不重跑，累加键（trace/raw_hits 等）从 checkpoint 恢复不重复。
"""
from __future__ import annotations

import json
import queue as queue_mod
import re
import threading
import time
import uuid

from .. import db, threads_store, trace_store
from ..config import settings
from ..memory.extract import extract_turn
from ..rag.answering import hit_summary
from . import cancel as cancel_mod
from .checkpointer import get_graph
from .nodes import graph_path


class _TeeQueue:
    """事件记账代理：put 先落本地列表（落盘 trace_events 用）再转发真实队列。

    节点侧只调用 q.put（鸭子类型），经 executor wrapper 的 configurable 白名单透传后
    行为与原 Queue 一致；capture 的 (kind, data) 序列即该线程的完整回放数据。
    """

    def __init__(self, sink: queue_mod.Queue) -> None:
        self._sink = sink
        self.captured: list[tuple] = []

    def put(self, item) -> None:
        # reasoning_delta 记账合并：连续思维链增量帧并入上一条（真实队列仍逐帧转发，
        # 流式不受影响）——防几百帧 delta 把 trace_events 回放数据撑爆
        if (item[0] == "reasoning_delta" and self.captured
                and self.captured[-1][0] == "reasoning_delta"):
            prev = self.captured[-1]
            self.captured[-1] = ("reasoning_delta",
                                 {"text": prev[1].get("text", "") + item[1].get("text", "")})
        else:
            self.captured.append(item)
        self._sink.put(item)

    def record_only(self, item) -> None:
        """只记账不转发（P1-1：done 先记账、trace 落盘后再由调用方转发，消回放竞态）。"""
        self.captured.append(item)


def _save_trace(tee: _TeeQueue, thread_id: str, conversation_id: str | None,
                turn: int | None, question: str, status: str) -> None:
    try:
        trace_store.append_trace(thread_id, conversation_id or "", turn or 0,
                                 question, status, tee.captured)
    except Exception:  # noqa: BLE001, S110 —— trace 落盘失败不阻塞主链路
        pass


def _resume_doc_mode(paper_ids_json: str) -> None:
    """续跑场景推导 doc_mode：选文中任一为普通文档即按 general 恢复上下文
    （chat 入口已保证不混选，此处只需还原方向）。失败静默回退 paper。"""
    from .tools import set_doc_mode
    try:
        ids = json.loads(paper_ids_json or "[]")
        if ids:
            qm = ",".join("?" * len(ids))
            rows = db.query(f"SELECT doc_type FROM papers WHERE id IN ({qm})", tuple(ids))
            if any((r["doc_type"] or "paper") == "general" for r in rows):
                set_doc_mode("general")
                return
    except Exception:  # noqa: BLE001, S110 —— 推导失败不阻塞续跑
        pass
    set_doc_mode("paper")


def _e_papers_of_final(final: dict) -> list[dict]:
    """时序生态（第 5 步）：e_papers = 本轮**被引用** E#（claims[].support[].eid）
    对应的论文 id 与年份——跨会话简报时效行的事实来源；未被引用的证据不入清单。
    （评审 C5：抽成纯函数，行为可测。）"""
    anchors = final.get("anchors") or {}
    e_papers: list[dict] = []
    _seen_pids: set[str] = set()
    for c in final.get("claims") or []:
        for s in (c.get("support") or []):
            a = anchors.get(str(s.get("eid", ""))) or {}
            pid = a.get("paper_id") or ""
            if not pid or pid in _seen_pids:
                continue
            _seen_pids.add(pid)
            e_papers.append({"paper_id": pid, "year": a.get("year")})
    return e_papers


def _spawn_memory_extraction(final: dict, question: str, thread_id: str,
                             conversation_id: str | None, turn: int | None,
                             use_memory: bool = True) -> None:
    """模块七 R2：done 之后起 daemon 线程跑轮末记忆抽取（清单 §2.8）。
    挂在收尾时序 finish_thread → _push_success → _save_trace → done 之后，
    问答主链路延迟零增加；抽取失败仅落 qa_logs 审计，绝不影响闭环。
    use_memory=False（无记忆口径）→ 整条记忆链关闭：不注入也不写入（r9 A/B 公平性）。"""
    if not use_memory:
        return
    anchors = final.get("anchors") or {}
    e_refs = sorted({str(k) for k in anchors},
                    key=lambda s: int(re.sub(r"\D", "", s) or 0))
    e_papers = _e_papers_of_final(final)

    def _run() -> None:
        try:
            out = extract_turn(question, final.get("answer", ""),
                               conversation_id=conversation_id or "",
                               turn=turn or 0, thread_id=thread_id, e_refs=e_refs,
                               e_papers=e_papers)
            if out.get("error"):
                db.log_qa(module="memory", question=question[:200],
                          guardrail=f"memory_extract_error:{out['error'][:120]}")
        except Exception as e:  # noqa: BLE001 —— 钩子级兜底：抽取器自身的异常也在这里拦住
            try:
                db.log_qa(module="memory", question=question[:200],
                          guardrail=f"memory_extract_error:{type(e).__name__}")
            except Exception:  # noqa: BLE001, S110
                pass

    threading.Thread(target=_run, daemon=True, name="memory-extract").start()


def run_stream(question: str, paper_ids: list[str], q: queue_mod.Queue, *,
               thread_id: str | None = None, conversation_id: str | None = None,
               turn: int | None = None, forced_agent: str = "auto",
               doc_mode: str = "paper", thinking: bool = True,
               use_memory: bool = True) -> None:
    """阻塞执行完整状态图，事件逐条入队；最后一条必为 done。

    thread_id/conversation_id/turn 缺省时自动生成（conversation_id → next_turn 推导），
    向后兼容旧的三位置参数调用。forced_agent 为 UI 强制指定的 Agent（auto/reader/…）。
    doc_mode=paper|general：普通文档模式（graph/writer 改道、意图/提示词/工具白名单收敛）。
    thinking：深度思考开关（responder 流式 reasoning_content → reasoning_delta 事件），
    进 checkpoint，续跑自动保留。事件流经 _TeeQueue 记账并落盘 trace_events（回放数据源）。
    """
    if thread_id is None:
        conversation_id = conversation_id or uuid.uuid4().hex
        turn = turn if turn is not None else threads_store.next_turn(conversation_id)
        thread_id = threads_store.make_thread_id(conversation_id, turn)
    threads_store.start_thread(thread_id, conversation_id or "", turn or 0,
                               question, paper_ids, doc_mode=doc_mode)

    from .tools import set_doc_mode  # 双模式工具硬兜底（本线程 ContextVar）
    set_doc_mode(doc_mode)
    # 每模式 SLO 数据源：本线程内所有 log_qa 落库带上 doc_mode（qa_logs.doc_mode）
    db.qa_doc_mode.set(doc_mode)
    # 深挖工程 0.1：调用归属标记（qa_logs.run_tag）——评测按 conversation_id 归集
    # 每题的 LLM 调用次数与 token；生产会话也带上（并行 compare 各题各自归属）。
    db.qa_run_tag.set(conversation_id or "")
    # 模块七：记忆轮次上下文（memory_save 工具读取以落会话/轮次溯源）
    from ..memory.extract import turn_ctx
    turn_ctx.set((conversation_id or "", turn or 0, thread_id))

    tee = _TeeQueue(q)
    graph = get_graph()
    config = {"recursion_limit": 40, "configurable": {"thread_id": thread_id, "queue": tee}}
    t0 = time.time()
    try:
        final = graph.invoke(
            {"question": question, "paper_ids": paper_ids, "retries": 0,
             "forced_agent": forced_agent, "doc_mode": doc_mode, "thinking": thinking,
             "use_memory": use_memory},
            config)
    except Exception as e:  # noqa: BLE001 —— 图级故障也必须以 done 收尾；断点已落盘可恢复
        threads_store.finish_thread(thread_id, "failed", error=f"{type(e).__name__}: {e}")
        tee.put(("final", {"answer": f"[执行失败：{type(e).__name__}: {e}]",
                           "claims": [], "mode": "none",
                           "guardrails": [f"graph_error:{type(e).__name__}"], "trace": [],
                           "thread_id": thread_id, "conversation_id": conversation_id,
                           "resumable": True}))
        tee.record_only(("done", {}))
        _save_trace(tee, thread_id, conversation_id, turn, question, "failed")
        tee.put(("done", {}))
        cancel_mod.pop(thread_id)
        return

    cancel_mod.pop(thread_id)
    threads_store.finish_thread(thread_id, "done", answer=final.get("answer", ""))
    _push_success(tee, final, question, t0, thread_id, conversation_id, defer_done=True)
    _save_trace(tee, thread_id, conversation_id, turn, question, "done")
    tee.put(("done", {"temperature": settings.llm_temperature}))
    _spawn_memory_extraction(final, question, thread_id, conversation_id, turn,
                             use_memory=use_memory)


def resume_stream(thread_id: str, q: queue_mod.Queue) -> None:
    """从最近 checkpoint 续跑指定线程（graph.invoke(None)），事件协议与 run_stream 一致。"""
    row = threads_store.get_thread(thread_id)

    def early_exit(final_evt: dict, status: str) -> None:
        """早退收尾（P1-3）：final 转发 → done 记账 → trace 落盘 → done 转发，与主路径同序。"""
        tee0 = _TeeQueue(q)
        tee0.put(("final", final_evt))
        tee0.record_only(("done", {}))
        _save_trace(tee0, thread_id, (row or {}).get("conversation_id") or "",
                    (row or {}).get("turn") or 0,
                    (row or {}).get("question") or "", status)
        q.put(("done", {}))

    if row is None:
        early_exit({"answer": "[恢复失败：线程不存在]", "claims": [], "mode": "none",
                    "guardrails": ["resume_not_found"], "trace": [],
                    "thread_id": thread_id, "resumable": False,
                    "conversation_id": ""}, "failed")
        return
    if row["status"] == "done":
        early_exit({"answer": row.get("answer") or "[该轮已完成，无需恢复]",
                    "claims": [], "mode": "none",
                    "guardrails": ["resume_already_done"], "trace": [],
                    "thread_id": thread_id, "resumable": False,
                    "conversation_id": row["conversation_id"]}, "done")
        return
    if not threads_store.mark_resume(thread_id):
        early_exit({"answer": f"[恢复失败：超出恢复预算 {threads_store.MAX_RESUME_ATTEMPTS} 次]",
                    "claims": [], "mode": "none",
                    "guardrails": ["resume_exhausted"], "trace": [],
                    "thread_id": thread_id, "resumable": False,
                    "conversation_id": row["conversation_id"]}, "failed")
        return

    tee = _TeeQueue(q)
    graph = get_graph()
    config = {"recursion_limit": 40, "configurable": {"thread_id": thread_id, "queue": tee}}
    t0 = time.time()
    try:
        # 断点续跑恢复双模式上下文：从线程记录的选文推导 doc_mode（checkpoint state 不回传）
        _resume_doc_mode(row.get("paper_ids_json") or "[]")
        final = graph.invoke(None, config)  # None → 从最近 checkpoint 的断点继续
    except Exception as e:  # noqa: BLE001
        threads_store.finish_thread(thread_id, "failed", error=f"{type(e).__name__}: {e}")
        attempts = threads_store.get_thread(thread_id)["resume_attempts"]
        tee.put(("final", {"answer": f"[执行失败：{type(e).__name__}: {e}]",
                           "claims": [], "mode": "none",
                           "guardrails": [f"graph_error:{type(e).__name__}"], "trace": [],
                           "thread_id": thread_id,
                           "conversation_id": row["conversation_id"],
                           "resumable": attempts < threads_store.MAX_RESUME_ATTEMPTS}))
        tee.record_only(("done", {}))
        _save_trace(tee, thread_id, row["conversation_id"], row["turn"],
                    row["question"], "failed")
        tee.put(("done", {}))
        cancel_mod.pop(thread_id)
        return

    cancel_mod.pop(thread_id)
    threads_store.finish_thread(thread_id, "done", answer=final.get("answer", ""))
    _push_success(tee, final, row["question"], t0, thread_id, row["conversation_id"],
                  defer_done=True)
    _save_trace(tee, thread_id, row["conversation_id"], row["turn"],
                row["question"], "done")
    tee.put(("done", {"temperature": settings.llm_temperature}))


def _push_success(q, final: dict, question: str, t0: float,
                  thread_id: str, conversation_id: str | None,
                  defer_done: bool = False) -> None:
    """成功收尾事件：retrieval → log_qa → final → done（run/resume 共用）。

    q 实参为 _TeeQueue：收尾事件经它转发真实队列的同时同步入账，保证回放完整。
    defer_done=True 时 done 只记账不转发——调用方须在 _save_trace 之后转发 done，
    保证「收到 done → 立即回放」必得完整 trace（P1-1 回放竞态）。
    """
    branch_stats = final.get("branch_stats", [])
    q.put(("retrieval", {
        "channels": sorted({c for b in branch_stats for c in b.get("channels", [])}),
        "bm25_count": sum(b.get("bm25", 0) for b in branch_stats),
        "dense_count": sum(b.get("dense", 0) for b in branch_stats),
        "hits": hit_summary(final.get("evidence", [])),
    }))

    trace = final.get("trace", [])
    guardrails = sorted(set(final.get("guardrails", [])))
    db.log_qa(module="qa", question=question,
              answer=final.get("answer", "")[:8000],
              latency_ms=int((time.time() - t0) * 1000),
              guardrail=(f"graph:{graph_path(trace)};" + ";".join(guardrails))[:400])
    q.put(("final", {"answer": final.get("answer", ""),
                     "claims": final.get("claims", []),
                     "mode": final.get("mode", "none"),
                     "guardrails": guardrails,
                     "trace": trace,
                     "elapsed": round(time.time() - t0, 1),
                     "agent": final.get("agent", "reader"),
                     "handoffs": final.get("handoffs", []),
                     "anchors": final.get("anchors", {}),   # 恒在：溯源链路字段稳定（空=抽取式无锚点）
                     **({"partial_missing": final["partial_missing"]}
                        if final.get("partial_missing") else {}),   # v2.3.0 部分回答缺失面
                     **({"compare_table": final["compare_table"]}
                        if final.get("compare_table") else {}),
                     **({"graph_data": final["graph_data"]}
                        if final.get("graph_data") else {}),
                     **({"outline": final["outline"]}
                        if final.get("outline") else {}),
                     **({"chart_spec": final["chart_spec"]}
                        if final.get("chart_spec") else {}),
                     **({"memory_anchors": final["memory_anchors"]}
                        if final.get("memory_anchors") else {}),   # 模块七：M# → 会话回放
                     **({"time_window": final["time_window"]}
                        if final.get("time_window") else {}),      # 时序生态：窗内/窗外/未知清单
                     **({"time_check": final["time_check"]}
                        if final.get("time_check") else {}),       # 时序生态：引用后验（E# 级）
                     "thread_id": thread_id, "conversation_id": conversation_id}))
    done_evt = ("done", {"temperature": settings.llm_temperature})
    if defer_done:
        q.record_only(done_evt)
    else:
        q.put(done_evt)
