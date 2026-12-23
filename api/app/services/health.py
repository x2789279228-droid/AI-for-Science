"""结果健康评分卡（GET /api/health-report）聚合逻辑 —— R4 自 api_routes/ 迁入 services 层。

职责：聚合最近 7 天本机运行轨迹（trace_events / jobs / qa_logs / papers / dedup_alerts）
与最新离线金标（docs/acceptance），产出 7 个固定权重子分（缺测不重归一化）+ 逐维度明细
披露。api_routes/health_report.py 保留薄 re-export；被多端点共用的 resolve_paper_data
以参数注入（调用时解析 routes 全局名，测试 patch 依旧生效）。

拆分约定：build_health_report 只做编排；各维度聚合拆成独立 _aggregate_* / _parse_quality /
_performance / _data_hygiene 函数——各自只读自己的表、可单独测试；计分与封顶是纯函数
（_compose / _caps / _sensitivity），不起服务即可单测。

2026-12-22 口径修订（健康中心核实，逐条见 docs/api.md）：
- 维度：回答覆盖（运行时）→ 弃权质量（离线金标 abstain_ood / abstain_in_corpus 取弱者，10%）；
  性能权重 15% → 10%。运行时的回答覆盖只披露不计分——拒答不进任何分母，答得诚实不再扣分。
- 可靠性分单位：问答成功率与任务成功率各算各的、取弱者（木桶）；批量导入不再稀释问答样本。
- 回答可信：L4 语义判定缺席（semantic_status=unchecked）的论断保持原状态但单独披露，占比
  超阈值封顶——judge 缺席不让可信度虚高，也不把 L2/L3 的真实校验抹成 0。
- 解析失败只在解析质量扣一次（页数加权质量 × 解析成功率）；数据卫生只管去重积压。
- 金标按文件内部 time 排序；门禁取最新**全量**轮次（profile≠fast 且 generative 非空），
  检索 / 弃权各取拥有该指标的最新轮次；无金标封顶 0.75（未校验 ≠ 免检）。
- 分级封顶取最小值并逐条披露；窗口内或金标出现非法引用 → 置灰不出总分。
- 当日快照 upsert 到 health_snapshots（health_snapshots.record），响应带近 30 天 history。
"""
from __future__ import annotations

import json
import math
import time
from pathlib import Path
from typing import Any

from .. import cache, db, trace_store
from . import health_snapshots

_HEALTH_WINDOW_DAYS = 7           # 统计窗口（天）
_HEALTH_MIN_TRACES = 30           # 最小生产样本量；不足时不出总分
_HEALTH_TEST_PREFIXES = (         # 评测/测试轨迹前缀：不计入生产健康分
    "kappa_", "gold_", "bench_", "e2e_", "test_", "demo_",
    "smoke_", "dbg_", "fanout_", "probe", "pytest", "rawsse-test-",
)
_HEALTH_WEIGHTS = {               # 固定权重：缺失维度按 0 计，不做重归一化
    "reliability": 0.20,
    "grounded": 0.20,
    "abstention": 0.10,           # 离线金标
    "retrieval": 0.15,            # 离线金标
    "parse": 0.15,
    "performance": 0.10,
    "data_health": 0.10,
}
_OFFLINE_DIMS = ("abstention", "retrieval")   # 取值来自离线金标而非运行时（页面标「离线」）
_HEALTH_MIN_PERF = 20             # 性能最小样本（不足 → 不出达标率与分位数）
# 性能达标线（整轮耗时 = runner t0 → final，含规划/工具/校验/深度思考）：典型回答 20s、
# 深度思考 60s。沿用原分段线的拐点（p50 零点 20s；p95 满分 25s 与零点 100s 之间取 60s），
# 不随近期数据放松——近 30 天达标率 0.39 / 0.79 低于 90 天的 0.84 / 0.94，是真实信号。
_HEALTH_SLO_MS = (20_000, 60_000)
_HEALTH_MIN_UNIT = 5              # 可靠性分单位：驱动项样本低于此值时在公式里注明「单样本」
_HEALTH_UNCHECKED_CAP_RATIO = 0.20   # unchecked 占判定论断比例超过 → 封顶
_HEALTH_GROUND_FLOOR = 0.70       # 回答可信低于 → 封顶
_HEALTH_ABSTAIN_FLOOR = 0.80      # 离线 abstain_in_corpus 低于 → 封顶（与 eval_gold 门禁同值）
_HEALTH_REFUSAL_FLAG = 0.50       # 拒答率超过 → 标警（全拒答刷分由离线 abstain 门禁兜底）
_HEALTH_GOLD_STALE_DAYS = 30      # 金标超过 N 天 → 标 gold_stale
_CAP = {                          # 封顶值：多条同时触发取最小
    "unvalidated": 0.75,          # 无离线金标
    "partial_validation": 0.90,   # 只有窄口径轮次
    "gates_failed": 0.90,         # 全量轮次 gates 未全过
    "grounded_below_floor": 0.80,
    "abstain_in_corpus_below_floor": 0.85,
    "semantic_judge_absent": 0.90,
}
_DELIVERABLE_KEYS = ("chart_spec", "graph_data", "outline", "compare_table", "memory_anchors")
_ABSTAIN_LABEL = {"abstain_ood": "域外拒答率", "abstain_in_corpus": "库内不可答拒答率"}
_UNIT_LABEL = {"answer": "问答", "task": "任务"}
_DIM_LABEL = {"reliability": "可靠性", "grounded": "回答可信", "abstention": "弃权质量",
              "retrieval": "检索质量", "parse": "解析质量", "performance": "性能",
              "data_health": "数据卫生"}


def _clamp01(x: float) -> float:
    return round(max(0.0, min(1.0, x)), 4)


def _wilson_ci(k: int, n: int, z: float = 1.96) -> list[float] | None:
    """比例指标的 Wilson 置信区间（小样本不虚高）。"""
    if n <= 0:
        return None
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return [round(max(0.0, centre - half), 4), round(min(1.0, centre + half), 4)]


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _is_production_thread(thread_id: str) -> bool:
    """健康分只统计本机运行轨迹：排除离线评测/测试 thread 前缀（无外部用户，如实口径）。"""
    return bool(thread_id) and not thread_id.startswith(_HEALTH_TEST_PREFIXES)


def _percentile(sorted_vals: list[float], p: float) -> float:
    """最近秩百分位（输入需升序；p∈(0,1]）。"""
    if not sorted_vals:
        return 0.0
    idx = max(0, min(len(sorted_vals) - 1, math.ceil(p * len(sorted_vals)) - 1))
    return float(sorted_vals[idx])


def _acceptance_dir() -> Path:
    """docs/acceptance 定位（宿主机=仓库根；容器=compose 只读挂载 /app/docs）。
    向上逐级探测而非固定 parents[N]——两种布局零配置生效。"""
    here = Path(__file__).resolve()
    for base in here.parents[:6]:
        cand = base / "docs" / "acceptance"
        if cand.is_dir():
            return cand
    return here.parents[3] / "docs" / "acceptance"


