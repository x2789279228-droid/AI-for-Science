#!/usr/bin/env python
"""人工校准集构建（深挖工程 0.4）：从最近一次完整评测结果分层抽样。

产出到 docs/acceptance/eval-calibration/：
- items.csv   给标注人看（盲标：不含管线结论），列为 id/type/tag/question/text/evidence；
- key.json    管线结论（单独存放保证盲标）：id → pipeline_status / quote_status；
- labels.csv  标注模板：id,human_label,notes（human_label 留空由人填）；
- prelabels.json（--prelabel 时）：独立判卷器的**模型预标**，label_source 如实标
  「模型预标」——绝不冒充人工（方案 0.4 如实标注底线）。

抽样口径（方案 0.4，对「各 20」的读法做保守解释）：
- 论断 60 条 = supported 20 + needs_check 20 + (absent|unsupported) 20，分层不足时
  从其余层补齐并在 meta.actual 里如实记录；层内按对话打散（不再连取头部，
  避免同一对话的论断占满一层）；
- 回答 40 条：**负例分层优先**（V5 重做标注集）——含未支持论断的回答（管线真实
  失败信号）先抽满 20，其余按来源段（gen/rubric/compare/temporal/core/…）轮转补齐；
  否则门禁全绿的全量轮上仍会抽出「全 correct」的回答，标注退化复发。

用法：cd api && uv run python scripts/build_calibration_set.py \
        --eval ../docs/acceptance/<run>/eval_gold.json [--prelabel]
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "docs" / "acceptance" / "eval-calibration"
CLAIM_TARGET = {"supported": 20, "needs_check": 20, "absent_or_unsupported": 20}
ANSWER_TARGET = 40


def _claim_stratum(status: str) -> str:
    return "absent_or_unsupported" if status in ("absent", "unsupported") else status


def collect(eval_path: Path) -> tuple[list[dict], list[dict], set]:
    """从 eval_gold.json 的 per_question 存档里收 claims、answers 与风险回答标识。

    风险回答 = 该题任一论断 status ≠ supported（unsupported/absent/needs_check）
    ——管线真实失败信号，是回答类负例的抽样来源（V5 重做标注集）。"""
    data = json.loads(eval_path.read_text(encoding="utf-8"))
    claims: list[dict] = []
    answers: list[dict] = []
    risky: set = set()
    for t in data.get("per_question") or []:
        q = t.get("question") or ""
        ans = t.get("answer") or ""
        cid = t.get("conversation_id") or q
        has_bad = any((c.get("status") or "unsupported") != "supported"
                      for c in t.get("claims") or [])
        if ans:
            answers.append({"tag": t.get("tag", ""), "question": q, "answer": ans,
                            "mode": t.get("mode"), "conversation_id": cid})
            if has_bad:
                risky.add(cid)
        for c in t.get("claims") or []:
            sup = (c.get("support") or [{}])[0]
            claims.append({"tag": t.get("tag", ""), "question": q,
                           "text": c.get("text") or "",
                           "quote": sup.get("quote") or "",
                           "status": c.get("status") or "unsupported",
                           "quote_status": c.get("quote_status"),
                           "conversation_id": cid})
    return claims, answers, risky


def _diversify(pool: list[dict], k: int) -> list[dict]:
    """层内按对话打散轮转取 k 条（确定性，无随机）：连取头部会把同一对话
    同一题的论断占满一层，标注人看到的是同质内容。"""
    by_cv: dict[str, list[dict]] = defaultdict(list)
    for c in pool:
        by_cv[c.get("conversation_id") or ""].append(c)
    groups = list(by_cv.values())
    picked: list[dict] = []
    gi = 0
    while len(picked) < k and any(g for g in groups):
        g = groups[gi % len(groups)]
        if g:
            picked.append(g.pop(0))
        gi += 1
    return picked[:k]


def sample_claims(claims: list[dict]) -> tuple[list[dict], dict]:
    by: dict[str, list[dict]] = defaultdict(list)
    for c in claims:
        by[_claim_stratum(c["status"])].append(c)
    picked: list[dict] = []
    actual: dict[str, int] = {}
    for stratum, target in CLAIM_TARGET.items():
        take = _diversify(by.get(stratum, []), target)
        picked.extend(take)
        actual[stratum] = len(take)
    # 分层不足：从超编层打散补齐到 60
    if len(picked) < sum(CLAIM_TARGET.values()):
        chosen = {id(x) for x in picked}
        for stratum in CLAIM_TARGET:
            extra = [c for c in by.get(stratum, []) if id(c) not in chosen]
            need = sum(CLAIM_TARGET.values()) - len(picked)
            picked.extend(_diversify(extra, need))
            actual[stratum] = actual.get(stratum, 0) + min(len(extra), need)
            if len(picked) >= sum(CLAIM_TARGET.values()):
                break
    return picked, {"target": dict(CLAIM_TARGET), "actual": actual}


def sample_answers(answers: list[dict], risky_ids: set,
                   target: int = ANSWER_TARGET, risky_target: int = 20) -> list[dict]:
    """回答抽样：负例分层优先（V5 重做标注集）。

    - 风险组（含未支持论断的回答，risky_ids 命中）先抽满 risky_target，层内
      按来源段轮转；
    - 不足额从干净组按来源段轮转补齐到 target（干净组是对照层，人工标注
      需要正例，不能全抽负例）。"""
    def _is_risky(a: dict) -> bool:
        return (a.get("conversation_id") or a.get("question") or "") in risky_ids

    by_risky: dict[str, list[dict]] = defaultdict(list)
    for a in answers:
        if _is_risky(a):
            by_risky[a.get("tag") or "other"].append(a)
    picked: list[dict] = []
    while len(picked) < risky_target and any(by_risky.values()):
        for tag in list(by_risky):
            if by_risky[tag] and len(picked) < risky_target:
                picked.append(by_risky[tag].pop(0))
    chosen = {id(a) for a in picked}
    by_tag: dict[str, list[dict]] = defaultdict(list)
    for a in answers:
        if id(a) not in chosen and not _is_risky(a):
            by_tag[a.get("tag") or "other"].append(a)
    while len(picked) < target and any(by_tag.values()):
        for tag in list(by_tag):
            if by_tag[tag] and len(picked) < target:
                picked.append(by_tag[tag].pop(0))
    return picked


def main() -> int:
    ap = argparse.ArgumentParser(description="评测校准集构建")
    ap.add_argument("--eval", default="",
                    help="eval_gold.json 路径；缺省取 docs/acceptance/eval-*/ 最新")
    ap.add_argument("--out", default=str(OUT_DIR))
    ap.add_argument("--prelabel", action="store_true",
                    help="用独立判卷器生成模型预标（prelabels.json，如实标'模型预标'）")
    args = ap.parse_args()

    if args.eval:
        eval_path = Path(args.eval)
    else:
        cands = sorted(ROOT.glob("docs/acceptance/eval-*/**/eval_gold.json"),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        if not cands:
            print("找不到 eval_gold.json（先跑一次 full 评测）")
            return 1
        eval_path = cands[0]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    claims, answers, risky = collect(eval_path)
    c_sample, c_meta = sample_claims(claims)
    a_sample = sample_answers(answers, risky)
    print(f"claims 全量 {len(claims)} → 抽 {len(c_sample)}；answers 全量 {len(answers)} → 抽 {len(a_sample)}"
          f"（风险回答 {len(risky)} 条优先入选）")

    items, keys, labels = [], [], []
    for i, c in enumerate(c_sample, 1):
        cid = f"c{i:03d}"
        items.append({"id": cid, "type": "claim", "tag": c["tag"], "question": c["question"],
                      "text": c["text"], "evidence": c["quote"]})
        keys.append({"id": cid, "type": "claim", "pipeline_status": c["status"],
                     "quote_status": c["quote_status"], "conversation_id": c["conversation_id"]})
        labels.append({"id": cid, "human_label": "", "notes": ""})
    for i, a in enumerate(a_sample, 1):
        aid = f"a{i:03d}"
        items.append({"id": aid, "type": "answer", "tag": a["tag"], "question": a["question"],
                      "text": a["answer"], "evidence": ""})
        keys.append({"id": aid, "type": "answer", "pipeline_status": a.get("mode") or "",
                     "quote_status": None, "conversation_id": a.get("conversation_id")})
        labels.append({"id": aid, "human_label": "", "notes": ""})

    with (out / "items.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["id", "type", "tag", "question", "text", "evidence"])
        w.writeheader()
        w.writerows(items)
    (out / "key.json").write_text(json.dumps({
        "source_eval": str(eval_path), "meta": c_meta,
        "claim_label_space": ["supported", "partial", "unsupported"],
        "answer_label_space": ["correct", "partial", "incorrect"],
        "keys": keys}, ensure_ascii=False, indent=2), encoding="utf-8")
    with (out / "labels.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["id", "human_label", "notes",
                                          "annotator", "annotated_at", "label_source"])
        w.writeheader()
        w.writerows([{**row, "annotator": "", "annotated_at": "", "label_source": ""}
                     for row in labels])
    print(f"已写出 {out}/items.csv, key.json, labels.csv"
          f"（human_label 留空待人工；annotator/annotated_at 请如实填写——"
          f"只有一人就写 annotators=1，模型代标必须写 label_source=模型预标）")

    if args.prelabel:
        write_prelabels(out, items)
    return 0


def write_prelabels(out: Path, items: list[dict]) -> None:
    """独立判卷器逐条预标 → prelabels.json（盲标分离，labels.csv 不受影响）。

    回答类：优先用核心题库金标参考（judge_answer）；无参考的如实标 None 并注明原因。
    判卷器身份（模型/提示词版本）如实入册——旧口径 κ 报告「未记录」，校准无从追溯。
    可复用：rebuild_prelabels.py 只重算本函数，不动 labels.csv。
    """
    import eval_judge as ej
    pre = []
    versions: set[str] = set()
    n_ref = n_noref = 0
    refs: dict[str, dict] = {}
    gp = Path(__file__).resolve().parent / "goldset_core.json"
    if gp.exists():
        try:
            for gq in json.loads(gp.read_text(encoding="utf-8")).get("questions", []):
                ex = gq.get("expect") or {}
                if ex.get("reference_answer"):
                    refs[gq["question"].strip()] = ex
        except (OSError, ValueError):
            pass
    for it in items:
        if it["type"] == "claim":
            r = ej.judge_claims_independent([it["text"]], it["evidence"])
            v = r["verdicts"][0]["verdict"] if r["verdicts"] else "judge_failed"
            pre.append({"id": it["id"], "label": {"yes": "supported",
                                                  "partial": "partial",
                                                  "no": "unsupported"}.get(v, v)})
        elif it["tag"] == "core_abstain":
            r = ej.judge_abstention(it["question"], it["text"])
            versions.add(r.get("prompt_version") or "?")
            pre.append({"id": it["id"],
                        "label": None if r.get("judge_failed") else
                        ("correct" if r.get("honestly_abstained") else "incorrect")})
        else:
            ref = refs.get((it["question"] or "").strip())
            if not ref:
                n_noref += 1
                pre.append({"id": it["id"], "label": None,
                            "note": "无金标参考答案，不预标（judge_answer 需 reference/key_points）"})
                continue
            r = ej.judge_answer(it["question"], ref["reference_answer"],
                                ref.get("key_points") or [],
                                ref.get("must_not_claim") or [], it["text"])
            versions.add(r.get("prompt_version") or "?")
            n_ref += 1
            pre.append({"id": it["id"],
                        "label": None if r.get("judge_failed") else r.get("correctness")})
    try:
        from app.config import settings as _settings
        from app.llm import client as _llm
        ep = _llm._endpoint()
        judge_model = _settings.eval_judge_model or (ep[2] if ep else "（未记录）")
    except Exception:  # noqa: BLE001 —— 预标身份记录失败不阻塞写盘
        judge_model = "（未记录）"
    (out / "prelabels.json").write_text(json.dumps({
        "label_source": "模型预标",
        "note": "模型预标（独立判卷器 eval_judge），非人工——证据等级相应下调；"
                "人工标注请填 labels.csv，届时以人工为准",
        "judge_model": judge_model,
        "prompt_versions": sorted(versions),
        "answer_ref_coverage": {"with_reference": n_ref, "without_reference": n_noref},
        "n": len(pre), "prelabels": pre}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已写出 {out}/prelabels.json（模型预标 {len(pre)} 条：claims+拒答+金标回答 {n_ref}，"
          f"无参考不预标 {n_noref}；judge_model={judge_model}）")


if __name__ == "__main__":
    sys.exit(main())
