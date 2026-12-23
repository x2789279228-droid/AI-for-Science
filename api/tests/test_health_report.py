"""健康报告聚合端点(/api/health-report)口径测试。

2026-12-22 口径修订后:
- 7 个固定权重子分：可靠性 20 / 回答可信 20 / 弃权质量 10 / 检索 15 / 解析 15 / 性能 10 /
  数据卫生 10；缺失维度按 0 计且不重归一化（coverage / q_obs 如实披露）；
- 只统计最近 7 天"真实用户轨迹"(排除 kappa_/gold_/bench_/e2e_ 等评测/测试前缀);
- 可靠性 = min(问答成功率, 任务成功率)；失败线程是否「可恢复中断」以最后一个 final 为准
  （恢复重试耗尽 = 永久失败，计入）；
- 运行时回答覆盖只披露不计分（拒答不进任何分母）；弃权质量只吃离线金标；
- 金标按文件内 time 排序，门禁取最新全量轮次；无金标封顶 0.75；分级封顶取最小值；
  窗口内或金标出现非法引用 → 置灰不出总分；
- 样本 < 30 时不出总分。

端到端用例共用会话库且顺序随机：种子一律用唯一 id 并在 finally 清理；断言用增量或
单元速率，不依赖库内绝对值。
"""
import json
import os
import time
import uuid

from fastapi.testclient import TestClient

from app.services import health as health_report_impl

_WEIGHTS = {"reliability": 0.20, "grounded": 0.20, "abstention": 0.10, "retrieval": 0.15,
            "parse": 0.15, "performance": 0.10, "data_health": 0.10}


def _tid() -> str:
    """生产形态的线程号（uuid:turn），每个用例唯一。"""
    return f"{uuid.uuid4().hex}:1"


def _seed_trace(thread_id: str, claims: list, status: str = "done",
                mode: str = "generative", guardrails: list | None = None) -> None:
    from app import trace_store
    trace_store.init()
    final = {"answer": "a", "elapsed": 1.0, "mode": mode, "claims": claims,
             "guardrails": guardrails or []}
    trace_store.append_trace(thread_id, "conv-hr", 0, "问题", status,
                             [("plan", {"round": 1, "steps": []}),
                              ("verifier", {"verdict": "pass", "evidence_count": 3}),
                              ("final", final)])


def _row(thread_id: str, finals: list, status: str = "done") -> dict:
    """_aggregate_traces 的合成输入行（不落库）。"""
    return {"thread_id": thread_id, "status": status, "updated_at": time.time(),
            "events_json": json.dumps([{"kind": "final", "data": f} for f in finals],
                                      ensure_ascii=False)}


def _wipe(thread_ids=(), job_ids=()) -> None:
    from app import db
    with db.tx() as c:
        for t in thread_ids:
            c.execute("DELETE FROM trace_events WHERE thread_id=?", (t,))
        for j in job_ids:
            c.execute("DELETE FROM jobs WHERE id=?", (j,))


def _get() -> dict:
    from app.main import app
    return TestClient(app).get("/api/health-report").json()


def test_health_report_structure():
    d = _get()
    for key in ("total", "runtime_total", "cap", "caps", "greyed", "insufficient", "validation",
                "coverage", "q_obs", "sensitivity", "alerts", "states", "history", "change",
                "scores", "samples", "window", "missing", "trace", "qa_perf", "parse", "dedup",
                "offline", "external", "calibration", "trend"):
        assert key in d, key
    assert d["window"]["days"] == 7 and d["window"]["min_traces"] == 30
    assert d["weights"] == _WEIGHTS and abs(sum(d["weights"].values()) - 1.0) < 1e-9
    assert set(d["scores"]) <= set(d["weights"])
    assert set(d["missing"]) == set(d["weights"]) - set(d["scores"])
    assert set(d["states"]) == set(d["weights"])
    for s in d["scores"].values():
        for k in ("value", "weight", "formula", "raw", "state"):
            assert k in s, k
        assert 0 <= s["value"] <= 1 and s["state"] in ("ok", "degraded")
    assert d["total"] is None or 0 <= d["total"] <= 1
    assert "claims" in d["trace"]
    # 覆盖率披露 = 观测到的权重占比；不重归一化
    used = round(sum(s["weight"] for s in d["scores"].values()), 4)
    assert d["coverage"] == used
    if used:
        assert d["q_obs"] == round(d["runtime_total"] / used, 4)
    assert d["offline_dims"] == ["abstention", "retrieval"]
    assert isinstance(d["history"], list) and "delta" in d["change"]


