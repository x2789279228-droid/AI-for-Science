"""实体图纯函数层（GraphRAG 层 2 / 层 3 的确定性部分，零 LLM）：
- 词表匹配：最长匹配不重叠、缩写大小写敏感（BERT ≠ Bert 人名）、中文别名子串、查询实体链接去重
- 规则候选的噪声闸：引用键 / 作者名上下文 / 修饰语 / 出处词 / 公式记号不收，有类型线索词支持的才收
- 接地过滤：参考文献段与样板段不参与
- 文献关系：参考文献分组（arXiv 基 id 优先）→ 共引对；实体共享的 idf 加权余弦；Louvain 的门槛与划分
- 二档抽取的契约：结构化校验后的载荷或 None；候选词进 user 消息
"""
from __future__ import annotations

import itertools

from app.rag import kg


def _names(lx, hits) -> list[str]:
    return [lx.ents[e].name for e, _a, _b, _s in hits]


def test_lexicon_find_longest_match_case_sensitive_and_cjk_alias():
    lx = kg.extract.seed_lexicon()
    text = ("BERT is not Bert. The multi-head attention of BERT uses 掩码语言模型; "
            "multi-head self-attention helps every Transformer.")
    hits = lx.find(text)
    names = _names(lx, hits)
    assert names.count("BERT") == 2, "缩写 BERT 命中两次；人名 Bert 不得命中"
    assert "multi-head attention" in names and "multi-head self-attention" not in names, "最长别名优先"
    assert "masked language modeling" in names, "中文别名在 CJK 段内子串匹配"
    assert "Transformer" in names
    surfaces = [text[a:b] for _e, a, b, _s in hits]
    assert all(s in ("BERT", "multi-head attention", "掩码语言模型", "multi-head self-attention",
                     "Transformer") for s in surfaces), surfaces
    spans = sorted((a, b) for _e, a, b, _s in hits)
    assert all(spans[i][1] <= spans[i + 1][0] for i in range(len(spans) - 1)), "匹配不得重叠"
    # 实体 id 稳定：同一名字重算得到同一 id（重建幂等）
    assert hits[0][0] == kg.lexicon.entity_id(lx.ents[hits[0][0]].name)


def test_lexicon_link_dedups_query_entities_and_ignores_lowercase_acronym():
    lx = kg.extract.seed_lexicon()
    linked = lx.link("How does BERT compare with bert and RoBERTa on BERT-style tasks?")
    surfaces = [s for _e, s in linked]
    assert surfaces.count("BERT") == 1, "同一实体在查询里多次出现只链接一次"
    assert "bert" not in surfaces, "小写 bert 不是缩写 BERT"
    assert "RoBERTa" in surfaces
    assert len({e for e, _s in linked}) == len(linked)


def _rep(sentence: str, n: int) -> str:
    return " ".join([sentence] * n)


def test_rule_candidates_keep_cued_terms_and_drop_noise():
    lx = kg.extract.seed_lexicon()
    body = ("We use the WQX-Bench dataset in all experiments. The WQX-Bench dataset contains 10k "
            "pairs. Rows of the WQX-Bench dataset are shuffled before training.")
    noise = ""
    for sentence, n in (
        ("As shown by RCM19 and SDSE19 the model outperforms baselines.", 4),
        ("The pre-trained state-of-the-art model is fine-tuned on task-specific data.", 6),
        ("We used ICLR and NeurIPS templates for our model.", 4),
        ("The L1 and QK matrices of the model are fixed.", 4),
        ("Following Devlin et al., 2019 our model is trained for 3 epochs.", 4),
    ):
        noise += _rep(sentence, n) + " "
    cands = kg.extract.rule_candidates([body, noise], lx)
    assert "WQX-Bench" in cands and cands["WQX-Bench"].type == "dataset"
    assert cands["WQX-Bench"].n == 3 and cands["WQX-Bench"].cue_support == 1.0
    for bad in ("RCM19", "SDSE19", "Devlin", "pre-trained", "state-of-the-art", "fine-tuned",
                "task-specific", "ICLR", "NeurIPS", "L1", "QK"):
        assert bad not in cands, f"噪声候选不得入表：{bad}"
    # 已在词表里的名字不重复发现（规则候选只补 seed 之外的）
    assert not {"BERT", "GLUE", "Transformer"} & set(cands)


def test_rule_candidates_treat_bracketed_citation_keys_as_citations():
    """[RWC+19] 切出来的 RWC 是引用键碎片（隔离快照实证：RWC 曾靠引用次数成了社区标签头一名）；
    不带方括号的 LHCG19a 形态同理；引用标记旁边的真实体照常收录。"""
    lx = kg.extract.seed_lexicon()
    text = _rep("[RWC+19] achieves only 4% on the Natural Questions dataset with our model.", 4)
    text += " " + _rep("The QVXN model [WSD18] is a strong baseline on the WMT dataset.", 4)
    text += " " + _rep("Baseline LHCG19a outperforms our model on the dataset.", 4)
    cands = kg.extract.rule_candidates([text], lx)
    assert not {"RWC", "WSD", "WSD18", "LHCG19a"} & set(cands)
    assert "QVXN" in cands and cands["QVXN"].n == 4, "引用标记旁边的实体照常收录"


