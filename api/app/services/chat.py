"""溯源问答用例编排（R4 自 api_routes/routes.py 逐字迁出）。

`prepare_chat` 完成 /api/chat 的全部前置规则（doc_mode 校验、空问题拦截、
Agent 白名单、混选兜底、隐式全库、范围收窄、8 篇上限、线程注册、事件预填），
返回队列与线程标识；SSE 响应出口留在路由层（app/sse.py）。
"""
from __future__ import annotations

import queue
import uuid

from fastapi import HTTPException
from pydantic import BaseModel, Field

from .. import cache as _cache
from .. import db, threads_store
from .. import sse as sse_mod
from ..config import settings
from .library import DOC_TYPES

# P9 归因动作3（去排队）：请求前置链的两处进程内短缓存。键都经 rev_key 带上 data_revision
# ——重新解析/上传/删除文档 bump 版本后自然失效，不会拿旧收窄结果污染新问题。
_probe_cache = _cache.TTLCache(maxsize=128, ttl=float(settings.probe_cache_ttl_s or 0) or 60.0)
_ids_cache = _cache.TTLCache(maxsize=8, ttl=float(settings.probe_cache_ttl_s or 0) or 60.0)


class ChatBody(BaseModel):
    # 问题长度上限：原样进 planner / responder 提示词并整份落 qa_logs 与 chat_threads，
    # 不设限则一条多 MB 的提问会占住内存、拖慢每次会话列表与回放（与翻译文本同口径 8000）
    question: str = Field(max_length=8000)
    paper_ids: list[str] = []
    conversation_id: str = ""   # 会话标识：断点续跑按会话归属；空则后端生成并经事件返回
    agent: str = "auto"         # Agent 指定：auto/reader/compare/graph/writer/viz（最高优先级）
    doc_mode: str = "paper"     # 双模式：paper（学术文献）| general（普通文档）——决定工具/意图白名单
    thinking: bool = True       # 深度思考（ChatGLM 模式）：responder 流式 reasoning_delta；全局可熔断
    # P2（性能优化方针 12-23）：四态自适应思考。auto=按题面分档（简单题 off / 复杂题 low）；
    # off/low/deep 显式指定；空串=旧前端只传 thinking bool（true→deep、false→off，行为不变）。
    thinking_effort: str = ""
    use_memory: bool = True     # 模块七：记忆时间线注入 + memory_brief 开场简报开关
    eval_run: bool = False      # F5：评测/跑批请求（不入 claims 图谱；artifacts 照写）

    def resolved_thinking_effort(self) -> str:
        """请求级思考档位的单一事实源（旧 bool 兼容迁移 + 非法值回退）。"""
        e = (self.thinking_effort or "").strip().lower()
        if e in ("auto", "off", "low", "deep"):
            return e
        return "deep" if self.thinking else "off"


# 单次请求的选文 id 数上限：远高于实际参与检索的 8 篇，只为挡住把数万个 id 灌进 IN (...) 的构造请求
_MAX_PAPER_IDS = 64


