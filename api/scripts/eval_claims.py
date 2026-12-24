#!/usr/bin/env python
"""V2 论断图谱评测（增量口径）：对 goldset_claims.json 双评种子金标跑图谱机器。

本轮可离线测（0 次 LLM）：
- 极性一致性：金标 unsupported/absent 的缺失声明类论断（负向陈述）应判 negative
  极性——normalization/polarity 机器的 sanity；
- 确定性 ID 稳定性：同文本两次 claim_id_for 一致；否定变体不合并；
- 规则关系精度探针：金标内构造「同改述不同数值」的冲突候选对，对照规则输出。

方案核心验收「抽取 P/R ≥0.85/0.80（100 条金标）」需要「答案→人工论断集」的
专门标注轮（现 59 条是 entailment 双评种子，如实登记差距，不冒充）。

用法：cd api && python scripts/eval_claims.py [--goldset scripts/goldset_claims.json]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parents[2]
GOLDSET = Path(__file__).resolve().parent / "goldset_claims.json"


def main() -> int:
    from app.rag.claims.extract import claim_id_for, normalize_claim_text, polarity_of
    from app.rag.claims.relations import rule_relation

    data = json.loads(Path(args.goldset if (args := _parse()).goldset else GOLDSET)
                      .read_text(encoding="utf-8"))
    items = data.get("items") or []

    # 1) 极性 sanity：缺失声明（未检索到/未明确说明…）应判 negative
    absence = [i for i in items
               if any(k in i["claim"] for k in ("未检索到", "未明确说明", "未涉及", "未提及"))]
    pol_ok = sum(1 for i in absence if polarity_of(i["claim"]) == "negative")
    # 2) 确定性 ID：同文本同 id、否定变体不同 id
    id_stable = all(claim_id_for(normalize_claim_text(i["claim"])) ==
                    claim_id_for(normalize_claim_text(i["claim"])) for i in items)
    neg_split = claim_id_for(normalize_claim_text("dropout 可以防止过拟合")) != \
        claim_id_for(normalize_claim_text("dropout 不能防止过拟合"))
    # 3) 冲突规则探针：同改述+不同数值 → contradicts；同数值 → replicates
    probe_pairs = [("最优模型在 ImageNet 上达到 88.55% 准确率",
                    "最优模型在 ImageNet 上达到 90.10% 准确率", "contradicts"),
                   ("最优模型在 ImageNet 上达到 88.55% 准确率",
                    "最优模型 ImageNet 准确率为 88.55%", "replicates"),
                   ("BERT 用掩码语言模型预训练",
                    "ViT 把图像切分为块序列", None)]
    probe_ok = 0
    for a, b, want in probe_pairs:
        rel = rule_relation(a, b)
        got = rel["relation"] if rel else None
        probe_ok += 1 if got == want else 0

    print(f"金标 {len(items)} 条（label_source={data.get('label_source', '')[:24]}…）")
    print(f"[极性] 缺失声明 {len(absence)} 条判 negative：{pol_ok}/{len(absence)}")
    print(f"[ID]   确定性稳定：{id_stable} · 否定不合并：{neg_split}")
    print(f"[规则] 关系探针：{probe_ok}/{len(probe_pairs)}")
    report = {
        "time": __import__("time").strftime("%Y-%m-%d %H:%M:%S"),
        "n_goldset": len(items),
        "label_source": data.get("label_source"),
        "polarity_absence_ok": [pol_ok, len(absence)],
        "id_stable": id_stable, "negation_split": neg_split,
        "rule_probe_ok": [probe_ok, len(probe_pairs)],
        "known_gaps": [
            ("方案核心验收「抽取 P/R≥0.85/0.80（100 条）」需答案→人工论断集标注轮，未做——"
             "现金标为 V5 双评 entailment 种子（59 条，模型标注非人工），如实登记。"),
            "近似去重 embedding 口径的金标校准（去重精度≥0.95）待 embedding 档启用后跑。",
            "关系 macro-F1≥0.70 需 LLM 关系分类档（当前 rule-only，extends/supports 不产出）。",
        ],
    }
    out = Path(args.out) if args.out else ROOT / "docs" / "acceptance" / "v2-claims-20261224"
    out.mkdir(parents=True, exist_ok=True)
    (out / "eval_claims.json").write_text(json.dumps(report, ensure_ascii=False, indent=1),
                                          encoding="utf-8")
    print(f"已写出 {out / 'eval_claims.json'}")
    return 0


def _parse():
    ap = argparse.ArgumentParser(description="V2 论断图谱评测（离线增量口径）")
    ap.add_argument("--goldset", default=str(GOLDSET))
    ap.add_argument("--out", default="")
    return ap.parse_args()


if __name__ == "__main__":
    sys.exit(main())
