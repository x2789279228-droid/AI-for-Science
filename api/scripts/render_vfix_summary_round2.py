#!/usr/bin/env python
"""纵向拓展修复二轮 · SUMMARY 渲染器。

从二轮的评测 JSON（`*_round2.json`、三批留出集、真实译文对照、提交前实测）渲染
`docs/acceptance/vfix-round1-20261225/SUMMARY-round2.md`。一轮的数字从一轮的 JSON 读，两轮并排。
数字只从 JSON 读，不手写；缺的产物如实标「未生成」——不猜、不补。

口径提醒（渲染进文档）：开发集上反复看过的数字不是无偏数字；V7 的无偏数字只看第三批留出集。

用法：cd api && ./.venv/Scripts/python.exe -X utf8 scripts/render_vfix_summary_round2.py
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

API = Path(__file__).resolve().parents[1]
ROUND = API.parent / "docs" / "acceptance" / "vfix-round1-20261225"
LINES = {"g1_precision": 0.95, "g1_recall": 0.75, "g2_cell": 0.90,
         "g3_precision": 0.80, "g3_recall": 0.70, "g4_precision": 0.80, "r3_cell_quote": 0.90}
FACT_LABELS = (("numbers_preserved", "数值"), ("entities_preserved", "专名"), ("negation_preserved", "否定"))
PERT_LABELS = {"number_remove": "删数字", "number_change": "改数字", "entity_drop": "删专名",
               "negation_drop": "删否定", "number_to_chinese": "阿拉伯数字→中文数字",
               "hours_to_days": "小时→天", "percent_to_fraction": "百分数→小数"}


def _load(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 —— 缺产物如实标未生成
        return None


def _x(v, nd: int = 3):
    return "—" if v is None else (round(v, nd) if isinstance(v, float) else v)


def _verdict(v, line: str) -> str:
    return "过线" if isinstance(v, int | float) and v >= LINES[line] else "未达"


def _tag(p: Path) -> str:
    try:
        rel = p.relative_to(ROUND).as_posix()
    except ValueError:
        rel = p.as_posix()
    return f"`{rel}`" if p.exists() else f"未生成（`{rel}`）"


def _g1(r1: dict | None, r2: dict | None) -> list[str]:
    lines = ["### G1 冲突规则（74 对，真冲突 24；标签是模型标注）", ""]
    if not r1 or not r2:
        lines += [(f"- G1：一轮 {_tag(ROUND / 'g1_conflicts/eval_conflicts.json')} · 二轮 "
                   f"{_tag(ROUND / 'g1_conflicts/eval_conflicts_round2.json')}。"), ""]
        return lines
    o1, o2 = (r1.get("after") or {}).get("overall") or {}, (r2.get("after") or {}).get("overall") or {}
    b = (r2.get("before") or {}).get("overall") or {}
    t1 = ((r1.get("after") or {}).get("positive_recall_by_template") or {})
    t2 = ((r2.get("after") or {}).get("positive_recall_by_template") or {})
    lines += [
        "| 版本 | 精确率 | 召回 | F1 | tp / fp / fn | 模板相同召回 | 模板不同召回 |",
        "|---|---|---|---|---|---|---|",
        (f"| F1 之前（`{r2.get('baseline_ref')}`） | {_x(b.get('precision'))} | {_x(b.get('recall'))} | "
         f"{_x(b.get('f1'))} | {b.get('tp')} / {b.get('fp')} / {b.get('fn')} | — | — |"),
        (f"| 一轮（保守版，只认模板完全相同） | {_x(o1.get('precision'))} | {_x(o1.get('recall'))} | "
         f"{_x(o1.get('f1'))} | {o1.get('tp')} / {o1.get('fp')} / {o1.get('fn')} | "
         f"{_x((t1.get('template_identical') or {}).get('recall'))} | {_x((t1.get('template_different') or {}).get('recall'))} |"),
        (f"| 二轮（模板不同按内容词框架判） | {_x(o2.get('precision'))} | {_x(o2.get('recall'))} | "
         f"{_x(o2.get('f1'))} | {o2.get('tp')} / {o2.get('fp')} / {o2.get('fn')} | "
         f"{_x((t2.get('template_identical') or {}).get('recall'))} | {_x((t2.get('template_different') or {}).get('recall'))} |"),
        "",
        f"读法：{r2.get('reading')}",
        "",
    ]
    return lines


def _g2(r1: dict | None, r2: dict | None) -> list[str]:
    lines = ["### G2 表格格子定位（32 条 / 19 篇 + 三批留出集 32 条）", ""]
    if not r1 or not r2:
        lines += ["- G2：产物未生成。", ""]
        return lines
    lines += [
        "| 版本 | 列对 | 行对 | 行列全对 | 回退表体 |",
        "|---|---|---|---|---|",
        (f"| 一轮（`g2_cell_anchor/eval_cell_anchor.json`） | {_x(r1.get('col_acc'))} | {_x(r1.get('row_acc'))} | "
         f"**{_x(r1.get('cell_exact_acc'))}**（{round(r1.get('cell_exact_acc', 0) * r1.get('n', 1))}/{r1.get('n')}） | {_x(r1.get('fallback_rate'))} |"),
        (f"| 二轮（`eval_cell_anchor_round2.json`，开发集） | {_x(r2.get('col_acc'))} | {_x(r2.get('row_acc'))} | "
         f"**{_x(r2.get('cell_exact_acc'))}**（{round(r2.get('cell_exact_acc', 0) * r2.get('n', 1))}/{r2.get('n')}） | {_x(r2.get('fallback_rate'))} |"),
        "",
        "留出集（每批 32 条，代码冻结并提交后、看任何预测之前建集并盲审标签；标签是模型标注）：",
        "",
        "| 批次 | 冻结时的代码 | 冻结时的无偏数字 | 一轮实现同批 | 之后 |",
        "|---|---|---|---|---|",
    ]
    for i in (1, 2, 3):
        h = _load(ROUND / "g2_cell_anchor" / f"holdout{i}" / f"eval_holdout{i}.json")
        if not h:
            lines.append(f"| 第 {i} 批 | 未生成 | — | — | — |")
            continue
        hist = (h.get("history") or {})
        frozen = next(iter(hist.values()), None) if isinstance(hist, dict) else None
        if frozen:
            code = next(iter(hist)).replace("frozen_code_", "")
            unbiased = f"{frozen.get('exact')}/{frozen.get('n')}（{_x(frozen.get('exact', 0) / frozen.get('n', 1))}）"
            after = ("之后又按这批条目补了通用机制，现在的数字不再无偏" if i < 3
                     else "定稿代码，跑完未再改")
        else:
            code, unbiased, after = "31284077（V7 定稿）", f"{h.get('new_exact')}/{h.get('n')}（{_x(h.get('new_exact', 0) / h.get('n', 1))}）", "定稿代码，跑完未再改"
        lines.append(f"| 第 {i} 批（`holdout{i}/`） | {code} | {unbiased} | {h.get('old_exact')}/{h.get('n')} | {after}；现为 {h.get('new_exact')}/{h.get('n')} |")
    h3 = _load(ROUND / "g2_cell_anchor" / "holdout3" / "eval_holdout3.json")
    unbiased = (h3.get("new_exact", 0) / h3.get("n", 1)) if h3 else None
    lines += ["",
              (f"判定用第三批（定稿代码，无偏）：行列全对 {_x(unbiased)}（方针线 ≥{LINES['g2_cell']}，"
               f"{_verdict(unbiased, 'g2_cell')}）。开发集上的 {_x(r2.get('cell_exact_acc'))} 是看着这 32 条调出来的，不能当无偏数字。"
               f"读法：{r2.get('reading')}"),
              ""]
    return lines


def _g3(r1: dict | None, r2: dict | None, wild: dict | None) -> list[str]:
    lines = ["### G3a 译文保真（50 块自然集 + 扰动集；真实译文对照 894 块）", ""]
    if not r1 or not r2:
        lines += ["- G3a：产物未生成。", ""]
        return lines
    p1, p2 = r1.get("per_fact") or {}, r2.get("per_fact") or {}
    lines += ["| 事实 | 金标被破坏 | 一轮 误报 / 漏报 | 二轮 误报 / 漏报 |", "|---|---|---|---|"]
    for k, label in FACT_LABELS:
        a, b = p1.get(k) or {}, p2.get(k) or {}
        lines.append(f"| {label} | {b.get('n_violated_in_gold')} | {a.get('fp')} / {a.get('fn')} | {b.get('fp')} / {b.get('fn')} |")
    b1, b2 = r1.get("block_level") or {}, r2.get("block_level") or {}
    lines += [
        "",
        (f"块级（有 high 级警告 ⇔ 金标至少一个事实被破坏）：一轮 误报 {b1.get('fp')}/{(b1.get('n_violated_blocks_in_gold') or 0) + (b1.get('fp') or 0) + (b1.get('tn') or 0) - (b1.get('n_violated_blocks_in_gold') or 0) if b1.get('n_clean_blocks') is None else b1.get('n_clean_blocks')}"
         f" / 漏报 {b1.get('fn')}；二轮 误报 {b2.get('fp')}/{b2.get('n_clean_blocks')} / 漏报 {b2.get('fn')}/{b2.get('n_violated_blocks_in_gold')}。"),
        "",
        "扰动集（确定性构造，标签由构造方式给定；「真丢失」= 删的不是引用标记里的数字、专名被换后译文里确实没有了）：",
        "",
        "| 扰动 | n | 一轮 检出 | 二轮 检出 | 二轮 真丢失子集 |",
        "|---|---|---|---|---|",
    ]
    q1, q2 = r1.get("perturbed") or {}, r2.get("perturbed") or {}
    pooled = [0, 0]
    for k, label in PERT_LABELS.items():
        a, b = q1.get(k) or {}, q2.get(k) or {}
        if b.get("expected") is False:
            key1, key2 = "detection_rate", "detection_rate"
            sub = (f"{b.get('true_loss_flagged')}/{b.get('true_loss_n')}（{_x(b.get('true_loss_detection_rate'))}）")
            pooled[0] += b.get("true_loss_flagged") or 0
            pooled[1] += b.get("true_loss_n") or 0
        else:
            key1, key2 = "false_alarm_rate", "false_alarm_rate"
            sub = "—（等价写法，看误报）"
        lines.append(f"| {label}（应为{'破坏' if b.get('expected') is False else '保留'}） | {b.get('n')} | "
                     f"{_x(a.get(key1))}（{a.get('flagged')}） | {_x(b.get(key2))}（{b.get('flagged')}） | {sub} |")
    fa = [q2.get(k) or {} for k in ("number_to_chinese", "hours_to_days", "percent_to_fraction")]
    lines += ["",
              (f"真丢失子集合计检出 {pooled[0]}/{pooled[1]}（{_x(pooled[0] / pooled[1]) if pooled[1] else '—'}）；"
               f"等价写法误报 {sum(v.get('flagged') or 0 for v in fa)}/{sum(v.get('n') or 0 for v in fa)}"
               "（剩下那条是 `GPT-2` → `GPT-二`，报的是实体丢失，报得对）。"),
              ("自然集只有 1 个被破坏块（tb26；标注有分歧：标注员 A 判序数丢失、B 判数量保留），"
               "二轮不报它——自然集上的精确率 / 召回没有统计意义，召回看扰动集的真丢失子集。"),
              ""]
    if wild:
        rv = wild.get("high_now_review") or {}
        cnt = rv.get("counts") or {}
        if cnt and not rv.get("unreviewed"):
            grouped: dict[tuple[str, str], int] = {}
            for d in rv.get("detail") or []:
                grouped[(d.get("kind"), d.get("note") or "")] = grouped.get((d.get("kind"), d.get("note") or ""), 0) + 1
            kind_label = {"true": "属实", "false_positive": "误报"}
            det = "；".join(f"{kind_label.get(k, k)} {n} 块：{note}" for (k, note), n in grouped.items())
            review_txt = (f"现行译文逐块复核（`wild_translation_round2.review.json`，{rv.get('label_source')}）：属实 "
                          f"{cnt.get('true', 0)}、误报 {cnt.get('false_positive', 0)}。{det}。")
        else:
            review_txt = "逐块复核记录与当前 high 块不一致或缺失，未计数。"
        now, stale = wild.get("all.high_now"), wild.get("high_now_stale")
        lines += [(f"真实译文对照（`wild_translation_round2.json`；已存译文 {wild.get('n')} 块，其中 {wild.get('n_outside_dev')} 块不在金标里；"
                   f"只读）：high 级警告块 {wild.get('all.high_round1')} → {now}；只当前报 {wild.get('new_only_n')} 块"
                   f"（{'、'.join(x['block_id'] + '（' + ('失效行' if x.get('stale') else '现行行') + '）' for x in wild.get('new_only') or [])}）。"
                   f"当前的 {now} 块里 {stale} 块是失效缓存行（论文重新解析后块 id 错位，存的译文是别的块的；"
                   f"读侧校验会拒绝，阅读器看不到）。只看现行译文：high 块 {wild.get('all.high_round1_current')} → "
                   f"{wild.get('all.high_now_current')}（一轮报、二轮撤掉 {wild.get('old_only_current')} 块）。{review_txt}"
                   f"读法：{wild.get('reading')}"), ""]
    else:
        lines += ["- 真实译文对照：未生成（`g3a_translation_block/wild_translation_round2.json`）。", ""]
    return lines


def _g4(r1: dict | None, r2: dict | None) -> list[str]:
    lines = ["### G4 记忆冲突（28 个合成案例 / 84 对，真冲突 13）", ""]
    if not r1 or not r2:
        return lines + ["- G4：产物未生成。", ""]
    lines += [
        "| 版本 | 精确率 | 召回 | F1 | tp / fp / fn |", "|---|---|---|---|---|",
        (f"| 一轮 | {_x(r1.get('precision'))} | {_x(r1.get('recall'))} | {_x(r1.get('f1'))} | "
         f"{r1.get('n_tp')} / {r1.get('n_fp')} / {r1.get('n_fn')} |"),
        (f"| 二轮（与回答内冲突共用改述规则） | {_x(r2.get('precision'))} | {_x(r2.get('recall'))} | "
         f"{_x(r2.get('f1'))} | {r2.get('n_tp')} / {r2.get('n_fp')} / {r2.get('n_fn')} |"),
        "", f"`memory_conflict_detect` 仍默认关；读法：{r2.get('reading')}", "",
    ]
    return lines


def _real_runs(r0, r3, r4, f4) -> list[str]:
    lines = ["## 3. 提交前实测（真跑 LLM；各产物的 git_head 是跑那时的代码，见各 JSON）", ""]
    if r0:
        pr = r0.get("probes") or {}
        lines += [(f"- **R0 连通性冒烟**（`r0/r0_smoke.json`）：{'通过' if r0.get('pass') else '**未通过**'}；直连探测 "
                   f"LLM {pr.get('llm')}、重排 {pr.get('rerank')}{'' if not pr.get('rerank_error') else '（' + str(pr.get('rerank_error')) + '）'}；"
                   + "；".join(f"{r['id']} {r.get('elapsed_s')}s · {r.get('mode')} · 护栏 {r.get('guardrails')}"
                              for r in r0.get("rows") or [])
                   + f"。用时 {r0.get('elapsed_s')}s。")]
    else:
        lines += ["- R0：未生成（`r0/r0_smoke.json`）。"]
    if r3:
        c = r3.get("compare") or {}
        qs = c.get("questions_detail") or []
        n_ok = sum(1 for q in qs if q.get("ok"))
        lines += [(f"- **R3 对比 3 题定向真跑**（`r3_compare_round2/eval_compare_cells.json`）：cell_quote_provenance "
                   f"{_x(c.get('cell_quote_provenance'))}（线 ≥{LINES['r3_cell_quote']}，{_verdict(c.get('cell_quote_provenance'), 'r3_cell_quote')}）· "
                   f"格 {c.get('found')}/{c.get('cells')} · gold_cell_acc {_x(c.get('gold_cell_acc'))} · "
                   f"整题通过 {n_ok}/{c.get('questions')} · 用时 {r3.get('elapsed_s')}s。")]
    else:
        lines += ["- R3：未生成（`r3_compare_round2/eval_compare_cells.json`）。"]
    if r4:
        el, val, gates = r4.get("elapsed_s") or {}, r4.get("evidence_validity") or {}, r4.get("gates") or {}
        foc = r4.get("focus_guardrails_before_after") or {}
        rev = r4.get("conflicts_review") or {}
        cats = "、".join(f"{k} {v}" for k, v in (r4.get("by_category") or {}).items())
        ac, nn = foc.get("answer_conflict") or {}, foc.get("number_not_in_evidence") or {}
        lines += [
            (f"- **R4 子集真跑**（`subset_round2/r4_summary.json`；{r4.get('n_questions')} 题：{cats}）：证据"
             f"{'有效' if val.get('valid') else '**无效**'}（rerank_degraded / timeout / llm_call_failed 被标题数 "
             f"{json.dumps({k: v for k, v in (val.get('bad_guardrails') or {}).items() if k != 'graph_error'}, ensure_ascii=False)}）· "
             f"单题用时中位 {_x(el.get('median'))}s、最大 {_x(el.get('max'))}s · 门禁通过 {r4.get('gates_passed')}/{len(gates)}。"),
            (f"  - 同一批题上的护栏（被标题数，修前归档 → 二轮）：`answer_conflict` {ac.get('before_questions')} → {ac.get('after_questions')}；"
             f"`number_not_in_evidence` {nn.get('before_questions')} → {nn.get('after_questions')}；"
             f"`readout_guardrail` 二轮 {len(r4.get('readout_guardrail_questions_after') or [])} 题。"),
            (f"  - 冲突规则在这批新回答上的表现：{rev.get('reading')}（逐对定性见 `conflicts_review.after_pairs`；"
             f"核对由模型会话完成，非人工）"),
            "",
        ]
    else:
        lines += ["- R4 子集真跑：未生成（`subset_round2/r4_summary.json`）。", ""]
    if f4:
        per = f4.get("per_section") or []
        rows = f4.get("rows") or []
        n_cl = sum(r.get("claims_n") or 0 for r in rows)
        n_un = sum(r.get("unsupported_n") or 0 for r in rows)
        n_rw = len(f4.get("draft_guardrails") or [])
        lines += [(f"- **F4 每节 LLM 调用数实测**（`f4_section_calls/f4_section_calls.json`；{f4.get('n_sections')} 节）："
                   f"每节 {per}，最多 {f4.get('max')}、均值 {_x(f4.get('mean'))}，超过 3 次的节 "
                   f"{f4.get('sections_over_3')}/{f4.get('n_sections')}（方案口径「每节 ≤3」）；提纲阶段 {f4.get('n_plan_calls')} 次，"
                   f"合计 {f4.get('total_calls')} 次、{f4.get('elapsed_s')}s。只实测不改口径、不砍校验。"
                   + (f" 同一份产物里的自检数字：{n_cl} 条论断、未支持 {n_un}（{n_un / n_cl:.1%}），改写找不到目标句 {n_rw} 次"
                      f"（方案 V6 的「自检未支持率 ≤0.05」）；只是一个题目的一次运行，不是方案要求的 10 个任务。"
                      if n_cl else "")), ""]
    else:
        lines += ["- F4：未生成（`f4_section_calls/f4_section_calls.json`）。", ""]
    return lines


def _checks(ch: dict | None) -> list[str]:
    lines = ["## 4. 静态检查与单测（`R1_checks_round2.txt` / `r1_checks_round2.json`）", ""]
    if not ch:
        return lines + ["- 未生成。", ""]
    for k, v in ch.items():
        lines.append(f"- {k}：{v}")
    return lines + [""]


def _verdicts(r1g1, r2g1, r2g2, r1g3, r2g3, wild, r1g4, r2g4, r3, h3, r4=None, f4=None, ch=None) -> list[str]:
    lines = ["## 5. 判定（二轮，对同一组方针线）", ""]
    o = (r2g1 or {}).get("after", {}).get("overall") if r2g1 else None
    if o:
        lines.append(f"- G1 冲突规则：精确率 {_x(o.get('precision'))}（线 ≥{LINES['g1_precision']}，{_verdict(o.get('precision'), 'g1_precision')}）；"
                     f"召回 {_x(o.get('recall'))}（线 ≥{LINES['g1_recall']}，{_verdict(o.get('recall'), 'g1_recall')}）。")
    if h3:
        u = h3.get("new_exact", 0) / h3.get("n", 1)
        lines.append(f"- G2 表格格子：行列全对 {_x(u)}（第三批留出集，定稿代码，无偏；线 ≥{LINES['g2_cell']}，{_verdict(u, 'g2_cell')}）"
                     "——规则法接近上限，过线需要语义层（小模型选格或双语向量），如实记缺口。")
    if r2g3:
        b = r2g3.get("block_level") or {}
        q = r2g3.get("perturbed") or {}
        pooled = [sum((q.get(k) or {}).get("true_loss_flagged") or 0 for k in PERT_LABELS if (q.get(k) or {}).get("expected") is False),
                  sum((q.get(k) or {}).get("true_loss_n") or 0 for k in PERT_LABELS if (q.get(k) or {}).get("expected") is False)]
        rec = pooled[0] / pooled[1] if pooled[1] else None
        n_new = (wild or {}).get("new_only_n")
        cnt = ((wild or {}).get("high_now_review") or {}).get("counts_outside_dev") or {}
        real = (f"；只看现行译文（缓存校验会放行的那些）：high 告警 {cnt.get('true', 0)} 块属实 / "
                f"{cnt.get('false_positive', 0)} 块误报（逐块复核，模型、非人工）" if cnt else "")
        lines.append(f"- G3 译文保真：自然块误报 {b.get('fp')}/{b.get('n_clean_blocks')}；扰动集真丢失子集召回 {_x(rec)}"
                     f"（线 ≥{LINES['g3_recall']}，{_verdict(rec, 'g3_recall')}）；真实译文 {((wild or {}).get('n'))} 块上新增告警 {n_new} 块"
                     f"{'（失效缓存行，见 wild_translation_round2.json）' if n_new is not None else ''}{real}。"
                     "自然集只有 1 个被破坏块且标注有分歧，精确率在自然集上无法判定——扰动集是本轮自己构造的确定性样本、"
                     "不是一轮金标的那套扰动，按它记过线时请连同这个口径一起看。")
    if r2g4:
        lines.append(f"- G4 记忆冲突：精确率 {_x(r2g4.get('precision'))}（线 ≥{LINES['g4_precision']}，{_verdict(r2g4.get('precision'), 'g4_precision')}）；"
                     f"召回 {_x(r2g4.get('recall'))}（改述类漏报）。")
    if r3:
        c = (r3.get("compare") or {}).get("cell_quote_provenance")
        lines.append(f"- R3 对比 3 题：`cell_quote_provenance` {_x(c)}（线 ≥{LINES['r3_cell_quote']}，{_verdict(c, 'r3_cell_quote')}）。")
    if r4:
        val, gates = (r4.get("evidence_validity") or {}).get("valid"), r4.get("gates") or {}
        rev = r4.get("conflicts_review") or {}
        lines.append(f"- R4 子集 {r4.get('n_questions')} 题：证据{'有效' if val else '**无效**'}、门禁通过 "
                     f"{r4.get('gates_passed')}/{len(gates)} → {'达标' if val and r4.get('gates_passed') == len(gates) else '未达标'}；"
                     f"冲突规则在新回答上报出 {rev.get('n_after')} 对（误报 {rev.get('n_false_alarm_after')} / "
                     f"真差异 {rev.get('n_true_after')} / 未核对 {rev.get('n_unreviewed_after')}）。")
    if f4:
        lines.append(f"- F4 写作每节 LLM 调用数：最多 {f4.get('max')}、均值 {_x(f4.get('mean'))}，超过 3 次的节 "
                     f"{f4.get('sections_over_3')}/{f4.get('n_sections')}（方案口径「每节 ≤3」，未达）；只实测不改口径。")
    if ch:
        lines.append(f"- R1 静态与单测：ruff {ch.get('ruff')}；tsc {ch.get('tsc')}；vitest {ch.get('vitest')}；"
                     f"pytest {ch.get('pytest')}。")
        lines.append(f"- R2 e2e：{ch.get('e2e')}")
    lines += ["- 门禁阈值未改；`docs/acceptance/eval-spec.md` 未编辑。", ""]
    return lines


def main() -> int:
    ap = argparse.ArgumentParser(description="纵向拓展修复二轮 · SUMMARY 渲染器")
    ap.add_argument("--out", default=str(ROUND / "SUMMARY-round2.md"))
    args = ap.parse_args()
    L = _load
    P = ROUND
    r1g1, r2g1 = L(P / "g1_conflicts/eval_conflicts.json"), L(P / "g1_conflicts/eval_conflicts_round2.json")
    r1g2, r2g2 = L(P / "g2_cell_anchor/eval_cell_anchor.json"), L(P / "g2_cell_anchor/eval_cell_anchor_round2.json")
    r1g3, r2g3 = L(P / "g3a_translation_block/eval_translation_block.json"), L(P / "g3a_translation_block/eval_translation_block_round2.json")
    wild = L(P / "g3a_translation_block/wild_translation_round2.json")
    r1g4, r2g4 = L(P / "g4_memory_conflict/eval_memory_conflict.json"), L(P / "g4_memory_conflict/eval_memory_conflict_round2.json")
    r0 = L(P / "r0/r0_smoke.json")
    r3 = L(P / "r3_compare_round2/eval_compare_cells.json")
    r4 = L(P / "subset_round2/r4_summary.json")
    f4 = L(P / "f4_section_calls/f4_section_calls.json")
    ch = L(P / "r1_checks_round2.json")
    h3 = L(P / "g2_cell_anchor/holdout3/eval_holdout3.json")
    lines = [
        "# 纵向拓展修复二轮 · SUMMARY（脚本渲染，数字不手写）",
        "",
        f"- 生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        "- 渲染器：`api/scripts/render_vfix_summary_round2.py`；一轮的数字在 `SUMMARY.md`（一轮渲染器）",
        "- 输入：各 `*_round2.json`、三批留出集、真实译文对照、提交前实测产物（缺失如实标「未生成」）",
        "- 金标是模型标注（阿里云 deepseek-v4.1-flash + ZCode 会话内独立标注），不是人工真值",
        "",
        "## 1. 金标线：一轮 → 二轮",
        "",
    ]
    lines += _g1(r1g1, r2g1) + _g2(r1g2, r2g2) + _g3(r1g3, r2g3, wild) + _g4(r1g4, r2g4)
    lines += _real_runs(r0, r3, r4, f4)
    lines += _checks(ch)
    lines += _verdicts(r1g1, r2g1, r2g2, r1g3, r2g3, wild, r1g4, r2g4, r3, h3, r4, f4, ch)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"已写出 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