def test_eval_and_test_traces_excluded_from_production_sample():
    before = _get()
    _seed_trace("kappa_hr_eval", [{"status": "unsupported"}] * 3)
    _seed_trace("gold_hr_eval", [{"status": "unsupported"}] * 2)
    _seed_trace("4f3c2a1b8e7d4c6f9a0b1c2d3e4f5a6b:1",
                [{"status": "supported"}])
    after = _get()
    # 只多出 1 条真实轨迹；评测轨迹既不进 samples 也不进 claims
    assert after["samples"]["traces"] == before["samples"]["traces"] + 1
    assert after["trace"]["claims"]["unsupported"] == before["trace"]["claims"]["unsupported"]
    assert after["trace"]["claims"]["supported"] == before["trace"]["claims"]["supported"] + 1


def test_failed_trace_penalizes_reliability_and_disclosure():
    tid = _tid()
    try:
        before = _get()
        _seed_trace(tid, [], status="failed", mode="none")
        after = _get()
        assert after["samples"]["traces"] == before["samples"]["traces"] + 1
        assert after["samples"]["failed"] == before["samples"]["failed"] + 1
        assert after["samples"]["no_answer"] == before["samples"]["no_answer"] + 1
        # 回答覆盖不再是维度：失败只进披露与可靠性，不进任何子分
        assert "answer_coverage" not in after["weights"]
        assert "answer_coverage" not in after["scores"]
        # 失败进问答成功率分母（不是被排除后抬分）
        bu = before["scores"]["reliability"]["raw"]["units"]["answer"]
        au = after["scores"]["reliability"]["raw"]["units"]["answer"]
        assert au["n"] == bu["n"] + 1 and au["failed"] == bu["failed"] + 1
        assert au["rate"] < bu["rate"]
        assert after["scores"]["reliability"]["value"] <= before["scores"]["reliability"]["value"]
    finally:
        _wipe([tid])


def test_refusal_leaves_denominators_and_is_not_scored():
    tid = _tid()
    try:
        before = _get()
        _seed_trace(tid, [], mode="refusal")
        after = _get()
        s0, s1 = before["samples"], after["samples"]
        assert s1["traces"] == s0["traces"] + 1
        assert s1["refusals"] == s0["refusals"] + 1
        # 拒答不进回答率分母：有回答 + 未答出 的总数不变
        assert s1["no_answer"] == s0["no_answer"]
        assert (s1["answered"] + s1["no_answer"]) == (s0["answered"] + s0["no_answer"])
        assert after["weights"]["abstention"] == 0.10 and after["weights"]["performance"] == 0.10
        if "abstention" in after["scores"]:          # 来自离线金标，与运行时拒答无关
            assert after["scores"]["abstention"]["raw"][
                "round"] == before["scores"]["abstention"]["raw"]["round"]
    finally:
        _wipe([tid])


def test_fixed_weights_no_renormalize_when_metric_missing(monkeypatch):
    """缺失维度按 0 计：runtime_total = Σ(value×weight)，权重不被重新归一化。"""
    from app.api_routes import routes
    orig_query = routes.db.query

    def fake_query(sql, *args, **kwargs):
        if "latency_ms FROM qa_logs" in sql:
            return []           # 强制 performance 缺失
        return orig_query(sql, *args, **kwargs)

    monkeypatch.setattr(routes.db, "query", fake_query)
    monkeypatch.setattr(health_report_impl, "_HEALTH_MIN_TRACES", 1)
    d = _get()
    assert "performance" in d["missing"]
    assert "performance" not in d["scores"]
    assert d["states"]["performance"] == "insufficient"
    used = sum(s["weight"] for s in d["scores"].values())
    assert used < 1.0                  # 缺失维度的权重不被分摊
    expected = sum(s["value"] * s["weight"] for s in d["scores"].values())
    assert abs(d["runtime_total"] - expected) < 1e-3
    assert abs(d["coverage"] - used) < 1e-9            # 覆盖率如实披露
    assert abs(d["q_obs"] - d["runtime_total"] / used) < 1e-3


