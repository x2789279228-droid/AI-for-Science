#!/usr/bin/env python
"""κ 校准报告（深挖工程 0.4 重写）：读标注文件，算 Cohen's κ + bootstrap 置信区间。

两组对照（方案 0.4）：
- 人工 vs 管线自检（key.json 的 pipeline_status，仅论断行有口径）；
- 人工 vs 独立判卷（prelabels.json / 判卷器现算）。

如实标注底线（方案 0.4）：
- 只有一个人标注就写 annotators: 1；无人工而用模型预标时 label_source 如实写
  「模型预标」、annotators: 0，κ 的证据等级相应下调并在报告里注明；
- 绝不把模型预标写成「人工」。

kappa_report.json 字段：label_source、annotators、n、judge_model、prompt_version、
各组 κ/CI/混淆矩阵、activation 建议（判卷器是否可进门禁）。

用法：cd api && uv run python scripts/eval_kappa.py [--calib ../docs/acceptance/eval-calibration]
        [--write-activation] [--write-sheet]
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(__file__).resolve().parents[2]
CLAIM_MAP = {"supported": "supported", "yes": "supported", "partial": "partial",
             "needs_check": "partial", "no": "unsupported", "absent": "unsupported",
             "unsupported": "unsupported"}


def cohens_kappa(pairs: list[tuple[str, str]]) -> float | None:
    """多类 Cohen's κ（pairs=(truth, pred)，类别集合取并集）。"""
    n = len(pairs)
    if not n:
        return None
    cats = sorted({t for t, _ in pairs} | {p for _, p in pairs})
    po = sum(1 for t, p in pairs if t == p) / n
    pe = sum((sum(1 for t, _ in pairs if t == c) / n) * (sum(1 for _, p in pairs if p == c) / n)
             for c in cats)
    return round((po - pe) / (1 - pe), 3) if pe < 1 else 1.0


def confusion(pairs: list[tuple[str, str]]) -> dict:
    out: dict[str, dict[str, int]] = {}
    for t, p in pairs:
        out.setdefault(t, {}).setdefault(p, 0)
        out[t][p] += 1
    return out


def bootstrap_ci(pairs: list[tuple[str, str]], n_boot: int = 2000,
                 seed: int = 42) -> list[float] | None:
    """κ 95%CI（percentile bootstrap，固定种子可复现）。"""
    n = len(pairs)
    if n < 2:
        return None
    rng = random.Random(seed)
    boots = []
    for _ in range(n_boot):
        sample = [pairs[rng.randrange(n)] for _ in range(n)]
        k = cohens_kappa(sample)
        boots.append(k if k is not None else 0.0)
    boots.sort()
    return [round(boots[int(0.025 * n_boot)], 3), round(boots[int(0.975 * n_boot) - 1], 3)]


def collapse_binary(pairs: list[tuple[str, str]], positive: set[str]) -> list[tuple[str, str]]:
    """折成二值：partial 类按 positive 集合合并（报告辅助口径）。"""
    return [("pos" if t in positive else "neg", "pos" if p in positive else "neg")
            for t, p in pairs]


