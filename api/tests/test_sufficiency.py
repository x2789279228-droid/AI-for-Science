"""V3 充分性与冲突推理单测：assess_sufficiency / detect_conflicts（0 次 LLM）。

验收口径（纵向拓展方针 V3）：
- 单跳题（无 aspects）直接 sufficient，不造「假不充分」；
- 每个子问题按证据覆盖判定 covered/missing → sufficient/partial/insufficient；
- 冲突：同主体同指标数值不一致 → contradicts（确定性规则，source=rule）；
  改述（数值相同）不误报；给双方论断与证据定位。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.rag.sufficiency import (
    _answers_item,
    _asks_about,
    _matches,
    _single_ask,
    assess_sufficiency,
    detect_conflicts,
    parse_unanswered,
)


def _hit(aspect: str, text: str = "证据文本", page: int = 1) -> dict:
    return {"text": text, "aspect": aspect, "aspects": [aspect],
            "page": page, "chunk_id": f"c_{aspect}"}


def test_single_hop_is_sufficient():
    rep = assess_sufficiency(question="BERT 有多少参数？", aspects=[],
                             hits=[_hit("参数量")], claims=[])
    assert rep["verdict"] == "sufficient"
    assert rep["missing"] == []
    assert rep["confidence"] == 1.0


def test_partial_when_some_aspects_covered():
    rep = assess_sufficiency(
        question="对比 A 和 B",
        aspects=["A 的方法", "B 的方法"],
        hits=[_hit("A 的方法")], claims=[])
    assert rep["verdict"] == "partial"
    assert rep["covered"] == ["A 的方法"]
    assert rep["missing"] == ["B 的方法"]
    assert 0 < rep["confidence"] < 1


def test_insufficient_when_nothing_covered():
    rep = assess_sufficiency(question="对比 A 和 B", aspects=["X", "Y"], hits=[], claims=[])
    assert rep["verdict"] == "insufficient"
    assert rep["missing"] == ["X", "Y"]
    assert rep["confidence"] == 0.0


def test_sufficient_all_covered():
    rep = assess_sufficiency(question="q", aspects=["X", "Y"],
                             hits=[_hit("X"), _hit("Y")], claims=[])
    assert rep["verdict"] == "sufficient"
    assert rep["missing"] == []


def test_verdicts_override_aspect_labels():
    """verifier 可答性 judge 优先于机械 aspect 标签（表格命中≠可回答）。

    answerable 真实形状：{aspect: [命中的 E#…]}（verifier judge 的 JSON 契约）。"""
    rep = assess_sufficiency(question="q", aspects=["X", "Y"],
                             hits=[_hit("X"), _hit("Y")], claims=[],
                             aspect_verdicts={"answerable": {"X": ["E1"]}})
    assert rep["verdict"] == "partial"
    assert rep["missing"] == ["Y"]


def test_conflict_detected_with_both_sides():
    claims = [
        {"text": "最优模型在 ImageNet 上达到 88.55% 的准确率", "status": "supported",
         "support": [{"eid": "E1", "chunk_id": "c1", "page": 5, "quote": "88.55%"}]},
        {"text": "最优模型在 ImageNet 上达到 90.10% 的准确率", "status": "supported",
         "support": [{"eid": "E2", "chunk_id": "c2", "page": 6, "quote": "90.10%"}]},
    ]
    conflicts = detect_conflicts(claims)
    assert len(conflicts) == 1
    c = conflicts[0]
    assert c["relation"] == "contradicts"
    assert c["source"] == "rule"
    assert c["claim_a"] == 0 and c["claim_b"] == 1
    assert c["text_a"] and c["text_b"]
    assert c["evidence_a"]["chunk_id"] == "c1" and c["evidence_b"]["chunk_id"] == "c2"


def test_conflict_paraphrase_not_flagged():
    """改述（数值相同）不误报冲突。"""
    claims = [
        {"text": "BERT base 的总参数量为 110M", "status": "supported",
         "support": [{"eid": "E1", "chunk_id": "c1", "page": 4, "quote": "110M"}]},
        {"text": "BERT-Base 一共有 110M 参数", "status": "supported",
         "support": [{"eid": "E2", "chunk_id": "c2", "page": 4, "quote": "110M"}]},
    ]
    assert detect_conflicts(claims) == []


def test_conflict_pairs_deduped():
    """同一对只报一次（i<j 遍历天然去重）；无冲突返回空。"""
    claims = [{"text": "训练用了 8 块 P100", "status": "supported",
               "support": [{"eid": "E1", "chunk_id": "c1", "page": 7, "quote": "8 P100"}]}]
    assert detect_conflicts(claims) == []


# ---------- 修复四轮（2026-12-25）：覆盖要有证据 + 答案自述缺失 ----------

_ANSWER = ("big 模型的训练时长为 3.5 天[E1]。\n\n**未能回答的部分**\n"
           "- 文档未明确说明：训练用了多少块 TPU\n"
           "- 文档未明确说明 base model 的具体学习率细节\n")
_TWO_PART_Q = "big model 训练了多久？训练用了多少块 TPU？"


def test_judge_answerable_without_evidence_is_not_coverage():
    """verifier judge 说「可答」却没给证据编号：不再算覆盖（旧实现只要键存在就算，空数组也放行）。"""
    rep = assess_sufficiency("q", ["X 的参数量", "Y 的训练时长"], [_hit("X 的参数量"), _hit("Y 的训练时长")],
                             claims=[], aspect_verdicts={
                                 "answerable": {"X 的参数量": ["E1"], "Y 的训练时长": []},
                                 "unanswerable": []})
    assert rep["verdict"] == "partial"
    assert rep["covered"] == ["X 的参数量"] and rep["missing"] == ["Y 的训练时长"]


def test_parse_unanswered_section_items():
    assert parse_unanswered(_ANSWER) == ["训练用了多少块 TPU", "base model 的具体学习率细节"]
    assert parse_unanswered("没有这一节的回答[E1]。") == []
    numbered = "前文[E1]。\n\n未能回答的部分：\n1. 文档未明确说明：训练用了多少块 TPU\n2. 论文未报告具体学习率\n\n### 参考\n- [E1] x"
    assert parse_unanswered(numbered) == ["训练用了多少块 TPU", "具体学习率"]   # 到下一个标题为止


def test_single_hop_partial_only_when_the_asked_part_is_declared_missing():
    """没有子问题结构（快路径）：问题确实问了两件事、答案自己单列其中一件没答 → partial；
    问题没问的那件（模型主动补充的「细节未说明」）不改判 → 仍 sufficient。"""
    rep = assess_sufficiency(_TWO_PART_Q, [], [], [], answer=_ANSWER)
    assert rep["verdict"] == "partial" and rep["missing"] == ["训练用了多少块 TPU"]
    assert rep["single_hop"] is True
    assert assess_sufficiency("big model 训练了多久？", [], [], [],
                              answer=_ANSWER)["verdict"] == "sufficient"


def test_single_hop_declared_missing_without_citations_is_insufficient():
    ans = "未能回答的部分\n- 文档未明确说明：训练用了多少块 TPU"
    rep = assess_sufficiency("训练用了多少块 TPU？", [], [], [], answer=ans)
    assert rep["verdict"] == "insufficient" and rep["missing"] == ["训练用了多少块 TPU"]


def test_aspects_follow_the_answers_declared_missing():
    """检索面对两面都「命中」了标签（检索命中 ≠ 可回答）；答案自述 TPU 那面没答 → 那一面缺失。"""
    aspects = ["big model 训练时长", "TPU 数量"]
    rep = assess_sufficiency(_TWO_PART_Q, aspects, [_hit(a) for a in aspects], [], answer=_ANSWER)
    assert rep["verdict"] == "partial"
    assert rep["covered"] == ["big model 训练时长"] and rep["missing"] == ["TPU 数量"]
    assert rep["confidence"] == 0.5


def test_answered_aspect_stays_covered_despite_volunteered_detail():
    """模型答出了训练时长，又在「未能回答的部分」补充「训练时长的细节未说明」——
    有 supported 论断落在这一面就是已答出，不被自己补充的细节改判成缺失。"""
    aspects = ["BERT 的参数量", "BERT 的训练时长"]
    ans = ("BERT-base 有 110M 参数[E1]，训练了 3.5 天[E2]。\n\n未能回答的部分\n"
           "- 文档未明确说明 BERT 的训练时长细节")
    claims = [{"text": "BERT-base 包含 110M 参数", "status": "supported", "support": [{"eid": "E1"}]},
              {"text": "BERT 的训练时长为 3.5 天", "status": "supported", "support": [{"eid": "E2"}]}]
    rep = assess_sufficiency("q", aspects, [_hit(a) for a in aspects], claims, answer=ans)
    assert rep["verdict"] == "sufficient" and rep["missing"] == []


@pytest.mark.parametrize("item, target, expected", [
    ("训练用了多少块 TPU", "TPU 数量", True),                     # 短语型子问题：共享 TPU
    ("BERT 的训练时长细节", "BERT 的训练时长", True),
    ("BERT 的训练时长细节", "BERT 的参数量", False),              # 同一实体的不同细节
    ("模型参数量的具体计算方式", "模型参数量", True),             # 纯汉字
    ("是否存在其他未被覆盖的学习形式", "GPT-3 论文的图展示了什么学习形式", False),
    ("训练用了多久", "训练时长", False),                           # 功能字二元组撞上不算
    ("训练用了多少块 TPU", "big model 训练了多久？", False),
    ("训练用了多少块 TPU", _TWO_PART_Q, True),
    ("anything", "Y", False),                                       # 单字母代号不硬配
])
def test_matches_reflects_whether_item_talks_about_target(item, target, expected):
    assert _matches(item, target) is expected


# ---------- 修复四轮 · 真跑回放：aspects=[question] 与带序号的小节标题 ----------

_LONGFORMER_Q = "Longformer 的注意力模式如何组织？它在 ImageNet 上的 top-1 准确率是多少？"
_TPU_DECLARED = "big 模型训练了 3.5 天[E1]。\n\n未能回答的部分\n- 文档未明确说明：big 模型训练使用的 TPU 数量"


def _claims(*texts: str) -> list[dict]:
    return [{"text": t, "status": "supported", "support": [{"eid": "E1"}]} for t in texts]


def test_parse_unanswered_numbered_markdown_header():
    """真跑答案用「### 二、未能回答的部分」作标题（模型给答案分节编号），旧正则认不出 → 整节丢失。"""
    ans = ("### 一、Longformer 注意力模式的组织方式\nLongformer 结合局部窗口注意力与全局注意力。[E4]\n\n"
           "### 二、未能回答的部分\n文档未明确说明：Longformer 在 ImageNet 上的 top-1 准确率。\n\n"
           "### 参考\n- [E1] x")
    assert parse_unanswered(ans) == ["Longformer 在 ImageNet 上的 top-1 准确率"]


def test_question_as_only_aspect_is_treated_as_single_hop():
    """快路径 / 规则路由给的是 aspects=[question]：整题当一个检索面时「有命中标签 / 有论断」永远成立，
    判不出来哪一半没答（真跑 7 例 partial→sufficient 的成因）。按没有子问题处理，只认答案自述。"""
    q = _TWO_PART_Q
    rep = assess_sufficiency(q, [q], [], _claims("big 模型的训练时长为 3.5 天"), answer=_TPU_DECLARED)
    assert rep["verdict"] == "partial" and rep["single_hop"] is True
    assert rep["missing"] == ["big 模型训练使用的 TPU 数量"] and rep["missing_source"] == "answer_declared"
    # 整题只有一句「未说明」、没有任何引用与论断 → 全部无据
    rep = assess_sufficiency(q, [q], [], [], answer="未能回答的部分\n- 文档未明确说明：训练用了多少块 TPU")
    assert rep["verdict"] == "insufficient" and rep["missing"]


def test_parse_unanswered_item_on_header_line_and_empty_section():
    """真跑变体：第一条与标题写在同一行（旧正则把整行当标题，条目被吞 → partial 判成 sufficient）；
    小节写着「无」= 没有缺失。"""
    ans = "论文训练使用的GPU数量为8块[E1]。\n未能回答的部分：文档未明确说明：论文训练使用了多少块TPU。"
    assert parse_unanswered(ans) == ["论文训练使用了多少块TPU"]
    assert parse_unanswered("x[E1]。\n\n未能回答的部分：无。") == []
    assert parse_unanswered("x[E1]。\n\n**未能回答的部分**\n- 文档未明确说明：训练用了多少块 TPU") == [
        "训练用了多少块 TPU"]
    rep = assess_sufficiency("论文的训练用了多少块 GPU？又用了多少块 TPU？", [], [],
                             _claims("论文训练使用的GPU数量为8块NVIDIA P100"), answer=ans)
    assert rep["verdict"] == "partial" and rep["missing"] == ["论文训练使用了多少块TPU"]


@pytest.mark.parametrize("item, question, expected", [
    ("big 模型训练使用的 TPU 数量", _TWO_PART_Q, True),          # 问题第二问的改述：专名全部出自问题
    ("Longformer 在 ImageNet 上的 top-1 准确率", _LONGFORMER_Q, True),
    ("GPT-3 的 API 每千 token 的定价是多少",
     "GPT-3 一共有多少参数？GPT-3 的 API 每千 token 的定价是多少？", True),
    ("base model 的具体学习率细节", "big model 训练了多久？", False),   # 问题没问的实体
    ("图1.4b对应的具体任务内容", "UDL 图 1.4 讲的是什么？", False),      # 子图 1.4b 不是图 1.4
    ("训练集的句子采样规则", "RoBERTa 的训练集句子采样规则是什么？", True),   # 纯汉字：对回去掉结尾疑问词的问题
    ("是否存在其他未被覆盖的学习形式", "GPT-3 论文的图展示了什么学习形式？", False),
])
def test_asks_about_separates_asked_part_from_volunteered_detail(item, question, expected):
    assert _asks_about(item, question) is expected


@pytest.mark.parametrize("claim, item, question, expected", [
    ("BERT 的训练时长为 3.5 天", "BERT 的训练时长细节", "BERT 的训练时长是多少？", True),
    ("BERT-base 包含 110M 参数", "BERT 参数量的具体统计口径", "BERT 的参数量是多少？", True),   # 复合专名
    ("ViT 默认采用标准可学习的 1D 位置嵌入", "ViT的代码仓库采用什么开源许可证",
     "ViT 里图像块的位置信息是怎么加进去的？ViT 的代码仓库采用什么开源许可证？", False),     # 只撞上「采用」
    ("big 模型在 WMT 2014 上同样耗时 3.5 天", "big 模型训练使用的 TPU 数量", _TWO_PART_Q, False),  # 没有 TPU
    ("论文训练模型使用了 8 块 NVIDIA P100 GPU", "论文训练使用的TPU数量",
     "论文的训练用了多少块 GPU？又用了多少块 TPU？", False),
])
def test_answers_item_tells_whether_a_supported_claim_already_answered_it(claim, item, question, expected):
    assert _answers_item([claim], item, question) is expected


def test_answers_item_takes_the_union_of_supported_claims():
    """定义与结论拆在两条论断里：专名在一条、汉字在另一条——取并集才算答到。"""
    assert _answers_item(["ELECTRA 的预训练任务定义在所有输入 token 上", "因此更省算力"],
                         "ELECTRA 更省算力的机制细节", "ELECTRA 为什么更省算力？") is True


def test_parse_unanswered_keeps_only_the_first_sentence_of_an_item():
    """真跑变体：缺失项后面跟一句解释，解释里的其它专名会让条目对不上它本来对应的子问题。"""
    ans = ("建议：换用关键词检索\n\n未能回答的部分：\n- 文档未明确说明：模型训练用了多少块 TPU。"
           "现有证据仅提及训练使用的硬件为 8 块 NVIDIA P100 GPU[E1]，未出现任何关于 TPU 数量的表述")
    assert parse_unanswered(ans) == ["模型训练用了多少块 TPU"]
    # 解释用逗号接在同一行（真跑变体）
    ans2 = ("未能回答的部分\n- 文档未明确说明：big 模型训练使用的 TPU 数量，现有资料仅提及训练硬件为 8 块 NVIDIA P100 GPU，"
            "未涉及 TPU 相关内容")
    assert parse_unanswered(ans2) == ["big 模型训练使用的 TPU 数量"]


def test_single_question_echoed_as_missing_is_insufficient_despite_related_citations():
    """问 TPU、证据只说 GPU：答案把所问整条列为未答，引用的是「相关但不是所问」的证据 → 全部无据。"""
    q = "Transformer 论文报告的模型训练用了多少块 TPU？"
    ans = ("未能回答的部分：\n- 文档未明确说明：Transformer 论文报告的模型训练用了多少块 TPU。"
           "现有证据仅提及训练使用的硬件为 8 块 NVIDIA P100 GPU[E1]")
    rep = assess_sufficiency(q, [q], [], _claims("训练使用了 8 块 NVIDIA P100 GPU"), answer=ans)
    assert rep["verdict"] == "insufficient"
    assert rep["missing"] == ["Transformer 论文报告的模型训练用了多少块 TPU"]


def test_paraphrased_declared_item_matches_its_aspect():
    """「训练时使用的 TPU 数量」对子问题「训练时用了多少块 TPU？」：改述换掉了功能字，一半口径
    被稀释对不上——条目没引入子问题之外的专名时，共用专名 + 一个汉字二元组即算对上。"""
    aspects = ["模型训练用了什么优化器？", "训练时用了多少块 TPU？"]
    ans = ("- 模型训练使用的优化器为 Adam[E1]。\n\n未能回答的部分\n- 文档未明确说明：训练时使用的 TPU 数量。"
           "检索到的硬件相关内容仅提及训练使用 8 块 NVIDIA P100 GPU[E2]")
    rep = assess_sufficiency("q", aspects, [_hit(a) for a in aspects],
                             _claims("模型训练使用的优化器为 Adam"), answer=ans)
    assert rep["missing"] == ["训练时用了多少块 TPU？"]
    assert rep["covered"] == ["模型训练用了什么优化器？"]


def test_whole_question_echo_wins_over_loosely_related_claims():
    """真跑变体：单问被整条列为未答，但正文有同一实体的其它论断（问开源协议，引的是方法介绍）——
    「已答掉」的宽口径（专名并集）不能把它放过去；两问合写只有一个问号时，只复述其中一问不算整条。"""
    q = "FlashAttention 的 CUDA 实现在什么开源协议下发布？"
    ans = ("FlashAttention 提出 IO 感知的精确注意力算法并用 CUDA 实现[E1]。\n\n未能回答的部分：\n"
           "- 文档未明确说明：FlashAttention 的 CUDA 实现在什么开源协议下发布")
    rep = assess_sufficiency(q, [q], [], _claims("FlashAttention 提出 IO 感知的精确注意力算法并用 CUDA 实现"),
                             answer=ans)
    assert rep["verdict"] == "insufficient"
    q2 = "ViT 论文的架构图展示了什么，ViT 论文的代码仓库采用什么开源许可证？"
    ans2 = ("ViT 的架构图展示把图像切成 patch 序列送入 Transformer[E1]。\n\n未能回答的部分\n"
            "- 文档未明确说明：ViT 论文的代码仓库采用什么开源许可证")
    rep2 = assess_sufficiency(q2, [q2], [], _claims("ViT 的架构图展示把图像切成 patch 序列送入 Transformer"),
                              answer=ans2)
    assert rep2["verdict"] == "partial"


def test_single_hop_answered_question_with_volunteered_detail_stays_sufficient():
    ans = "BERT-base 包含 110M 参数[E1]。\n\n未能回答的部分\n- 文档未明确说明 BERT 参数量的具体统计口径"
    rep = assess_sufficiency("BERT 的参数量是多少？", [], [], _claims("BERT-base 包含 110M 参数"), answer=ans)
    assert rep["verdict"] == "sufficient" and rep["missing"] == []


def test_paraphrased_whole_question_with_no_claim_on_it_is_insufficient():
    """真跑变体（确认集）：一问的问题被**改述**着列为未答（「一共使用的 TPU 加速器数量」），不到整条
    复述的四分之三；引用只是「相关但不是所问」的补充（问 TPU、说的是 GPU）→ 仍是整问无据。"""
    q = "训练 Transformer 一共用了多少块 TPU 加速器？"
    ans = ("未能回答的部分：\n文档未明确说明：训练 Transformer 一共使用的 TPU 加速器数量。\n\n"
           "补充说明：现有证据仅提及训练所用的 GPU 配置：训练在搭载 8 块 NVIDIA P100 GPU 的机器上完成[E1][E6][E8]")
    rep = assess_sufficiency(q, [q], [], _claims("训练在搭载 8 块 NVIDIA P100 GPU 的机器上完成"), answer=ans)
    assert rep["verdict"] == "insufficient" and rep["missing"] == ["训练 Transformer 一共使用的 TPU 加速器数量"]
    # 条目只带到问题里的一部分专名（一问里问了 NSP 和 MLM，只缺 MLM）→ 不算整问无据
    q2 = "BERT 的 NSP 和 MLM 分别是什么？"
    ans2 = "NSP 判断两个句子是否相邻[E1]。\n\n未能回答的部分：文档未明确说明 MLM 的任务定义"
    rep2 = assess_sufficiency(q2, [q2], [], _claims("NSP 判断两个句子是否相邻"), answer=ans2)
    assert rep2["verdict"] == "partial"
    # 逗号连写的两问只数标点会被当成一问：疑问词数出来是两个，不走整问无据
    assert _single_ask("ViT 论文的架构图展示了什么，ViT 论文的代码仓库采用什么开源许可证？") is False
    assert _single_ask(q) is True


def test_inline_not_reported_sentence_outside_the_section_counts_as_declared():
    """真跑变体（确认集）：没答的部分写在自定义小标题下（「### 训练硬件 ⏎ 文档未明确说明：训练用了多少块 TPU。」），
    不在「未能回答的部分」里——旧解析整条漏掉，partial 判成 sufficient。带冒号的陈述句才算；
    「文档未说明 X 的细节，但…」这类让步句不算；小节里已有的条目不重复。"""
    ans = ("### 编码器与解码器层数\n编码器由 6 个相同的层堆叠组成[E1]。\n\n"
           "### 训练硬件\n文档未明确说明：训练用了多少块 TPU。")
    assert parse_unanswered(ans) == ["训练用了多少块 TPU"]
    assert parse_unanswered("文档未说明该值的统计口径，以下按表格原值给出[E1]。") == []
    rep = assess_sufficiency("编码器和解码器各有几层？训练用了多少块 TPU？",
                             ["编码器和解码器各有几层", "训练用了多少块 TPU"],
                             [_hit("编码器和解码器各有几层"), _hit("训练用了多少块 TPU")],
                             _claims("编码器由 6 个相同的层堆叠组成"), answer=ans)
    assert rep["verdict"] == "partial" and rep["missing"] == ["训练用了多少块 TPU"]
    assert parse_unanswered(_ANSWER) == ["训练用了多少块 TPU", "base model 的具体学习率细节"]   # 小节解析不变


def test_volunteered_yes_no_question_is_not_the_asked_thing():
    """真跑变体（确认集）：问的是 dropout 比例是多少，模型补了一条自己另起的是非问
    （「比例是否与子层输出的存在差异」）——不是问过的那件事，不算缺失。"""
    q = "模型使用了哪种正则化来避免过拟合？残差嵌入之和的 dropout 比例是多少？"
    assert _asks_about("残差嵌入之和的dropout比例是否与子层输出的dropout比例存在差异", q) is False
    # 问题本身是是非问时，条目的「是否」不算另起
    assert _asks_about("训练时是否可以去掉 warm-up", "训练时真的能去掉 warm-up 吗？") is True