def test_performance_uses_qa_module_and_window():
    from app import db

    cutoff = time.time() - 7 * 86400
    old_ts = time.time() - 10 * 86400
    now = time.time()
    with db.tx() as c:
        # 20 条窗口内 qa 调用（1000..2900ms）；窗口外/非问答模块的慢调用不得污染 p50/p95
        for v in range(1000, 3000, 100):
            c.execute("INSERT INTO qa_logs(ts,module,latency_ms,guardrail) "
                      "VALUES(?,?,?,?)", (now, "qa", float(v), ""))
        c.execute("INSERT INTO qa_logs(ts,module,latency_ms,guardrail) VALUES(?,?,?,?)",
                  (old_ts, "qa", 99000.0, ""))
        c.execute("INSERT INTO qa_logs(ts,module,latency_ms,guardrail) VALUES(?,?,?,?)",
                  (now, "translate", 88000.0, ""))
    # 与端点同口径从 DB 复算期望值（会话内其他用例可能也写过 qa_logs）
    rows = db.query(
        "SELECT latency_ms FROM qa_logs WHERE CAST(ts AS REAL) >= ? "
        "AND module IN ('qa', 'chat') AND latency_ms > 0 ORDER BY latency_ms",
        (cutoff,))
    vals = [float(r["latency_ms"]) for r in rows]
    assert len(vals) >= 20
    import math
    exp_p50 = vals[math.ceil(0.50 * len(vals)) - 1]
    exp_p95 = vals[math.ceil(0.95 * len(vals)) - 1]
    d = _get()
    perf = d["scores"].get("performance")
    assert perf is not None
    assert perf["raw"]["p50_ms"] == int(exp_p50)      # 分位数保留展示
    assert perf["raw"]["p95_ms"] == int(exp_p95)
    # 计分口径 = SLO 达标率（窗口内全部样本，不受单个离群值支配）
    typ_ms, deep_ms = perf["raw"]["slo_ms"]
    exp = (sum(v <= typ_ms for v in vals) + sum(v <= deep_ms for v in vals)) / (2 * len(vals))
    assert abs(perf["value"] - exp) < 1e-3
    assert perf["raw"]["count"] == len(vals)
    assert d["qa_perf"]["count"] == len(vals)      # 只统计窗口内 qa/chat
    assert d["window"]["days"] == 7


def test_external_eval_gate_cap(monkeypatch):
    from app.api_routes import health_report  # noqa: F401

    monkeypatch.setattr(health_report_impl, "_HEALTH_MIN_TRACES", 1)
    monkeypatch.setattr(health_report_impl, "_latest_eval_gold", lambda: (
        "test-round",
        {"time": "2026-11-15 12:00:00",
         "gates": {"recall": True, "compare_ok": False},
         "generative": {"hallucination_rate": 0.0},
         "recall_at5": 0.9},
    ))
    d = _get()
    assert d["external"]["available"] is True
    assert d["external"]["gates_passed"] == 1
    assert d["external"]["gates_total"] == 2
    assert d["external"]["gates_failed"] == ["compare_ok"]
    assert d["validation"] == "full"
    assert d["cap"] == 0.9
    gate = [c for c in d["caps"] if c["key"] == "gates_failed"]
    assert gate and gate[0]["value"] == 0.9 and "compare_ok" in gate[0]["reason"]
    assert d["total"] is not None and d["total"] <= 0.9 + 1e-9
    if d["runtime_total"] > 0.9:
        assert d["cap_applied"] is True
        assert abs(d["total"] - 0.9) < 1e-9


def test_insufficient_sample_no_total(monkeypatch):
    monkeypatch.setattr(health_report_impl, "_HEALTH_MIN_TRACES", 10_000)
    d = _get()
    assert d["insufficient"] is True
    assert d["total"] is None
    assert "最小样本" in d["insufficient_reason"]


def test_parse_quality_counts_parse_fail_once(monkeypatch):
    """解析质量 = 页数加权质量 × 解析成功率；质量元数据覆盖率只披露、不再相乘。"""
    from app import db
    from app.api_routes import routes

    with db.tx() as c:
        c.execute("INSERT INTO papers(id,title,file_path,file_hash,page_count,"
                  "created_at,docir_path,status) VALUES(?,?,?,?,?,?,?,?)",
                  ("p_hr_parse", "测试论文", "hr.pdf", "hrhash", 10,
                   time.time(), "hr.json", "active"))
    monkeypatch.setattr(routes, "_resolve_paper_data", lambda pid: {
        "meta": {"quality": {"text_coverage": 0.9, "reference_parse_rate": 0.8}}})
    d = _get()
    p = d["parse"]
    assert p is not None
    assert p["papers_with_quality"] == p["papers_total"] >= 1
    assert p["page_weighted"] == 0.85
    assert p["parse_success"] == 1.0 and p["parse_fail"] == 0
    assert abs(p["value"] - round(p["page_weighted"] * p["parse_success"], 4)) < 1e-6
    # 数据卫生只管去重积压：raw 里不再带解析失败
    assert "parse_fail" not in d["scores"]["data_health"]["raw"]
    worst = d["scores"]["parse"]["raw"]["worst_papers"]
    assert 1 <= len(worst) <= 3 and worst[0]["quality"] == 0.85
    assert {"id", "title", "quality", "pages"} <= set(worst[0])