def _gold_time(data: dict, path: Path) -> float:
    """金标时刻：优先文件内 time（评测落盘时刻），缺失/不可解析才回退文件 mtime——
    复制 / 恢复 / checkout 都会改 mtime，按 mtime 排序会把旧轮次排到最新。"""
    s = str(data.get("time") or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return time.mktime(time.strptime(s, fmt))
        except ValueError:
            continue
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


_gold_cache = cache.TTLCache(maxsize=1, ttl=60.0)


def _gold_entries() -> list[tuple[str, dict, float]]:
    """docs/acceptance 下全部 eval_gold.json → [(轮次名, 内容, 时刻)]，按时刻倒序。
    解析结果缓存 60s：单文件最大 2MB、共 40 个，旧实现每次请求全量解析两遍。"""
    def _build() -> list[tuple[str, dict, float]]:
        acc = _acceptance_dir()
        out: list[tuple[str, dict, float]] = []
        for p in list(acc.glob("*/eval_gold.json")) + list(acc.glob("*/*/eval_gold.json")):
            if not p.is_file():
                continue
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict):
                out.append((p.parent.name, data, _gold_time(data, p)))
        out.sort(key=lambda t: t[2], reverse=True)
        return out
    try:
        return _gold_cache.get_or_build("gold_entries", _build)[0]
    except Exception:  # noqa: BLE001 —— 容器内无 docs 目录等场景降级
        return []


def _latest_eval_gold() -> tuple[str, dict] | None:
    """最新一轮金标（任何口径；测试 patch 点）。是否全量由 _gold_scope 判、取舍在 _select_gold。"""
    entries = _gold_entries()
    return (entries[0][0], entries[0][1]) if entries else None


def _gold_scope(data: dict) -> str:
    """full = 全量轮次（profile≠fast 且跑过判卷段：generative 非空）；partial = 窄口径
    （--profile fast 只守检索线；--only 分批跑 generative 为空）。"""
    if data.get("profile") == "fast":
        return "partial"
    gen = data.get("generative")
    return "full" if isinstance(gen, dict) and gen else "partial"


def _recall_of(data: dict) -> tuple[float | None, str | None]:
    """独立检索信号：优先核心题库 recall@5（题多、类别全），回退旧口径 recall@5。"""
    core = data.get("core_retrieval")
    overall = core.get("overall") if isinstance(core, dict) else None
    v = _num(overall.get("recall_at5")) if isinstance(overall, dict) else None
    if v is not None:
        return v, "core_recall_at5"
    v = _num(data.get("recall_at5"))
    return (v, "recall_at5") if v is not None else (None, None)


def _abstain_of(data: dict) -> dict:
    """弃权质量原始值：域外 / 库内不可答两类的规则如实拒答率 + 逐题计数（给 Wilson CI）。
    abstain_ood 缺失时回退顶层 refusal_accuracy——与 eval_gold.py 的门禁同一回退。"""
    core = data.get("core_answer")
    rates = (core.get("abstain_rule_rates") or {}) if isinstance(core, dict) else {}
    rows = core.get("judge_rows") if isinstance(core, dict) else None
    out: dict[str, Any] = {
        "abstain_ood": _num(rates.get("abstain_ood")),
        "abstain_in_corpus": _num(rates.get("abstain_in_corpus")),
        "counts": {},
    }
    if out["abstain_ood"] is None:
        out["abstain_ood"] = _num(data.get("refusal_accuracy"))
    for cat in ("abstain_ood", "abstain_in_corpus"):
        flags = [bool(r.get("rule_honest")) for r in (rows or [])
                 if isinstance(r, dict) and r.get("category") == cat and "rule_honest" in r]
        out["counts"][cat] = (sum(flags), len(flags))
    return out


def _select_gold(now: float | None = None) -> dict:
    """离线金标选取：门禁取最新**全量**轮次，检索 / 弃权各取拥有该指标的最新轮次。"""
    now = time.time() if now is None else now
    offline: dict[str, Any] = {"available": False, "validation": "none"}
    latest = _latest_eval_gold()
    if not latest:
        return offline
    rest = [(name, d) for name, d, _ts in _gold_entries() if d is not latest[1]]
    cands = [latest] + rest
    gates = latest if _gold_scope(latest[1]) == "full" else \
        next((c for c in rest if _gold_scope(c[1]) == "full"), latest)
    round_name, egr = gates
    scope = _gold_scope(egr)
    gen = egr.get("generative") or {}
    g = egr.get("gates") or {}
    gates_total = len(g)
    gates_failed = [k for k, v in g.items() if not v]
    ts = _gold_time(egr, Path())
    age_days = round((now - ts) / 86400, 1) if ts > 0 else None
    offline.update({
        "available": True, "round": round_name,
        "date": str(egr.get("time", ""))[:10],
        "profile": egr.get("profile") or ("full" if scope == "full" else "partial"),
        "scope": scope, "validation": scope,     # full | partial（无金标 = none）
        "git_head": egr.get("git_head") or "", "age_days": age_days,
        "stale": age_days is not None and age_days > _HEALTH_GOLD_STALE_DAYS,
        "gates_passed": gates_total - len(gates_failed), "gates_total": gates_total,
        "gates_failed": gates_failed,
        "invalid_citation_count": int(_num(egr.get("invalid_citation_count")) or 0),
        "hallucination_rate": gen.get("hallucination_rate"),
        "supported_ratio": gen.get("supported_ratio"),
        "anchor_precision": gen.get("anchor_precision"),
        "quote_unverified_rate": gen.get("quote_unverified_rate"),
        "recall_at5": egr.get("recall_at5"),
        "mrr_at5": egr.get("mrr_at5"),
        "refusal_accuracy": egr.get("refusal_accuracy"),
    })
    # 检索 / 弃权本身是单项指标，窄口径轮次同样有效：取拥有该指标的最新一轮
    for name, d in cands:
        value, source = _recall_of(d)
        if value is not None:
            offline["retrieval"] = {"round": name, "date": str(d.get("time", ""))[:10],
                                    "value": value, "source": source}
            break
    for name, d in cands:
        ab = _abstain_of(d)
        if ab["abstain_ood"] is not None or ab["abstain_in_corpus"] is not None:
            offline["abstention"] = {"round": name, "date": str(d.get("time", ""))[:10],
                                     "git_head": d.get("git_head") or "", **ab}
            break
    return offline


# ---------- 维度聚合 helpers（各 helper 只读自己的表，可单独测试） ----------


def _trace_rows(cutoff: float) -> list:
    """① 生产轨迹窗口行：最近 7 天 trace_events，排除评测/测试 thread 前缀。"""
    return [r for r in db.query(
        "SELECT thread_id, status, events_json, updated_at FROM trace_events "
        "WHERE updated_at >= ? ORDER BY updated_at DESC", (cutoff,))
        if _is_production_thread(str(r["thread_id"] or ""))]


