"""论断拆解的按出处分列引文（prompts/claims.yaml 2.2.0 的 quotes[E#]）与出处回填。

P3 修复四轮（2026-12-25）探针归因：一条论断只有一句 quote 却挂多个 evidence_ids，代码把这句
复制到每个出处，L2 逐出处校验时除真正来源那条外必然不过线 → 重抽触发率 49%。改成抽取那一次
调用就按出处各要一句。模型偶尔因为摘不出逐字引文把整条论断的出处留空 → 用答案里这句话
自带的 [E#] 回填（真实跑里无出处论断 32 → 45，集中在公式符号释义这类转述句）。
"""
from __future__ import annotations

import pytest

from app.llm import prompts
from app.llm.schemas import Claim, ClaimList
from app.rag.answering import generate as G


def _hits(n: int = 2) -> list[dict]:
    return [{"chunk_id": f"c{i}", "paper_id": "p1", "page": i, "section_path": f"S{i}",
             "kind": "text", "text": f"evidence number {i}"} for i in range(1, n + 1)]


def _stub(monkeypatch, payload: dict, calls: list | None = None) -> None:
    def fake(msgs, schema, **kw):
        if calls is not None:
            calls.append({"msgs": msgs, "kw": kw})
        return payload
    monkeypatch.setattr(G.llm, "chat_json_validated", fake)


# ---------- schema ----------

def test_claim_quotes_coerced_from_dict_keys_and_list_items() -> None:
    """quotes 的键宽容：{"E1": …, "2": …} 与 [{"eid": 1, "quote": …}] 都收成 {编号: 引文}；空引文丢弃。"""
    c = Claim.model_validate({"text": "t", "evidence_ids": [1, 2],
                              "quotes": {"E1": "quote one", "2": "quote two", "E3": "  "}})
    assert c.quotes == {1: "quote one", 2: "quote two"}
    c2 = Claim.model_validate({"text": "t", "quotes": [{"eid": "E5", "quote": "five"},
                                                       {"evidence_id": 6, "quote": "six"},
                                                       {"id": "x", "quote": "nope"}]})
    assert c2.quotes == {5: "five", 6: "six"}
    assert ClaimList.model_validate({"claims": [{"text": "t"}]}).claims[0].quotes == {}


def test_claim_quotes_bad_shape_is_ignored() -> None:
    """形状不对不炸：非映射整体忽略；值不是字符串按 str() 收（宽松入参，与 evidence_ids 同口径）。"""
    assert Claim.model_validate({"text": "t", "quotes": "not a map"}).quotes == {}
    assert Claim.model_validate({"text": "t", "quotes": {"E1": ["x"]}}).quotes == {1: "['x']"}


# ---------- llm_claims：按出处取引文 ----------

def test_llm_claims_uses_each_evidences_own_quote(monkeypatch) -> None:
    _stub(monkeypatch, {"claims": [{"text": "claim", "evidence_ids": [1, 2],
                                    "quotes": {"E1": "from evidence one", "E2": "from evidence two"},
                                    "quote": "from evidence one"}]})
    claims, _eid_map = G.llm_claims("answer", _hits())
    assert [s["quote"] for s in claims[0]["support"]] == ["from evidence one", "from evidence two"]
    assert "evidence_backfilled" not in claims[0]


def test_llm_claims_falls_back_to_single_quote_like_before(monkeypatch) -> None:
    """模型没按出处分列（旧习惯只给 quote）→ 沿用旧行为：同一句复制到每个出处。"""
    _stub(monkeypatch, {"claims": [{"text": "claim", "evidence_ids": [1, 2], "quote": "the only quote"}]})
    claims, _ = G.llm_claims("answer", _hits())
    assert [s["quote"] for s in claims[0]["support"]] == ["the only quote", "the only quote"]
    assert [s["eid"] for s in claims[0]["support"]] == ["E1", "E2"]
    assert [s["page"] for s in claims[0]["support"]] == [2, 3]      # 页码 1 基


def test_llm_claims_partial_quotes_fill_the_rest_from_quote(monkeypatch) -> None:
    _stub(monkeypatch, {"claims": [{"text": "claim", "evidence_ids": [1, 2, 3],
                                    "quotes": {"E2": "two"}, "quote": "fallback"}]})
    claims, _ = G.llm_claims("answer", _hits(3))
    assert [s["quote"] for s in claims[0]["support"]] == ["fallback", "two", "fallback"]