# ---------------- 2026-12-22 口径修订新增 ----------------


def test_trace_outcomes_and_resumable_by_last_final():
    """结局四分类 + 可恢复中断以最后一个 final 为准 + unchecked / 非法引用计数。"""
    def claim(status, sem=None):
        return {"status": status, **({"semantic_status": sem} if sem else {})}
    rows = [
        # 恢复 worker 重试耗尽：前面的 final 可恢复，最后一个是永久失败
        _row("t1", [{"mode": "none", "resumable": True, "claims": []},
                    {"mode": "none", "resumable": True, "claims": []},
                    {"mode": "none", "resumable": False, "guardrails": ["resume_exhausted"],
                     "claims": []}], status="failed"),
        _row("t2", [{"mode": "none", "resumable": True, "claims": []}], status="failed"),
        _row("t3", [{"mode": "refusal", "claims": [], "answer": "范围外"}]),
        _row("t4", [{"mode": "none", "claims": [], "answer": "未找到依据"}]),      # 无证据拒答
        _row("t5", [{"claims": [claim("supported")]}]),                            # 旧轨迹无 mode
        _row("t6", [{"mode": "generative", "claims": [], "answer": "已生成图",
                     "chart_spec": {"type": "bar"}}]),                             # 出图无 claims
        _row("t7", [{"mode": "generative", "claims": [], "answer": ""}]),         # 空答
        _row("t8", [{"mode": "generative",
                     "claims": [claim("supported", "unchecked"),
                                claim("needs_check", "unchecked"),
                                claim("unsupported"), claim("weird")],
                     "guardrails": ["semantic_judge_skipped", "invalid_citation:E3"]}]),
        _row("t9", [], status="running"),
    ]
    tr = health_report_impl._aggregate_traces(rows)
    assert tr["failed_traces"] == 1 and tr["resumable_traces"] == 1 and tr["running"] == 1
    assert tr["failed_thread_ids"] == ["t1"]
    assert tr["refusals"] == 2 and tr["answered"] == 3 and tr["empty"] == 1
    assert tr["judged"] == 4 and tr["unchecked"] == 2 and tr["unchecked_supported"] == 1
    assert tr["judge_skipped"] == 1 and tr["invalid_citation"] == 1
    assert tr["unknown_claim_status"] == 1
    assert tr["claims"] == {"supported": 2, "needs_check": 1, "unsupported": 1, "absent": 0}