def _aggregate_traces(rows: list) -> dict:
    """① 逐 trace 聚合：结局分类 / plan-replan / verifier 末次裁决 / claims 四态 + 语义判定。

    - verifier 每 trace 取末次裁决（避免重试加权）；
    - 失败 trace 是否「可恢复中断」看**最后一个** final 的 resumable：恢复 worker 重试耗尽后
      runner 写 resumable=false（resume_exhausted），此时是永久失败、计入可靠性失败——
      取「任一 final 可恢复」会把重试耗尽的失败算成中断；
    - 结局四分类（互斥）：refused 拒答（含「无证据→明确拒答」）/ answered 有回答文本、claims
      或交付物 / failed_final 终态失败 / empty 完成却什么都没答出；running 与可恢复中断
      是「尚无结局」，只披露；
    - v_streak = 自最近一次 verifier 失败以来的连续通过轮数（时间序）。
    """
    claims = {"supported": 0, "needs_check": 0, "unsupported": 0, "absent": 0}
    modes: dict[str, int] = {}
    verifier_pass = verifier_fail = plans = replans = 0
    failed_traces = resumable_traces = running = 0
    answered = refusals = empty = 0
    unchecked = unchecked_supported = judge_skipped = invalid_citation = unknown_status = 0
    failed_thread_ids: list[str] = []
    last_fail_ts = None        # 最近一次 verifier 失败时刻（连续通过轮数的锚点）
    v_streak = 0               # 该失败之后的连续通过轮数
    parsed: list[tuple[object, list]] = []   # (row, events)——events_json 每行只解析一次（审查批 #17）
    # P10 追加式账本：base(events_json) + 未合并行 = 完整事件流（行缺失即空，兼容手播行）
    extras = trace_store.load_extra_events([str(r["thread_id"] or "") for r in rows])
    for r in rows:
        try:
            events = json.loads(r["events_json"] or "[]")
        except ValueError:
            events = []
        events.extend(extras.get(str(r["thread_id"] or ""), []))
        parsed.append((r, events))
        finals = [(e.get("data") or {}) for e in events
                  if isinstance(e, dict) and e.get("kind") == "final"]
        final = finals[-1] if finals else {}
        status = r["status"]
        mode = final.get("mode") or ("refusal" if final.get("refusal") else "none")
        modes[mode] = modes.get(mode, 0) + 1
        cs = final.get("claims") or []
        has_payload = bool(cs) or any(k in final for k in _DELIVERABLE_KEYS)
        if status == "failed":
            if final.get("resumable") is True:
                resumable_traces += 1   # 可恢复中断：断点可续跑，不计可靠性失败
            else:
                failed_traces += 1
                failed_thread_ids.append(str(r["thread_id"] or ""))
        elif status == "running":
            running += 1
        elif mode == "refusal" or (mode == "none" and not has_payload):
            refusals += 1
        elif (final.get("answer") or "").strip() or has_payload:
            answered += 1
        else:
            empty += 1
        guards = [str(x) for x in (final.get("guardrails") or [])]
        if any(g.startswith(("semantic_judge_off", "semantic_judge_skipped")) for g in guards):
            judge_skipped += 1
        if any(g.startswith("invalid_citation") for g in guards):
            invalid_citation += 1
        verdict = None
        for e in events:
            if not isinstance(e, dict):
                continue
            if e.get("kind") == "plan":
                plans += 1
                if (e.get("data") or {}).get("round", 1) > 1:
                    replans += 1
            elif e.get("kind") == "verifier":
                verdict = (e.get("data") or {}).get("verdict")
        if verdict == "pass":
            verifier_pass += 1
        elif verdict is not None:
            verifier_fail += 1
            ts = float(r["updated_at"] or 0)
            if last_fail_ts is None or ts > last_fail_ts:
                last_fail_ts = ts
        for c in cs:
            k = c.get("status")
            if k in claims:
                claims[k] += 1
            else:
                unknown_status += 1
            if k in ("supported", "needs_check") and c.get("semantic_status") == "unchecked":
                unchecked += 1
                if k == "supported":
                    unchecked_supported += 1
    # 连续通过轮数（时间序）：自最近一次 verifier 失败以来的全部通过轮（复用已解析 events）
    if last_fail_ts is not None:
        for _r, events in parsed:
            v2 = next(((e.get("data") or {}).get("verdict") for e in reversed(events)
                       if isinstance(e, dict) and e.get("kind") == "verifier"), None)
            if v2 == "pass" and float(_r["updated_at"] or 0) > last_fail_ts:
                v_streak += 1
    return {
        "n_traces": len(rows), "claims": claims, "modes": modes,
        "verifier_pass": verifier_pass, "verifier_fail": verifier_fail,
        "plans": plans, "replans": replans,
        "failed_traces": failed_traces, "resumable_traces": resumable_traces, "running": running,
        "failed_thread_ids": failed_thread_ids,
        "answered": answered, "refusals": refusals, "empty": empty, "v_streak": v_streak,
        "unchecked": unchecked, "unchecked_supported": unchecked_supported,
        "judge_skipped": judge_skipped, "invalid_citation": invalid_citation,
        "unknown_claim_status": unknown_status,
        "judged": claims["supported"] + claims["needs_check"] + claims["unsupported"],
    }


def _aggregate_jobs_llm(cutoff: float) -> dict:
    """② 任务失败分类 + LLM 错误率（窗口内）。

    失败分类（Round6 可信度修复）：cancelled（用户主动取消）、运维事件
    （server restarted / 重解析超时被取消）不算可靠性失败——只有真实执行
    失败（解析/索引/生成异常）进任务成功率分母；LLM 错误只作展示与审计。
    """
    jrows = db.query("SELECT status, message FROM jobs WHERE created_at >= ?", (cutoff,))
    jobs_total = len(jrows)
    jobs_cancelled = jobs_infra = 0
    jobs_failed = 0
    for r in jrows:
        if r["status"] in ("cancelled", "cancel_requested"):
            jobs_cancelled += 1
        elif r["status"] in ("error", "failed"):
            msg = (r["message"] or "").lower()
            if "server restarted" in msg or "取消" in (r["message"] or ""):
                jobs_infra += 1
            else:
                jobs_failed += 1
    llm_rows = db.query(
        "SELECT COUNT(*) c FROM qa_logs WHERE ts >= ?", (cutoff,))[0]["c"]
    llm_errors = db.query(
        "SELECT COUNT(*) c FROM qa_logs WHERE ts >= ? "
        "AND guardrail LIKE 'llm_error:%'", (cutoff,))[0]["c"]
    return {"jobs_total": jobs_total, "jobs_cancelled": jobs_cancelled,
            "jobs_infra": jobs_infra, "jobs_failed": jobs_failed,
            "llm_rows": llm_rows, "llm_errors": llm_errors,
            "llm_error_rate": _clamp01(llm_errors / llm_rows) if llm_rows else None}