def load_labels(calib: Path) -> tuple[list[dict], dict]:
    """读 labels.csv（人工）与 prelabels.json（模型预标）。

    返回 (id→label 行, meta)；meta.label_source ∈
    {人工, 人工（部分，其余模型预标）, 模型预标（无人工）}。"""
    human: dict[str, str] = {}
    with (calib / "labels.csv").open(encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            lab = (row.get("human_label") or "").strip()
            if lab:
                human[row["id"]] = lab
    pre: dict[str, str] = {}
    pre_meta: dict = {}
    pre_path = calib / "prelabels.json"
    if pre_path.exists():
        pre_data = json.loads(pre_path.read_text(encoding="utf-8"))
        pre_meta = pre_data
        pre = {r["id"]: r["label"] for r in pre_data.get("prelabels", []) if r.get("label")}
    ids = set(human) | set(pre)
    rows = []
    for i in sorted(ids):
        if i in human:
            rows.append({"id": i, "label": human[i], "source": "human"})
        else:
            rows.append({"id": i, "label": pre[i], "source": "model_prelabel"})
    n_human = sum(1 for r in rows if r["source"] == "human")
    if n_human == len(rows) and rows:
        label_source, annotators = "人工", 1
    elif n_human == 0:
        label_source, annotators = "模型预标（无人工）", 0
    else:
        label_source, annotators = f"人工（{n_human}/{len(rows)}，其余模型预标）", 1
    return rows, {"label_source": label_source, "annotators": annotators,
                  "n_human": n_human, "n_prelabel": len(rows) - n_human,
                  "prelabel_meta": {k: pre_meta.get(k) for k in
                                    ("label_source", "note", "judge_model", "prompt_version",
                                     "prompt_versions", "answer_ref_coverage")}}


def degenerate_warnings(rows: list[dict]) -> list[str]:
    """标注信息量检查（T2-1）：某类型标注单一值占比 ≥80% → κ 无从谈起。

    历史教训：labels.csv 曾是 60 条全 supported + 40 条全 correct 的单值口径，
    κ 恒为 0、CI [0,0]——不是判卷器差，是标注本身没有信息量。
    """
    msgs: list[str] = []
    for typ, prefix in (("论断", "c"), ("回答", "a")):
        labs = [r["label"] for r in rows if r["id"].startswith(prefix) and r.get("label")]
        if len(labs) < 10:
            continue
        top, n = collections.Counter(labs).most_common(1)[0]
        if n / len(labs) >= 0.8:
            msgs.append(f"{typ}标注退化：{n}/{len(labs)} 条全是「{top}」（占比 ≥80%）——"
                        "负例缺失，κ 无意义；请补标 partial / unsupported（或 incorrect）等并附理由")
    return msgs


def judge_pairs_from(rows: list[dict], pre: dict[str, str]) -> list[tuple[str, str, str]]:
    """标注行 vs 独立判卷对拍，返回 (id, 标注, 判卷) 三元组（标签不做映射）。

    模型预标行必须剔除（V5 修复）：预标就是判卷器自己的输出，自己对自己
    恒 κ=1——2026-12-24 之前 rows 全量来自 prelabels 时会产出假数字。"""
    out: list[tuple[str, str, str]] = []
    for r in rows:
        if r.get("source") != "human":
            continue
        j = pre.get(r["id"])
        if not j:
            continue
        out.append((r["id"], r["label"], j))
    return out


def cross_family_pairs(a2: dict[str, str], pre: dict[str, str]) -> list[tuple[str, str, str]]:
    """第二标注源（annotator2.json，模型标注）vs 独立判卷的跨家族对拍。

    这是「模型 vs 模型」一致性测量（如实标注，不冒充人工、不构成激活依据）：
    判卷器换模型家族正是 eval-spec §3 的方向要求——GLM 标注 vs doubao 判卷
    度量的是判定稳定性，不是对现实的准确率。判卷侧 None（无参考不预标）跳过。"""
    out: list[tuple[str, str, str]] = []
    for i in sorted(set(a2) & set(pre)):
        if not pre[i]:
            continue
        out.append((i, a2[i], pre[i]))
    return out


def load_annotator2(calib: Path) -> tuple[dict[str, str], dict]:
    """读 annotator2.json（第二标注源）。缺失/空 → ({}, {})。"""
    p = calib / "annotator2.json"
    if not p.exists():
        return {}, {}
    data = json.loads(p.read_text(encoding="utf-8"))
    a2 = {r["id"]: r["label"] for r in data.get("annotations", []) if r.get("label")}
    meta = {k: data.get(k) for k in ("annotator", "model", "label_source",
                                     "annotated_at", "note") if data.get(k)}
    return a2, meta


def prevalence(pairs: list[tuple[str, str]]) -> dict:
    """标签分布（V5：κ 对 prevalence 敏感，负例太少必然退化——分布必须入册）。"""
    n = len(pairs)
    truth = collections.Counter(t for t, _ in pairs)
    pred = collections.Counter(p for _, p in pairs)
    rate = lambda c: {k: round(v / n, 3) for k, v in c.items()} if n else {}
    return {"n": n,
            "truth": dict(sorted(truth.items())), "truth_rate": rate(truth),
            "pred": dict(sorted(pred.items())), "pred_rate": rate(pred)}


def kappa_report(pairs: list[tuple[str, str]], positive: set[str], meta: dict) -> dict:
    k3 = cohens_kappa(pairs)
    bin_pairs = collapse_binary(pairs, positive)
    kb = cohens_kappa(bin_pairs)
    return {"n": len(pairs), "kappa_3class": k3, "ci95_3class": bootstrap_ci(pairs),
            "kappa_binary": kb, "ci95_binary": bootstrap_ci(bin_pairs),
            "prevalence": prevalence(pairs),
            "confusion": confusion(pairs)}


def write_labeling_sheet(calib: Path) -> Path:
    """人工标注用并排表：items.csv（盲标：题目 / 论断或回答 / 证据）+ labels.csv 里已填的列。

    可选标签按类型给出——论断：supported / partial / unsupported；回答：correct / partial /
    incorrect。items.csv 不含管线结论（key.json 单独存），标注时不要看 key.json。"""
    labels: dict[str, dict] = {}
    with (calib / "labels.csv").open(encoding="utf-8-sig") as f:
        labels = {row["id"]: row for row in csv.DictReader(f)}
    dest = calib / "labeling_sheet.csv"
    n = 0
    with (calib / "items.csv").open(encoding="utf-8-sig") as fin, \
            dest.open("w", encoding="utf-8-sig", newline="") as fout:
        rows = csv.DictReader(fin)
        cols = ["id", "type", "question", "text", "evidence", "label_options",
                "human_label", "notes", "annotator", "annotated_at", "label_source"]
        w = csv.DictWriter(fout, fieldnames=cols)
        w.writeheader()
        for row in rows:
            lab = labels.get(row["id"], {})
            w.writerow({"id": row["id"], "type": row["type"], "question": row.get("question", ""),
                        "text": row.get("text", ""), "evidence": row.get("evidence", ""),
                        "label_options": ("supported / partial / unsupported" if row["type"] == "claim"
                                          else "correct / partial / incorrect"),
                        "human_label": lab.get("human_label", ""), "notes": lab.get("notes", ""),
                        "annotator": lab.get("annotator", ""),
                        "annotated_at": lab.get("annotated_at", ""),
                        "label_source": lab.get("label_source", "")})
            n += 1
    print(f"已写出 {dest}（{n} 条）")
    return dest


def main() -> int:
    ap = argparse.ArgumentParser(description="κ 校准报告")
    ap.add_argument("--calib", default=str(ROOT / "docs" / "acceptance" / "eval-calibration"))
    ap.add_argument("--write-activation", action="store_true",
                    help="把 activation 结论落盘为 activation.json——eval_gold._judge_gates_activated "
                         "读它决定判卷器是否进门禁。只在该文件里如实写本次判定，不手改 JSON")
    ap.add_argument("--write-sheet", action="store_true",
                    help="另出一份人工标注用 labeling_sheet.csv（题目 / 论断 / 证据 / 可选标签并排；"
                         "labels.csv 的列原样保留，人工填 human_label 即可）")
    args = ap.parse_args()
    calib = Path(args.calib)

    key = json.loads((calib / "key.json").read_text(encoding="utf-8"))
    rows, meta = load_labels(calib)
    if not rows:
        print("labels.csv / prelabels.json 都没有标注——先人工标注或跑 --prelabel")
        return 1
    label_of = {r["id"]: r["label"] for r in rows}

    # ---- 人工（或模型预标） vs 管线自检（仅论断行）----
    pipe_pairs: list[tuple[str, str]] = []
    for k in key["keys"]:
        if k["type"] != "claim":
            continue
        lab = label_of.get(k["id"])
        if not lab:
            continue
        pipe = CLAIM_MAP.get(k.get("pipeline_status") or "", "unsupported")
        pipe_pairs.append((CLAIM_MAP.get(lab, lab), pipe))

    # ---- 人工（或模型预标） vs 独立判卷 ----
    pre = {}
    pre_path = calib / "prelabels.json"
    if pre_path.exists():
        pre = {r["id"]: r["label"] for r in
               json.loads(pre_path.read_text(encoding="utf-8")).get("prelabels", [])}
    # 判卷列：优先 prelabels（独立判卷器）；只对拍人工标注行——模型预标行是判卷器
    # 自己的输出，对拍恒 κ=1（V5 修复；2026-12-24 前该路径会产出假数字）
    judge_pairs_claim = []
    judge_pairs_answer = []
    for rid, truth, judge in judge_pairs_from(rows, pre):
        if rid.startswith("c"):
            judge_pairs_claim.append((CLAIM_MAP.get(truth, truth),
                                      CLAIM_MAP.get(judge, judge)))
        else:
            judge_pairs_answer.append((truth, judge))
    n_prelabel_rows = sum(1 for r in rows if r.get("source") != "human")

    rep_claim_pipe = kappa_report(pipe_pairs, {"supported", "partial"}, meta) \
        if pipe_pairs else {"n": 0}
    rep_claim_judge = kappa_report(judge_pairs_claim, {"supported", "partial"}, meta) \
        if judge_pairs_claim else {"n": 0}
    rep_ans_judge = kappa_report(judge_pairs_answer, {"correct", "partial"}, meta) \
        if judge_pairs_answer else {"n": 0}

    # ---- 跨家族一致性：annotator2（模型标注，如实非人工） vs 独立判卷 ----
    a2, a2_meta = load_annotator2(calib)
    rep_claim_cross = rep_ans_cross = {"n": 0}
    if a2 and pre:
        cf = cross_family_pairs(a2, pre)
        cf_claim = [(CLAIM_MAP.get(t, t), CLAIM_MAP.get(j, j))
                    for rid, t, j in cf if rid.startswith("c")]
        cf_ans = [(t, j) for rid, t, j in cf if not rid.startswith("c")]
        rep_claim_cross = kappa_report(cf_claim, {"supported", "partial"}, meta) \
            if cf_claim else {"n": 0}
        rep_ans_cross = kappa_report(cf_ans, {"correct", "partial"}, meta) \
            if cf_ans else {"n": 0}

    # ---- 判卷器进门禁的激活建议（方案 0.4 验收线）----
    kj = rep_claim_judge.get("kappa_3class")
    ci = rep_claim_judge.get("ci95_3class") or [None, None]
    human_enough = meta["n_human"] >= 20
    gate_ok = (kj is not None and kj >= 0.60 and (ci[1] is None or ci[0] >= 0.40)
               and human_enough)
    activation = {
        "judge_in_gates": bool(gate_ok),
        "reason": (
            "κ(判卷,标注)≥0.60 且 CI 下界≥0.40 且人工标注≥20 条" if gate_ok else
            ("无人工标注（或不足 20 条）——模型预标不可作为授权依据，判卷器不进门禁"
             if not human_enough else
             f"κ(判卷,标注)={kj} CI={ci} 未达 0.60/0.40 线")),
    }

    # ---- 标注信息量检查（T2-1）：单一值占比 ≥80% 的标注不构成有效校准 ----
    degenerate = degenerate_warnings(rows)
    if degenerate:
        activation["judge_in_gates"] = False
        activation["reason"] += "；另有标注退化问题（见 degenerate），修复标注前激活无从谈起"

    pre_meta = meta.get("prelabel_meta") or {}
    notes = [
        "κ 为 3 类主口径；binary 口径把 partial 并入正类（辅助）。",
        "证据等级：label_source=模型预标 时全部 κ 仅作参考，不构成判卷器授权（方案 0.4）。",
        "回答类 κ 如实报告，不设线（方案 0.4 验收）。",
        "标注退化（单一值占比 ≥80%）时 κ 无意义——degenerate 字段非空即校准无效。",
        ("判卷 vs 标注的对拍只计人工标注行（V5）：模型预标行是判卷器自身输出，"
         "自对拍恒 κ=1，不构成一致性证据。"),
    ]
    if n_prelabel_rows and meta["n_human"] == 0:
        notes.append(f"本轮标注行全部来自模型预标（{n_prelabel_rows} 条）——"
                     "「判卷 vs 标注」两组 n=0 是防伪剔除后的如实结果，不是缺数据。")
    if a2:
        notes.append("跨家族一致性（annotator2 模型标注 vs 独立判卷）如实标注为"
                      "「模型 vs 模型」：度量判定稳定性，不构成对现实的准确率，"
                      "不作为激活依据——门禁仍以人工标注为前提。")
    out = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        **meta,
        "n": len(rows),
        "judge_model": pre_meta.get("judge_model") or pre_meta.get("judge_model_new") or "（未记录）",
        "prompt_version": pre_meta.get("prompt_version") or "（未记录）",
        "prompt_versions": pre_meta.get("prompt_versions") or [],
        "answer_ref_coverage": pre_meta.get("answer_ref_coverage"),
        "annotator2": {**a2_meta, "n": len(a2)} if a2 else None,
        "degenerate": degenerate,
        "claim_pipeline_vs_labels": rep_claim_pipe,
        "claim_judge_vs_labels": rep_claim_judge,
        "answer_judge_vs_labels": rep_ans_judge,
        "claim_judge_vs_annotator2": rep_claim_cross,
        "answer_judge_vs_annotator2": rep_ans_cross,
        "activation": activation,
        "notes": notes,
    }
    dest = calib / "kappa_report.json"
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.write_activation:
        act = {"time": out["time"], "judge_in_gates": activation["judge_in_gates"],
               "reason": activation["reason"], "kappa_claim_judge_vs_labels": kj, "ci95": ci,
               "line": "κ(判卷,人工) ≥0.60 且 95%CI 下界 ≥0.40 且人工标注 ≥20 条",
               "n_human": meta["n_human"], "label_source": meta["label_source"],
               "annotators": meta["annotators"], "degenerate": degenerate}
        (calib / "activation.json").write_text(
            json.dumps(act, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已写出 {calib / 'activation.json'}（judge_in_gates={act['judge_in_gates']}）")
    if args.write_sheet:
        write_labeling_sheet(calib)
    print(f"label_source={meta['label_source']} · annotators={meta['annotators']} · n={len(rows)}")
    print(f"[论断] κ(管线,标注)={rep_claim_pipe.get('kappa_3class')} "
          f"CI={rep_claim_pipe.get('ci95_3class')}")
    print(f"[论断] κ(判卷,标注)={kj} CI={ci}")
    print(f"[回答] κ(判卷,标注)={rep_ans_judge.get('kappa_3class')}（不设线）")
    if a2:
        print(f"[跨家族] κ(判卷,{a2_meta.get('annotator', 'annotator2')})="
              f"{rep_claim_cross.get('kappa_3class')} CI={rep_claim_cross.get('ci95_3class')}"
              f" n={rep_claim_cross.get('n')}（模型 vs 模型，不构成激活依据）")
    for msg in degenerate:
        print(f"[degenerate] {msg}")
    print(f"activation: {activation}")
    print(f"已写出 {dest}")
    return 2 if degenerate else 0


if __name__ == "__main__":
    sys.exit(main())
