#!/usr/bin/env python
"""纵向拓展修复一轮 · SUMMARY 渲染器（R5）。

从 before.json / after.json 与阶段 2/3/4 的评测 JSON 渲染
`docs/acceptance/vfix-round1-20261225/SUMMARY.md`。数字只从 JSON 读，不手写；
缺的产物如实标「未生成」——不猜、不补。

用法：cd api && ./.venv/Scripts/python.exe -X utf8 scripts/render_vfix_summary.py
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

API = Path(__file__).resolve().parents[1]
ROUND = API.parent / "docs" / "acceptance" / "vfix-round1-20261225"

# 阶段 2 · 金标与评测产物（G1–G5）
STAGE2 = {
    "G1 conflicts": ROUND / "g1_conflicts" / "eval_conflicts.json",
    "G2 cell anchor": ROUND / "g2_cell_anchor" / "eval_cell_anchor.json",
    "G3a translation block": ROUND / "g3a_translation_block" / "eval_translation_block.json",
    "G3b translation align": ROUND / "g3b_translation_align" / "eval_translation_align.json",
    "G4 memory conflict": ROUND / "g4_memory_conflict" / "eval_memory_conflict.json",
    "G5 human_labels_v5": ROUND / "human_labels_v5.csv",
}
# 阶段 3/4 · 定向验证与离线重放
STAGE3 = {
    "S2 claims eval": ROUND / "claims" / "eval_claims.json",
    "S2 sufficiency eval": ROUND / "sufficiency" / "eval_sufficiency.json",
    "S5 number_not_in_evidence 归因": ROUND / "s5_number_guard" / "s5_number_guard.json",
    "S6 artifacts SHA256 重放": ROUND / "s6_artifact_replay" / "s6_artifact_replay.json",
    "S7 readout guardrail 重放": ROUND / "s7_readout_guard" / "s7_readout_guard.json",
    "R2 e2e": ROUND / "e2e" / "e2e_result.json",
    "R3 compare 定向真跑": ROUND / "r3_compare" / "eval_compare_cells.json",
    # R4 的数字读归档脚本压出来的 r4_summary.json（它与修前归档逐题对照）；完整存档在同目录 eval_gold.json
    "R4 子集真跑": ROUND / "subset" / "r4_summary.json",
}
# 计划给的达标线（方针口径）。只用来渲染「过线 / 未达」；eval_gold 的门禁阈值一个都没动。
LINES = {
    "g1_precision": 0.95,
    "g1_recall": 0.75,
    "g2_cell": 0.90,
    "g3_precision": 0.80,
    "g3_recall": 0.70,
    "g4_precision": 0.80,
    "r3_cell_quote": 0.90,
}


def _load(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 —— 缺产物如实标未生成，异常在表里可见
        return None


def _exists_label(p: Path) -> str:
    try:
        rel = p.relative_to(ROUND).as_posix()
    except ValueError:
        rel = p.as_posix()
    return f"`{rel}`" if p.exists() else "未生成"


def _x(v, nd: int = 3):
    """None → 「—」（样本里没有这一类时不冒充 0）。"""
    return "—" if v is None else (round(v, nd) if isinstance(v, float) else v)


def _verdict(v, line: str) -> str:
    return "过线" if isinstance(v, int | float) and v >= LINES[line] else "未达"


def _cov(cells: list, key: str) -> str:
    return " / ".join(f"`{c.get('chunk_id')}` {_x(c.get(key))}" for c in cells) if cells else "—"


def _baseline_section(before: dict | None, after: dict | None) -> list[str]:
    lines = ["## 1. 修前 / 修后对照（只引用 before.json、after.json）", ""]
    if not before or not after:
        lines.append("- 缺少 before.json 或 after.json（阶段 0/1 未完成）。")
        return lines
    b, a = before.get("conflicts", {}), after.get("conflicts", {})
    bp, ap = before.get("polarity", {}), after.get("polarity", {})
    bi, ai = before.get("claim_ids", {}), after.get("claim_ids", {})
    bc, ac = before.get("compare_cells", {}), after.get("compare_cells", {})
    bn, an = (before.get("number_not_in_evidence", {}),
              after.get("number_not_in_evidence", {}))
    pair_row = (
        f"| conflicts 对数 / 被标题数 | {b.get('pairs')} 对 / {b.get('questions')} 题 | "
        f"{a.get('pairs')} 对 / {a.get('questions')} 题 |"
    )
    pol_row = (
        f"| polarity negative 占比 | {bp.get('negative')}/{bp.get('claims')} "
        f"({bp.get('negative_ratio')}) | {ap.get('negative')}/{ap.get('claims')} "
        f"({ap.get('negative_ratio')}) |"
    )
    nonneg_row = (
        f"| 仅因常见非否定词被判 negative | {bp.get('nonneg_only_count')} | "
        f"{ap.get('nonneg_only_count')} |"
    )
    id_row = (
        f"| claim_id 数值不同但归一 ID 相同 | {bi.get('collisions')} | "
        f"{ai.get('collisions')} |"
    )
    prov_row = (
        f"| compare cell_quote_provenance（归档） | {bc.get('archive_provenance')} | "
        f"{ac.get('archive_provenance')} |"
    )
    cov_row = (f"| 两个失败格离线重放覆盖率 | {_cov(bc.get('replay') or [], 'old_coverage')} | "
               f"{_cov(ac.get('replay') or [], 'new_coverage')} |")
    num_row = (
        f"| number_not_in_evidence 题 / 数字 | {bn.get('questions')} 题 / "
        f"{bn.get('numbers')} 个 | {an.get('questions')} 题 / {an.get('numbers')} 个 |"
    )
    gone = (b.get("pairs") or 0) - (a.get("pairs") or 0)
    lines += [
        "| 指标 | 修前（before.json） | 修后（after.json） |",
        "|---|---|---|",
        pair_row, pol_row, nonneg_row, id_row, prov_row, cov_row, num_row,
        "",
        (f"注：after.json 的 conflicts 只剩 {a.get('pairs')} 对（同主体同指标同模板、单数值位不同），"
         f"其余 {gone} 对不再误报；逐对清单见 after.json 的 conflicts.per_question。"),
        "",
    ]
    return lines


def _table(title: str, items: dict, note: str = "") -> list[str]:
    lines = [f"## {title}", "", "| 项 | 产物 | 状态 |", "|---|---|---|"]
    for name, path in items.items():
        lines.append(f"| {name} | {_exists_label(path)} | {'已生成' if path.exists() else '未生成'} |")
    if note:
        lines += ["", note]
    lines.append("")
    return lines


def _numbers_section(d: dict) -> list[str]:
    """阶段 2/3/4 的关键数字：全部从评测 JSON 读；缺哪个就标「未生成」。"""
    lines = ["## 4. 金标上的实测数字（全部读自评测 JSON；标签是模型标注，非人工）", ""]
    g1 = d["G1 conflicts"]
    if g1:
        b, a = g1.get("before") or {}, g1.get("after") or {}
        ob, oa = b.get("overall", {}), a.get("overall", {})
        tb, ta = (b.get("positive_recall_by_template") or {}), (a.get("positive_recall_by_template") or {})
        agree = g1.get("annotator_agreement") or {}
        src = ((_load(API / "scripts" / "goldset_conflicts.json") or {}).get("by_source") or {})
        lines += [
            "| G1 冲突规则（同一批对上跑修前/修后规则） | 精确率 | 召回 | F1 | tp / fp / fn |",
            "|---|---|---|---|---|",
            (f"| 修前（{g1.get('baseline_ref')} 的 relations.py） | {_x(ob.get('precision'))} | "
            f"{_x(ob.get('recall'))} | {_x(ob.get('f1'))} | {ob.get('tp')} / {ob.get('fp')} / {ob.get('fn')} |"),
            (f"| 修后（保守版） | {_x(oa.get('precision'))} | {_x(oa.get('recall'))} | "
            f"{_x(oa.get('f1'))} | {oa.get('tp')} / {oa.get('fp')} / {oa.get('fn')} |"),
            "",
            (f"金标 {g1.get('n')} 对（归档 {(src.get('archive') or {}).get('n', '—')} + "
             f"构造 {(src.get('constructed') or {}).get('n', '—')}），真冲突 {g1.get('n_conflict')}"
             f"（模板相同 {g1.get('n_conflict_template_identical')}、模板不同 "
             f"{(g1.get('n_conflict') or 0) - (g1.get('n_conflict_template_identical') or 0)}）；"
             f"两名模型标注员原始一致 {agree.get('raw_agreement')}、κ {agree.get('kappa')}。"),
            (f"修后正例召回：模板相同 {_x((ta.get('template_identical') or {}).get('recall'))}、"
             f"模板不同 {_x((ta.get('template_different') or {}).get('recall'))}"
             f"（修前分别为 {_x((tb.get('template_identical') or {}).get('recall'))} / "
             f"{_x((tb.get('template_different') or {}).get('recall'))}）。"),
            "",
        ]
    else:
        lines += ["- G1：未生成。", ""]
    g4 = d["G4 memory conflict"]
    if g4:
        bf = g4.get("before_F6_label_only") or {}
        lines += [(f"- **G4 记忆冲突**：{g4.get('n_cases')} 个合成案例 / {g4.get('n_pairs')} 对 / "
                  f"真冲突 {g4.get('n_conflict_pairs')}。修后 P {_x(g4.get('precision'))} · "
                  f"R {_x(g4.get('recall'))} · F1 {_x(g4.get('f1'))}（返回 {g4.get('conflicts_returned')}）；"
                  f"F6 之前（只剥冒号标签）返回 {bf.get('n_returned')}、R {_x(bf.get('recall'))}。"), ""]
    g2 = d["G2 cell anchor"]
    if g2:
        n_papers = len({r.get("paper_id") for r in g2.get("rows") or []})
        n_exact = sum(1 for r in g2.get("rows") or [] if r.get("exact"))
        lines += [(f"- **G2 表格格子**（{g2.get('n')} 条 / {n_papers} 篇）：列对 {_x(g2.get('col_acc'))} · "
                  f"行对 {_x(g2.get('row_acc'))} · **行列全对 {_x(g2.get('cell_exact_acc'))}"
                  f"（{n_exact}/{g2.get('n')}）** · 回退表体（fallback）{_x(g2.get('fallback_rate'))}。"), ""]
    g3a = d["G3a translation block"]
    if g3a:
        pf = g3a.get("per_fact") or {}
        cells = []
        for k, label in (("numbers_preserved", "数值"), ("entities_preserved", "专名"),
                         ("negation_preserved", "否定")):
            v = pf.get(k) or {}
            cells.append(f"{label}：金标被破坏 {_x(v.get('n_violated_in_gold'))} · 误报 {v.get('fp')} · "
                         f"漏报 {v.get('fn')} · P {_x(v.get('precision'))} · R {_x(v.get('recall'))}")
        lines += [f"- **G3a 译文保真**（自然集 {g3a.get('n')} 块）：" + "；".join(cells) + "。"]
        pert = g3a.get("perturbed") or {}
        det = "；".join(f"{k} {_x(v.get('detection_rate'))}（n={v.get('n')}）"
                       for k, v in pert.items() if v.get("expected") is False)
        fa = "；".join(f"{k} {_x(v.get('false_alarm_rate'))}（n={v.get('n')}）"
                      for k, v in pert.items() if v.get("expected") is True)
        if det:
            lines += [f"  - 扰动集检出率（应报）：{det}。",
                      f"  - 等价写法误报率（不应报）：{fa}。"]
        bf = g3a.get("before_F3") or {}
        if bf:
            bpf, bpert = bf.get("per_fact") or {}, bf.get("perturbed") or {}
            FACT_LABELS = (("numbers_preserved", "数值"), ("entities_preserved", "专名"),
                           ("negation_preserved", "否定"))
            fa_cmp = "、".join(f"{label} {(bpf.get(k) or {}).get('fp')}→{(pf.get(k) or {}).get('fp')}"
                              for k, label in FACT_LABELS)
            det_cmp = "、".join(f"{k} {_x((bpert.get(k) or {}).get('detection_rate'))}→{_x(v.get('detection_rate'))}"
                               for k, v in pert.items() if v.get("expected") is False)
            lines += [(f"  - 同一批样本上的修前（`{g3a.get('baseline_ref')}` 的 check_fidelity）→ 修后："
                       f"自然集误报 {fa_cmp}；扰动集检出率 {det_cmp}。"), ""]
        lines.append("")
    g3b = d["G3b translation align"]
    if g3b:
        m = g3b.get("alignment_micro") or {}
        seg = g3b.get("segmentation_identical_rate") or {}
        n_pairs = sum(r.get("n_ref_pairs", 0) for r in g3b.get("rows") or [])
        lines += [(f"- **G3b 句级对齐**（{g3b.get('n_blocks')} 块 / {n_pairs} 句对）："
                  f"P {_x(m.get('precision'))} · R {_x(m.get('recall'))} · F1 {_x(m.get('f1'))} · "
                  f"块级全对 {_x(g3b.get('block_exact_rate'))} · 分段一致率 {_x(seg.get('both'))}。"), ""]
    su = d["S2 sufficiency eval"]
    if su:
        reasons = "；".join(su.get("acc_fail_reasons") or [])
        lines += [(f"- **S2 充分性判别力护栏**（归档 {su.get('n')} 题）：模块对全部题输出 sufficient，"
                  f"acc {_x(su.get('verdict_accuracy'))} = 恒判 sufficient 的基线 "
                  f"{_x(su.get('baseline_always_sufficient'))}（增益 {_x(su.get('acc_gain_over_baseline'))}）"
                  f"→ `acc_pass` = {su.get('acc_pass')}（{reasons}）。"), ""]
    s5 = d["S5 number_not_in_evidence 归因"]
    if s5:
        bf, af = s5.get("before") or {}, s5.get("after") or {}
        lines += [(f"- **S5 number_not_in_evidence 归因**：被标题数 {bf.get('n_questions_flagged')} → "
                  f"{af.get('n_questions_flagged')}（去掉重放副本后 "
                  f"{af.get('n_questions_flagged_excluding_replay_copies')}；重放把 "
                  f"{af.get('replay_distinct_questions')} 道题复制出 {af.get('replay_copies_flagged')} 份被标副本）；"
                  f"引用表格 chunk 的被标 claim {af.get('claims_citing_table_chunks')} 条，其中「只因剥前缀才缺失」的 "
                  f"token {len(af.get('tokens_missing_only_because_prefix_stripped') or [])} 个。"
                  f"结论：{s5.get('conclusion')}"), ""]
    s7 = d["S7 readout guardrail 重放"]
    if s7:
        lines += [(f"- **S7 读数护栏离线重放**：figure 类 {s7.get('n_figure_questions')} 题，引用读数块 "
                  f"{s7.get('n_citing_readout_chunks')} 题、答案用了读数数字 "
                  f"{s7.get('n_answers_using_readout_numbers')} 题，其中含未佐证读数 "
                  f"{s7.get('n_with_uncorroborated_readout_numbers')} 题，护栏触发 "
                  f"{s7.get('n_guard_fired_replay')} 次。读法：{s7.get('reading')}"), ""]
    s6 = d["S6 artifacts SHA256 重放"]
    if s6:
        lines += [(f"- **S6 证据清单重放**：库内 artifacts {s6.get('artifacts_in_db')} 行，"
                  f"重放 {s6.get('replayed')} 条，指纹一致 {s6.get('n_fingerprint_ok')}，整条一致 "
                  f"{s6.get('n_ok')}，证据项 {s6.get('evidence_ok')}/{s6.get('evidence_entries')} → "
                  f"{'通过' if s6.get('pass') else '未通过'}。"), ""]
    r3 = d["R3 compare 定向真跑"]
    if r3:
        cmp_ = r3.get("compare") or {}
        qs = cmp_.get("questions_detail") or []
        n_ok = sum(1 for q in qs if q.get("ok"))
        lines += [(f"- **R3 对比 3 题定向真跑**：cell_quote_provenance = {_x(cmp_.get('cell_quote_provenance'))}"
                  f"（修前归档 0.80，线 ≥0.90）· 格 {cmp_.get('found')}/{cmp_.get('cells')} · "
                  f"gold_cell_acc {_x(cmp_.get('gold_cell_acc'))} · unsupported_ratio "
                  f"{_x(cmp_.get('unsupported_ratio'))} · missing_honest {_x(cmp_.get('missing_honest'))} · "
                  f"整题通过 {n_ok}/{cmp_.get('questions')}（compare_ok={cmp_.get('ok')}）· "
                  f"用时 {r3.get('elapsed_s')}s。"), ""]
    ee = d["R2 e2e"]
    if ee:
        lines += [(f"- **R2 e2e**：{ee.get('passed')} passed / {ee.get('failed')} failed / "
                  f"{ee.get('skipped')} skipped（{ee.get('existing')} 条既有 + {ee.get('added')} 条新增 "
                  f"`vertical.spec.ts`）。"), ""]
    r4 = d["R4 子集真跑"]
    if r4:
        el = r4.get("elapsed_s") or {}
        foc = r4.get("focus_guardrails_before_after") or {}
        c_a, c_b = r4.get("conflicts_after") or {}, r4.get("conflicts_before_archive") or {}
        nn_a, nn_b = (r4.get("number_not_in_evidence_after") or {},
                      r4.get("number_not_in_evidence_before_archive") or {})
        val = r4.get("evidence_validity") or {}
        gates = r4.get("gates") or {}
        rev = r4.get("conflicts_review") or {}
        rows = r4.get("answer_conflict_review") or []
        n_fa = sum(1 for x in rows if x.get("verdict") == "false_alarm")
        n_td = sum(1 for x in rows if x.get("verdict") == "true_difference")
        aq = r4.get("answer_quality_listed_only") or {}
        cats = "、".join(f"{k} {v}" for k, v in (r4.get("by_category") or {}).items())
        foc_s = "、".join(f"{k} {v.get('before_questions')}→{v.get('after_questions')} 题"
                         for k, v in foc.items())
        missed = rev.get("n_missed_true_after") or 0
        missed_s = (f"；修后新回答里未被报出的已知真差异 {missed} 处"
                    f"（模板不同，保守规则按设计不判；见 answer_conflict_review）" if missed else "")
        lines += [
            (f"- **R4 子集真跑**（{r4.get('n_questions')} 题：{cats}；修前归档同批 "
             f"{r4.get('n_questions_archive')} 题，只取核心题库问答段）：证据"
             f"{'有效' if val.get('valid') else '**无效**'}（rerank_degraded / timeout / llm_call_failed / "
             f"graph_error 被标题数 {json.dumps(val.get('bad_guardrails'), ensure_ascii=False)}）· "
             f"单题用时中位 {_x(el.get('median'))}s、最大 {_x(el.get('max'))}s · 门禁通过 "
             f"{r4.get('gates_passed', sum(1 for v in gates.values() if v))}/{len(gates)}。"),
            f"  - 同一批题上的护栏（被标题数，修前归档 → 修后）：{foc_s}。",
            (f"  - 冲突对数（同一把尺子重放）：修前归档 {c_b.get('pairs')} 对 / {c_b.get('questions')} 题 → "
             f"修后 {c_a.get('pairs')} 对 / {c_a.get('questions')} 题。修前归档被 `answer_conflict` 标的 "
             f"{len(rows)} 题逐题核对：误报 {n_fa}、真差异 {n_td}{missed_s}（核对由模型会话完成，非人工）。"),
            (f"  - `number_not_in_evidence`：修前归档 {nn_b.get('questions')} 题 / {nn_b.get('numbers')} 个 → "
             f"修后 {nn_a.get('questions')} 题 / {nn_a.get('numbers')} 个；`readout_guardrail` 修后 "
             f"{len(r4.get('readout_guardrail_questions_after') or [])} 题。"),
            (f"  - 回答质量（判卷器未校准，仅列示）：correct_judged 修前 "
             f"{json.dumps(aq.get('correct_judged_before_archive'), ensure_ascii=False)} → 修后 "
             f"{json.dumps(aq.get('correct_judged_after'), ensure_ascii=False)}。"),
            "",
        ]
    else:
        lines += [("- **R4 子集真跑**：未执行——另一个会话的全量评测一直在跑，按计划不同时跑两份；"
                   "修后各护栏在新回答上的触发数没有数字。"), ""]
    return lines


def _verdict_section(d: dict) -> list[str]:
    """每条金标线一个判定；过线 / 未达由数字对计划线算出，不手写结论数字。"""
    lines = ["## 5. 判定", ""]
    lines.append("- 阶段 1 五项修复（F1–F5）已实现并各带单测；接手后另修 F6（记忆引导语剥离）、"
                 "F7（`AgentState` 声明 final 超集字段）与 F8（表格前缀剥离对无合成头文本保持旧行为），见 git log。")
    g1 = d["G1 conflicts"]
    if g1:
        oa = (g1.get("after") or {}).get("overall") or {}
        lines.append(f"- G1 冲突规则：精确率 {_x(oa.get('precision'))}（线 ≥{LINES['g1_precision']}，"
                     f"{_verdict(oa.get('precision'), 'g1_precision')}）；召回 {_x(oa.get('recall'))}"
                     f"（方针线 ≥{LINES['g1_recall']}，{_verdict(oa.get('recall'), 'g1_recall')}）"
                     "——保守规则只抓模板完全相同的冲突，改述类结构性漏报，如实记缺口，不回头调规则凑线。")
    g2 = d["G2 cell anchor"]
    if g2:
        lines.append(f"- G2 表格格子：行列全对 {_x(g2.get('cell_exact_acc'))}"
                     f"（方针线 ≥{LINES['g2_cell']}，{_verdict(g2.get('cell_exact_acc'), 'g2_cell')}）"
                     "——`find_cell` 只区分列不区分行，如实记缺口。")
    g3a = d["G3a translation block"]
    if g3a:
        pf = g3a.get("per_fact") or {}
        fp = sum(v.get("fp") or 0 for v in pf.values())
        fn = sum(v.get("fn") or 0 for v in pf.values())
        bad = sum(v.get("n_violated_in_gold") or 0 for v in pf.values())
        tp = bad - fn
        p = tp / (tp + fp) if tp + fp else None
        r = tp / bad if bad else None
        split = f"{tp} 条为真、{fp} 条为误报" if tp else f"{fp} 条警告全部是误报"
        bf = g3a.get("before_F3") or {}
        trade = ""
        if bf:
            bpf, apert = bf.get("per_fact") or {}, g3a.get("perturbed") or {}
            bpert = bf.get("perturbed") or {}
            b_fp = sum(v.get("fp") or 0 for v in bpf.values())
            trade = (f"修前 → 修后（同一批样本，`{g3a.get('baseline_ref')}`）：删否定检出 "
                     f"{_x((bpert.get('negation_drop') or {}).get('detection_rate'))} → "
                     f"{_x((apert.get('negation_drop') or {}).get('detection_rate'))}，删专名检出 "
                     f"{_x((bpert.get('entity_drop') or {}).get('detection_rate'))} → "
                     f"{_x((apert.get('entity_drop') or {}).get('detection_rate'))}，自然集误报 {b_fp} → {fp} 条"
                     "——修前在生产方向（英→中）否定检查从不触发，修后能触发，但正常译文上的警告仍几乎全是误报。")
        lines.append(f"- G3 译文保真：自然集上警告精确率 {_x(p)}（线 ≥{LINES['g3_precision']}，"
                     f"{_verdict(p, 'g3_precision')}）、召回 {_x(r)}（线 ≥{LINES['g3_recall']}，"
                     f"{_verdict(r, 'g3_recall')}）——{split}。{trade}"
                     "警告只供「待核对」，如实记缺口。")
    g4 = d["G4 memory conflict"]
    if g4:
        lines.append(f"- G4 记忆冲突：精确率 {_x(g4.get('precision'))}"
                     f"（线 ≥{LINES['g4_precision']}，{_verdict(g4.get('precision'), 'g4_precision')}）；"
                     f"召回 {_x(g4.get('recall'))}（改述类漏报）。"
                     "`memory_conflict_detect` 仍默认关，是否默认开由你定。")
    r3 = d["R3 compare 定向真跑"]
    if r3:
        cmp_ = r3.get("compare") or {}
        lines.append(f"- R3 对比 3 题：`cell_quote_provenance` {_x(cmp_.get('cell_quote_provenance'))}"
                     f"（修前归档 0.80，目标 ≥{LINES['r3_cell_quote']}，"
                     f"{_verdict(cmp_.get('cell_quote_provenance'), 'r3_cell_quote')}）；整题 "
                     f"`compare_ok` = {cmp_.get('ok')}——层数/参数量题的 BERT 格引文取到表头行，"
                     "与 G2 同源，如实记缺口。")
    ee = d["R2 e2e"]
    if ee:
        ok = ee.get("failed") == 0 and ee.get("skipped") == 0
        lines.append(f"- R2 e2e：{ee.get('passed')} passed / {ee.get('failed')} failed / "
                     f"{ee.get('skipped')} skipped → {'达标' if ok else '未达标'}"
                     f"（{ee.get('existing')} 条既有全过 + {ee.get('added')} 条新增）。")
    r4 = d["R4 子集真跑"]
    if r4:
        val = r4.get("evidence_validity") or {}
        gates = r4.get("gates") or {}
        foc = r4.get("focus_guardrails_before_after") or {}
        rev = r4.get("conflicts_review") or {}
        rows = r4.get("answer_conflict_review") or []
        n_fa = sum(1 for x in rows if x.get("verdict") == "false_alarm")
        n_td = sum(1 for x in rows if x.get("verdict") == "true_difference")
        ac = foc.get("answer_conflict") or {}
        nn = foc.get("number_not_in_evidence") or {}
        lines.append(f"- R4 子集真跑：{r4.get('n_questions')} 题跑完，证据"
                     f"{'有效' if val.get('valid') else '**无效**（出现 rerank_degraded / timeout / llm_call_failed，不能当证据）'}"
                     f"；门禁通过 {r4.get('gates_passed')} / {len(gates)}。"
                     f"`answer_conflict` 被标题数 {ac.get('before_questions')} → {ac.get('after_questions')}"
                     f"——修前的 {len(rows)} 题里 {n_fa} 题是误报（已清掉）、{n_td} 题是真差异"
                     f"{('，修后新回答里未被报出（G1 召回缺口的真实一例）') if rev.get('n_missed_true_after') else ''}；"
                     f"`number_not_in_evidence` 被标题数 {nn.get('before_questions')} → {nn.get('after_questions')}；"
                     f"`readout_guardrail` 修后 {len(r4.get('readout_guardrail_questions_after') or [])} 题；"
                     f"`memory_conflict` 默认关且评测不带记忆，"
                     f"{(foc.get('memory_conflict') or {}).get('after_questions')} 题。")
    else:
        lines.append("- R4 子集真跑：**未做**（另一个会话的全量评测一直在跑）——修后 `answer_conflict` / "
                     "`memory_conflict` / `number_not_in_evidence` / `readout_guardrail` 在新回答上的触发数没有数字。")
    lines += ["- 门禁阈值未改；`docs/acceptance/eval-spec.md` 未编辑（待同步条目见 HANDOFF.md）。", ""]
    return lines


def main() -> int:
    ap = argparse.ArgumentParser(description="纵向拓展修复一轮 · SUMMARY 渲染器")
    ap.add_argument("--out", default=str(ROUND / "SUMMARY.md"))
    args = ap.parse_args()
    before = _load(ROUND / "before.json")
    after = _load(ROUND / "after.json")
    data = {k: _load(p) for k, p in {**STAGE2, **STAGE3}.items()}
    lines = [
        "# 纵向拓展修复一轮 · SUMMARY（脚本渲染，数字不手写）",
        "",
        f"- 生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        "- 渲染器：`api/scripts/render_vfix_summary.py`",
        "- 输入：`before.json`、`after.json` 及各评测 JSON（缺失如实标「未生成」）",
        "",
    ]
    lines += _baseline_section(before, after)
    lines += _table("2. 阶段 2 金标与评测（G1–G5）", STAGE2,
                    "金标标签来自两名**模型**标注员（阿里云 deepseek-v4.1-flash + ZCode 会话内标注），不是人工真值；"
                    "`api/scripts/verify_goldset_vfix.py` 静态自检全过。")
    lines += _table("3. 阶段 3/4 定向验证（S / R）", STAGE3)
    lines += _numbers_section(data)
    lines += _verdict_section(data)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"已写出 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