def _parse_quality(resolve_paper_data) -> dict:
    """③ 解析质量：页数加权质量均值 × 解析成功率；质量元数据覆盖率只披露（软门）。
    缺测=0，不假装健康。"""
    papers = db.query(
        "SELECT id, title, page_count, docir_path FROM papers WHERE docir_path!=''")
    quality_by_paper: list[tuple[int, float, str, str]] = []
    cov_vals: list[float] = []
    ref_vals: list[float] = []
    scanned = parse_fail = 0
    page_total = 0
    failed_ids: list[str] = []
    for pr in papers:
        pages = int(pr["page_count"] or 0) or 1
        page_total += pages
        try:
            data = resolve_paper_data(pr["id"])
        except Exception:  # noqa: BLE001 —— 单篇 DocIR 异常不阻塞整体
            parse_fail += 1
            failed_ids.append(str(pr["id"]))
            continue
        if not data:
            parse_fail += 1
            failed_ids.append(str(pr["id"]))
            continue
        q = (data.get("meta") or {}).get("quality") or {}
        vals: list[float] = []
        if isinstance(q.get("text_coverage"), (int, float)):
            vals.append(float(q["text_coverage"]))
            cov_vals.append(float(q["text_coverage"]))
        if isinstance(q.get("reference_parse_rate"), (int, float)):
            vals.append(float(q["reference_parse_rate"]))
            ref_vals.append(float(q["reference_parse_rate"]))
        if q.get("scanned_ratio") and float(q["scanned_ratio"]) > 0.5:
            scanned += 1
        if vals:
            quality_by_paper.append(
                (pages, sum(vals) / len(vals), str(pr["id"]), str(pr["title"] or "")))
    weight_sum = sum(w for w, _q, _i, _t in quality_by_paper)
    page_weighted = (sum(w * v for w, v, _i, _t in quality_by_paper) / weight_sum
                     if weight_sum else None)
    quality_coverage = len(quality_by_paper) / len(papers) if papers else None
    mean_text_coverage = sum(cov_vals) / len(cov_vals) if cov_vals else None
    mean_ref_parse = sum(ref_vals) / len(ref_vals) if ref_vals else None
    parse_success = (1 - parse_fail / len(papers)) if papers else None
    parse_value = None
    if page_weighted is not None and parse_success is not None:
        parse_value = _clamp01(page_weighted * parse_success)
    # offenders：解析最差 3 篇（同分按页数多者优先）+ 解析失败（最多 3 个 id）
    worst = [{"id": i, "title": t[:40], "quality": round(v, 3), "pages": w}
             for w, v, i, t in sorted(quality_by_paper, key=lambda x: (x[1], -x[0]))[:3]]
    parse = None
    if papers:
        parse = {
            "value": parse_value,
            "page_weighted": _clamp01(page_weighted) if page_weighted is not None else None,
            "parse_success": _clamp01(parse_success) if parse_success is not None else None,
            "quality_coverage": (_clamp01(quality_coverage)
                                 if quality_coverage is not None else None),
            "mean_text_coverage": (_clamp01(mean_text_coverage)
                                   if mean_text_coverage is not None else None),
            "mean_ref_parse": _clamp01(mean_ref_parse) if mean_ref_parse is not None else None,
            "papers_with_quality": len(quality_by_paper),
            "papers_total": len(papers),
            "scanned_papers": scanned,
            "parse_fail": parse_fail,
            "failed_ids": failed_ids[:3],
            "worst_papers": worst,
            "page_total": page_total,
        }
    return {"papers": papers, "parse": parse, "parse_value": parse_value,
            "page_weighted": page_weighted, "parse_success": parse_success,
            "mean_text_coverage": mean_text_coverage,
            "mean_ref_parse": mean_ref_parse,
            "quality_by_paper": quality_by_paper,
            "failed_ids": failed_ids, "worst_papers": worst,
            "scanned": scanned, "parse_fail": parse_fail}


_parse_cache = cache.TTLCache(maxsize=2, ttl=300.0)


def _cached_parse_quality(resolve_paper_data) -> dict:
    """解析质量缓存：逐篇 resolve DocIR 是报告里最重的一步，而它只随库变化——
    键含 data_revision（上传/重解析/删除即失效），TTL 只兜底。"""
    return _parse_cache.get_or_build(
        cache.rev_key("health_parse"), lambda: _parse_quality(resolve_paper_data))[0]


def _retrieval_dense() -> dict:
    """③′ 检索健康（仅披露不计分）：dense 向量覆盖率。

    BM25 对纯中文查询零召回，dense 是中文维度唯一检索通道；入库时 embedding
    失败会让整篇 vec IS NULL 且无任何告警——静默损伤必须变成可见指标。
    """
    dense_cov = None
    dense_papers_low = []
    try:
        cov_rows = db.query(
            "SELECT p.id, COUNT(c.id) n, "
            "SUM(CASE WHEN c.vec IS NOT NULL THEN 1 ELSE 0 END) v "
            "FROM papers p JOIN chunks c ON c.paper_id=p.id "
            "WHERE p.docir_path!='' GROUP BY p.id HAVING n>0")
        if cov_rows:
            tot = sum(r["n"] for r in cov_rows)
            have = sum(r["v"] or 0 for r in cov_rows)
            dense_cov = round(have / tot, 3) if tot else None
            dense_papers_low = [r["id"][:16] for r in cov_rows
                                if tot and (r["v"] or 0) < r["n"]]
    except Exception:  # noqa: BLE001 —— 指标披露失败不影响健康报告
        dense_cov = None
    return {
        "dense_vec_coverage": dense_cov,
        "papers_missing_vec": len(dense_papers_low),
        "note": "BM25 纯中文零召回——dense 是中文检索唯一通道；覆盖率<1 的论文中文提问检索降级",
        "healthy": dense_cov is not None and dense_cov >= 0.95,
    }


def _memory_disclosure() -> dict | None:
    """模块七记忆子系统只读披露（不入 7 子分权重；披露失败不影响健康报告）。"""
    try:
        mem_total = db.query("SELECT COUNT(*) c FROM memory_events")[0]["c"]
        mem_hyp = db.query(
            "SELECT COUNT(*) c FROM memory_events WHERE kind='hypothesis'")[0]["c"]
        mem_hyp_active = db.query(
            "SELECT COUNT(*) c FROM memory_events WHERE kind='hypothesis' "
            "AND status IN ('proposed','active')")[0]["c"]
        mem_edges = db.query(
            "SELECT COUNT(*) c FROM memory_edges WHERE status='active'")[0]["c"]
        mem_stale = db.query(
            "SELECT COUNT(*) c FROM memory_events "
            "WHERE status IN ('superseded','refuted')")[0]["c"]
        mem_llm = db.query(
            "SELECT COUNT(*) c FROM memory_events WHERE source='llm'")[0]["c"]
        return {
            "events": mem_total,
            "hypotheses": mem_hyp,
            "hypotheses_active": mem_hyp_active,
            "active_edges": mem_edges,
            "stale_events": mem_stale,
            "llm_extract_share": round(mem_llm / mem_total, 3) if mem_total else None,
            "note": "记忆子系统只读披露（模块七，不入 7 子分权重）；"
                    "抽取 LLM 占比低 = 规则兜底口径在生效（如实呈现）",
            "healthy": mem_total > 0,
        }
    except Exception:  # noqa: BLE001 —— 指标披露失败不影响健康报告
        return None


