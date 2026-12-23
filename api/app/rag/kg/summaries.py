"""实体社区摘要（GraphRAG 层 3）：给每个实体社区生成一段可追溯的中文综述并落库 kg_communities。

证据 = 社区成员实体的提及块（真实 chunk），按「新覆盖的成员实体数 → 出现次数」挑选并分散到
不同论文；之后与引用图社区综述（agents/insights/future.community_summary）走同一条抗幻觉链：
Evidence Pack（[E#] 编号）→ LLM → validate_citations → llm_claims → verify_claims → build_anchors。

状态如实（summary_status）：pending（待生成）| done | unavailable（LLM 关 / 不可用）| failed（生成或
校验失败）。按「成员集合签名」缓存：成员没变的社区不重生成（communities.persist 保留 done 行）；
unavailable / failed 的在下次构建成功或启动补生成时重试。

触发：构建成功后的回调（本模块导入时向 build.register_post_hook 登记 → 后台线程串行生成）与
启动后延迟补生成（schedule_startup_summaries，由 main 调用）；CLI scripts/build_kg.py --summaries
同步执行。这条链放在 rag 内而不借 agents/insights：rag 不得导入 agents（架构守卫 R1），而校验链
（answering / verify）本就在 rag。
"""
from __future__ import annotations

import json
import threading
import time
from collections import Counter

from ... import db
from ...config import settings
from ...llm import client as llm
from ...llm.prompts import resolve as _resolve
from ...log import logger
from ...rag.answering import build_anchors, format_context, llm_claims, validate_citations
from ...rag.verify import verify_claims
from . import build, store
from . import communities as comm_mod

PROMPT_MODULE = "kg"
SLOT_COMMUNITY = "system_kg_community"
_BUILTIN_COMMUNITY = (
    "你是文献综述作者。依据带 [E#] 标签的证据片段，为一个实体社区（一组在库内共同出现的方法 / "
    "模型 / 数据集 / 任务）写一段中文综述：共同关注的问题、代表性工作与彼此关系。每个事实性论断后"
    "紧跟 [E编号]；证据不足处如实写「（证据不足，待补）」；禁止编造引用或数据。")

EVIDENCE_MAX = 10            # 每个社区进 Evidence Pack 的块数
EVIDENCE_MIN = 3             # 证据块不足这个数不生成（如实记 failed: no_evidence_chunks）
PER_PAPER_CAP = 3            # 单篇论文最多贡献的证据块：证据分散到社区涉及的论文
CANDIDATE_POOL = 80
CONTEXT_CAP = 9000
MAX_COMMUNITIES_PER_RUN = 16
STARTUP_DELAY_S = 40.0       # 晚于 schedule_startup_build（25s）：先让图建出来

_lock = threading.Lock()
_running = {"flag": False}


# ---------- 事实与证据（零 LLM） ----------

def community_facts(comm: dict) -> str:
    """社区的计算事实：成员按类型分组（度最高的在前）、规模、涉及论文数、年份跨度。"""
    members = comm["members"]
    ph = ",".join("?" * len(members))
    rows = db.query(f"SELECT name,type,degree FROM kg_entities WHERE id IN ({ph})", tuple(members))
    by_type: dict[str, list[tuple[float, str]]] = {}
    for r in rows:
        by_type.setdefault(r["type"], []).append((-float(r["degree"] or 0), r["name"]))
    parts = [f"{t}：" + "、".join(n for _d, n in sorted(v)[:8]) + ("…" if len(v) > 8 else "")
             for t, v in sorted(by_type.items())]
    span = comm.get("year_span") or []
    head = (f"标签：{comm['label']}；成员 {comm['member_count']} 个实体；涉及论文 "
            f"{len(comm.get('paper_ids') or [])} 篇"
            + (f"；年份 {span[0]}-{span[1]}" if len(span) == 2 else ""))
    return head + "\n" + "\n".join(parts)


