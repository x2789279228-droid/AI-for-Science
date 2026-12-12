#!/usr/bin/env python
"""给 5 篇零题语料补核心金标题（T2-2）：T5 / XLNet / PreLN / DeBERTa / Megatron-LM。

背景：97 题核心题库只覆盖 14 篇论文（5 篇零题），检索/生成指标对这 5 篇的退化
完全盲。本脚本逐篇补 3 题（2 single_hop + 1 paraphrase），题目/参考答案/key_points/
引文块号全部从 data-real DocIR 的真实块提取（verify_goldset 会校验 quote 覆盖）。
幂等：已存在的 id 跳过；跑完 bump goldset version 并就地校验。

用法：cd api && uv run python scripts/gen/merge_missing_paper_questions.py [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
ROOT = SCRIPTS.parents[1]
GOLD = SCRIPTS / "goldset_core.json"

# (qid, category, lang, papers, question, expect, evidence(paper, block_ids, quote))
NEW = [
    # ---- T5（p_726220983df7）----
    ("sh_t5_adafactor", "single_hop", "en", ["p_726220983df7"],
     "Which optimizer does T5 use for fine-tuning?",
     {"kind": "answer", "reference_answer": "T5 uses AdaFactor for optimization.",
      "key_points": ["AdaFactor"], "must_not_claim": []},
     ("p_726220983df7", ["b68"], "For optimization, we use AdaFactor")),
    ("sh_t5_c4", "single_hop", "en", ["p_726220983df7"],
     "What dataset is T5 pre-trained on before fine-tuning?",
     {"kind": "answer", "reference_answer": "T5 is pre-trained on C4 (Colossal Clean Crawled Corpus).",
      "key_points": ["C4"], "must_not_claim": []},
     ("p_726220983df7", ["b69"], "We pre-train each model for")),
    ("par_t5_c4", "paraphrase", "zh", ["p_726220983df7"],
     "T5 的预训练语料叫什么名字？",
     {"kind": "answer", "reference_answer": "T5 的预训练语料是 C4。",
      "key_points": ["C4"], "must_not_claim": []},
     ("p_726220983df7", ["b69"], "on C4 before fine-tuning")),
    # ---- XLNet（p_cc1c5d1b12b0）----
    ("sh_xlnet_plm", "single_hop", "en", ["p_cc1c5d1b12b0"],
     "What pre-training objective does XLNet propose?",
     {"kind": "answer", "reference_answer": "XLNet proposes the Permutation Language Modeling objective.",
      "key_points": ["Permutation Language Modeling"], "must_not_claim": []},
     ("p_cc1c5d1b12b0", ["b27"], "Permutation Language Modeling")),
    ("sh_xlnet_backbone", "single_hop", "en", ["p_cc1c5d1b12b0"],
     "Which neural architecture does XLNet use as its backbone?",
     {"kind": "answer", "reference_answer": "XLNet uses Transformer-XL as the backbone neural architecture.",
      "key_points": ["Transformer-XL"], "must_not_claim": []},
     ("p_cc1c5d1b12b0", ["b76"], "The importance of using Transformer-XL as the backbone")),
    ("par_xlnet_backbone", "paraphrase", "zh", ["p_cc1c5d1b12b0"],
     "XLNet 以哪个模型作为骨干网络？",
     {"kind": "answer", "reference_answer": "XLNet 以 Transformer-XL 作为骨干网络。",
      "key_points": ["Transformer-XL"], "must_not_claim": []},
     ("p_cc1c5d1b12b0", ["b47"], "Incorporating Ideas from Transformer-XL")),
    # ---- PreLN（p_ddce4827d16b）----
    ("sh_preln_warmup", "single_hop", "en", ["p_ddce4827d16b"],
     "Why is the learning-rate warm-up stage essential for the Post-LN Transformer?",
     {"kind": "answer",
      "reference_answer": "Because gradients at initialization are poorly behaved (too large), "
                          "directly using a large learning rate makes optimization unstable; "
                          "warm-up with small learning rates avoids this.",
      "key_points": ["unstable"], "must_not_claim": []},
     ("p_ddce4827d16b", ["b11"],
      "directly using a large learning rate to those parameters can make the optimization process unstable")),
    ("sh_preln_removal", "single_hop", "en", ["p_ddce4827d16b"],
     "Can the learning-rate warm-up stage be removed for the Pre-LN Transformer?",
     {"kind": "answer",
      "reference_answer": "Yes. The paper is the first to show that the warm-up stage can be "
                          "removed for the Pre-LN Transformer, which eases hyperparameter tuning.",
      "key_points": ["removed"], "must_not_claim": []},
     ("p_ddce4827d16b", ["b10"],
      "the learning-rate warm-up stage can be removed for the Pre-LN Transformer")),
    ("par_preln_warmup", "paraphrase", "zh", ["p_ddce4827d16b"],
     "Pre-LN Transformer 训练时还需要学习率 warm-up 吗？",
     {"kind": "answer", "reference_answer": "不需要——论文首次证明 Pre-LN Transformer 可以去掉 warm-up，超参调优更省心。",
      "key_points": ["removed"], "must_not_claim": []},
     ("p_ddce4827d16b", ["b10"],
      "the learning-rate warm-up stage can be removed for the Pre-LN Transformer")),
    # ---- DeBERTa（p_e8177ae1ece9）----
    ("sh_deberta_two", "single_hop", "en", ["p_e8177ae1ece9"],
     "Which two novel techniques does DeBERTa introduce?",
     {"kind": "answer",
      "reference_answer": "A disentangled attention mechanism and an enhanced mask decoder.",
      "key_points": ["disentangled attention", "enhanced"], "must_not_claim": []},
     ("p_e8177ae1ece9", ["b7"],
      "two novel techniques: a disentangled attention mechanism, and an enhanced")),
    ("sh_deberta_attention", "single_hop", "en", ["p_e8177ae1ece9"],
     "How are attention weights computed among words in DeBERTa?",
     {"kind": "answer",
      "reference_answer": "Using disentangled matrices on their contents and relative positions, respectively.",
      "key_points": ["disentangled matrices"], "must_not_claim": []},
     ("p_e8177ae1ece9", ["b15"],
      "computed using disentangled matrices on their contents and relative positions")),
    ("par_deberta_vector", "paraphrase", "zh", ["p_e8177ae1ece9"],
     "DeBERTa 的双向量表示把哪两种信息解耦了？",
     {"kind": "answer", "reference_answer": "把词的内容（content）与相对位置（position）两种嵌入解耦。",
      "key_points": ["CONTENT", "POSITION"], "must_not_claim": []},
     ("p_e8177ae1ece9", ["b21"], "A TWO-VECTOR APPROACH TO CONTENT AND POSITION")),
    # ---- Megatron-LM（p_fc5094c7c36b）----
    ("sh_megatron_scale", "single_hop", "en", ["p_fc5094c7c36b"],
     "Up to what parameter size were GPT-2 models scaled in Megatron-LM?",
     {"kind": "answer", "reference_answer": "Up to 8.3 billion parameters.",
      "key_points": ["8.3 billion"], "must_not_claim": []},
     ("p_fc5094c7c36b", ["b16"], "studied up to 8.3 billion parameters")),
    ("sh_megatron_parallel", "single_hop", "en", ["p_fc5094c7c36b"],
     "How does Megatron-LM parallelize transformer layers?",
     {"kind": "answer",
      "reference_answer": "With a simple model-parallel implementation that adds a few "
                          "synchronization primitives to the transformer structure.",
      "key_points": ["model parallel"], "must_not_claim": []},
     ("p_fc5094c7c36b", ["b34"],
      "create a simple model parallel implementation by adding a few synchronization primitives")),
    ("par_megatron_bert", "paraphrase", "zh", ["p_fc5094c7c36b"],
     "Megatron-LM 研究的 BERT 模型最大参数规模是多少？",
     {"kind": "answer", "reference_answer": "最大研究到 3.9B（39 亿）参数。",
      "key_points": ["3.9B"], "must_not_claim": []},
     ("p_fc5094c7c36b", ["b16"], "BERT (studied up to 3.9B parameters)")),
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    data = json.loads(GOLD.read_text(encoding="utf-8"))
    qs = data["questions"]
    have = {q["id"] for q in qs}
    docir = ROOT / "data-real" / "docir"

    added, skipped = [], []
    for qid, cat, lang, papers, question, expect, (paper, blocks, quote) in NEW:
        if qid in have:
            skipped.append(qid)
            continue
        # 引文必须真实存在于该论文 DocIR（块号与文本双校验）
        d = json.loads((docir / f"{paper}.json").read_text(encoding="utf-8"))
        byid = {b["id"]: (b.get("text") or "") for b in d.get("blocks", [])}
        for bid in blocks:
            if bid not in byid:
                raise SystemExit(f"{qid}: 块号不存在 {paper}:{bid}")
        full = " ".join(byid[b] for b in blocks).replace("\n", " ")
        if quote not in full:
            raise SystemExit(f"{qid}: 引文不匹配 {paper}:{blocks}\n  quote={quote!r}")
        qs.append({
            "id": qid, "category": cat, "lang": lang, "question": question,
            "papers": papers,
            "expect": expect,
            "evidence": [{"paper": paper, "block_ids": blocks, "quote": quote}],
            "authored_by": "agent(audit-20261212 零题语料补题)",
            "reviewed_by": "", "reviewed_at": None,
        })
        added.append(qid)

    print(f"新增 {len(added)} 题，跳过（已存在）{len(skipped)}：{skipped or '无'}")
    covered = {p for q in qs for p in (q.get("papers") or [])}
    print(f"覆盖选择器数：{len(covered)}")
    if args.dry_run:
        return 0
    data["version"] = "core-1.1.0"
    data["note"] = (data.get("note") or "") + \
        "；core-1.1.0（2026-12-12）：补 5 篇零题语料（T5/XLNet/PreLN/DeBERTa/Megatron-LM）各 3 题，twin_09 选择器修复（jvt→vit 显式区间）"
    GOLD.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"已写回 {GOLD}（version={data['version']}，共 {len(qs)} 题）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
