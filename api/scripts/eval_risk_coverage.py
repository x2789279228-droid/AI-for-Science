#!/usr/bin/env python
"""风险-覆盖曲线（V5 · 独立判卷与校准 第 6 步）：用 verifier 的确定性分数做
选择性预测——风险低的答案先进，看准确率随覆盖率怎么掉。

分数（全部来自管线自检产物，0 次 LLM）：
- quote_coverage：论断引文覆盖率均值（verify.py L2）；
- unsupported 占比：status ∈ {unsupported, absent} 的论断比例；
- 语义不支持占比：semantic_status ≠ yes 的论断比例。
risk = 0.5*(1-cov_mean) + 0.3*unsup_frac + 0.2*(1-sem_yes_frac)   权重固定不调。

真值：优先 labels.csv 人工标注；没有人工行退回 prelabels.json 模型预标——
真值来源如实入册（模型预标 = 判卷器打分，非独立真值，曲线只作参考）。
correct=1.0 / partial=0.5 / incorrect=0.0；无标注（如无金标参考的回答）不入曲线。

输出：<out>/risk_coverage.json + risk_coverage.svg（无第三方依赖）：
- 各覆盖率的准确率、AURC（曲线下面积）、coverage@acc≥0.90、
  随机基线（全量均值准确率）与 Δ（>0 说明分数有排序能力）。

用法：cd api && python scripts/eval_risk_coverage.py \
        --eval ../docs/acceptance/perf-20261223_full/eval_gold.json \
        [--out ../docs/acceptance/v5-calibration-20261224]
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(__file__).resolve().parents[2]
CALIB = ROOT / "docs" / "acceptance" / "eval-calibration"
ANSWER_LABEL_SCORE = {"correct": 1.0, "partial": 0.5, "incorrect": 0.0}
# 权重固定入册（不调阈值原则）：引文覆盖为主信号，结构缺失次之，语义再之
W_COV, W_UNSUP, W_SEM = 0.5, 0.3, 0.2


def load_truth(calib: Path) -> tuple[dict[str, str], str, str]:
    """读标注真值：人工行优先，退回模型预标。返回 (id→label, 来源, 模型)。"""
    truth: dict[str, str] = {}
    labels_path = calib / "labels.csv"
    if labels_path.exists():
        with labels_path.open(encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                lab = (row.get("human_label") or "").strip()
                if lab:
                    truth[row["id"]] = lab
    if truth:
        return truth, "人工标注（labels.csv）", ""
    pre_path = calib / "prelabels.json"
    if pre_path.exists():
        data = json.loads(pre_path.read_text(encoding="utf-8"))
        truth = {r["id"]: r["label"] for r in data.get("prelabels", [])
                 if r.get("label") and r["id"].startswith("a")}
        judge = data.get("judge_model") or "（未记录）"
        if truth:
            return truth, f"模型预标（prelabels.json，judge={judge}）——非独立真值，曲线仅作参考", judge
    return {}, "无标注", ""


def risk_score(claims: list[dict]) -> float | None:
    """verifier 分数 → 0..1 风险（越高越险）。无论断（拒答等）返回 None 不入曲线。"""
    if not claims:
        return None
    covs = [c.get("quote_coverage") for c in claims if isinstance(c.get("quote_coverage"), (int, float))]
    cov_mean = sum(covs) / len(covs) if covs else 0.0
    unsup = sum(1 for c in claims if c.get("status") in ("unsupported", "absent")) / len(claims)
    sem_yes = sum(1 for c in claims if c.get("semantic_status") == "yes") / len(claims)
    return round(W_COV * (1 - cov_mean) + W_UNSUP * unsup + W_SEM * (1 - sem_yes), 4)


def build_points(eval_path: Path, calib: Path) -> tuple[list[dict], dict]:
    """把抽样回答（a###）、verifier 分数、真值拼成点集。"""
    truth, source, judge = load_truth(calib)
    data = json.loads(eval_path.read_text(encoding="utf-8"))
    by_cid = {}
    for t in data.get("per_question") or []:
        if t.get("answer"):
            by_cid[t.get("conversation_id") or t.get("question")] = t
    key = json.loads((calib / "key.json").read_text(encoding="utf-8"))
    points: list[dict] = []
    n_unlabeled = n_noquestion = 0
    for k in key.get("keys") or []:
        if k.get("type") != "answer":
            continue
        t = by_cid.get(k.get("conversation_id"))
        lab = truth.get(k["id"])
        if t is None:
            n_noquestion += 1
            continue
        if not lab or lab not in ANSWER_LABEL_SCORE:
            n_unlabeled += 1
            continue
        r = risk_score(t.get("claims") or [])
        if r is None:
            n_unlabeled += 1
            continue
        points.append({"id": k["id"], "risk": r,
                       "score": ANSWER_LABEL_SCORE[lab], "label": lab})
    meta = {"truth_source": source, "judge_model": judge, "n_points": len(points),
            "n_unlabeled": n_unlabeled, "n_noquestion": n_noquestion}
    return points, meta