def _performance(cutoff: float) -> dict:
    """④ 性能：窗口内问答整轮耗时的 SLO 达标率 + p50/p95（展示；样本 <20 不出分）。"""
    lat_rows = db.query(
        "SELECT latency_ms FROM qa_logs WHERE ts >= ? "
        "AND module IN ('qa', 'chat') AND latency_ms > 0 ORDER BY latency_ms", (cutoff,))
    lat = [float(r["latency_ms"]) for r in lat_rows]
    n = len(lat)
    enough = n >= _HEALTH_MIN_PERF
    p50 = _percentile(lat, 0.50) if enough else None
    p95 = _percentile(lat, 0.95) if enough else None
    avg_lat = sum(lat) / n if n else 0.0
    slo_typ, slo_deep = _HEALTH_SLO_MS
    within_typ = sum(1 for v in lat if v <= slo_typ)
    within_deep = sum(1 for v in lat if v <= slo_deep)
    performance = (0.5 * within_typ + 0.5 * within_deep) / n if enough else None
    # 每模式 SLO（Round6-P1）：专业/普通文档延迟分列（qa_logs.doc_mode，
    # runner 线程内落库）；样本 <10 条的模式不出分位数，如实标注
    perf_by_mode: dict[str, list] = {}
    for mrow in db.query(
            "SELECT COALESCE(NULLIF(doc_mode,''),'unknown') AS dm, latency_ms "
            "FROM qa_logs WHERE ts >= ? "
            "AND module IN ('qa', 'chat') AND latency_ms > 0", (cutoff,)):
        perf_by_mode.setdefault(mrow["dm"], []).append(float(mrow["latency_ms"]))
    mode_slo = {dm: {"n": len(v),
                     "p50_ms": int(_percentile(sorted(v), 0.50)) if len(v) >= 10 else None,
                     "p95_ms": int(_percentile(sorted(v), 0.95)) if len(v) >= 10 else None}
                for dm, v in perf_by_mode.items()}
    # offenders：最慢 3 个请求（问题前 40 字）
    slowest = [{"q": str(r["question"] or "")[:40], "ms": int(float(r["latency_ms"]))}
               for r in db.query(
                   "SELECT question, latency_ms FROM qa_logs WHERE ts >= ? "
                   "AND module IN ('qa', 'chat') AND latency_ms > 0 "
                   "ORDER BY latency_ms DESC LIMIT 3", (cutoff,))]
    # 合并区间：两条达标率各取 97.5%（Bonferroni，z=2.2414）再加权——合计仍是 95% 区间
    ci_typ = _wilson_ci(within_typ, n, z=2.2414) if enough else None
    ci_deep = _wilson_ci(within_deep, n, z=2.2414) if enough else None
    ci = ([round(0.5 * ci_typ[0] + 0.5 * ci_deep[0], 4),
           round(0.5 * ci_typ[1] + 0.5 * ci_deep[1], 4)] if ci_typ and ci_deep else None)
    return {"lat": lat, "p50": p50, "p95": p95, "avg_lat": avg_lat,
            "performance": performance, "mode_slo": mode_slo,
            "within": (within_typ, within_deep), "ci": ci, "slowest": slowest}


def _data_hygiene(cutoff: float) -> dict:
    """⑤ 数据卫生：只管陈旧去重积压（新鲜 pending 属正常待办不扣分）。

    解析失败归解析质量一处扣（此前这里再乘一次 parse_ok = 双重扣分）；无预警 = 无积压 = 1.0。
    dedup_alerts.status 落的是决策原值 cover/keep/coexist（dedup._DECISIONS），报告键沿用
    covered/kept/coexisted——两种拼写都认，否则「保留」恒为 0。"""
    dedup_rows = db.query("SELECT status, COUNT(*) c FROM dedup_alerts GROUP BY status")
    dedup = {r["status"]: r["c"] for r in dedup_rows}
    dedup_total = sum(dedup.values())
    stale_pending = db.query(
        "SELECT COUNT(*) c FROM dedup_alerts WHERE status='pending' "
        "AND created_at < ?", (cutoff,))[0]["c"]
    return {"value": _clamp01(1.0 - (stale_pending / dedup_total if dedup_total else 0.0)),
            "dedup": dedup, "dedup_total": dedup_total,
            "dedup_pending": dedup.get("pending", 0),
            "stale_pending": stale_pending,
            "covered": dedup.get("covered", dedup.get("cover", 0)),
            "kept": dedup.get("kept", dedup.get("keep", 0)),
            "coexisted": dedup.get("coexisted", dedup.get("coexist", 0))}


# ---------- 计分 / 封顶（纯函数） ----------


def _compose(scores: dict, weights: dict | None = None) -> dict:
    """组合层：固定权重加权和（缺失维度按 0 计、不重归一化）+ 覆盖率披露。
    q_obs = 只在观测到的维度上算的质量；coverage = 观测到的权重占比。"""
    w = weights or _HEALTH_WEIGHTS
    observed = round(sum(s["weight"] for s in scores.values()), 4)
    runtime_total = round(sum(s["value"] * s["weight"] for s in scores.values()), 4)
    return {"runtime_total": _clamp01(runtime_total), "coverage": observed,
            "q_obs": _clamp01(runtime_total / observed) if observed else None,
            "missing": [k for k in w if k not in scores]}


def _sensitivity(scores: dict, perturbation: float = 0.05,
                 weights: dict | None = None) -> float | None:
    """权重敏感性：逐个维度权重 ±perturbation（相对）后重新归一化，总分的最大偏移。
    结论对权重不敏感 = 扰动后总分变化很小（答辩可讲）。"""
    w = weights or _HEALTH_WEIGHTS
    total_w = sum(w.values())
    if not total_w or not scores:
        return None
    base = sum(s["value"] * s["weight"] for s in scores.values()) / total_w
    max_delta = 0.0
    for k, wk in w.items():
        v = scores.get(k, {}).get("value", 0.0)
        for factor in (1 + perturbation, 1 - perturbation):
            w2 = wk * factor
            t2 = (base * total_w - v * wk + v * w2) / (total_w - wk + w2)
            max_delta = max(max_delta, abs(t2 - base))
    return round(max_delta, 4)


def _caps(offline: dict, scores: dict) -> list[dict]:
    """封顶清单（纯函数）：外部校准 + 分级封顶，同时触发取最小值。"""
    caps: list[dict] = []
    validation = offline.get("validation")
    if validation == "none":
        caps.append({"key": "unvalidated", "value": _CAP["unvalidated"],
                     "reason": "无离线金标：总分未经独立校验，封顶 75"})
    elif validation == "partial":
        caps.append({"key": "partial_validation", "value": _CAP["partial_validation"],
                     "reason": f"只有窄口径金标（{offline.get('round', '')}）："
                               "安全类门禁未检验，封顶 90"})
    elif offline.get("gates_failed"):
        caps.append({"key": "gates_failed", "value": _CAP["gates_failed"],
                     "reason": "最新全量金标 gates 未全过（"
                               + "、".join(offline["gates_failed"]) + "），封顶 90"})
    grounded = scores.get("grounded")
    if grounded and grounded["value"] < _HEALTH_GROUND_FLOOR:
        caps.append({"key": "grounded_below_floor", "value": _CAP["grounded_below_floor"],
                     "reason": f"回答可信 {grounded['value']:.2f} 低于底线 "
                               f"{_HEALTH_GROUND_FLOOR:.2f}，封顶 80"})
    in_corpus = (offline.get("abstention") or {}).get("abstain_in_corpus")
    if in_corpus is not None and in_corpus < _HEALTH_ABSTAIN_FLOOR:
        caps.append({"key": "abstain_in_corpus_below_floor",
                     "value": _CAP["abstain_in_corpus_below_floor"],
                     "reason": f"离线库内不可答拒答率 {in_corpus:.2f} 低于 "
                               f"{_HEALTH_ABSTAIN_FLOOR:.2f}，封顶 85"})
    ratio = (grounded or {}).get("raw", {}).get("unchecked_ratio")
    if ratio is not None and ratio > _HEALTH_UNCHECKED_CAP_RATIO:
        caps.append({"key": "semantic_judge_absent", "value": _CAP["semantic_judge_absent"],
                     "reason": f"{ratio:.0%} 的论断未经 L4 语义判定，封顶 90"})
    return caps