def evidence_for_community(comm: dict) -> list[dict]:
    """社区证据块（与检索命中同形的 hit）：候选按命中实体数 / 出现次数取，贪心优先覆盖新成员，
    并把证据分散到不同论文。"""
    from ...rag.indexing import _row_to_hit  # 延迟导入：indexing 的图通道反向依赖本包，避免环

    rows = store.mention_chunks(comm["members"], limit=CANDIDATE_POOL)
    if not rows:
        return []
    ent_of = store.mention_rows_for_chunks([r["chunk_id"] for r in rows])
    chosen: list[dict] = []
    covered: set[str] = set()
    per_paper: Counter = Counter()

    def rank(r: dict) -> tuple:
        return (len(set(ent_of.get(r["chunk_id"], [])) - covered),
                per_paper[r["paper_id"]] < PER_PAPER_CAP, r["n_ent"] or 0, r["n"] or 0)

    pool = list(rows)
    while pool and len(chosen) < EVIDENCE_MAX:
        best = max(pool, key=rank)
        pool.remove(best)
        chosen.append(best)
        covered |= set(ent_of.get(best["chunk_id"], []))
        per_paper[best["paper_id"]] += 1
    chosen.sort(key=lambda r: (r["paper_id"], r["page"] or 0))
    hits: list[dict] = []
    for i, r in enumerate(chosen):
        hit = _row_to_hit(dict(r), round(1.0 - i * 0.01, 4))
        hit["page"] = hit["page"] or 0
        hits.append(hit)
    return hits


# ---------- 生成（LLM + 抗幻觉链） ----------

def _claims_safe(answer: str, hits: list[dict]) -> tuple[list[dict], list[str]]:
    """ClaimTrace 拆分；拆分失败不阻塞摘要交付（论断列表如实为空）。"""
    try:
        claims, _ = llm_claims(answer, hits)
        return claims, []
    except Exception as e:  # noqa: BLE001
        logger.warning(f"kg 社区摘要论断拆分失败: {type(e).__name__}: {e}", module="kg")
        return [], ["claims_split_failed"]


def _store(comm: dict, status: str, *, now: float | None = None, summary: str = "",
           claims: list | None = None, anchors: dict | None = None, guardrails: list | None = None,
           model: str = "", prompt_version: str = "") -> dict:
    """把一次生成结果写回该社区行；返回落库后的状态摘要。"""
    now = time.time() if now is None else now
    guardrails = guardrails or []
    with db.tx() as c:
        c.execute(
            "UPDATE kg_communities SET summary_status=?, summary=?, claims_json=?, anchors_json=?, "
            "guardrails_json=?, model=?, prompt_version=?, updated_at=? WHERE sig=? AND community_id=?",
            (status, summary, json.dumps(claims or [], ensure_ascii=False),
             json.dumps(anchors or {}, ensure_ascii=False), json.dumps(guardrails, ensure_ascii=False),
             model, prompt_version, now, comm["sig"], comm["community_id"]))
    return {"community_id": comm["community_id"], "label": comm["label"], "summary_status": status,
            "guardrails": guardrails, "n_evidence": len(anchors or {})}


def summarize_community(comm: dict, ready: bool | None = None, now: float | None = None) -> dict:
    """生成一个社区的摘要并落库；LLM 关 / 不可用 → unavailable（如实，不冒充）。"""
    if ready is None:
        ready = bool(settings.kg_llm_extract) and llm.available()
    if not ready:
        return _store(comm, "unavailable", now=now,
                      guardrails=["kg_llm_extract_off" if not settings.kg_llm_extract else "llm_unavailable"])
    hits = evidence_for_community(comm)
    if len(hits) < EVIDENCE_MIN:
        return _store(comm, "failed", now=now, guardrails=["no_evidence_chunks"])
    context, eid_map = format_context(hits)
    system, pv = _resolve(PROMPT_MODULE, SLOT_COMMUNITY, _BUILTIN_COMMUNITY)
    res = llm.chat(
        [{"role": "system", "content": system},
         {"role": "user", "content": f"<community>\n{community_facts(comm)}\n</community>\n\n"
                                     f"<context>\n{context[:CONTEXT_CAP]}\n</context>\n\n请写这个社区的综述。"}],
        temperature=0.2, max_tokens=700, module="kg_community",
        audit_prompt=f"kg community: {comm['label'][:80]}", prompt_version=pv)
    answer = (res.get("text") or "").strip()
    if not answer:
        return _store(comm, "failed", now=now, guardrails=[f"llm_error:{res.get('error', '')}"])
    answer, g1 = validate_citations(answer, eid_map)
    claims, g2 = _claims_safe(answer, hits)
    claims, g3 = verify_claims(claims, eid_map)
    # V1 校验总线：community_summary 产物证据清单（后台批量作业，失败只记 guardrail）
    if settings.verification_manifest:
        try:
            from ...verification import bus as verification_bus
            from ...verification.models import VerificationResult
            verification_bus.seal_artifact(
                VerificationResult(artifact_type="community_summary", claims=claims,
                                   guardrails=g1 + g2 + g3, eid_map=eid_map),
                text=answer, eid_map=eid_map,
                model=(settings.llm_endpoint or ("", "", ""))[2], prompt_version=pv)
        except Exception as e:  # noqa: BLE001 —— 清单失败不吞摘要
            logger.warning(f"kg community 证据清单失败: {type(e).__name__}: {e}",
                           module="kg_community")
    return _store(comm, "done", now=now, summary=answer, claims=claims, anchors=build_anchors(eid_map),
                  guardrails=g1 + g2 + g3, model=(settings.llm_endpoint or ("", "", ""))[2],
                  prompt_version=pv)