def probe_doc_scope(paper_ids: list[str], question: str,
                    top_k: int = 24, keep: int = 3) -> list[str] | None:
    """隐式全库范围收窄（v2.3.0）：原问题一次混合检索探查，按每篇命中数取前 keep 篇。

    背景：未勾选文档时全库（≤8 篇）参与 aspects×papers 笛卡尔规划，无关文档
    （如"伴碟"）挤占 8 块证据预算稀释相关证据。命中文档 <2 篇或探查失败返回
    None（保持全库，不阻断——compare 等需要多篇场景不被饿死）。
    """
    from ..rag import indexing  # 惰性导入：服务顶层不依赖 rag 的重模块

    try:
        res = indexing.hybrid_search(paper_ids, question, top_k=top_k)
    except Exception:  # noqa: BLE001 —— 探查失败保持全库
        return None
    counts: dict[str, int] = {}
    for h in res.get("hits", []):
        pid = h.get("paper_id", "")
        if pid in set(paper_ids):
            counts[pid] = counts.get(pid, 0) + 1
    if len(counts) < 2:
        return None
    # 四通道检索 · 篇级图先验（开关默认关）：命中的论文沿引用 / 共引 / 共享实体 / 同社区互相加分，
    # 彼此相关的命中论文排到无关命中论文之前——只重排命中的论文，不把零命中的论文拉进范围
    # （零命中 = 这个问题在它里面检索不到证据）。kg_edge_kinds 里的 "entity" 是块级图通道的
    # 实体共现，不是文献关系，这里不参与。
    kinds = tuple(k for k in (s.strip() for s in settings.kg_edge_kinds.split(",")) if k != "entity")
    if settings.kg_paper_prior_enabled and kinds:
        ranked = indexing.rank_papers_with_prior(counts, paper_ids, keep, kinds)
    else:
        ranked = sorted(counts, key=lambda p: -counts[p])[:keep]
    return ranked if 0 < len(ranked) < len(paper_ids) else None


def probe_doc_scope_cached(paper_ids: list[str], question: str) -> list[str] | None:
    """P9 动作3：probe 结果按 (归一化问题, sorted(paper_ids), data_revision) 短缓存。

    归因实测 probe=160ms 全花在 hybrid_search 同步往返，且演示场景同一问题常被重复提问
    （P6 关缓存或不同思考档时仍会走到这里）。None（未收窄）同样缓存——负结果复用等价。
    `PROBE_CACHE_TTL_S=0` 关闭。
    """
    if int(settings.probe_cache_ttl_s or 0) <= 0:
        return probe_doc_scope(paper_ids, question)
    key = _cache.rev_key("probe", question.strip().lower(), tuple(sorted(paper_ids)))
    val, _age, _hit = _probe_cache.get_or_build(
        key, lambda: probe_doc_scope(paper_ids, question))
    return val


def implicit_active_ids(doc_mode: str) -> list[str]:
    """P9 动作3：隐式全库的 active 清单缓存（同 doc_mode + data_revision 内复用）。"""
    if int(settings.probe_cache_ttl_s or 0) <= 0:
        return [r["id"] for r in db.query(
            "SELECT id FROM papers WHERE status='active' AND COALESCE(doc_type,'paper')=?",
            (doc_mode,))]
    val, _age, _hit = _ids_cache.get_or_build(
        _cache.rev_key("implicit_ids", doc_mode),
        lambda: [r["id"] for r in db.query(
            "SELECT id FROM papers WHERE status='active' AND COALESCE(doc_type,'paper')=?",
            (doc_mode,))])
    return list(val)