def test_reliability_units_are_not_pooled(monkeypatch):
    """问答与任务分单位取弱者：30 个成功任务不能把「1 条问答失败」稀释掉。"""
    from app import db
    jobs = [f"hr_job_{uuid.uuid4().hex[:8]}" for _ in range(30)]
    try:
        with db.tx() as c:
            for j in jobs:
                c.execute("INSERT INTO jobs(id,paper_id,kind,status,progress,message,payload,"
                          "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                          (j, "", "parse", "done", 1.0, "", "{}", time.time(), time.time()))
        monkeypatch.setattr(health_report_impl, "_trace_rows", lambda cutoff: [
            _row(_tid(), [{"mode": "none", "resumable": False, "claims": []}], status="failed")])
        rel = _get()["scores"]["reliability"]
        units = rel["raw"]["units"]
        assert set(units) == {"answer", "task"}
        assert units["answer"]["n"] == 1 and units["answer"]["rate"] == 0.0
        assert units["task"]["n"] >= 30
        assert units["task"]["rate"] == 1 - units["task"]["failed"] / units["task"]["n"]
        assert rel["value"] == 0.0 and rel["n"] == 1          # 旧口径混加会是 30/31
        assert "min(" in rel["formula"] and "单次失败即触底" in rel["formula"]
    finally:
        _wipe(job_ids=jobs)


def test_gold_selected_by_internal_time_and_full_scope(monkeypatch, tmp_path):
    acc = tmp_path / "docs" / "acceptance"

    def write(round_name, data, mtime_offset):
        d = acc / round_name
        d.mkdir(parents=True)
        p = d / "eval_gold.json"
        p.write_text(json.dumps(data), encoding="utf-8")
        ts = time.time() + mtime_offset
        os.utime(p, (ts, ts))

    full_old = {
        "time": "2026-12-01 10:00:00", "profile": "full", "git_head": "aaaa1111",
        "generative": {"hallucination_rate": 0.1}, "gates": {"g1": False, "g2": True},
        "recall_at5": 0.9, "invalid_citation_count": 0,
        "core_answer": {"abstain_rule_rates": {"abstain_ood": 0.95, "abstain_in_corpus": 1.0},
                        "judge_rows": [{"category": "abstain_ood", "rule_honest": True}] * 5
                        + [{"category": "abstain_ood", "rule_honest": False}]}}
    narrow_mid = {"time": "2026-12-10 10:00:00", "profile": "full", "generative": {},
                  "gates": {"x": True}}
    fast_new = {"time": "2026-12-20 10:00:00", "profile": "fast",
                "gates": {"recall_at5>=0.8": True}, "recall_at5": 0.9,
                "core_retrieval": {"overall": {"recall_at5": 0.8}}}
    # 旧轮次的 mtime 最新：按 mtime 排会把它当「最新」——必须按文件内 time 排
    write("a-full-old", full_old, 3600)
    write("c-fast-new", fast_new, 0)
    write("b-narrow-mid", narrow_mid, -3600)
    monkeypatch.setattr(health_report_impl, "_acceptance_dir", lambda: acc)

    assert health_report_impl._latest_eval_gold()[0] == "c-fast-new"
    now = time.mktime((2026, 12, 22, 12, 0, 0, 0, 0, -1))
    off = health_report_impl._select_gold(now=now)
    # 门禁取最新**全量**轮次：窄口径的 fast / --only 轮次都不算
    assert off["round"] == "a-full-old" and off["validation"] == "full"
    assert off["gates_failed"] == ["g1"] and off["gates_passed"] == 1 and off["gates_total"] == 2
    assert 20 < off["age_days"] < 22 and off["stale"] is False and off["git_head"] == "aaaa1111"
    # 检索 / 弃权各取拥有该指标的最新轮次（窄口径轮次也是有效的单项来源）
    assert off["retrieval"] == {"round": "c-fast-new", "date": "2026-12-20", "value": 0.8,
                                "source": "core_recall_at5"}
    assert off["abstention"]["abstain_ood"] == 0.95
    assert off["abstention"]["counts"]["abstain_ood"] == (5, 6)
    trend = health_report_impl._eval_trend()
    assert [t["dir"] for t in trend] == ["a-full-old", "b-narrow-mid", "c-fast-new"]
    assert [t["scope"] for t in trend] == ["full", "partial", "partial"]


def test_newest_full_scope_round_drives_gates(monkeypatch):
    full = {"time": "2026-12-10 10:00:00", "profile": "full",
            "generative": {"hallucination_rate": 0.1}, "gates": {"compare_ok": False}}
    fast = {"time": "2026-12-20 10:00:00", "profile": "fast", "gates": {"recall": True}}
    monkeypatch.setattr(health_report_impl, "_latest_eval_gold", lambda: ("c-fast", fast))
    monkeypatch.setattr(health_report_impl, "_gold_entries",
                        lambda: [("c-fast", fast, 2.0), ("a-full", full, 1.0)])
    off = health_report_impl._select_gold()
    assert off["round"] == "a-full" and off["validation"] == "full"
    assert off["gates_failed"] == ["compare_ok"]
    caps = health_report_impl._caps(off, {})
    assert [c["key"] for c in caps] == ["gates_failed"]


def test_no_gold_is_unvalidated_not_exempt(monkeypatch):
    """无金标 ≠ 免检：封顶 0.75，检索 / 弃权缺失。"""
    monkeypatch.setattr(health_report_impl, "_HEALTH_MIN_TRACES", 1)
    monkeypatch.setattr(health_report_impl, "_latest_eval_gold", lambda: None)
    monkeypatch.setattr(health_report_impl, "_gold_entries", list)
    d = _get()
    assert d["validation"] == "none" and d["cap"] == 0.75
    assert d["external"]["available"] is False
    assert {"retrieval", "abstention"} <= set(d["missing"])
    assert d["states"]["retrieval"] == "absent" and d["states"]["abstention"] == "absent"
    assert [c["key"] for c in d["caps"]] == ["unvalidated"]
    assert d["total"] is not None and d["total"] <= 0.75 + 1e-9


def test_partial_gold_only_caps_at_090(monkeypatch):
    fast = {"time": "2026-12-20 10:00:00", "profile": "fast", "gates": {"r": True},
            "recall_at5": 0.9}
    monkeypatch.setattr(health_report_impl, "_latest_eval_gold", lambda: ("eval-fast-x", fast))
    monkeypatch.setattr(health_report_impl, "_gold_entries",
                        lambda: [("eval-fast-x", fast, 1.0)])
    off = health_report_impl._select_gold()
    assert off["validation"] == "partial" and off["scope"] == "partial"
    caps = health_report_impl._caps(off, {})
    assert [c["key"] for c in caps] == ["partial_validation"] and caps[0]["value"] == 0.9
    # 检索指标窄口径也认；弃权两项都没有 → 回退 refusal_accuracy，再没有就缺失
    assert off["retrieval"]["value"] == 0.9 and off["retrieval"]["source"] == "recall_at5"
    assert "abstention" not in off


def test_abstention_falls_back_to_refusal_accuracy(monkeypatch):
    gold = {"time": "2026-12-20 10:00:00", "profile": "full", "generative": {"x": 1},
            "gates": {}, "refusal_accuracy": 0.93}
    monkeypatch.setattr(health_report_impl, "_latest_eval_gold", lambda: ("r", gold))
    monkeypatch.setattr(health_report_impl, "_gold_entries", lambda: [("r", gold, 1.0)])
    off = health_report_impl._select_gold()
    assert off["abstention"]["abstain_ood"] == 0.93
    assert off["abstention"]["abstain_in_corpus"] is None


def test_full_gold_all_pass_has_no_cap(monkeypatch):
    full = {"time": "2026-12-21 10:00:00", "profile": "full", "generative": {"x": 1},
            "gates": {"a": True, "b": True}, "invalid_citation_count": 0}
    monkeypatch.setattr(health_report_impl, "_latest_eval_gold", lambda: ("r2", full))
    monkeypatch.setattr(health_report_impl, "_gold_entries", lambda: [("r2", full, 2.0)])
    off = health_report_impl._select_gold()
    assert off["validation"] == "full" and off["gates_failed"] == []
    assert health_report_impl._caps(off, {}) == []          # 全过：不封顶


def test_caps_tiered_take_minimum():
    off = {"validation": "full", "round": "r", "gates_failed": [],
           "abstention": {"abstain_in_corpus": 0.79}}
    scores = {"grounded": {"value": 0.69, "raw": {"unchecked_ratio": 0.3}}}
    caps = health_report_impl._caps(off, scores)
    assert {c["key"]: c["value"] for c in caps} == {
        "grounded_below_floor": 0.80, "abstain_in_corpus_below_floor": 0.85,
        "semantic_judge_absent": 0.90}
    # 边界值不触发
    edge = {"validation": "full", "gates_failed": [], "abstention": {"abstain_in_corpus": 0.80}}
    assert health_report_impl._caps(
        edge, {"grounded": {"value": 0.70, "raw": {"unchecked_ratio": 0.20}}}) == []


def test_grounded_floor_caps_total(monkeypatch):
    """回答可信低于 0.70 → 总分封顶 0.80（页面列出触发了哪条封顶）。"""
    monkeypatch.setattr(health_report_impl, "_HEALTH_MIN_TRACES", 1)
    full = {"time": "2026-12-21 10:00:00", "profile": "full", "generative": {"x": 1},
            "gates": {"a": True}, "invalid_citation_count": 0}
    monkeypatch.setattr(health_report_impl, "_latest_eval_gold", lambda: ("r2", full))
    monkeypatch.setattr(health_report_impl, "_gold_entries", lambda: [("r2", full, 2.0)])
    monkeypatch.setattr(health_report_impl, "_trace_rows", lambda cutoff: [
        _row(_tid(), [{"mode": "generative", "claims": [{"status": "unsupported"}] * 5}])])
    d = _get()
    assert d["scores"]["grounded"]["value"] == 0.0 and d["scores"]["grounded"]["state"] == "degraded"
    assert d["cap"] == 0.80 and [c["key"] for c in d["caps"]] == ["grounded_below_floor"]
    assert d["total"] == min(d["runtime_total"], 0.80)      # 封顶取最小
    assert d["cap_applied"] == (d["runtime_total"] > 0.80)
    assert any(a["key"] == "grounded_low" for a in d["alerts"])


def test_invalid_citation_greys_out_total(monkeypatch):
    """窗口内出现非法引用 → 置灰不出总分（离线金标有非法引用同理）。"""
    monkeypatch.setattr(health_report_impl, "_HEALTH_MIN_TRACES", 1)
    full = {"time": "2026-12-21 10:00:00", "profile": "full", "generative": {"x": 1},
            "gates": {"a": True}, "invalid_citation_count": 0}
    monkeypatch.setattr(health_report_impl, "_latest_eval_gold", lambda: ("r2", full))
    monkeypatch.setattr(health_report_impl, "_gold_entries", lambda: [("r2", full, 2.0)])
    monkeypatch.setattr(health_report_impl, "_trace_rows", lambda cutoff: [
        _row(_tid(), [{"mode": "generative", "claims": [{"status": "supported"}],
                      "guardrails": ["invalid_citation:E7"]}])])
    d = _get()
    assert d["greyed"] is True and d["total"] is None and d["insufficient"] is False
    assert "非法引用" in d["greyed_reason"]
    assert any(a["key"] == "invalid_citation" and a["level"] == "danger" for a in d["alerts"])
    full_bad = {**full, "invalid_citation_count": 2}
    monkeypatch.setattr(health_report_impl, "_latest_eval_gold", lambda: ("r3", full_bad))
    monkeypatch.setattr(health_report_impl, "_gold_entries", lambda: [("r3", full_bad, 3.0)])
    monkeypatch.setattr(health_report_impl, "_trace_rows", lambda cutoff: [])
    d2 = _get()
    assert d2["greyed"] is True and "invalid_citation_count=2" in d2["greyed_reason"]


def test_unchecked_claims_are_disclosed_not_dropped(monkeypatch):
    """L4 缺席时论断保持 supported（四态不变、grounded 仍虚高）——不把它们从分子剔除，
    而是披露 unchecked 占比、维度标 degraded 并封顶 0.90。"""
    monkeypatch.setattr(health_report_impl, "_HEALTH_MIN_TRACES", 1)
    full = {"time": "2026-12-21 10:00:00", "profile": "full", "generative": {"x": 1},
            "gates": {"a": True}, "invalid_citation_count": 0}
    monkeypatch.setattr(health_report_impl, "_latest_eval_gold", lambda: ("r2", full))
    monkeypatch.setattr(health_report_impl, "_gold_entries", lambda: [("r2", full, 2.0)])
    claims = [{"status": "supported", "semantic_status": "unchecked"}] * 3 \
        + [{"status": "supported", "semantic_status": "yes"}]
    monkeypatch.setattr(health_report_impl, "_trace_rows", lambda cutoff: [
        _row(_tid(), [{"mode": "generative", "claims": claims,
                      "guardrails": ["semantic_judge_skipped"]}])])
    d = _get()
    g = d["scores"]["grounded"]
    assert g["value"] == 1.0                     # 四态不变：judge 缺席时 supported 原样保留
    assert g["n"] == 4 and g["raw"]["unchecked"] == 3 and g["raw"]["unchecked_ratio"] == 0.75
    assert g["state"] == "degraded"
    assert d["cap"] == 0.90 and [c["key"] for c in d["caps"]] == ["semantic_judge_absent"]
    assert d["trace"]["judge_skipped_traces"] == 1
    assert any(a["key"] == "semantic_judge_absent" for a in d["alerts"])


def test_retrieval_uses_independent_recall_only(monkeypatch):
    """检索质量只吃离线 recall@5；在线 verifier 通过率降为自检披露。"""
    full = {"time": "2026-12-21 10:00:00", "profile": "full", "generative": {"x": 1},
            "gates": {"a": True}, "invalid_citation_count": 0, "recall_at5": 0.9,
            "core_retrieval": {"overall": {"recall_at5": 0.8}}}
    monkeypatch.setattr(health_report_impl, "_latest_eval_gold", lambda: ("r2", full))
    monkeypatch.setattr(health_report_impl, "_gold_entries", lambda: [("r2", full, 2.0)])
    monkeypatch.setattr(health_report_impl, "_trace_rows", lambda cutoff: [
        _row(_tid(), [{"mode": "generative", "claims": [{"status": "supported"}]}]),
        _row(_tid(), [{"mode": "generative", "claims": [{"status": "supported"}]}]),
        _row(_tid(), [{"mode": "generative", "claims": [{"status": "supported"}]}]),
        _row(_tid(), [{"mode": "refusal", "claims": []}])])
    # verifier 全过（每个合成行没有 verifier 事件 → 自检无样本）：自检不该抬高维度
    monkeypatch.setattr(health_report_impl, "_HEALTH_MIN_TRACES", 1)
    d = _get()
    r = d["scores"]["retrieval"]
    assert r["value"] == 0.8 and r["raw"]["independent"]["source"] == "core_recall_at5"
    assert r["raw"]["self_check"] == {"pass": 0, "fail": 0, "rate": None}
    assert "不计分" in r["formula"]


def test_performance_attainment_ratio(monkeypatch):
    from app import db
    lats = [1000.0 * (i + 1) for i in range(25)]        # 1s … 25s

    def fake(sql, *args, **kwargs):
        if "ORDER BY latency_ms DESC" in sql:
            return [{"question": f"q{i}", "latency_ms": v}
                    for i, v in enumerate(sorted(lats, reverse=True)[:3])]
        if "SELECT latency_ms FROM qa_logs" in sql:
            return [{"latency_ms": v} for v in sorted(lats)]
        return []
    monkeypatch.setattr(db, "query", fake)
    pf = health_report_impl._performance(time.time())
    assert pf["within"] == (20, 25)
    assert abs(pf["performance"] - (0.5 * 20 + 0.5 * 25) / 25) < 1e-9
    assert pf["p50"] == 13000 and pf["p95"] == 24000            # 分位数保留展示
    assert pf["ci"] and pf["ci"][0] <= pf["performance"] <= pf["ci"][1]
    assert pf["slowest"][0] == {"q": "q0", "ms": 25000} and len(pf["slowest"]) == 3
    # 样本 <20：不出达标率也不出分位数
    monkeypatch.setattr(db, "query", lambda sql, *a, **k: (
        [{"latency_ms": v} for v in lats[:5]] if "SELECT latency_ms FROM qa_logs" in sql else []))
    small = health_report_impl._performance(time.time())
    assert small["performance"] is None and small["p50"] is None


def test_data_hygiene_only_dedup_backlog(monkeypatch):
    from app import db
    rows = [{"status": "keep", "c": 2}]
    monkeypatch.setattr(db, "query", lambda sql, *a, **k: (
        rows if "GROUP BY status" in sql else [{"c": 0}]))
    dh = health_report_impl._data_hygiene(time.time())
    assert dh["value"] == 1.0 and dh["dedup_total"] == 2 and dh["kept"] == 2
    stale = [{"status": "pending", "c": 4}]
    monkeypatch.setattr(db, "query", lambda sql, *a, **k: (
        stale if "GROUP BY status" in sql else [{"c": 1}]))
    dh2 = health_report_impl._data_hygiene(time.time())
    assert dh2["value"] == 0.75 and dh2["dedup_pending"] == 4 and dh2["stale_pending"] == 1
    # 空库：无预警 = 无积压 = 1.0（不是缺失，也不随论文数变化）
    monkeypatch.setattr(db, "query", lambda sql, *a, **k: (
        [] if "GROUP BY status" in sql else [{"c": 0}]))
    assert health_report_impl._data_hygiene(time.time())["value"] == 1.0


def test_compose_and_sensitivity_are_pure():
    w = {"a": 0.5, "b": 0.5}
    scores = {"a": {"value": 0.8, "weight": 0.5}}
    comp = health_report_impl._compose(scores, w)
    assert comp["runtime_total"] == 0.4 and comp["coverage"] == 0.5
    assert comp["q_obs"] == 0.8 and comp["missing"] == ["b"]
    assert health_report_impl._sensitivity(scores, 0.05, w) == 0.0103
    assert health_report_impl._sensitivity({}, 0.05, w) is None
    # 全维度同分：权重怎么扰动总分都不动
    same = {k: {"value": 0.9, "weight": w[k]} for k in w}
    assert health_report_impl._sensitivity(same, 0.05, w) == 0.0


def test_gold_entries_and_parse_quality_are_cached(monkeypatch):
    from app.api_routes import routes
    a = health_report_impl._gold_entries()
    assert a is health_report_impl._gold_entries()           # 60s 内同一对象
    monkeypatch.setattr(routes, "_resolve_paper_data", lambda pid: {
        "meta": {"quality": {"text_coverage": 0.9, "reference_parse_rate": 0.8}}})
    p1 = health_report_impl._cached_parse_quality(routes._resolve_paper_data)
    p2 = health_report_impl._cached_parse_quality(routes._resolve_paper_data)
    assert p1 is p2