# ---------- 出处回填 ----------

def test_llm_claims_backfills_eids_from_the_answers_own_citations(monkeypatch) -> None:
    """模型把出处留空，但答案里这句话后面标着 [E2] → 出处回填为 E2（引文为空，交 L2 重抽取句）。"""
    _stub(monkeypatch, {"claims": [{"text": "T5 的预训练语料名为 C4", "evidence_ids": []}]})
    answer = "背景介绍[E1]。\nT5 的预训练语料名为 C4（Colossal Clean Crawled Corpus），以 Common Crawl 为源[E2]。后续内容[E3]。"
    claims, _ = G.llm_claims(answer, _hits(3))
    assert claims[0]["status"] == "supported"
    assert [s["eid"] for s in claims[0]["support"]] == ["E2"]
    assert claims[0]["support"][0]["quote"] == "" and claims[0]["evidence_backfilled"] is True


def test_llm_claims_keeps_claim_unsupported_without_a_citation_on_its_sentence(monkeypatch) -> None:
    _stub(monkeypatch, {"claims": [{"text": "这句没有任何引用标记", "evidence_ids": []}]})
    answer = "有据的一句[E1]。这句没有任何引用标记。\n下一句才有出处[E2]。"
    claims, _ = G.llm_claims(answer, _hits())
    assert claims[0]["status"] == "unsupported" and claims[0]["support"] == []


@pytest.mark.parametrize("claim, expected", [
    ("T5 的预训练语料名为 C4（Colossal Clean Crawled Corpus）", [2]),   # 同句、隔几个词才到引用
    ("T5 的预训练语料名为 C4（Colossal Clean Crawled Corpus）。", [2]),  # 句尾标点不入定位
    ("其中 $h_G(\\boldsymbol{x})_t$ 是生成器在位置 $t$ 的隐藏状态输出", [4]),   # $ 与空白差异
    ("$h_G(x)_t$ 是生成器在位置 $t$ 的隐藏状态输出", [4]),               # 只找得到句尾 10 字也行
    ("The big model was trained on 8 GPUs", [5]),                       # 英文句末引用
    ("No citation on this sentence", []),                               # 引用在下一句
    ("建议补充图1的坐标轴刻度", []),                                     # 建议句无引用
    ("答案里根本不存在的论断文字", []), ("x", []),                        # 定位不到 / 太短
])
def test_citations_after_only_within_the_same_sentence(claim, expected) -> None:
    answer = ("T5 的预训练语料名为 C4（Colossal Clean Crawled Corpus），以 Common Crawl 为源[E2]。后续内容[E3]。\n"
              "其中 $h_G(\\boldsymbol{x})_t$ 是生成器在位置 $t$ 的隐藏状态输出[E4]。"
              "The big model was trained on 8 GPUs[E5]. No citation on this sentence. Then this[E6].\n"
              "建议补充图1的坐标轴刻度。")
    assert G._citations_after(answer, claim) == expected


# ---------- 提示词登记 ----------

@pytest.mark.parametrize("variant", ["default", "strict"])
def test_claims_prompt_asks_for_per_evidence_quotes(variant) -> None:
    p = prompts.get_prompt("claims", "system_claims", variant=variant)
    assert p is not None and p.version == "2.2.0"
    assert '"quotes"' in p.text
    assert "对应那一条证据" in p.text or "该证据内" in p.text     # 每句必须在自己那条证据里
    assert "省略号" in p.text                                      # 不拼接
    assert "不要丢掉出处" in p.text or "不要因为引文不好摘而丢掉出处" in p.text


def test_builtin_claims_prompt_and_reextract_prompt_follow_suit() -> None:
    """内置兜底常量与 YAML 同口径（YAML 缺失时不会退回「一句 quote 复制到多出处」）；
    重抽提示词也要求每个键只摘该证据内的一段连续原文。"""
    assert '"quotes"' in G.SYSTEM_CLAIMS
    reextract = prompts.get_prompt("claims", "quote_reextract")
    assert reextract is not None and "论断原文|E编号" in reextract.text and "省略号" in reextract.text
