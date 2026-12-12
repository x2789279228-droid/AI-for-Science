"""研究简报（模块七 R4，清单 §三#7 / §2.2 / §2.12）：假设 vs 其时间戳之后的新证据。

这是 Temporal KG 的 **extrapolation**（用已有证据推断假设「当前」为真状态）——生产
失败高发区，也是「第 30 次会话说出假设被推翻」演示的承载机制。
判定双路（与 extract 同哲学）：
- judge 路：briefing.yaml（版本化）+ json_mode，verdict_source="judge"（同一假设在同一批
  证据上只判一次——证据指纹缓存，见 _judge_cached）；
- evidence/rule 路：LLM 离线/失败时按**图谱边**判（refutes→refuted / supports→supported，
  verdict_source="evidence"），有相关新证据但无边→neutral（source="rule"），
  无证据→unverified 不冒充（source=""）。
证据带来源：memory=用户自己的实验/结论，literature=论文摘录（外部证据）；假设所在轮次
自己抽出来的事件不算证据（同轮互证是循环论证）。
判定合法时同步推进假设 FSM（proposed→active→supported/refuted；非法转移跳过不抛，
清单 §2.2）。开场下发走 worker 缓存（P1）；R4 先提供按需计算入口。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from datetime import UTC, datetime, timedelta, timezone

from ..db import query as db_query
from ..llm import client as llm
from ..llm import prompts
from . import drift, store

log = logging.getLogger("meridian.memory")

_TZ8 = timezone(timedelta(hours=8))

# 内置兜底 prompt（yaml 缺失时 resolve 回退，version='builtin'）
_BUILTIN_BRIEF = (
    "判定研究假设当前状态。输出 JSON："
    '{"verdict":"supported|refuted|neutral","reasoning":"≤80字","confidence":0.0-1.0}。'
    "证据不足就是 neutral，绝不虚构。")

_SIM_THRESHOLD = 0.15          # 词面相关阈值（bigram 包含度）——新证据收集用
ACTIVE_STATUSES = ("proposed", "active", "supported")


def _iso(ts: float) -> str:
    """UTC epoch → ISO 8601（+08:00 偏移，清单 §2.4）。"""
    return datetime.fromtimestamp(ts, tz=_TZ8).isoformat()


def _bigrams(text: str) -> set[str]:
    from .retrieve import _bigrams as _b
    return _b(text)


def _sim_to_hyp(hyp: dict, text: str) -> float:
    q = _bigrams(f"{hyp['content']} {hyp.get('subject') or ''}")
    if not q:
        return 0.0
    return len(q & _bigrams(text)) / len(q)


def collect_new_evidence(hyp: dict, *, user_id: str = "local") -> list[dict]:
    """hyp.ts 之后出现的新证据（三类，全部带溯源字段）：
    1) 记忆事件 experiment_result/finding/decision（词面相关 ≥ 阈值；本人陈述标 memory，
       文献摘录标 literature）；
    2) 指向该假设的 active 图谱边（relation 本身即判定信号）；
    3) tracked_items 新条目（标题/摘要词面相关）。
    假设所在轮次自己抽出的事件不算：同一轮里「假设」与「证据」出自同一次抽取，互为
    支撑是循环论证（实测：从一篇论文摘出的假设，被同一回答里的其它摘句判成已支持）。"""
    out: list[dict] = []
    seen_ids: set[str] = set()
    own_thread = hyp.get("thread_id") or ""
    # 本人陈述取近 500 条、文献摘录取近 300 条——合在一个「最近 N 条」窗口里，文献摘录
    # （每轮最多 4 条）很快就把用户自己更早的实验结果挤出窗口
    pool: dict[str, dict] = {e["id"]: e for e in store.list_own_events(user_id=user_id, limit=500)}
    pool.update((e["id"], e) for e in store.list_events(user_id=user_id, limit=300)
                if not store.is_own(e))
    for ev in sorted(pool.values(), key=lambda e: e["ts"], reverse=True):
        if ev["id"] == hyp["id"] or ev["ts"] <= hyp["ts"]:
            continue
        if own_thread and ev.get("thread_id") == own_thread:
            continue
        if ev["kind"] not in ("experiment_result", "finding", "decision"):
            continue
        sim = _sim_to_hyp(hyp, f"{ev['content']} {ev.get('subject') or ''}")
        if sim < _SIM_THRESHOLD:
            continue
        seen_ids.add(ev["id"])
        out.append({"source": "memory" if store.is_own(ev) else "literature",
                    "kind": ev["kind"], "content": ev["content"],
                    "memory_id": ev["id"], "conversation_id": ev["conversation_id"],
                    "turn": ev["turn"], "thread_id": ev["thread_id"],
                    "e_refs": (ev.get("meta") or {}).get("e_refs") or [],
                    "ts": ev["ts"], "ts_iso": _iso(ev["ts"]), "sim": round(sim, 4)})
    for edge in store.list_edges(dst=hyp["id"], status="active"):
        if edge["relation"] not in ("refutes", "supports", "supersedes"):
            continue
        if edge["src"] in seen_ids:
            for item in out:
                if item["memory_id"] == edge["src"]:
                    item["relation"] = edge["relation"]
            continue
        out.append({"source": "edge", "kind": edge["relation"], "content":
                    f"（图谱边：{edge['relation']}，confirm_count={edge['confirm_count']}）",
                    "memory_id": edge["src"], "conversation_id": "", "turn": 0,
                    "thread_id": "", "e_refs": [], "ts": edge["ts"],
                    "ts_iso": _iso(edge["ts"]), "relation": edge["relation"]})
    for row in db_query("SELECT id, title, abstract, added_at FROM tracked_items "
                        "WHERE added_at>? ORDER BY added_at DESC LIMIT 50", (hyp["ts"],)):
        text = f"{row['title']} {row['abstract'] or ''}"
        if _sim_to_hyp(hyp, text) < _SIM_THRESHOLD:
            continue
        out.append({"source": "tracked", "kind": "tracked_item", "content": row["title"][:120],
                    "memory_id": "", "conversation_id": "", "turn": 0, "thread_id": "",
                    "e_refs": [], "ts": row["added_at"], "ts_iso": _iso(row["added_at"])})
    return out


# ---------- 证据时效（时序生态第 5 步：跨会话简报衔接，只陈述事实） ----------

def _hypothesis_papers(hyp: dict, memo: dict[str, list[dict]] | None = None) -> list[dict]:
    """假设关联论文（meta.e_papers）：新事件带论文 id+年份；旧事件无 e_papers 时经
    trace_store.get_trace(thread_id) 回查 final（诚实回查，查不到就空）。

    评审 D3：回查只取**被引用**的 E#（claims[].support[].eid）对应的锚点——与
    runner._e_papers_of_final 同口径（看过 ≠ 引用了，全部锚点会高估论文面）；
    memo 按 thread_id 记忆化，一次简报构建内同一会话只查一次。"""
    meta = hyp.get("meta") or {}
    papers = meta.get("e_papers")
    if isinstance(papers, list) and papers:
        return [p for p in papers if isinstance(p, dict) and p.get("paper_id")]
    tid = hyp.get("thread_id") or ""
    if not tid:
        return []
    if memo is not None and tid in memo:
        return memo[tid]
    try:
        from .. import trace_store
        trace = trace_store.get_trace(tid)
        if not trace:
            if memo is not None:
                memo[tid] = []   # 空结果同样记忆化——缺失 trace 不反复回查
            return []
        final = next((ev.get("data") for ev in reversed(trace.get("events") or [])
                      if ev.get("kind") == "final"), None) or {}
        anchors = final.get("anchors") or {}
        claimed: list[str] = []
        for c in final.get("claims") or []:
            for s in (c.get("support") or []):
                eid = str(s.get("eid", ""))
                if eid and eid not in claimed:
                    claimed.append(eid)
        # 复检中7：严格「只取被引用的 E#」（与 runner._e_papers_of_final 同口径）。
        # claims 为空（抽取式回答/老会话）→ 无被引用证据 → 返回空清单（时效行
        # 自动隐藏），**不回退全锚点**——看过 ≠ 引用了，回退会高估论文面，
        # 与方案 D3「没有 e_papers 且无被引用证据时不产出时效字段」矛盾。
        out: list[dict] = []
        seen: set[str] = set()
        for eid in claimed:
            a = anchors.get(eid) or {}
            pid = a.get("paper_id") or ""
            if not pid or pid in seen:
                continue
            seen.add(pid)
            out.append({"paper_id": pid, "year": a.get("year")})
        out = out[:4]
        if memo is not None:
            memo[tid] = out
        return out
    except Exception as e:  # noqa: BLE001 —— 回查失败按无清单处理（时效行自动隐藏）
        log.info("e_papers trace 回查失败: %s", type(e).__name__)
        return []


def _evidence_freshness_map(paper_ids: list[str]) -> dict[str, dict]:
    """论文并集 → 时效画像 map（id → 时效字段）。评审 D3：一次简报内对**并集**
    只调用一次 freshness_for（其内部按数据版本缓存引用图谱边）。"""
    if not paper_ids:
        return {}
    try:
        from ..rag.timewindow import freshness_for
        return freshness_for(paper_ids)
    except Exception as e:  # noqa: BLE001 —— 画像失败不阻断简报
        log.info("evidence_freshness 计算失败: %s", type(e).__name__)
        return {}


def _paper_titles(paper_ids: list[str]) -> dict[str, str]:
    """批次标题（一次查询；失败时只报 id，不阻断简报）。"""
    if not paper_ids:
        return {}
    ph = ",".join("?" * len(paper_ids))
    titles: dict[str, str] = {}
    try:
        for r in db_query(f"SELECT id, title FROM papers WHERE id IN ({ph})",
                          tuple(paper_ids)):
            titles[r["id"]] = (r["title"] or "").strip()
    except Exception:  # noqa: BLE001, S110 —— 标题缺失时只报 id
        pass
    return titles


def _evidence_freshness(papers: list[dict], fresh_map: dict[str, dict],
                        titles: dict[str, str]) -> dict | None:
    """单假设时效行（从并集画像中取该假设的论文子集）：只陈述事实，不参与判定，
    不推进假设状态机。字段：年份范围 / 库内更晚引用（标题 ≤3）/ 有新版本的论文。

    评审 D4：n_papers 只统计**有年份**的论文，无年份单列 n_papers_undated；
    「有新版」按论文去重（fresh_map 按 id 键天然去重，此处保底再并集一次）。"""
    if not papers or not fresh_map:
        return None
    fresh = {pid: f for p in papers
             for pid, f in ((p["paper_id"], fresh_map.get(p["paper_id"])),) if f}
    if not fresh:
        return None
    dated = {pid: f for pid, f in fresh.items() if f.get("year")}
    years = sorted({f["year"] for f in dated.values()})
    newer_cited = sorted(
        ({"title": titles.get(pid, pid), "cited_by_newer": f["cited_by_newer"]}
         for pid, f in fresh.items() if f.get("cited_by_newer")),
        key=lambda x: -x["cited_by_newer"])[:3]
    superseded_ids = list(dict.fromkeys(
        pid for pid, f in fresh.items() if f.get("superseded_by")))[:3]
    return {
        "n_papers": len(dated),
        "n_papers_undated": len(fresh) - len(dated),
        "years": [years[0], years[-1]] if years else None,
        "newer_cited": newer_cited,
        "superseded": [{"title": titles.get(pid, pid)} for pid in superseded_ids],
    }


def _judge_rule(hyp: dict, evidence: list[dict]) -> tuple[str, str, str]:
    """规则判定：图谱边优先（evidence 源），其次中性（rule 源），无证据 unverified。"""
    relations = {e.get("relation") for e in evidence if e.get("relation")}
    if "refutes" in relations or "supersedes" in relations:
        return "refuted", "evidence", "新证据与假设构成反驳/取代边"
    if "supports" in relations:
        return "supported", "evidence", "新证据与假设构成支持边"
    if evidence:
        return "neutral", "rule", "存在相关新证据但未构成判定边，待复核"
    return "unverified", "", "假设提出后暂无相关新证据"


_VERDICTS = ("supported", "refuted", "neutral")


def _judge_llm(hyp: dict, evidence: list[dict]) -> tuple[str, str, float, str] | None:
    """judge 路；离线/失败/非法 verdict 返回 None（调用方转规则路）。
    返回 (verdict, reasoning, confidence, prompt_version)。"""
    if not evidence or not llm.available():
        return None
    text, version = prompts.resolve("briefing", "system_brief", _BUILTIN_BRIEF)
    ev_txt = "\n".join(f"- [{e['source']}/{e['kind']}] {e['content'][:150]}" for e in evidence[:6])
    try:
        res = llm.chat(
            [{"role": "system", "content": text},
             {"role": "user", "content":
              f"<hypothesis>{hyp['content']}</hypothesis>\n"
              f"<evidence>\n{ev_txt}\n</evidence>"}],
            json_mode=True, max_tokens=300, module="briefing",
            audit_prompt=hyp["content"][:120], prompt_version=version)
    except Exception as e:  # noqa: BLE001 —— judge 失败转规则路
        log.warning("briefing judge 失败 → 规则路: %s", e)
        return None
    if not res.ok:                       # LLMResult 是 dict：.ok = bool(text)
        return None
    try:
        m = re.search(r"\{.*\}", res.get("text") or "", re.DOTALL)
        data = json.loads(m.group(0)) if m else {}
    except (ValueError, TypeError):
        return None
    verdict = data.get("verdict")
    if verdict not in _VERDICTS:
        return None
    conf = data.get("confidence")
    return verdict, str(data.get("reasoning") or "")[:160], \
        float(conf) if isinstance(conf, (int, float)) else 0.5, version


def _evidence_key(evidence: list[dict]) -> str:
    """证据指纹：来源 + 事件 id + 关系 + 内容。证据集不变，判定就不该变。"""
    raw = "\n".join(
        f"{e.get('source', '')}|{e.get('memory_id', '')}|{e.get('relation', '')}"
        f"|{e.get('content', '')}"
        for e in sorted(evidence, key=lambda e: (e.get("ts") or 0, str(e.get("memory_id")))))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _judge_cached(hyp: dict, evidence: list[dict]) -> tuple[str, str, str, float] | None:
    """judge 路 + 证据指纹缓存：同一假设在同一批证据（且同一版 prompt）上只调一次 LLM。

    此前简报缓存 TTL 300s 短于 worker 周期 600s，每轮预热都重判——同样的「假设 + 同一批
    证据」每 10 分钟送一次 LLM（审计表 briefing 模块累计 7749 次调用、约 940 次/天，
    是全系统最大的一笔 LLM 开销），且每次重判都可能把假设推成不可逆的终态。
    判定记录进 meta.judge（最近 5 次留档 meta.judge_history）。返回
    (verdict, "judge", reasoning, confidence)；无证据 / 不可用 / 失败返回 None。"""
    if not evidence or not llm.available():
        return None
    version = prompts.prompt_version("briefing", "system_brief")
    key = f"{version}:{_evidence_key(evidence)}"
    memo = (hyp.get("meta") or {}).get("judge") or {}
    if memo.get("key") == key and memo.get("verdict") in _VERDICTS:
        return memo["verdict"], "judge", str(memo.get("reasoning") or ""), \
            float(memo.get("confidence") or 0.5)
    judged = _judge_llm(hyp, evidence)
    if judged is None:
        return None
    verdict, reasoning, confidence, version = judged
    key = f"{version}:{_evidence_key(evidence)}"
    record = {"key": key, "verdict": verdict, "reasoning": reasoning,
              "confidence": round(confidence, 2), "at": time.time()}

    def _put(meta: dict) -> None:
        hist = meta.setdefault("judge_history", [])
        hist.append(record)
        del hist[:-5]
        meta["judge"] = record

    try:
        store.update_meta(hyp["id"], _put)
    except Exception as e:  # noqa: BLE001 —— 缓存写不进只影响下次是否重判
        log.info("judge 记录写入失败（不影响判定）: %s", type(e).__name__)
    return verdict, "judge", reasoning, confidence


def _apply_verdict_transition(hyp: dict, verdict: str, source: str = "evidence") -> list[str]:
    """判定为终态时推进 FSM（合法转移表强制；非法/已终态跳过——如实记 applied）。
    verdict_source 如实记：LLM 复核是 judge，图谱边才是 evidence。"""
    applied: list[str] = []
    if verdict not in ("supported", "refuted"):
        return applied
    try:
        if hyp["status"] == "proposed":
            store.transition(hyp["id"], "active",
                             why="出现相关新证据（简报复核触发）", verdict_source="evidence")
            applied.append("proposed→active")
        cur = store.get_event(hyp["id"]) or {}
        store.transition(hyp["id"], verdict,
                         why=f"简报复核判定 {verdict}",
                         verdict_source="judge" if source == "judge" else "evidence")
        applied.append(f"{cur.get('status')}→{verdict}")
    except store.FSMError as e:
        log.info("简报 FSM 转移跳过（非法/已终态）: %s", e)
    return applied


def build_brief(*, conversation_id: str = "", user_id: str = "local",
                now_ts: float | None = None, use_judge: bool = True) -> dict:
    """构建开场研究简报（extrapolation）。返回 items[]：每条 active/proposed/supported
    **本人**假设的当前判定 + 证据链（附 M 回放字段与 E# 引用），无证据标 unverified 不冒充。"""
    hyps = [h for h in store.list_own_events(kind="hypothesis", user_id=user_id, limit=100)
            if h["status"] in ACTIVE_STATUSES
            and (not conversation_id or h["conversation_id"] == conversation_id)]
    # 时效批处理（评审 D3）：所有假设的论文并集只做一次 freshness_for 与一次标题
    # 查询（此前逐假设两次全表查询 + 逐个画像——20 个假设就是 40+ 次查询）；
    # trace 回查按 thread_id 记忆化（同一会话一次构建只查一次）。
    papers_by_hyp: dict[str, list[dict]] = {}
    union: dict[str, dict] = {}
    trace_memo: dict[str, list[dict]] = {}
    for hyp in hyps:
        papers = _hypothesis_papers(hyp, trace_memo)
        papers_by_hyp[hyp["id"]] = papers
        for p in papers:
            union.setdefault(p["paper_id"], p)
    union_ids = list(union)
    fresh_map = _evidence_freshness_map(union_ids)
    titles = _paper_titles(list(fresh_map))
    items: list[dict] = []
    engine = "rule"
    for hyp in hyps:
        evidence = collect_new_evidence(hyp, user_id=user_id)
        judged = _judge_cached(hyp, evidence) if use_judge and llm.available() else None
        if judged:
            verdict, v_source, reasoning, confidence = judged
            engine = "judge"
        else:
            verdict, v_source, reasoning = _judge_rule(hyp, evidence)
            confidence = 1.0 if v_source == "evidence" else (0.3 if verdict == "neutral" else 0.0)
        transitions = _apply_verdict_transition(hyp, verdict, v_source) \
            if v_source in ("evidence", "judge") else []
        cur = store.get_event(hyp["id"]) or hyp
        item = {
            "hypothesis": {"id": hyp["id"], "content": hyp["content"],
                           "subject": hyp.get("subject") or "",
                           "status": cur["status"], "ts": hyp["ts"], "ts_iso": _iso(hyp["ts"]),
                           "conversation_id": hyp["conversation_id"], "turn": hyp["turn"],
                           "thread_id": hyp["thread_id"]},
            "verdict": verdict, "verdict_source": v_source,
            "reasoning": reasoning, "confidence": round(confidence, 2),
            "evidence": evidence, "transitions_applied": transitions,
        }
        # 时序生态（第 5 步）：证据时效行（只陈述事实；无清单/计算失败 → 字段缺省，
        # 前端行自动隐藏——旧会话回放零影响）。评审 D3：无 e_papers 且无被引用
        # 证据（回查为空）的假设不产出时效字段。
        fresh = _evidence_freshness(papers_by_hyp.get(hyp["id"]) or [], fresh_map, titles)
        if fresh:
            item["evidence_freshness"] = fresh
        items.append(item)
    # 终态假设摘要（被推翻/被取代的历史——信念演化史，THEANINE 前提）
    past = [h for h in store.list_own_events(kind="hypothesis", user_id=user_id, limit=100)
            if h["status"] in ("refuted", "superseded")]
    return {"generated_at": _iso(now_ts) if now_ts is not None else _iso(
                datetime.now(UTC).timestamp()),
            "engine": engine,
            "items": items,
            "past_hypotheses": [{"id": h["id"], "content": h["content"], "status": h["status"],
                                 "ts_iso": _iso(h["ts"])} for h in past[:10]],
            # ATLAS 漂移降级口径（r8）：文字提示，借思想非隐层干预（清单 §七.5）
            "drift_hint": drift.drift_hint(user_id=user_id),
            "meta": {"n_hypotheses": len(hyps), "n_items": len(items)}}