def test_rule_candidates_drop_camel_names_found_in_reference_authors():
    """审计抽样实证：LeGresley 这类参考文献作者名靠引用次数进了词表。"""
    lx = kg.extract.seed_lexicon()
    text = _rep("The LeGresley method improves our model on the dataset.", 4)
    assert "LeGresley" in kg.extract.rule_candidates([text], lx), "不传作者名表时按线索词照收"
    assert "LeGresley" not in kg.extract.rule_candidates([text], lx, {"legresley"})
    authors = kg.extract.author_tokens([{"authors": "Patrick LeGresley, Jared Casper, and Bryan Catanzaro"}])
    assert {"legresley", "jared", "catanzaro"} <= authors and "and" not in authors
    assert "LeGresley" not in kg.extract.rule_candidates([text], lx, authors)
    assert "QVXN" in kg.extract.rule_candidates(
        [_rep("The QVXN model is a strong baseline on the WMT dataset.", 4)], lx, {"qvxn"}), \
        "作者名过滤只管驼峰形态；缩写形态的实体不受影响"


def test_multiword_names_match_case_insensitively_but_single_token_acronyms_do_not():
    """多词短语不敏感（句首 Title Case / 句中小写是同一个实体）；单 token 缩写仍敏感（BERT ≠ Bert）。"""
    lx = kg.extract.seed_lexicon()
    lx.add("Top-1 Accuracy", "metric", ["Top1 Accuracy"], source="llm")
    lx.build()
    hits = lx.find("we report top-1 accuracy and TOP-1 ACCURACY, also Top1 accuracy here")
    assert [text for _e, _a, _b, text in hits] == ["top-1 accuracy", "TOP-1 ACCURACY", "Top1 accuracy"]
    assert {lx.ents[e].name for e, _a, _b, _s in hits} == {"Top-1 Accuracy"}
    assert lx.resolve("TOP-1 ACCURACY") == lx.resolve("Top-1 Accuracy")
    surfaces = [s for _e, _a, _b, s in lx.find("bert and Bert are different from BERT")]
    assert surfaces == ["BERT"], "小写 bert 与人名 Bert 仍不命中"


def test_add_alias_merges_plural_forms_into_the_existing_entity():
    lx = kg.extract.seed_lexicon()
    gan = lx.add("GAN", "model", [])
    assert lx.add_alias(gan, "GANs") is True and lx.add_alias(gan, "GANs") is False
    lx.build()
    text = "GANs and GAN training; also GANS"
    assert [(text[a:b], s) for _e, a, b, s in lx.find(text)] == [("GANs", "GANs"), ("GAN", "GAN")], \
        "复数形态并入同一实体；全大写 GANS 是另一个写法，不冒充"
    assert "GANs" in lx.ents[gan].aliases and len(lx) == len(kg.extract.seed_lexicon()) + 1


def test_merge_into_known_absorbs_variants_without_new_nodes():
    """审计抽样实证：RoBERTaBASE / ALBERT-xxlarge / auto-regressive 是已有实体的变体写法。"""
    lx = kg.extract.seed_lexicon()
    n0 = len(lx)
    roberta = lx.resolve("RoBERTa")
    assert lx.merge_into_known("RoBERTaBASE") and "RoBERTaBASE" in lx.ents[roberta].aliases
    assert lx.merge_into_known("Transformers") and lx.resolve("Transformers") == lx.resolve("Transformer")
    assert lx.merge_into_known("ALBERT-xxlarge") and lx.resolve("ALBERT-xxlarge") == lx.resolve("ALBERT")
    assert not lx.merge_into_known("QVXNet") and not lx.merge_into_known("analysis")
    assert not lx.merge_into_known("auto-regressive"), "去连字符后对不上任何已有实体 → 仍是新候选"
    assert len(lx) == n0, "并入不新增节点"


def test_field_abbreviations_are_not_entities():
    lx = kg.extract.seed_lexicon()
    text = _rep("Our model achieves SOTA on the NLP benchmark using PLMs.", 4)
    cands = kg.extract.rule_candidates([text], lx)
    assert not {"SOTA", "NLP", "PLMs", "PLM"} & set(cands)


def test_reference_and_boilerplate_filters():
    assert kg.lexicon.is_reference_section("References")
    assert kg.lexicon.is_reference_section("2 › Bibliography")
    assert kg.lexicon.is_reference_section("_front")
    assert not kg.lexicon.is_reference_section("3.2 Experimental Setup")
    assert kg.lexicon.is_boilerplate("This work is licensed under CC BY 4.0.")
    long_body = ("We propose a new training method for encoders. " * 40) + "Copyright © 2019 the authors."
    assert not kg.lexicon.is_boilerplate(long_body), "长正文里出现一次版权声明仍是正文"


def _ref(pid: str, title: str, norm: str = "", arxiv: str = "", year: int = 0) -> dict:
    return {"paper_id": pid, "title": title, "title_norm": norm or title.lower(),
            "arxiv_id": arxiv, "doi": "", "year": year}


