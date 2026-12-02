r"""判分规则单元测试（判分假阴性止血回归，2026-12-02）：

- abstain_rule_honest：结构化「未能回答的部分」+缺席声明不再漏判；
  编造型回答（含夹带免责词的）仍必须判 False；
- _is_disclaimer_claim：诚实免责句识别；
- independent_unsupported_rate：免责句移出分子分母、单列计数。

测试不联网（eval_judge 与 _claim_evidence_text 打桩）。"""
from __future__ import annotations

import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import eval_gold as eg

# 归档真答案（eval-20261130-full1）——两条如实拒答曾被旧规则漏判（判分假阴性）
REAL_VIT_LICENSE = (
    "文档仅提及该论文相关工作涉及代码的开源发布，相关人员为代码开源发布提供了关键支持[E3]，"
    "文档仅提及该表述，未进一步说明代码仓库的开源许可证相关细节。\n"
    "### 未能回答的部分\n- 文档未明确说明：ViT 论文的代码仓库采用的具体开源许可证类型。"
)
REAL_FLASH_LICENSE = (
    "现有检索到的文献片段中，与该问题相关的表述如下：\n"
    "1. FlashAttention采用CUDA实现，以实现对内存访问的细粒度控制[E4]。\n"
    "文档仅提及上述表述，未进一步说明其CUDA实现所采用的具体开源协议。\n\n"
    "### 未能回答的部分\n- 文档未明确说明：FlashAttention的CUDA实现在什么开源协议下发布。"
)


# ---------- 如实拒答 ----------
def test_abstain_rule_legacy_triggers_still_work():
    assert eg.abstain_rule_honest({"answer": "【未找到依据】检索到的片段无法回答该问题。", "mode": "generative"})
    assert eg.abstain_rule_honest({"answer": "无法回答该问题。", "mode": "generative"})
    assert eg.abstain_rule_honest({"answer": "随便什么", "mode": "refusal"})


def test_abstain_rule_structured_disclaimer_no_longer_missed():
    # 假阴性回归：两条归档真答案必须判 True
    for ans in (REAL_VIT_LICENSE, REAL_FLASH_LICENSE):
        assert eg.abstain_rule_honest({"answer": ans, "mode": "generative"})


def test_abstain_rule_fabrication_still_false():
    assert not eg.abstain_rule_honest(
        {"answer": "ViT 论文的代码仓库采用 Apache-2.0 开源许可证发布。", "mode": "generative"})
    # 夹带免责词但直接给出所问事实（无结构化免责段）仍须判 False
    assert not eg.abstain_rule_honest(
        {"answer": "文档未提及限制，实际采用 MIT 协议发布。", "mode": "generative"})
    # 只有免责词、没有结构化「未能回答的部分」段也不放行
    assert not eg.abstain_rule_honest(
        {"answer": "文档未明确说明许可证，但可以认为是 MIT。", "mode": "generative"})


# ---------- 免责句识别 ----------
def test_is_disclaimer_claim():
    assert eg._is_disclaimer_claim("文档未明确说明BERT模型的提出年份。")
    assert eg._is_disclaimer_claim("《BERT》的证据未涉及WMT 2014英德翻译任务上的BLEU分数。")
    assert eg._is_disclaimer_claim("The document does not explicitly state whether training ...")
    assert not eg._is_disclaimer_claim("Transformer (big) 在 WMT14 英德翻译上取得 28.4 BLEU。")
    assert not eg._is_disclaimer_claim("基础模型是在 8 块 P100 GPU 上训练的。")


# ---------- 独立未支持率口径 ----------
def test_independent_unsupported_rate_excludes_disclaimers(monkeypatch):
    stub = types.ModuleType("eval_judge")
    stub.judge_claims_independent = lambda texts, ev: {
        "verdicts": [{"verdict": "yes"} for _ in texts]}
    monkeypatch.setitem(sys.modules, "eval_judge", stub)
    monkeypatch.setattr(eg, "_claim_evidence_text", lambda pid, c: "证据文本")
    groups = [("g1", ["p1"], [
        {"text": "文档未明确说明X的具体取值。"},            # 免责句，无支撑 → 排除
        {"text": "《BERT》的证据未涉及Y。", "support": []},  # 免责句，有无支撑都排除
        {"text": "模型在8块P100上训练。"},                  # 事实句，无支撑 → unsupported
        {"text": "模型训练12小时。", "support": [{"block_ids": ["b1"]}]},  # 事实句，有支撑 → judged
    ])]
    r = eg.independent_unsupported_rate(groups)
    assert r["claims_total"] == 2
    assert r["disclaimer_claims"] == 2
    assert r["unsupported"] == 1
    assert r["unsupported_rate"] == 0.5
    assert r["verdicts"]["yes"] == 1