def prepare_chat(body: ChatBody) -> tuple[
        queue.Queue, str, str, str, list[str], int, str, dict | None]:
    """全部前置规则 + 事件预填；返回 (队列, thread_id, conversation_id,
    question, paper_ids, turn)——调用方据此后给 runner.spawn。

    事件顺序协议：guardrail(paper_cap) → guardrail(doc_scope_pruned) →
    meta(thread_id) → memory_brief（use_memory 时）→ runner 事件。HTTPException
    的 400 文案与基线逐字一致（test_doc_mode 断言）。
    """
    from ..agents import (
        cancel,
        runner,  # noqa: F401 —— 供路由 spawn 引用（保持单一入口）
    )
    from ..agents.state import FORCED_AGENT_VALUES, GENERAL_FORCED_AGENTS

    if body.doc_mode not in DOC_TYPES:
        raise HTTPException(400, f"doc_mode 仅支持 {'|'.join(DOC_TYPES)}")
    # 空问题入口拦截（P1）：空输入此前会流进执行链失败并留下 resumable 轨迹，
    # 把「用户输入错误」伪装成系统中断——400 直接拒绝，不产生失败样本
    question = (body.question or "").strip()
    if not question:
        raise HTTPException(400, "问题不能为空")
    # 双模式 Agent 白名单：普通模式无 Graph（引用图谱）/Writer（学术写作）
    allowed_agents = FORCED_AGENT_VALUES if body.doc_mode == "paper" else GENERAL_FORCED_AGENTS
    if body.agent not in allowed_agents:
        raise HTTPException(400, f"doc_mode={body.doc_mode} 下 agent 取值须为 {sorted(allowed_agents)}")

    paper_ids: list[str] = []
    if body.paper_ids:
        # 上限护栏：8 篇的截断在后面，但下面的混选校验先把全部 id 拼进 IN (?,?,…)——
        # 数万个 id 会超 SQLite 的绑定变量上限（32766），未处理的 OperationalError 直接 500。
        if len(body.paper_ids) > _MAX_PAPER_IDS:
            raise HTTPException(400, f"paper_ids 过多（单次最多 {_MAX_PAPER_IDS} 个）")
        # 混选兜底：普通模式与专业模式的文档不得混在一轮问答里（前端按模式过滤，此为防线）
        qm = ",".join("?" * len(body.paper_ids))
        mismatch = db.query(f"SELECT id FROM papers WHERE id IN ({qm}) "
                            "AND COALESCE(doc_type,'paper')!=?", (*body.paper_ids, body.doc_mode))
        if mismatch:
            raise HTTPException(400, "选文同时包含学术文献与普通文档——请按模式分开提问")
    else:
        # 隐式全库：只取当前模式的 active 文档（P9 动作3：清单按 data_revision 短缓存，
        # 并发尖峰不再每请求全表 SELECT）
        paper_ids = implicit_active_ids(body.doc_mode)
    paper_ids = body.paper_ids or paper_ids
    if not paper_ids:
        raise HTTPException(400, "文献库为空，请先上传 PDF")
    # v2.3.0 隐式全库自动收窄：无关文档挤占证据预算（显式勾选绝不干预）
    scope_note = ""
    if not body.paper_ids and len(paper_ids) > 3:
        pruned = probe_doc_scope_cached(paper_ids, question)
        if pruned:
            scope_note = (f"未指定文档：已按问题相关度自动收窄到 {len(pruned)} 篇"
                          f"（全库 {len(paper_ids)} 篇参与探查，可在文献库勾选指定文档）")
            paper_ids = pruned
    paper_cap_note = ""
    if len(paper_ids) > 8:   # 演示护栏：默认选文上限 ≤8 篇（超出截断并如实告知前端）
        paper_cap_note = f"选文超过上限 8 篇，已截断为前 8 篇参与检索（共 {len(paper_ids)} 篇请求）"
        paper_ids = paper_ids[:8]

    conv = body.conversation_id.strip() or uuid.uuid4().hex
    # 轮次分配 + 线程登记在同一写事务里（每轮独立 thread，避免累加键跨轮污染）：此前
    # next_turn 与 runner 里的登记是两步，同一会话并发发送会拿到同一个 turn / thread_id，
    # 两个 worker 往同一个 checkpoint 线程里交错写。runner 侧的 INSERT OR REPLACE 幂等。
    thread_id, turn = threads_store.start_thread_next(
        conv, question, paper_ids, doc_mode=body.doc_mode)

    q: queue.Queue = sse_mod.new_queue()
    if paper_cap_note:                            # 先入队保证顺序：runner 事件之前到达前端
        q.put(("guardrail", {"message": paper_cap_note, "kind": "paper_cap"}))
    if scope_note:                                # v2.3.0 范围收窄如实告知（可溯源）
        q.put(("guardrail", {"message": scope_note, "kind": "doc_scope_pruned"}))

    # P6（性能优化方针 12-23）：答案级缓存短路。键在**收窄/截断后的最终 paper_ids** 上计算
    # （runner 收尾写缓存用同一个 key），命中直接回放 meta → cache_hit → final → done，
    # 不注册停止、不 spawn worker、0 次 LLM。缓存故障=miss（answer_cache 内部兜底）。
    from ..answer_cache import lookup as _ac_lookup
    from ..answer_cache import make_key as _ac_key
    from ..llm import client as _llm_client
    _ep = _llm_client._endpoint()
    _model = _ep[2] if _ep else ""
    _effort = body.resolved_thinking_effort()
    cache_key = _ac_key(question, paper_ids, body.doc_mode, _effort, _model, body.use_memory)
    hit = _ac_lookup(cache_key)
    if hit is not None:
        threads_store.finish_thread(thread_id, "done", answer=hit["answer"])
        meta_ev = ("meta", {"thread_id": thread_id, "conversation_id": conv})
        hit_ev = ("cache_hit", {"age_s": hit["cache_age_s"],
                                "data_revision": hit["data_revision"]})
        final_ev = ("final", {"answer": hit["answer"], "claims": hit["claims"],
                              "mode": hit["mode"], "guardrails": hit["guardrails"],
                              "trace": hit["trace"], "elapsed": 0,
                              "anchors": hit["anchors"],
                              "cached": True, "resumable": False,
                              "thread_id": thread_id, "conversation_id": conv})
        done_ev = ("done", {"temperature": settings.llm_temperature})
        for ev in (meta_ev, hit_ev, final_ev, done_ev):
            q.put(ev)
        # 修复一轮#1 抓到的真缺陷：命中轮此前不落 trace 账本——/api/qa/{thread_id}
        # 与前端 TracePanel 对缓存轮 404（eval_gold replay_10_10 门禁实测复现：缓存
        # 命中 11 次、trace 表无行）。与实时轮同序补写回放账，失败不阻断命中短路。
        try:
            from .. import trace_store
            trace_store.append_trace(thread_id, conv, turn, question, "done",
                                     [meta_ev, hit_ev, final_ev, done_ev])
        except Exception:  # noqa: BLE001, S110 —— 账本失败降级（回放 404 好于问答失败）
            pass
        return q, thread_id, conv, question, paper_ids, turn, cache_key, hit

    cancel.register(thread_id)   # 停止生成注册表：POST /chat/{thread_id}/stop 置位
    # meta 先行下发 thread_id：流式期间前端即可发起停止（无需等 final 才知道线程）
    q.put(("meta", {"thread_id": thread_id, "conversation_id": conv}))
    # 模块七：开场研究简报（清单 §2.7）——meta 后直发，读缓存零 LLM 阻塞；
    # 空简报 {empty:true} 前端不渲染；use_memory=false 整条链不下发
    if body.use_memory:
        from ..log import logger
        from ..memory.briefing import cached_brief
        try:
            mb = cached_brief(conversation_id=conv)
            # O3：memory_brief 轻量契约（M# 引用 + engine）——非空才 seal，失败不阻断问答流
            if not mb.get("empty"):
                try:
                    from ..config import settings as _s
                    if _s.verification_manifest:
                        from ..verification.light import brief_text, seal_memory_brief
                        _aid, _res = seal_memory_brief(
                            text=brief_text(mb), brief=mb, conversation_id=conv,
                            thread_id=f"chat:{thread_id}", record=True)
                        mb = dict(mb) | {"artifact_id": _aid}
                except Exception as e:  # noqa: BLE001 —— 清单失败不影响简报
                    logger.warning(f"简报清单落库失败: {type(e).__name__}: {e}", module="memory")
            q.put(("memory_brief", mb))
        except Exception as e:  # noqa: BLE001 —— 简报失败绝不阻断问答流（降级为无简报）
            logger.warning(f"开场简报构建失败，降级为无简报: {type(e).__name__}: {e}",
                           module="memory")
    return q, thread_id, conv, question, paper_ids, turn, cache_key, None