def test_group_references_prefers_arxiv_base_and_feeds_cocitation():
    groups, total, unresolved = kg.litgraph.group_references([
        _ref("p1", "Attention", "attention is all you need", "1706.03762v7", 2017),
        _ref("p2", "Attention!", "attention is all you need", "1706.03762", 2017),
        _ref("p1", "Solo", "solo", "", 2019),
        _ref("p2", "", "", "", 0),
    ])
    assert (total, unresolved) == (4, 1), "无标题无 arXiv 的条目如实计入 unresolved"
    star = groups["b:1706.03762"]
    assert star["n"] == 2 and star["cited_by"] == {"p1", "p2"} and max(star["years"]) == 2017
    cocites = kg.litgraph.cocitation_edges(groups)
    assert [(a, b, w) for a, b, w, _ev in cocites] == [("p1", "p2", 1.0)]
    assert cocites[0][3]["shared"] == 1 and "attention" in cocites[0][3]["examples"][0].lower()


def test_shares_entities_rare_shared_entities_weigh_more():
    idf = {"hub": 0.2, "rare": 2.0}
    paper_ents = {"p1": {"hub", "a"}, "p2": {"hub", "b"},      # 只共享 hub
                  "p3": {"rare", "c"}, "p4": {"rare", "d"}}     # 只共享 rare
    rows = {(a, b): w for a, b, w, _ev in
            kg.litgraph.shares_entities_edges(paper_ents, idf, {"rare": "QKVX"})}
    assert set(rows) == {("p1", "p2"), ("p3", "p4")}, "没有共享实体的论文对不成边"
    assert 0 < rows[("p1", "p2")] < rows[("p3", "p4")] < 1


def test_louvain_reports_insufficient_and_splits_two_clusters_deterministically():
    comm, mod, insufficient = kg.litgraph.louvain(["a", "b"], [("a", "b", 1.0)])
    assert insufficient and mod is None and comm == {"a": 0, "b": 0}, "规模不足如实标 insufficient"
    left, right = [f"l{i}" for i in range(5)], [f"r{i}" for i in range(5)]
    edges = [(a, b, 1.0) for grp in (left, right) for a, b in itertools.combinations(grp, 2)]
    edges.append((left[0], right[0], 0.01))
    comm, mod, insufficient = kg.litgraph.louvain(left + right, edges)
    assert not insufficient and mod > 0.4, "双簇图应切出两个社区且模块度明显为正"
    assert len({comm[x] for x in left}) == 1 and len({comm[x] for x in right}) == 1
    assert comm[left[0]] != comm[right[0]]
    again, _, _ = kg.litgraph.louvain(left + right, edges)
    assert again == comm, "seed 固定 → 划分可复现"


def test_adjacency_lists_each_relation_kind():
    rows = kg.litgraph.adjacency(["p1", "p2"], [("p1", "p2")], [("p1", "p2", 3.0, {"shared": 3})],
                                 [("p1", "p2", 0.5, {"n": 2})], {"p1": 0, "p2": 0})
    assert sorted(k for _s, _t, k, _w, _e in rows) == [
        "cites", "cocites", "same_community", "shares_entities"]
    by_kind = {k: (w, ev) for _s, _t, k, w, ev in rows}
    assert by_kind["cocites"][0] == 3.0 and '"shared": 3' in by_kind["cocites"][1]
    assert by_kind["shares_entities"][0] == 0.5 and by_kind["cites"][0] == 1.0


def test_llm_extract_returns_validated_payload_or_none(monkeypatch):
    seen: dict = {}

    def fake(messages, schema, **kw):
        seen["messages"] = messages
        seen["kw"] = kw
        return schema.model_validate({"entities": [
            {"name": "BERT", "type": "model", "aliases": "Bidirectional Encoder",
             "description": "pre-trained encoder"}], "relations": []}).model_dump()

    monkeypatch.setattr(kg.llm_extract.llm, "chat_json_validated", fake)
    card = kg.llm_extract.make_card("Title", "Abstract", ["1 Intro", "1 Intro", "2 Method"],
                                    ["excerpt one", ""])
    assert card["sections"] == ["1 Intro", "2 Method"] and card["excerpts"] == ["excerpt one"]
    out = kg.llm_extract.extract(card, ["BERT", "GLUE"])
    assert out and out["entities"][0]["name"] == "BERT"
    assert out["entities"][0]["aliases"] == ["Bidirectional Encoder"], "字符串别名归一成列表"
    user = seen["messages"][1]["content"]
    assert "<candidates>" in user and "BERT, GLUE" in user
    assert seen["kw"]["module"] == "kg_extract" and seen["kw"]["prompt_version"]
    # 卡片签名只认内容：同一卡片同一签名
    assert kg.llm_extract.card_sig(card) == kg.llm_extract.card_sig(dict(card))
    monkeypatch.setattr(kg.llm_extract.llm, "chat_json_validated", lambda *a, **k: None)
    assert kg.llm_extract.extract(card) is None