def pending_communities(limit: int = MAX_COMMUNITIES_PER_RUN) -> list[dict]:
    """待生成 / 待重试的社区（按规模降序）。"""
    return [c for c in comm_mod.list_communities() if c["summary_status"] != "done"][:limit]


def summarize_pending(communities: list[dict] | None = None, now: float | None = None) -> dict:
    """生成一批社区的摘要（缺省 = 全部待补的）→ {done, unavailable, failed}（各自计数）。"""
    todo = pending_communities() if communities is None else communities
    if not todo:
        return {"done": 0, "unavailable": 0, "failed": 0}
    ready = bool(settings.kg_llm_extract) and llm.available()
    out = {"done": 0, "unavailable": 0, "failed": 0}
    for comm in todo:
        try:
            row = summarize_community(comm, ready=ready, now=now)
        except Exception as e:  # noqa: BLE001 —— 单个社区失败不拖垮整批
            logger.warning(f"kg 社区摘要生成异常: {comm['label'][:60]} {type(e).__name__}: {e}",
                           module="kg")
            row = _store(comm, "failed", now=now, guardrails=[f"exception:{type(e).__name__}"])
        out[row["summary_status"]] = out.get(row["summary_status"], 0) + 1
    logger.info(f"实体社区摘要补生成：{out}", module="kg")
    return out


# ---------- 触发 ----------

def schedule(delay: float = 0.0) -> bool:
    """后台补生成（同一时刻只跑一个）。生成途中若又有新社区（并发重建），本轮结束后再扫一遍
    新出现的；同一批失败的社区不在一轮里反复重试。已有在跑 → False（那一轮会自己扫到）。"""
    with _lock:
        if _running["flag"]:
            return False
        _running["flag"] = True

    def _run() -> None:
        try:
            seen: set = set()
            for _ in range(5):                    # 上限防「生成 ↔ 重建」互相触发时空转
                todo = [c for c in pending_communities()
                        if (c["sig"], c["community_id"]) not in seen]
                if not todo:
                    break
                seen |= {(c["sig"], c["community_id"]) for c in todo}
                out = summarize_pending(todo)
                if out["unavailable"] and not out["done"]:
                    break                         # LLM 不可用：其余的也会是 unavailable
        except Exception as e:  # noqa: BLE001 —— 后台任务失败只记日志；摘要留 pending 下次再补
            logger.warning(f"实体社区摘要后台生成失败: {type(e).__name__}: {e}", module="kg")
        finally:
            with _lock:
                _running["flag"] = False

    t = threading.Timer(delay, _run) if delay > 0 else threading.Thread(target=_run)
    t.daemon = True
    t.start()
    return True


def schedule_startup_summaries(delay_s: float = STARTUP_DELAY_S) -> None:
    """启动后延迟补生成：库里有图、但还有社区没摘要（上次 LLM 不可用 / 被关闭）时触发。"""
    def _run() -> None:
        try:
            st = store.stats()
            if st["built"] and st["communities_summarized"] < st["communities"]:
                schedule()
        except Exception as e:  # noqa: BLE001 —— 启动期后台任务，失败只记日志
            logger.warning(f"实体社区摘要启动补生成未触发: {type(e).__name__}: {e}", module="kg")

    timer = threading.Timer(delay_s, _run)
    timer.daemon = True
    timer.start()


def _after_build(_stats: dict) -> None:
    schedule()


build.register_post_hook(_after_build)