def curve(points: list[dict]) -> tuple[list[dict], float, int | None, float]:
    """按风险升序的选择性预测曲线。

    返回 (每步 {coverage, accuracy} 列表, AURC, coverage@0.90 的 k, 随机基线)。"""
    pts = sorted(points, key=lambda p: p["risk"])
    n = len(pts)
    steps = []
    run = 0.0
    for k, p in enumerate(pts, 1):
        run += p["score"]
        acc = run / k
        steps.append({"k": k, "coverage": round(k / n, 4), "accuracy": round(acc, 4)})
    # AURC：覆盖网格 0.1..1.0 的阶梯插值均值（与样本量无关的可比口径）——
    # 每个网格点取「覆盖不超过 c」的最大前缀准确率（n 不整除 10 时依旧良定义）
    def _acc_at(c: float) -> float:
        best = 0.0
        for s in steps:
            if s["coverage"] <= c + 1e-9:
                best = s["accuracy"]
        return best

    aurc = sum(_acc_at(i / 10) for i in range(1, 11)) / 10
    cov90 = next((s["k"] for s in reversed(steps) if s["accuracy"] >= 0.90), None)
    baseline = sum(p["score"] for p in pts) / n if n else 0.0
    return steps, round(aurc, 4), cov90, round(baseline, 4)


def write_svg(steps: list[dict], aurc: float, cov90: int | None, path: Path) -> None:
    """手写 SVG 曲线（无第三方依赖）：x=覆盖率，y=准确率。"""
    if not steps:
        return
    W, H, PAD = 640, 400, 50
    xs = lambda c: PAD + c * (W - 2 * PAD)
    ys = lambda a: H - PAD - a * (H - 2 * PAD)
    pts_svg = " ".join(f"{xs(s['coverage']):.1f},{ys(s['accuracy']):.1f}" for s in steps)
    grid = "".join(
        f'<line x1="{PAD}" y1="{ys(i / 10):.1f}" x2="{W - PAD}" y2="{ys(i / 10):.1f}" '
        f'stroke="#ddd" stroke-width="1"/>'
        f'<text x="{PAD - 6}" y="{ys(i / 10) + 4:.1f}" font-size="11" text-anchor="end" fill="#666">{i / 10:.1f}</text>'
        for i in range(0, 11, 2))
    note = f"AURC={aurc:.3f}" + (f" · coverage@0.90={cov90}/{len(steps)}" if cov90 else " · 未达 0.90")
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" font-family="sans-serif">'
           f'<rect width="{W}" height="{H}" fill="white"/>'
           f'<text x="{W / 2}" y="24" font-size="14" text-anchor="middle">准确率-覆盖率（风险升序选择性预测）</text>'
           f'{grid}'
           f'<line x1="{PAD}" y1="{H - PAD}" x2="{W - PAD}" y2="{H - PAD}" stroke="#333"/>'
           f'<line x1="{PAD}" y1="{PAD}" x2="{PAD}" y2="{H - PAD}" stroke="#333"/>'
           f'<text x="{W / 2}" y="{H - 12}" font-size="12" text-anchor="middle" fill="#333">coverage</text>'
           f'<text x="14" y="{H / 2}" font-size="12" fill="#333" transform="rotate(-90 14 {H / 2})">accuracy</text>'
           f'<polyline points="{pts_svg}" fill="none" stroke="#1a73e8" stroke-width="2"/>'
           f'<text x="{W - PAD}" y="{PAD - 8}" font-size="12" text-anchor="end" fill="#1a73e8">{note}</text>'
           f'</svg>')
    path.write_text(svg, encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description="风险-覆盖曲线（V5）")
    ap.add_argument("--eval", default="", help="eval_gold.json 路径；缺省取最新")
    ap.add_argument("--calib", default=str(CALIB))
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    if args.eval:
        eval_path = Path(args.eval)
    else:
        cands = sorted(ROOT.glob("docs/acceptance/**/eval_gold.json"),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        if not cands:
            print("找不到 eval_gold.json——先跑全量评测或用 --eval 指定")
            return 1
        eval_path = cands[0]
    calib = Path(args.calib)
    out_dir = Path(args.out) if args.out else eval_path.parent

    points, meta = build_points(eval_path, calib)
    print(f"eval={eval_path}")
    print(f"真值来源：{meta['truth_source']}")
    if len(points) < 5:
        print(f"入曲线样本不足（n={len(points)}，未标注/无论断 {meta['n_unlabeled']}）——"
              "先重建校准集并产出标注（build_calibration_set.py --prelabel 或人工填 labels.csv）")
        return 1
    steps, aurc, cov90, baseline = curve(points)
    result = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "eval": str(eval_path),
        **meta,
        "risk_formula": f"{W_COV}*(1-quote_coverage_mean) + {W_UNSUP}*unsupported_frac "
                        f"+ {W_SEM}*(1-semantic_yes_frac)（权重固定，未调）",
        "n": len(points),
        "aurc": aurc,
        "random_baseline_accuracy": baseline,
        "aurc_gain_over_random": round(aurc - baseline, 4),
        "coverage_at_acc_090": None if cov90 is None else round(cov90 / len(points), 4),
        "curve": steps,
        "caveats": [
            "真值为模型预标时，本曲线是「判卷器口径下的自评排序」，非独立真值（V5 注意事项）。",
            "n 为校准集抽样（40 条回答内有标注者），曲线只作趋势参考，不作门禁。",
        ],
    }
    (out_dir / "risk_coverage.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    write_svg(steps, aurc, cov90, out_dir / "risk_coverage.svg")
    print(f"n={len(points)} · AURC={aurc} · 随机基线={baseline} "
          f"· Δ={result['aurc_gain_over_random']} · coverage@0.90={result['coverage_at_acc_090']}")
    print(f"已写出 {out_dir}/risk_coverage.json, risk_coverage.svg")
    return 0


if __name__ == "__main__":
    sys.exit(main())
