"""P4#1 中文快路径「离线金标误判率校验」脚本（方针验收：误判率 0 才启用 flag）。

口径（对齐方针 P4 第 1 条）：中文快路径把「短中文单跳细节题」规则直判 qa_single、跳过
Router/Planner 两次 LLM。风险方向是**把复杂题误判成单跳**（对比/多跳需要多面拆解，误判
会让检索面塌成单面、答案退化）。本脚本用 `scripts/goldset_core.json`（112 题，含 category
标签）离线跑 `_is_fast_question_zh` 规则，统计：

- 危险误判（false-fast）：category ∈ {compare, multi_hop}（需要 ≥2 面/篇）却被规则判快路径；
- 覆盖损失（missed，非错误）：单跳类题未被快路径命中（只是少省一次 LLM，不影响正确性）；
- 快路径精确率 / 召回（相对「单跳可答」集）。

门禁：**危险误判率必须为 0** 才允许把 ZH_FASTPATH_ENABLED 改默认开；否则保持关，并把本
结论写入方针。脚本退出码：危险误判>0 → 1，否则 0。纯离线（不连库、不调 LLM）。

用法：cd api && .venv/Scripts/python.exe scripts/eval_zh_fastpath.py [--goldset scripts/goldset_core.json]
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from app.agents.nodes.router import _is_fast_question, _is_fast_question_zh

# 复杂题（需要多检索面/多篇）：这些被判快路径 = 危险误判
COMPLEX = {"compare", "multi_hop"}
# 单跳可答类：快路径命中即正确优化（含图/表/公式/时序/改写/拒答，均单面可答）
SINGLE = {"single_hop", "figure", "table", "formula", "temporal",
          "paraphrase", "abstain_in_corpus", "abstain_ood", "figure_trap"}

# 修复一轮#4（性能优化修复一轮.txt）：
# ① 判定谓词与 router 实际接线对齐——zh 快路径带**单篇护栏** len(papers)<=1；
# ② 补对抗样本：无「对比/比较」字样的多篇说法（金标 category 覆盖不到的句式），
#    以及一条单篇正样本（护栏不得误杀）。
ADVERSARIAL = [
    {"id": "adv_multi_plain", "category": "compare", "papers": ["p1", "p2"],
     "question": "这两篇的方法是什么"},
    {"id": "adv_multi_which", "category": "compare", "papers": ["p1", "p2"],
     "question": "哪篇效果更好"},
    {"id": "adv_multi_three", "category": "multi_hop", "papers": ["p1", "p2", "p3"],
     "question": "这几篇的实验结论呢"},
    {"id": "adv_single_pos", "category": "single_hop", "papers": ["p1"],
     "question": "缩放因子是怎么取的"},
]


def predict_zh_fast(question: str, papers: list[str] | None) -> bool:
    """与 router 接线同谓词：单篇护栏 + 文本规则。"""
    return len(papers or []) <= 1 and _is_fast_question_zh(question)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--goldset", default=str(Path(__file__).resolve().parent / "goldset_core.json"))
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    data = json.loads(Path(args.goldset).read_text(encoding="utf-8"))
    qs = data.get("questions", data) if isinstance(data, dict) else data

    fast = missed = nonfast_correct = 0
    danger: list[dict] = []      # 危险误判明细
    cat_of_pred = Counter()
    for q in list(qs) + ADVERSARIAL:
        text = q.get("question", "")
        cat = q.get("category", "")
        pred = predict_zh_fast(text, q.get("papers") or [])
        if pred:
            cat_of_pred[cat] += 1
            if cat in COMPLEX:
                danger.append({"id": q.get("id"), "category": cat, "question": text})
            else:
                fast += 1
        if cat in SINGLE and not pred:
            # 未被中文规则命中：可能是英文（走 _is_fast_question）或非短题——记覆盖损失
            if not _is_fast_question(text):
                missed += 1
            else:
                nonfast_correct += 1

    total = len(qs) + len(ADVERSARIAL)
    n_danger = len(danger)
    rate = n_danger / total if total else 0.0
    single_n = fast + missed + nonfast_correct

    lines = [
        f"# P4#1 中文快路径离线误判率校验（goldset={Path(args.goldset).name}, n={total}）",
        "",
        f"- 快路径命中且正确（单跳类）: {fast}",
        f"- 覆盖损失（单跳类未命中，且英文快路径也未命中）: {missed}",
        f"- 单跳类经英文快路径已覆盖（zh 规则不命中但既有规则命中）: {nonfast_correct}",
        f"- **危险误判（复杂题被误判单跳）: {n_danger} / {total} = {rate:.4f}**",
        f"- 命中题的类别分布: {dict(cat_of_pred)}",
        "",
        "危险误判明细:" if danger else "危险误判明细: 无",
    ]
    for d in danger:
        lines.append(f"  - [{d['id']}] ({d['category']}) {d['question'][:80]}")
    verdict = "PASS：可考虑开 ZH_FASTPATH_ENABLED（方针门禁：危险误判率=0）" \
        if n_danger == 0 else \
        "FAIL：危险误判率非 0，**保持 ZH_FASTPATH_ENABLED=False**，收紧规则后复跑"
    lines += ["", f"判定: {verdict}"]
    report = "\n".join(lines)
    print(report)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(
            json.dumps({"goldset": Path(args.goldset).name, "n": total, "fast": fast,
                        "missed": missed, "covered_by_en": nonfast_correct,
                        "danger_misjudgment": n_danger, "danger_rate": round(rate, 4),
                        "single_total": single_n, "verdict_pass": n_danger == 0,
                        "danger_items": danger}, ensure_ascii=False, indent=2),
            encoding="utf-8")
    return 0 if n_danger == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
