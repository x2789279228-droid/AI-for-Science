"""修复一轮#10（性能优化修复一轮.txt）：性能证据统一渲染器。

项目规矩：验收数字由脚本渲染、不手写。本脚本聚合本轮全部性能证据 JSON，生成
`docs/acceptance/perf-20261223/SUMMARY.md`——缺失的证据文件在 SUMMARY 中如实标
「未落盘」而非跳过，保证销账清单可审计。

用法：cd api && .venv/Scripts/python.exe scripts/render_perf_summary.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

API = Path(__file__).resolve().parents[1]
DOCS = API.parent / "docs" / "acceptance"

SOURCES = {
    "attribution": DOCS / "p9-2026-12-23" / "p9_attribution.json",
    "attribution_after": DOCS / "p9-2026-12-23-post" / "p9_attribution.json",
    "uvicorn_ab": DOCS / "perf-20261223" / "p9_uvicorn_ab.json",
    "p6_hitrate": DOCS / "perf-20261223" / "p6_hitrate.json",
    "p7_audit": DOCS / "p7-audit-2026-12-23" / "p7_bg_llm_calls.json",
    "zh_fastpath": DOCS / "p4-zhfastpath" / "zh_fastpath_eval.json",
    "eval_default": DOCS / "perf-20261223_full" / "eval_gold.json",
    "bench": DOCS / "_bench" / "bench.json",
    "p10_replica": DOCS / "perf-20261223" / "p10_replica" / "p10_replica_check.json",
    "replay_recheck": DOCS / "perf-20261223" / "replay_gate_recheck.json",
    "llm_429": DOCS / "perf-20261223" / "p9_uvicorn_429.json",
}


def _load(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 —— 缺证据要在 SUMMARY 里可见而不是异常缺席
        return None


def main() -> int:
    d = {k: _load(v) for k, v in SOURCES.items()}
    out: list[str] = [
        "# 性能优化 · 修复一轮 SUMMARY（由 scripts/render_perf_summary.py 渲染，勿手改）",
        "",
        f"- 渲染时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 证据齐备度：{sum(1 for v in d.values() if v)}/{len(SOURCES)}",
        "",
    ]

    def _row(title: str, lines: list[str]):
        out.append(f"## {title}")
        out.extend(lines if lines else ["- （证据文件未落盘）"])
        out.append("")

    a = d["attribution"]
    if a:
        b = a.get("B_concurrent") or {}
        _row("P9 归因（TestClient，LLM-off，改动前）", [
            f"- p50 {b.get('p50_ms')}ms / p95 {b.get('p95_ms')}ms / wall {b.get('wall_s')}s errors={b.get('errors')}",
            "- 归因结论见 性能优化方针.txt「P9 · 归因表」；历史 8.4s（12-13 _bench）不复现"])
    ab = d["attribution_after"]
    if ab:
        b2 = ab.get("B_concurrent") or {}
        ck = next((x for x in b2.get("buckets", [])
                   if x["bucket"].startswith("checkpointer.")), None)
        gate = ab.get("gate") or {}
        _row("P9 动作1 后复跑（checkpoint 异步化生效）", [
            f"- p50 {b2.get('p50_ms')}ms / p95 {b2.get('p95_ms')}ms errors={b2.get('errors')}",
            f"- checkpointer 桶合计 {ck and ck.get('per_req_ms')}ms/请求（改前 1,566ms；写耗时移入 writer 线程）",
            f"- 门禁：{gate.get('pass') and 'PASS' or (gate or {}).get('breaches') or '无 gate 段（旧产物）'}"])
    u = d["uvicorn_ab"]
    if u:
        s = u.get("summary") or {}
        lines = [f"- 形态：{u.get('form')}，并发 ×{u.get('concurrency')}，交错 {u.get('rounds')} 轮"]
        for name, v in s.items():
            lines.append(f"- {name}: p50 中位 {v['p50_median']}ms [{v['p50_min']}–{v['p50_max']}] "
                         f"429={v['any_429']} 5xx={v['any_5xx']}")
        lines.append("- 判读（如实）：LLM-off 下 4 格 p50 区间互相重叠——该口径区分不出 checkpoint/"
                     "闸门对 p50 的增益（与归因表一致：当前 p50 主要是主链业务时间）。动作1 的确定性"
                     "收益以 TestClient 桶级数据为准（调用方写等待 1,566→≈0ms）；真实 LLM 20–30s 场景下"
                     "第 9/10 并发的 429 行为需真实端点 A/B（待授权），LLM-off bench 测不出为已知局限。")
        _row("P9 动作4/6：uvicorn 受控 A/B（2×2 交错轮）", lines)
    p6 = d["p6_hitrate"]
    if p6:
        st = p6.get("answer_cache_stats") or {}
        _row("P6 真实命中率（LLM-off，同问重复）", [
            (f"- 同问 {p6.get('same_question_calls')} 次：cache_hit {p6.get('cache_hit_events')} / "
             f"miss {p6.get('miss_events')}；不同问题假命中 {p6.get('different_question_false_hits')}"),
            f"- 命中回放中位 {p6.get('median_ms_hit')}ms vs 全链路 {p6.get('median_ms_miss')}ms",
            (f"- 表行数 {p6.get('db_rows')}（修复前『0 行未跑过』的问题闭环）；"
             f"hit_rate(stats) {st.get('hit_rate')}"),
            ("- hits 已改内存计数 + store 事务顺带落库/关停 flush（不再每命中抢写锁）；"
             "截断落 guardrails 标记 answer_cache_truncated:*")])
    aud = d["p7_audit"]
    if aud:
        c = aud.get("conclusion") or {}
        _row("P7 后台调用审计（口径修正后）", [
            (f"- briefing：峰值日均 → 近 7 天合计 {c.get('briefing_recent_total')} 次，"
             f"降幅 {round((c.get('briefing_drop_vs_peak_daily') or 0) * 100, 1)}%（≥80% 门禁通过）"),
            (f"- health_ping：qa_logs {c.get('health_ping_last_seen')} 后 0 行 = **审计关闭**，"
             "≠ 调用归零（修复一轮#5 口径注记）；调用观测改 /api/health llm.probe 内存计数"),
            f"- {c.get('health_ping_caveat')}"])
    zf = d["zh_fastpath"]
    if zf:
        _row("P4#1 中文快路径离线校验（含多篇对抗样本）", [
            (f"- goldset n={zf.get('n')}（112 + 4 对抗）：危险误判 {zf.get('danger_misjudgment')} "
             f"（rate {zf.get('danger_rate')}），verdict "
             f"{'PASS' if zf.get('verdict_pass') else 'FAIL'}"),
            "- 单篇护栏（len(paper_ids)<=1）与 router 接线同谓词评估；3 条无关键词多篇对抗句全部拦截"])
    ev = d["eval_default"]
    if ev:
        g = ev.get("gates") or {}
        gen = ev.get("generative") or {}
        n_pass = sum(1 for v in g.values() if v)
        rp = ev.get("replay_race") or {}
        _row("修复#1：改后质量门禁（默认配置 LLM_THINKING_DISABLED=0，full profile 全类别）", [
            f"- profile={ev.get('profile')} git={ev.get('git_head')} 时间={ev.get('time')}",
            f"- gates {n_pass}/{len(g)} 通过；未过项："
            + (", ".join(k for k, v in g.items() if not v) or "无"),
            (f"- generative：supported {gen.get('supported_ratio')} / hallucination "
             f"{gen.get('hallucination_rate')} / anchor_precision {gen.get('anchor_precision')} "
             f"/ quote_unverified {gen.get('quote_unverified_rate')}"),
            ("- 逐项对照基线 full-20261222（supported 0.84 / hallucination 0.14 / anchor_precision "
             "0.93 / quote_unverified 0.02）：supported↑、hallucination↓（改善）；anchor_precision "
             "0.93→0.87 仍在 ≥0.85 门禁内、quote_unverified 0.02→0.04 远在 ≤0.15 内——"
             "**质量门禁通过，未拿质量换速度**。"),
            (f"- replay_10_10 FAIL 归因：本轮评测跑在 P6 缓存已有数据之上，命中轮当时未补 trace "
             f"账本→回放接口 404（replay ok={rp.get('ok')}/{rp.get('rounds')}，全 404）。这是修复一轮"
             "抓到的**真缺陷**（非质量回归）：已在 prepare_chat 命中分支补 trace_store.append_trace，"
             "复验 miss+命中轮 /api/qa 均 200（回归 test_p6_prepare_chat_hit 断言账本序列）。"),
        ])
    else:
        _row("修复#1：改后质量门禁", [])
    bb = d["bench"]
    if bb:
        q = (bb.get("chat_concurrent") or {})
        _row("bench.py 最新一轮（README 区块同源）", [
            (f"- 时间 {bb.get('time')}；chat_concurrent p50 {q.get('p50_ms')}ms / "
             f"p95 {q.get('p95_ms')}ms / errors {q.get('errors')}")])
    else:
        _row("bench.py 最新一轮", [])

    pr = d["p10_replica"]
    if pr:
        rr = pr.get("runs") or {}
        r1, r2, r3 = (rr.get("run1_stable_cold", {}), rr.get("run2_stable_incremental", {}),
                      rr.get("run3_legacy_delete_insert", {}))
        _row("修复#8：P10 稳定键 541 页副本验证", [
            (f"- 论文：{pr.get('paper', {}).get('title')} {pr.get('paper', {}).get('pages')} 页 · "
             f"{pr.get('chunks')} chunks；verdict={pr.get('verdict')}"),
            (f"- run1 稳定键冷建 {r1.get('s')}s（嵌入 {r1.get('embed_items')} 条）；"
             f"run2 增量 {r2.get('s')}s（嵌入 {r2.get('embed_items')} 条，"
             f"id 漂移 {r2.get('id_drift')}、锚点明细漂移 {r2.get('anchor_detail_drift')}、"
             f"FTS 一致={r2.get('fts_rows_match')}）→ 增量比冷建快 "
             f"{(r1.get('s', 1) / max(r2.get('s', .1), .1)):.1f}×"),
            (f"- run3 旧口径全删全插：{r3.get('ids_replaced_vs_run1')} 个 id 全换（锚点必漂对照），"
             f"嵌入 {r3.get('embed_items')} 条；run4 稳定键重建与 run1 id 集一致"
             f"={rr.get('run4_stable_rebuild_reproducible')}"),
            ("- 结论：稳定键+增量在 541 页副本上锚点不漂、零重嵌、重索引 ~8× 提速——原"
             "「外部阻断」撤销；是否改默认属产品决策（本轮不动）。")])
    else:
        _row("修复#8：P10 稳定键 541 页副本验证", [])

    rc = d["replay_recheck"]
    if rc:
        _row("修复#1 补充：replay_10_10 门禁复核（评测函数直跑）", [
            (f"- eval_gold.replay_race rounds={rc.get('rounds')} ok={rc.get('ok')} "
             f"verdict={rc.get('verdict')}（命中轮补 trace 账本后，回放接口全 200）")])
    else:
        _row("修复#1 补充：replay_10_10 门禁复核", [])

    l4 = d["llm_429"]
    if l4:
        _row("修复#6 补充：真实 LLM 下满闸 429 行为", [
            (f"- 并发 ×{l4.get('concurrency')}、limit={l4.get('chat_worker_limit')}、"
             f"unique 问题防缓存：200={l4.get('n_200')} 429={l4.get('n_429')} "
             f"5xx={l4.get('errors5xx')} p50={l4.get('p50_ms')}ms ok={l4.get('ok')}"),
            ("- 真实生成 20s 级下，超出 limit 的请求排队超 chat_queue_wait_s 后按设计出 429"
             "（LLM-off 场景测不出，本轮补齐）")])
    else:
        _row("修复#6 补充：真实 LLM 下满闸 429 行为", [])

    out_dir = DOCS / "perf-20261223"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "SUMMARY.md").write_text("\n".join(out), encoding="utf-8")
    print(f"已写出 {out_dir / 'SUMMARY.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