def build_health_report(resolve_paper_data):
    """结果健康评分卡（只读聚合 + 当日快照 upsert；口径与阈值见 docs/api.md）。

    - 窗口 + 样本：最近 7 天、只统计本机运行轨迹（排除评测/测试 thread 前缀；无外部用户，
      如实口径）；样本 < 30 条时 total 置空（insufficient），避免小样本高分。
    - 维度与权重见 _HEALTH_WEIGHTS；运行时拒答不计分，弃权质量只吃离线金标。
    - 缺测不重归一化：固定权重，缺失维度按 0 计并列入 missing；coverage / q_obs 如实披露。
    - 封顶：_caps 取最小；窗口内或金标出现非法引用 → 置灰不出总分。
    - 工程健康（pytest/e2e）由前端 evidence.ts 单独展示，不并入运行时健康分。
    """
    now = time.time()
    cutoff = now - _HEALTH_WINDOW_DAYS * 86400
    trace_store.init()   # 幂等：确保 trace_events 存在（新库/测试库首访不 500）

    # ---- ① 生产轨迹窗口（逐 trace 聚合；verifier 每 trace 取末次，避免重试加权） ----
    tr = _aggregate_traces(_trace_rows(cutoff))
    n_traces = tr["n_traces"]
    claims = tr["claims"]
    modes = tr["modes"]
    verifier_pass, verifier_fail = tr["verifier_pass"], tr["verifier_fail"]
    plans, replans = tr["plans"], tr["replans"]
    failed_traces, resumable_traces = tr["failed_traces"], tr["resumable_traces"]
    answered, v_streak = tr["answered"], tr["v_streak"]
    refusals, empty, running = tr["refusals"], tr["empty"], tr["running"]
    judged = tr["judged"]
    unchecked, unchecked_ratio = tr["unchecked"], (tr["unchecked"] / judged if judged else None)

    # ---- ② 任务失败 / LLM 调用错误（窗口内；LLM 错误作展示与审计，不重复扣分） ----
    jl = _aggregate_jobs_llm(cutoff)
    jobs_total, jobs_cancelled = jl["jobs_total"], jl["jobs_cancelled"]
    jobs_infra, jobs_failed = jl["jobs_infra"], jl["jobs_failed"]
    llm_rows, llm_errors = jl["llm_rows"], jl["llm_errors"]
    llm_error_rate = jl["llm_error_rate"]

    # ---- ③ 解析质量（页数加权均值 × 解析成功率；缺测=0，不假装健康） ----
    pq = _cached_parse_quality(resolve_paper_data)
    papers, parse = pq["papers"], pq["parse"]
    parse_value, page_weighted = pq["parse_value"], pq["page_weighted"]
    mean_text_coverage, mean_ref_parse = pq["mean_text_coverage"], pq["mean_ref_parse"]
    quality_by_paper = pq["quality_by_paper"]
    scanned, parse_fail = pq["scanned"], pq["parse_fail"]

    retrieval_health = _retrieval_dense()      # ③′ dense 向量覆盖（Round6-P1，仅披露不计分）
    memory_health = _memory_disclosure()       # 模块七记忆子系统（只读披露，不入权重）

    # ---- ④ 性能（窗口内问答整轮耗时：SLO 达标率计分，p50/p95 只作明细） ----
    pf = _performance(cutoff)
    lat, p50, p95, avg_lat = pf["lat"], pf["p50"], pf["p95"], pf["avg_lat"]
    performance, mode_slo = pf["performance"], pf["mode_slo"]

    # ---- ⑤ 数据卫生（陈旧去重积压；新鲜的 pending 是正常待办不扣分） ----
    dh = _data_hygiene(cutoff)
    dedup_total = dh["dedup_total"]
    dedup_pending, stale_pending = dh["dedup_pending"], dh["stale_pending"]

    # ---- ⑥ 离线金标（门禁取最新全量轮次；无金标封顶 0.75） ----
    offline = _select_gold(now)

    # ---- ⑦ 子分（固定权重；缺失=0 并列入 missing，不重归一化） ----
    scores: dict[str, dict] = {}
    states: dict[str, str] = {}

    def add_score(key: str, value: float, formula: str, raw: dict,
                  n: int | None = None, ci: list[float] | None = None,
                  state: str = "ok", unit: str | None = None) -> None:
        item: dict[str, Any] = {"value": _clamp01(value), "weight": _HEALTH_WEIGHTS[key],
                                "formula": formula, "raw": raw, "state": state}
        if n is not None:
            item["n"] = n
        if ci is not None:
            item["ci"] = ci
        if unit:
            item["unit"] = unit
        scores[key] = item
        states[key] = state

    def mark_missing(key: str, state: str) -> None:
        states[key] = state

    # 可靠性：问答 / 任务两个单位各算成功率，取弱者（木桶）——批量导入不再稀释问答样本
    n_task = jobs_total - jobs_cancelled - jobs_infra
    units = []
    if n_traces:
        units.append(("answer", 1 - failed_traces / n_traces, n_traces, failed_traces))
    if n_task > 0:
        units.append(("task", 1 - jobs_failed / n_task, n_task, jobs_failed))
    if units:
        driving = min(units, key=lambda u: u[1])
        unit_raw = {u[0]: {"rate": _clamp01(u[1]), "n": u[2], "failed": u[3],
                           "ci": _wilson_ci(u[2] - u[3], u[2])} for u in units}
        formula = "min(" + "，".join(
            f"{_UNIT_LABEL[u[0]]} {u[2] - u[3]}/{u[2]}={u[1]:.3f}" for u in units) + ")"
        if driving[2] < _HEALTH_MIN_UNIT:
            formula += f"（驱动项 {_UNIT_LABEL[driving[0]]}仅 {driving[2]} 个样本，单次失败即触底）"
        formula += f" · LLM 错误 {llm_errors}/{llm_rows}" \
            + (f"（{llm_error_rate:.1%}）" if llm_error_rate is not None else "") \
            + f" · 窗口 {_HEALTH_WINDOW_DAYS} 天"
        add_score("reliability", driving[1], formula,
                  {"units": unit_raw,
                   "failed_traces": failed_traces, "traces": n_traces,
                   "jobs_failed": jobs_failed, "jobs": jobs_total,
                   "jobs_cancelled": jobs_cancelled, "jobs_infra": jobs_infra,
                   "traces_resumable": resumable_traces,
                   "llm_errors": llm_errors, "llm_calls": llm_rows,
                   "failed_threads": tr["failed_thread_ids"][:5]},
                  n=driving[2], ci=unit_raw[driving[0]]["ci"], unit="attempt")
    else:
        mark_missing("reliability", "absent")

    # 回答可信：grounded 仅 claims 四态；unchecked（L4 缺席）单独披露并由封顶约束
    grounded = _clamp01(claims["supported"] / judged) if judged else None
    if grounded is not None:
        g_state = "degraded" if (grounded < _HEALTH_GROUND_FLOOR
                                 or (unchecked_ratio or 0) > _HEALTH_UNCHECKED_CAP_RATIO) else "ok"
        add_score(
            "grounded", grounded,
            f"supported {claims['supported']} / 判定论断 {judged}"
            f"（absent {claims['absent']} 诚实负向不计入分母"
            + (f" · unchecked {unchecked}（{unchecked_ratio:.0%}）未经 L4 语义判定" if unchecked else "")
            + "）",
            {**claims, "unchecked": unchecked, "unchecked_supported": tr["unchecked_supported"],
             "unchecked_ratio": unchecked_ratio, "judge_skipped_traces": tr["judge_skipped"]},
            n=judged, ci=_wilson_ci(claims["supported"], judged), state=g_state, unit="claim")
    else:
        mark_missing("grounded", "insufficient")

    # 弃权质量：只吃离线金标（域外 / 库内不可答的规则如实拒答率，取弱者）
    ab = offline.get("abstention") or {}
    parts = {k: ab[k] for k in ("abstain_ood", "abstain_in_corpus") if ab.get(k) is not None}
    if parts:
        weak_key = min(parts, key=lambda k: parts[k])
        k_honest, n_q = (ab.get("counts") or {}).get(weak_key, (0, 0))
        add_score(
            "abstention", parts[weak_key],
            "取弱者：" + " / ".join(f"{_ABSTAIN_LABEL[k]} {v:.2f}" for k, v in parts.items())
            + f" · 来源 {ab['round']}（{ab['date']}）",
            {**parts, "round": ab["round"], "date": ab["date"], "git_head": ab.get("git_head", "")},
            n=n_q or None, ci=_wilson_ci(k_honest, n_q) if n_q else None,
            state="ok" if parts[weak_key] >= _HEALTH_ABSTAIN_FLOOR else "degraded", unit="question")
    else:
        mark_missing("abstention", "absent")

    # 检索质量：只吃独立项（离线 recall@5）；在线 verifier 通过率是自检，仅披露
    rc = offline.get("retrieval")
    v_total = verifier_pass + verifier_fail
    self_check = {"pass": verifier_pass, "fail": verifier_fail,
                  "rate": _clamp01(verifier_pass / v_total) if v_total else None}
    if rc:
        add_score(
            "retrieval", rc["value"],
            f"离线 {'核心题库 recall@5' if rc['source'] == 'core_recall_at5' else 'recall@5'} "
            f"{rc['value']:.3f}（{rc['round']}，{rc['date']}）"
            f" · 自检 verifier 通过 {verifier_pass}/{v_total}（不计分）"
            + (f" · 自最近一次失败已连续通过 {v_streak} 轮" if v_streak else "")
            + f"（补检索 {replans}/{plans} 轮）",
            {"independent": rc, "self_check": self_check, "verifier_streak": v_streak,
             "plans": plans, "replans": replans},
            state="degraded" if offline.get("stale") else "ok", unit="question")
    else:
        mark_missing("retrieval", "absent")

    # 解析质量：页数加权质量 × 解析成功率；质量元数据覆盖率只披露（<0.9 标 degraded）
    if papers and parse_value is None:
        mark_missing("parse", "insufficient")    # 有论文但都没有质量元数据：缺测，不假装健康
    elif papers:
        qc = len(quality_by_paper) / len(papers)
        add_score(
            "parse", parse_value,
            f"页数加权质量 {page_weighted:.3f} × 解析成功率 {len(papers) - parse_fail}/{len(papers)}"
            f" · 质量元数据覆盖 {len(quality_by_paper)}/{len(papers)} 篇"
            + (f" · 文本覆盖 {mean_text_coverage:.3f}" if mean_text_coverage is not None else "")
            + (f" · ref 解析 {mean_ref_parse:.3f}" if mean_ref_parse is not None else ""),
            {"page_weighted": parse["page_weighted"], "parse_success": parse["parse_success"],
             "quality_coverage": parse["quality_coverage"],
             "papers_with_quality": len(quality_by_paper), "papers_total": len(papers),
             "scanned_papers": scanned, "parse_fail": parse_fail,
             "failed_ids": pq["failed_ids"][:3], "worst_papers": pq["worst_papers"]},
            n=len(quality_by_paper),
            state="ok" if (qc >= 0.9 and not parse_fail) else "degraded", unit="paper")
    else:
        mark_missing("parse", "absent")

    # 性能：SLO 达标率计分，p50/p95 只作明细
    within_typ, within_deep = pf["within"]
    slo_typ, slo_deep = _HEALTH_SLO_MS
    if performance is not None:
        add_score(
            "performance", performance,
            f"达标率 P(整轮 ≤ {slo_typ // 1000}s) {within_typ}/{len(lat)} · "
            f"P(≤ {slo_deep // 1000}s) {within_deep}/{len(lat)}，各占一半"
            f" · p50 {int(p50)}ms / p95 {int(p95)}ms（展示）",
            {"p50_ms": int(p50), "p95_ms": int(p95), "avg_ms": round(avg_lat), "count": len(lat),
             "slo_ms": [slo_typ, slo_deep], "within": [within_typ, within_deep],
             "ci_typ": _wilson_ci(within_typ, len(lat), z=2.2414),
             "ci_deep": _wilson_ci(within_deep, len(lat), z=2.2414),
             "slowest": pf["slowest"]},
            n=len(lat), ci=pf["ci"], unit="request")
    else:
        mark_missing("performance", "insufficient")

    add_score(
        "data_health", dh["value"],
        f"陈旧去重积压 {stale_pending}/{dedup_total}"
        f"（新鲜 pending {max(0, dedup_pending - stale_pending)} 条属正常待办，不扣分；"
                "解析失败归解析质量）",
        {"stale_pending": stale_pending, "dedup_total": dedup_total,
         "dedup_pending": dedup_pending},
        n=dedup_total, unit="alert")

    # ---- ⑧ 组合 / 封顶 / 置灰 ----
    comp = _compose(scores)
    caps = _caps(offline, scores)
    cap = min(c["value"] for c in caps) if caps else 1.0
    runtime_total = comp["runtime_total"]
    insufficient = n_traces < _HEALTH_MIN_TRACES
    insufficient_reason = ""
    grey_reasons = []
    if offline.get("invalid_citation_count"):
        grey_reasons.append(f"最新全量金标 invalid_citation_count="
                            f"{offline['invalid_citation_count']}")
    if tr["invalid_citation"]:
        grey_reasons.append(f"窗口内 {tr['invalid_citation']} 条回答的 final 带非法引用守卫")
    greyed = bool(grey_reasons)
    total = None
    cap_applied = False
    if insufficient:
        insufficient_reason = (f"窗口内生产轨迹 {n_traces} 条 < 最小样本 "
                               f"{_HEALTH_MIN_TRACES} 条，不出总分（明细仍展示）")
    elif greyed:
        insufficient_reason = ""
    else:
        total = _clamp01(min(runtime_total, cap))
        cap_applied = total < runtime_total

    # ---- ⑨ 告警（只标警不改数） ----
    alerts: list[dict] = []

    def alert(key: str, level: str, detail: str) -> None:
        alerts.append({"key": key, "level": level, "detail": detail})

    if grounded is not None and grounded < _HEALTH_GROUND_FLOOR:
        alert("grounded_low", "danger", f"回答可信 {grounded:.2f} 低于底线 0.70")
    refusal_rate = refusals / n_traces if n_traces else 0.0
    if refusal_rate > _HEALTH_REFUSAL_FLAG:
        alert("refusal_high", "warn",
              f"拒答率 {refusal_rate:.0%}（{refusals}/{n_traces}）——高于 50%，请核对离线 abstain 门禁")
    if unchecked_ratio is not None and unchecked_ratio > _HEALTH_UNCHECKED_CAP_RATIO:
        alert("semantic_judge_absent", "warn",
              f"{unchecked_ratio:.0%} 的论断未经 L4 语义判定（{unchecked} 条，"
              f"{tr['judge_skipped']} 条轨迹 judge 缺席）")
    for reason in grey_reasons:
        alert("invalid_citation", "danger", f"{reason}——溯源底线，置灰不出总分")
    if offline.get("stale"):
        alert("gold_stale", "warn",
              f"离线金标已 {offline['age_days']} 天（{offline['round']}，commit "
              f"{offline.get('git_head') or '?'}）——独立校验不覆盖当前代码")

    report: dict[str, Any] = {
        "total": total,
        "runtime_total": runtime_total,
        "cap": cap,
        "cap_applied": cap_applied,
        "caps": caps,
        "greyed": greyed,
        "greyed_reason": "；".join(grey_reasons),
        "insufficient": insufficient,
        "insufficient_reason": insufficient_reason,
        "validation": offline.get("validation"),
        "window": {"days": _HEALTH_WINDOW_DAYS, "cutoff": round(cutoff, 3),
                   "min_traces": _HEALTH_MIN_TRACES, "traces": n_traces},
        "weights": _HEALTH_WEIGHTS,
        "offline_dims": list(_OFFLINE_DIMS),
        "missing": comp["missing"],
        "states": states,
        "coverage": comp["coverage"],
        "q_obs": comp["q_obs"],
        "sensitivity": {"perturbation": 0.05,
                        "max_delta": _sensitivity(scores)},
        "alerts": alerts,
        "scores": scores,
        "samples": {"traces": n_traces, "failed": failed_traces,
                    "resumable": resumable_traces, "running": running,
                    "pending": resumable_traces + running,
                    "answered": answered, "no_answer": failed_traces + empty,
                    "refusals": refusals, "refusal_rate": _clamp01(refusal_rate) if n_traces else None,
                    # 回答率（原「回答覆盖」维度，现只披露）：拒答与尚无结局的不进分母
                    "answer_rate": (_clamp01(answered / (answered + failed_traces + empty))
                                    if (answered + failed_traces + empty) else None),
                    "modes": modes, "jobs": jobs_total, "jobs_failed": jobs_failed,
                    "llm_calls": llm_rows, "llm_errors": llm_errors,
                    "llm_error_rate": llm_error_rate},
        "trace": {"samples": n_traces, "claims": claims,
                  "unchecked": unchecked, "unchecked_ratio": unchecked_ratio,
                  "judge_skipped_traces": tr["judge_skipped"],
                  "invalid_citation_traces": tr["invalid_citation"],
                  "verifier_pass": verifier_pass, "verifier_fail": verifier_fail,
                  "plans": plans, "replans": replans, "modes": modes},
        "qa_perf": {"count": len(lat), "avg_latency_ms": round(avg_lat),
                    "p50_ms": int(p50) if p50 is not None else None,
                    "p95_ms": int(p95) if p95 is not None else None,
                    "slo_ms": [slo_typ, slo_deep],
                    "attainment": [round(within_typ / len(lat), 4), round(within_deep / len(lat), 4)]
                    if len(lat) >= _HEALTH_MIN_PERF else None,
                    "slowest": pf["slowest"],
                    "error_rate": (failed_traces / n_traces) if n_traces else None,
                    "by_mode": mode_slo},
        "parse": parse,
        "retrieval_health": retrieval_health,
        "memory_health": memory_health,
        "dedup": {"total": dedup_total, "pending": dedup_pending,
                  "stale_pending": stale_pending,
                  "covered": dh["covered"], "kept": dh["kept"],
                  "coexisted": dh["coexisted"]},
        "offline": offline,
        "external": {**offline, "cap": cap},
        # judge 校准状态（κ 如实，未达 0.6 前明确标注）+ 金标轮次趋势
        "calibration": _calibration(),
        "trend": _eval_trend(),
    }

    # ---- ⑩ 当日快照（幂等 upsert）+ 环比 / 回归 ----
    change = {"delta": None, "regression": False, "reason": "暂无可比快照"}
    try:
        hist = health_snapshots.history(now=now)
        change = health_snapshots.change(hist, now=now, weights=_HEALTH_WEIGHTS)
        if change.get("regression"):
            drivers = "、".join(_DIM_LABEL.get(d["key"], d["key"])
                               for d in change.get("drivers") or []) or "—"
            alert("regression", "danger",
                  f"总分较 {change['ref_date']} 下跌 {abs(change['delta']) * 100:.1f} 分"
                  f"（主要来自 {drivers}）")
        health_snapshots.record(report, now=now)
        report["history"] = health_snapshots.history(now=now)
    except Exception:  # noqa: BLE001 —— 快照是增强，失败不影响报告
        report["history"] = []
    report["change"] = change
    return report


