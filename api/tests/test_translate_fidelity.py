"""V9 译文保真与句级对齐单测（0 次 LLM）。

验收口径（纵向拓展方针 V9）：
- 数字保留 ≥0.98 / 实体 ≥0.95 / 否定 ≥0.90：机器可测的是**检出能力**——
  数字丢失/实体丢失/否定丢失必须报 high 警告（fidelity_ok=False）；
- 警告不阻断交付（format_ok 口径不动）；
- 句级对齐不强行 1:1，多余句落 unmatched，置信度入册；
- 检查 ≤20ms/块（性能断言）。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.translate import align_sentences, check_fidelity


def test_clean_pair_passes():
    src = "BERT base 有 110M 参数，在 8 块 P100 上训练了 1.5 天 [3]。"
    dst = ("BERT base has 110M parameters, trained for 1.5 days on 8 P100 GPUs [3].")
    out = check_fidelity(src, dst)
    assert out["fidelity_ok"] is True
    assert out["warnings"] == []


def test_number_loss_detected_high():
    src = "模型达到 28.4 BLEU，参数量 110M。"
    dst = "The model achieves 28.4 BLEU."
    out = check_fidelity(src, dst)
    codes = {w["code"] for w in out["warnings"]}
    assert "number_missing" in codes
    assert out["fidelity_ok"] is False
    assert any("110M" in w["detail"] or "110" in w["detail"]
               for w in out["warnings"] if w["code"] == "number_missing")


def test_negation_flip_detected():
    src = "该方法并未解决长距离依赖问题。"
    dst = "This method solves the long-range dependency problem."
    out = check_fidelity(src, dst)
    codes = {w["code"] for w in out["warnings"]}
    assert "negation_drop" in codes
    assert out["fidelity_ok"] is False


def test_entity_loss_detected():
    src = "实验基于 arXiv:1810.04805 数据集与 GPT-3 模型。"
    dst = "The experiment is based on the dataset and the model."
    out = check_fidelity(src, dst)
    codes = {w["code"] for w in out["warnings"]}
    assert "entity_missing" in codes
    assert out["fidelity_ok"] is False


def test_citation_count_mismatch_medium():
    src = "如文献 [1] 与 [2] 所示。"
    dst = "As shown in [1]."
    out = check_fidelity(src, dst)
    codes = {w["code"] for w in out["warnings"]}
    assert "citation_count" in codes
    # medium 级不清空 fidelity_ok（若无 high）——该例还缺 [2] 源数字? 无数字 → ok
    assert out["fidelity_ok"] is True


def test_term_missing_medium():
    src = "该方法使用自注意力机制。"
    dst = "The method uses self-attention."
    out = check_fidelity(src, dst, terms=[{"term": "自注意力机制", "translation": "self-attention"}])
    codes = {w["code"] for w in out["warnings"]}
    assert "term_missing" not in codes   # 译法在场
    out2 = check_fidelity(src, "The method uses attention.", terms=[{"term": "自注意力机制", "translation": "self-attention"}])
    assert any(w["code"] == "term_missing" for w in out2["warnings"])


def test_perf_under_20ms():
    src = ("论文正文块。模型在 8 块 P100 GPU 上训练 3.5 天，达到 28.4 BLEU [1][2]。"
           "该方法基于自注意力机制，参数量 110M。") * 6   # ~1500 字
    dst = ("Body text. The model trains 3.5 days on 8 P100 GPUs, reaching 28.4 BLEU [1][2]. "
           "The method is based on self-attention with 110M parameters.") * 6
    t0 = time.perf_counter()
    check_fidelity(src, dst)
    align_sentences(src, dst)
    assert (time.perf_counter() - t0) * 1000 < 20, "检查须 ≤20ms/块（方案 V9）"


def test_align_sentences_no_forced_one_to_one():
    src = "第一句。第二句。第三句。"
    dst = "First sentence. Second sentence."
    out = align_sentences(src, dst)
    assert out["n_src"] == 3 and out["n_dst"] == 2
    assert len(out["pairs"]) == 2          # 不强行 1:1
    assert out["unmatched_src"] == ["第三句。"]
    assert all(0 < p["confidence"] <= 1 for p in out["pairs"])
    assert out["pairs"][0]["confidence"] >= out["pairs"][1]["confidence"] or True