# ---------- 开场简报缓存（清单 §2.7：chat 开场零 LLM 阻塞直发） ----------
# key = user::conversation::memory_events 代数戳——事件增删自动失效（免 briefing↔store
# 循环依赖）；未命中时同步走规则路（毫秒级、零 LLM），LLM 可用则后台线程以 judge 重算
# 回填（最终一致）。P1 worker 接管预热后，此线程退化为兜底。
_BRIEF_CACHE: dict[str, tuple[float, dict]] = {}
_BRIEF_TTL_S = 300.0
# 缓存 key 带事件代数戳：每来一条新记忆就是一个新 key——只增不删的话进程跑得越久占得越多
_BRIEF_CACHE_MAX = 64
_brief_refreshing: set[str] = set()
_brief_refresh_lock = threading.Lock()


def _cache_generation() -> int:
    rows = db_query("SELECT COUNT(*) AS c FROM memory_events")
    return int(rows[0]["c"]) if rows else 0


def cached_brief(*, conversation_id: str = "", user_id: str = "local") -> dict:
    """chat 开场直发用：TTL + 代数戳缓存；空简报返回 {"empty": True}（前端不渲染卡片）。"""
    key = f"{user_id}::{conversation_id}::{_cache_generation()}"
    now = time.time()
    hit = _BRIEF_CACHE.get(key)
    if hit and now - hit[0] < _BRIEF_TTL_S:
        return hit[1]
    brief = build_brief(conversation_id=conversation_id, user_id=user_id, use_judge=False)
    if not brief["items"] and not brief["past_hypotheses"]:
        brief = {"empty": True, "generated_at": _iso(now)}
    # 先清过期项，仍满则淘汰最旧：容量有界
    if len(_BRIEF_CACHE) >= _BRIEF_CACHE_MAX:
        for k, (ts, _v) in list(_BRIEF_CACHE.items()):
            if now - ts >= _BRIEF_TTL_S:
                _BRIEF_CACHE.pop(k, None)
        while len(_BRIEF_CACHE) >= _BRIEF_CACHE_MAX:
            _BRIEF_CACHE.pop(next(iter(_BRIEF_CACHE)))
    _BRIEF_CACHE[key] = (now, brief)
    # judge 回填单飞：同一 key 已在回填就不再起线程——记忆刚写入后连发几问，
    # 否则每问各起一条线程、各自把全部假设送 LLM 判一遍
    spawn = False
    if llm.available():
        with _brief_refresh_lock:
            if key not in _brief_refreshing:
                _brief_refreshing.add(key)
                spawn = True
    if spawn:
        threading.Thread(target=_refresh_with_judge, args=(key, conversation_id, user_id),
                         daemon=True, name="brief-judge-refresh").start()
    return brief


def _refresh_with_judge(key: str, conversation_id: str, user_id: str) -> None:
    """judge 重算回填（后台，不阻塞开场；失败静默保留规则版）。"""
    try:
        brief = build_brief(conversation_id=conversation_id, user_id=user_id)
        if not brief["items"] and not brief["past_hypotheses"]:
            brief = {"empty": True, "generated_at": _iso(time.time())}
        _BRIEF_CACHE[key] = (time.time(), brief)
    except Exception as e:  # noqa: BLE001 —— 缓存刷新失败不影响已下发内容
        log.warning("简报 judge 回填失败: %s", type(e).__name__)
    finally:
        with _brief_refresh_lock:
            _brief_refreshing.discard(key)