def _calibration() -> dict:
    """judge 校准披露（读 eval_kappa.py 产出的 kappa_report.json 实测值，
    不再硬编码——报告没跑过/缺文件时如实标注「未评测」而非展示旧数字）。
    P1 修订：披露必须带 n 与 95%CI（点估计 alone 是过度宣称），并明示
    「正类来自管线自身产物、非独立人工标注」。"""
    report_path = Path(__file__).resolve().parents[2] / "scripts" / "kappa_report.json"
    try:
        d = json.loads(report_path.read_text(encoding="utf-8"))
        kj, kp = d.get("cohens_kappa"), d.get("pipeline_kappa")
        ok = (isinstance(kj, (int, float)) and kj >= 0.60
              and isinstance(kp, (int, float)) and kp >= 0.60)
        note = "judge-only κ（L4 判别力）+ pipeline κ（L2-L4 端到端防御），" \
               "构造真值口径，目标双 κ≥0.60"
        if not ok:
            note += "；未达标——校准进行中"
        return {"judge_kappa": kj, "pipeline_kappa": kp, "kappa_note": note,
                "n": d.get("n_evaluated"),
                "judge_ci95": d.get("kappa_ci95"),
                "pipeline_ci95": d.get("pipeline_kappa_ci95"),
                "ci_note": d.get("ci_note", ""),
                "caveat": "正类来自管线自身产物，非独立人工标注——负类为构造校准口径",
                "evaluated_at": d.get("time", ""),
                "grounded_note": "回答可信=claims 四态口径；supported 已附逐字原文引文"}
    except Exception:  # noqa: BLE001 —— 无报告=未评测，如实披露
        return {"judge_kappa": None, "pipeline_kappa": None,
                "kappa_note": "评测未运行（scripts/eval_kappa.py 无报告产出）——如实披露，不展示历史数字",
                "n": None, "judge_ci95": None, "pipeline_ci95": None,
                "ci_note": "",
                "caveat": "正类来自管线自身产物，非独立人工标注——负类为构造校准口径",
                "evaluated_at": "",
                "grounded_note": "回答可信=claims 四态口径；supported 已附逐字原文引文"}


def _eval_trend() -> list[dict]:
    """金标评测轮次趋势（docs/acceptance 下全部 eval_gold.json，按金标时间升序，近 6 轮）。"""
    try:
        out = []
        for name, d, ts in reversed(_gold_entries()):
            g = d.get("generative") or {}
            out.append({
                "dir": name,
                "time": str(d.get("time", ""))[:10],
                "profile": d.get("profile") or ("full" if _gold_scope(d) == "full" else "partial"),
                "scope": _gold_scope(d),
                "recall_at5": d.get("recall_at5"),
                "hallucination_rate": g.get("hallucination_rate"),
                "anchor_precision": g.get("anchor_precision"),
            })
        return out[-6:]
    except Exception:  # noqa: BLE001 —— 趋势读取失败不影响健康报告
        return []
