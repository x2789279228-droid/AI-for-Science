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

from .. import db, threads_store
from ..config import settings
from ..memory.extract import extract_turn
from ..rag.answering import hit_summary
from . import cancel as cancel_mod
from .checkpointer import get_graph, get_saver
from .nodes import graph_path
from .trace_ledger import _save_trace, _TeeQueue


def _resume_doc_mode(paper_ids_json: str) -> str:
    """续跑场景推导 doc_mode：选文中任一为普通文档即按 general 恢复上下文
    （chat 入口已保证不混选，此处只需还原方向）。失败静默回退 paper。返回推导出的模式。"""
    from .tools import set_doc_mode
    try:
        ids = json.loads(paper_ids_json or "[]")
        if ids:
            qm = ",".join("?" * len(ids))
            rows = db.query(f"SELECT doc_type FROM papers WHERE id IN ({qm})", tuple(ids))
            if any((r["doc_type"] or "paper") == "general" for r in rows):
                set_doc_mode("general")
                return "general"
    except Exception:  # noqa: BLE001, S110 —— 推导失败不阻塞续跑
        pass
    set_doc_mode("paper")
    return "paper"


def _bind_run_context(doc_mode: str, conversation_id: str | None, turn: int | None,
                      thread_id: str, question: str) -> None:
    """绑定本线程的运行上下文（一组 ContextVar）：工具的双模式、调用日志的模式与归属、
    记忆的轮次上下文。首轮执行与断点续跑共用——续跑在新的 worker 线程里跑，此前只恢复了
    工具的双模式一项，续跑期间的调用日志没有 doc_mode / run_tag：普通模式的续跑被记进
    专业模式的统计，评测按会话归集调用时这一段也丢了归属。"""
    from .tools import set_doc_mode  # 双模式工具硬兜底（本线程 ContextVar）
    set_doc_mode(doc_mode)
    # 每模式 SLO 数据源：本线程内所有 log_qa 落库带上 doc_mode（qa_logs.doc_mode）
    db.qa_doc_mode.set(doc_mode)
    # 深挖工程 0.1：调用归属标记（qa_logs.run_tag）——评测按 conversation_id 归集
    # 每题的 LLM 调用次数与 token；生产会话也带上（并行 compare 各题各自归属）。
    db.qa_run_tag.set(conversation_id or "")
    # 模块七：记忆轮次上下文（memory_save 工具读取以落会话/轮次溯源；用户原话供其复核
    # 「本人陈述」是否落在用户的话里）
    from ..memory.extract import question_ctx, turn_ctx
    turn_ctx.set((conversation_id or "", turn or 0, thread_id))
    question_ctx.set(question or "")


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
    # e_refs = 本轮**被引用**的 E#（与 _e_papers_of_final 同口径：看过 ≠ 引用了）。
    # 此前取整个 Evidence Pack 的锚点键——记忆问答 / 抽取式轮次没引用任何证据也挂着
    # E1–E8，M#↔E#「同源双链」名不副实。它同时是文献摘录的开关（无引用 → 不抽回答）。
    e_refs = sorted({str(s.get("eid", "")) for c in final.get("claims") or []
                     for s in (c.get("support") or []) if s.get("eid")},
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


def _abort_before_invoke(tee: _TeeQueue, thread_id: str, conversation_id: str | None,
                         turn: int | None, question: str, exc: BaseException,
                         resumable: bool = True) -> None:
    """执行前的准备段故障（线程登记 / checkpoint 图构建失败）：与图级异常同构收尾。

    final + done 恒达——此前准备段在 try 之外，worker 带异常静默退出，既无 error/final/done
    帧（客户端空等到 SSE 超时兜底），取消注册表里的条目也永不清理。记账类调用逐个兜底：
    库本身不可用时优先把 done 送出去。"""
    err = f"{type(exc).__name__}: {exc}"

    def _best(fn) -> None:
        try:
            fn()
        except Exception:  # noqa: BLE001, S110 —— 记账失败不阻断 done
            pass

    _best(lambda: threads_store.finish_thread(thread_id, "failed", error=err))
    _best(lambda: cancel_mod.pop(thread_id))
    tee.put(("final", {"answer": f"[执行失败：{err}]",
                       "claims": [], "mode": "none",
                       "guardrails": [f"graph_error:{type(exc).__name__}"], "trace": [],
                       "thread_id": thread_id, "conversation_id": conversation_id,
                       "resumable": resumable}))
    tee.record_only(("done", {}))
    _best(lambda: _save_trace(tee, thread_id, conversation_id, turn, question, "failed"))
    tee.put(("done", {}))


def _flush_checkpoints(timeout: float = 5.0) -> None:
    """P9（归因第一动作）：checkpoint 异步写——图收尾（成功/异常/续跑退出）后把 pending
    全部落库，再走记账。读路径 get_tuple 自带 flush；这里保「本轮结束后断点必在盘上」。
    flush 自身异常一律吞掉——checkpoint 落后一步只是续跑多重放一步，不致命。"""
    try:
        flush = getattr(get_saver(), "flush", None)
        if callable(flush):
            flush(timeout=timeout)
    except Exception:  # noqa: BLE001, S110
        pass


def run_stream(question: str, paper_ids: list[str], q: queue_mod.Queue, *,
               thread_id: str | None = None, conversation_id: str | None = None,
               turn: int | None = None, forced_agent: str = "auto",
               doc_mode: str = "paper", thinking: bool = True,
               thinking_effort: str = "", cache_key: str = "",
               use_memory: bool = True, eval_run: bool = False) -> None:
    """阻塞执行完整状态图，事件逐条入队；最后一条必为 done。

    thread_id/conversation_id/turn 缺省时自动生成（conversation_id → next_turn 推导），
    向后兼容旧的三位置参数调用。forced_agent 为 UI 强制指定的 Agent（auto/reader/…）。
    doc_mode=paper|general：普通文档模式（graph/writer 改道、意图/提示词/工具白名单收敛）。
    thinking：深度思考开关（responder 流式 reasoning_content → reasoning_delta 事件），
    进 checkpoint，续跑自动保留。P2：thinking_effort ∈ auto/off/low/deep 为主档位，
    空串（旧调用方）由 thinking bool 迁移推导（true→deep / false→off）。
    事件流经 _TeeQueue 记账并落盘 trace_events（回放数据源）。
    """
    if thread_id is None:
        conversation_id = conversation_id or uuid.uuid4().hex

    tee = _TeeQueue(q)
    try:
        if thread_id is None:
            turn = turn if turn is not None else threads_store.next_turn(conversation_id)
            thread_id = threads_store.make_thread_id(conversation_id, turn)
        threads_store.start_thread(thread_id, conversation_id or "", turn or 0,
                                   question, paper_ids, doc_mode=doc_mode)
        _bind_run_context(doc_mode, conversation_id, turn, thread_id, question)
        graph = get_graph()
    except Exception as e:  # noqa: BLE001 —— 准备段故障也必须以 final + done 收尾
        _abort_before_invoke(tee, thread_id, conversation_id, turn, question, e)
        return

    config = {"recursion_limit": 40, "configurable": {"thread_id": thread_id, "queue": tee}}
    t0 = time.time()
    try:
        final = graph.invoke(
            {"question": question, "paper_ids": paper_ids, "retries": 0,
             "forced_agent": forced_agent, "doc_mode": doc_mode, "thinking": thinking,
             # P2：四态档位入 checkpoint（旧调用方未传 → 按 thinking bool 迁移推导）
             "thinking_effort": thinking_effort or ("deep" if thinking else "off"),
             "use_memory": use_memory, "eval_run": eval_run},
            config)
    except Exception as e:  # noqa: BLE001 —— 图级故障也必须以 done 收尾；断点已落盘可恢复
        _flush_checkpoints()   # P9：先落尽 pending checkpoint，resume 才拿得到断点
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

    # 收尾序列异常安全（评审修复）：此前 finish_thread/_push_success/_save_trace 任一
    # DB 故障会杀死 worker、done 永不入队 → 客户端空等到 300s SSE 超时（答案其实已
    # 完整生成）。现保证 done 恒收尾：记账失败 → 与图级异常路径同构，补一条带
    # bookkeeping_error 的 final 再转 done。无异常时事件序列与旧实现逐字节一致。
    marked_done = False
    try:
        _flush_checkpoints()   # P9：本轮 checkpoint 全部落库再记账/收尾
        cancel_mod.pop(thread_id)
        threads_store.finish_thread(thread_id, "done", answer=final.get("answer", ""))
        marked_done = True
        # P6（性能优化方针 12-23）：拿到 final、落盘之前写答案缓存（键由 prepare_chat
        # 计算并透传；store 内部过滤不可缓存轮次：mode=none/空答案/执行失败/用户停止）
        if cache_key:
            from ..answer_cache import store as _ac_store
            from ..llm import client as _llm_client
            _ep = _llm_client._endpoint()
            _ac_store(cache_key, final, question=question, paper_ids=paper_ids,
                      doc_mode=doc_mode,
                      thinking_effort=thinking_effort or ("deep" if thinking else "off"),
                      model=(_ep[2] if _ep else ""), use_memory=use_memory)
        _push_success(tee, final, question, t0, thread_id, conversation_id, defer_done=True)
        _save_trace(tee, thread_id, conversation_id, turn, question, "done")
        tee.put(("done", {"temperature": settings.llm_temperature}))
    except Exception as e:  # noqa: BLE001 —— 记账失败不得吞掉 done
        if not marked_done:
            try:
                threads_store.finish_thread(thread_id, "failed",
                                            error=f"{type(e).__name__}: {e}")
            except Exception:  # noqa: BLE001, S110 —— 库彻底不可用时优先保 done
                pass
        tee.put(("final", {"answer": final.get("answer", ""),
                           "claims": final.get("claims", []),
                           "mode": final.get("mode", "none"),
                           "guardrails": sorted(set(final.get("guardrails", [])))
                                        + [f"bookkeeping_error:{type(e).__name__}"],
                           "trace": final.get("trace", []),
                           "thread_id": thread_id, "conversation_id": conversation_id,
                           "resumable": False}))
        tee.record_only(("done", {}))
        _save_trace(tee, thread_id, conversation_id, turn, question, "failed")
        tee.put(("done", {}))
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
    try:
        graph = get_graph()
    except Exception as e:  # noqa: BLE001 —— checkpoint 图构建失败：同样以 final + done 收尾
        try:
            resumable = (threads_store.get_thread(thread_id) or {}).get(
                "resume_attempts", 0) < threads_store.MAX_RESUME_ATTEMPTS
        except Exception:  # noqa: BLE001 —— 账本读失败按可恢复处理
            resumable = True
        _abort_before_invoke(tee, thread_id, row["conversation_id"], row.get("turn") or 0,
                             row["question"], e, resumable=resumable)
        return

    config = {"recursion_limit": 40, "configurable": {"thread_id": thread_id, "queue": tee}}
    t0 = time.time()
    try:
        # 断点续跑恢复运行上下文：从线程记录的选文推导 doc_mode（checkpoint state 不回传），
        # 再与首轮同一口径绑定日志 / 记忆上下文
        doc_mode = _resume_doc_mode(row.get("paper_ids_json") or "[]")
        _bind_run_context(doc_mode, row["conversation_id"], row.get("turn"), thread_id,
                          row["question"])
        final = graph.invoke(None, config)  # None → 从最近 checkpoint 的断点继续
    except Exception as e:  # noqa: BLE001
        _flush_checkpoints()   # P9：续跑再失败也要把新 checkpoint 落尽（下一轮 resume 可用）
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

    # 收尾序列异常安全（与 run_stream 同口径）：记账故障也必须以 done 收尾
    marked_done = False
    try:
        _flush_checkpoints()   # P9：本轮 checkpoint 全部落库再记账/收尾
        cancel_mod.pop(thread_id)
        threads_store.finish_thread(thread_id, "done", answer=final.get("answer", ""))
        marked_done = True
        _push_success(tee, final, row["question"], t0, thread_id, row["conversation_id"],
                      defer_done=True)
        _save_trace(tee, thread_id, row["conversation_id"], row["turn"],
                    row["question"], "done")
        tee.put(("done", {"temperature": settings.llm_temperature}))
    except Exception as e:  # noqa: BLE001 —— 记账失败不得吞掉 done
        if not marked_done:
            try:
                threads_store.finish_thread(thread_id, "failed",
                                            error=f"{type(e).__name__}: {e}")
            except Exception:  # noqa: BLE001, S110
                pass
        tee.put(("final", {"answer": final.get("answer", ""),
                           "claims": final.get("claims", []),
                           "mode": final.get("mode", "none"),
                           "guardrails": sorted(set(final.get("guardrails", [])))
                                        + [f"bookkeeping_error:{type(e).__name__}"],
                           "trace": final.get("trace", []),
                           "thread_id": thread_id,
                           "conversation_id": row["conversation_id"],
                           "resumable": False}))
        tee.record_only(("done", {}))
        _save_trace(tee, thread_id, row["conversation_id"], row["turn"],
                    row["question"], "failed")
        tee.put(("done", {}))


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
                     **({"artifact_id": final["artifact_id"]}
                        if final.get("artifact_id") else {}),      # V1 校验总线：证据清单 id（超集字段）
                     **({"conflicts": final["conflicts"]}
                        if final.get("conflicts") else {}),        # V3：冲突并列（双方论断+证据定位）
                     **({"memory_conflicts": final["memory_conflicts"]}
                        if final.get("memory_conflicts") else {}),  # V8：记忆×论文冲突并列（修复四轮：
                     # 此前 SSE 边界漏发——responder 产出、AgentState 已声明，但 final 事件不带，
                     # /api/chat 客户端的「记忆与论文不一致」徽标（memory_conflicts?.length>0）永远不亮
                     **({"sufficiency": final["sufficiency"]}
                        if final.get("sufficiency") else {}),      # V3：结构化充分性（多跳题）
                     "thread_id": thread_id, "conversation_id": conversation_id}))
    done_evt = ("done", {"temperature": settings.llm_temperature})
    if defer_done:
        q.record_only(done_evt)
    else:
        q.put(done_evt)
