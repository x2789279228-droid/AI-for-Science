"""P3 本地对齐（rag/verify.py `_local_align_pass` / `_fix_support`）的回归与去向测试。

夹具取自 2026-12-25 真跑探针里的真实残余形态（docs/acceptance/vfix-round4-20261225/
p3_probe_v1/align_probe.jsonl）：省略号拼接、一句引文被复制到多个出处、编号写错、
断词连字符。修复四轮的两条教训也钉在这里：
- R0 真跑抓到探针未开时「就地修好」的 support 把整条回答链路炸成 graph_error（`{**None}`）；
- 重写时漏了回写 quote_coverages，trim 修好了论断却一直停在 unverified。
"""
from __future__ import annotations

import json

from app.rag import verify as V

_EV = ("The big model was trained for 300,000 steps on 8 NVIDIA P100 GPUs. "
       "Each training step took about 1.0 second.")
# 转述型引文：主体来自证据，但数字写法、措辞被改并多出尾巴（覆盖率落在 0.75~0.85）
_PARAPHRASE = ("The big model was trained for 300,000 steps on eight NVIDIA P100 GPUs. "
               "Each training step took approximately 1.0 second in total.")
_P1 = "We trained our models on one machine with 8 NVIDIA P100 GPUs."
_P2 = "The big models were trained for 300,000 steps (3.5 days)."
_STITCHED = f"{_P1} ... {_P2}"


def _map() -> dict[int, dict]:
    return {1: {"text": _EV, "page": 0, "paper_id": "p1", "kind": "text"}}


def _hit(idx: int, text: str, page: int = 0, paper: str = "p1", section: str = "Intro") -> dict:
    return {"text": text, "page": page, "paper_id": paper, "kind": "text",
            "section_path": section, "chunk_id": f"c{idx}"}


# ---------- v1 按句窗口（回归） ----------

def test_fixture_is_a_trim_case() -> None:
    """夹具自检：引文初始确实不过线，且按句窗口能修回证据原文（否则下面的测试测不到东西）。"""
    assert V.quote_coverage(_PARAPHRASE, _EV) < V.QUOTE_COVERAGE_MIN
    assert V.quote_coverage(_PARAPHRASE, _EV) >= 0.75
    assert V.trim_quote_to_evidence(_PARAPHRASE, _EV) == _EV


def test_trim_fix_without_probe_does_not_crash(monkeypatch) -> None:
    """探针未开（生产默认）：trim 修好的 support 不得因记录探针行而抛异常。"""
    monkeypatch.setattr(V, "_ALIGN_DEBUG", "")
    claims = [{"text": "big model", "status": "supported",
               "support": [{"eid": "E1", "quote": _PARAPHRASE}]}]
    stats: dict = {}
    V._local_align_pass(claims, _map(), stats)
    assert claims[0]["support"][0]["quote"] == _EV       # 矫正回原文引文（逐字）
    assert claims[0]["quote_status"] == "verified"       # 覆盖率回写，论断不再停在 unverified
    assert claims[0]["quote_coverages"] == [1.0]
    assert stats == {"align_trim": 1}


def test_trim_fix_writes_probe_row(monkeypatch, tmp_path) -> None:
    """探针开着：写出一行 fixed_by=trim 的记录，带原引文、修后引文与修后覆盖率。"""
    log = tmp_path / "align.jsonl"
    monkeypatch.setattr(V, "_ALIGN_DEBUG", str(log))
    claims = [{"text": "big model", "status": "supported",
               "support": [{"eid": "E1", "quote": _PARAPHRASE}]}]
    V._local_align_pass(claims, _map(), {})
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    row = rows[0]
    assert row["fixed_by"] == "trim"
    assert row["quote"] == _PARAPHRASE and row["new_quote"] == _EV
    assert row["initial_cov"] < V.QUOTE_COVERAGE_MIN <= row["fixed_cov"]
    assert row["eid"] == "E1" and row["kind"] == "text" and row["ev_text"] == _EV


def test_already_verified_supports_write_nothing(monkeypatch, tmp_path) -> None:
    """本就过线的 support 不进探针、不进去向计数（探针只记「初始没过线」的）。"""
    log = tmp_path / "align.jsonl"
    monkeypatch.setattr(V, "_ALIGN_DEBUG", str(log))
    claims = [{"text": "x", "status": "supported",
               "support": [{"eid": "E1", "quote": "trained for 300,000 steps"}]}]
    stats: dict = {}
    V._local_align_pass(claims, _map(), stats)
    assert claims[0]["quote_status"] == "verified" and stats == {}
    assert not log.exists()


def test_residual_writes_probe_row_with_best_other_evidence(monkeypatch, tmp_path) -> None:
    """残余（本地修不了）也记一行：带同篇其他证据里的最佳覆盖率，供归因「是不是指错了证据」。"""
    log = tmp_path / "align.jsonl"
    monkeypatch.setattr(V, "_ALIGN_DEBUG", str(log))
    monkeypatch.setattr(V.settings, "quote_local_align_v2", False)   # 关掉 v2：残余路径只看 v1
    eid_map = _map()
    eid_map[2] = _hit(2, "Smaller models were trained for 100,000 steps.", page=1)
    claims = [{"text": "x", "status": "supported",
               "support": [{"eid": "E1", "quote": "Smaller models were trained for 100,000 steps"}]}]
    stats: dict = {}
    V._local_align_pass(claims, eid_map, stats)
    assert claims[0]["quote_status"] == "unverified" and stats == {"align_residual": 1}
    row = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
    assert row["fixed_by"] == "residual"
    assert row["best_other_eid"] == "E2" and row["best_other_cov"] == 1.0


# ---------- v2 拼接拆分 ----------

def test_stitch_reorders_pieces_by_evidence_position() -> None:
    """模型把两句倒序拼起来（A 在 B 后面，却写成 B ... A）：按序匹配只对得上一半；
    各片段分别逐字定位后按原文顺序拼回。"""
    ev = f"Training setup. {_P1} Each step took 1.0 second for the big models. {_P2} We used Adam."
    backwards = f"{_P2} ... {_P1}"
    assert V.quote_coverage(backwards, ev) < V.QUOTE_COVERAGE_MIN
    assert V._stitch_spans(backwards, ev) == f"{_P1} … {_P2}"


def test_stitch_refuses_when_pieces_land_on_the_same_text() -> None:
    """两个片段落到同一段原文（重复句 / 句式相同的近似句）→ 整体放弃，不产「A … A」这种假引文。"""
    ev = "Intro. The quick brown fox jumps over the lazy dog. Outro."
    quote = ("The quick brown fox jumps over the lazy dog. ... "
             "The quick brown fox jumps over the lazy dog.")
    assert V.quote_coverage(quote, ev) < V.QUOTE_COVERAGE_MIN
    assert V._stitch_spans(quote, ev) is None


def test_stitch_refuses_when_a_piece_carries_a_different_number() -> None:
    """片段里的数字在证据里不一样（300,000 对 100,000）→ 不对齐掉数值。"""
    ev = f"Training setup. {_P1} The base models were trained for 100,000 steps (1.0 days)."
    assert V._stitch_spans(_STITCHED, ev) is None


# ---------- v2 主体片段 ----------

def test_core_span_bridges_line_break_hyphenation() -> None:
    """PDF 断词连字符（vary- ing）被模型抄成 varying：小间隙并簇后仍是一段逐字原文。"""
    ev = ("Figure 3: ROUGE-1 and ROUGE-2 of LED when vary- ing the input size "
          "(arXiv validation set).")
    quote = "Figure 3: ROUGE-1 and ROUGE-2 of LED when varying the input size (arXiv validation set)."
    hit = V._core_span(quote, ev)
    assert hit is not None and hit.text == ev and hit.share == 1.0


def test_core_rule_multi_support_takes_this_evidences_own_part() -> None:
    """一句引文被复制到两个出处（探针里 93% 的残余）：E3 整句逐字、E1 只有第一句——
    E1 的引文矫正成它自己那句逐字原文，整条论断 verified，不进模型重抽。"""
    eid_map = {1: _hit(1, f"{_P1} Each training step took about 0.4 seconds for the base model."),
               3: _hit(3, f"{_P1} {_P2}", page=2, section="Training")}
    claims = [{"text": "训练用了 8 块 P100、30 万步（3.5 天）", "status": "supported",
               "support": [{"eid": "E1", "quote": _STITCHED}, {"eid": "E3", "quote": _STITCHED}]}]
    stats: dict = {}
    V._local_align_pass(claims, eid_map, stats)
    assert claims[0]["quote_status"] == "verified"
    assert claims[0]["support"][0]["quote"] == _P1          # E1：主体片段
    assert claims[0]["support"][1]["quote"] == _STITCHED    # E3：本就按序覆盖过线，原样保留
    assert stats == {"align_core": 1}


def test_core_rule_single_support_needs_three_quarters() -> None:
    """单出处论断只对上一半：没有「其余部分在别的出处」这回事，不硬对 → 留给模型重抽。"""
    eid_map = {1: _hit(1, f"{_P1} Each training step took about 0.4 seconds for the base model.")}
    claims = [{"text": "训练配置", "status": "supported", "support": [{"eid": "E1", "quote": _STITCHED}]}]
    stats: dict = {}
    V._local_align_pass(claims, eid_map, stats)
    assert claims[0]["quote_status"] == "unverified"
    assert claims[0]["support"][0]["quote"] == _STITCHED and stats == {"align_residual": 1}


_FIVE = ("S1 alpha beta gamma. S2 delta epsilon zeta. S3 eta theta iota. "
         "S4 kappa lambda 1.0 mu. S5 nu xi omicron.")
_HEAD4 = "S1 alpha beta gamma. S2 delta epsilon zeta. S3 eta theta iota. S4 kappa lambda 1.0 mu."


def test_core_rule_single_support_beyond_three_sentences_keeps_numbers() -> None:
    """按句窗口最多 3 句、对不上跨 4 句的引文；主体片段能对，但单出处必须保留引文的全部数字。"""
    eid_map = {1: _hit(1, _FIVE)}
    ok = f"{_HEAD4}, plus many more details"      # 对上 ~79%：过不了线，但 ≥75%
    bad = f"{_HEAD4}, plus 9.9 more details"      # 同样对得上（~80%），但引文里的 9.9 不在证据里
    for q in (ok, bad):
        assert V.quote_coverage(q, _FIVE) < V.QUOTE_COVERAGE_MIN   # 前置：确实没过线
        assert V.trim_quote_to_evidence(q, _FIVE) is None          # 前置：v1 修不了
    claims = [{"text": "t", "status": "supported", "support": [{"eid": "E1", "quote": ok}]}]
    stats: dict = {}
    V._local_align_pass(claims, eid_map, stats)
    assert claims[0]["support"][0]["quote"] == _HEAD4 and stats == {"align_core": 1}
    claims = [{"text": "t", "status": "supported", "support": [{"eid": "E1", "quote": bad}]}]
    stats = {}
    V._local_align_pass(claims, eid_map, stats)
    assert claims[0]["support"][0]["quote"] == bad and stats == {"align_residual": 1}   # 9.9 不丢


def test_core_rule_does_not_chain_through_unrelated_text() -> None:
    """公共块之间靠 1~2 个字符的偶然相同连不到一起：片段到引文结束为止，不把后面的原文顺带进来。"""
    quote = f"{_HEAD4}, plus more details about something else entirely"
    hit = V._core_span(quote, _FIVE)
    assert hit is not None and hit.text == _HEAD4


def test_core_rule_does_not_bridge_a_number_mismatch() -> None:
    """簇对应的那段引文里数字不同（300,000 对 100,000）：小间隙不能把它「桥」过去。"""
    ev = f"{_P1} The big models were trained for 100,000 steps (3.5 days). Something else follows."
    hit = V._core_span(_STITCHED, ev)
    assert hit is not None and hit.share >= 0.34
    assert not V._span_numbers_kept(hit)
    eid_map = {1: _hit(1, ev), 3: _hit(3, f"{_P1} {_P2}", page=2)}
    claims = [{"text": "t", "status": "supported",
               "support": [{"eid": "E1", "quote": _STITCHED}, {"eid": "E3", "quote": _STITCHED}]}]
    V._local_align_pass(claims, eid_map, {})
    assert claims[0]["support"][0]["quote"] == _STITCHED      # E1 没被改成 100,000 那句


# ---------- v2 跨证据重指向 ----------

def test_repoint_moves_support_to_the_evidence_that_really_has_the_quote() -> None:
    """编号写错：引文逐字来自同篇另一条证据 → 出处信息整体换过去；别篇论文里同样的句子不算。"""
    eid_map = {1: _hit(1, "Unrelated chunk about attention layers."),
               5: _hit(5, f"{_P1} {_P2}", page=3, section="Setup"),
               9: _hit(9, f"{_P1} {_P2}", page=7, paper="p2", section="Training")}
    claims = [{"text": "训练配置", "status": "supported",
               "support": [{"eid": "E1", "quote": _P1, "page": 1, "section_path": "Intro",
                            "chunk_id": "c1"}]}]
    stats: dict = {}
    V._local_align_pass(claims, eid_map, stats)
    s = claims[0]["support"][0]
    assert (s["eid"], s["page"], s["section_path"], s["chunk_id"]) == ("E5", 4, "Setup", "c5")
    assert claims[0]["quote_status"] == "verified" and stats == {"align_repoint": 1}


def test_repoint_skips_evidences_the_claim_already_cites() -> None:
    """同一句引文已在另一个出处里逐字命中（复制型，不是编号写错）→ 不重指向成重复出处。"""
    eid_map = {1: _hit(1, "Training took 3.5 days on 8 P100 GPUs. Even our base model is strong."),
               5: _hit(5, f"{_P1} {_P2}", page=3)}
    claims = [{"text": "t", "status": "supported",
               "support": [{"eid": "E1", "quote": _STITCHED}, {"eid": "E5", "quote": _STITCHED}]}]
    stats: dict = {}
    V._local_align_pass(claims, eid_map, stats)
    assert [s["eid"] for s in claims[0]["support"]] == ["E1", "E5"]
    assert claims[0]["support"][0]["quote"] == _STITCHED and stats == {"align_residual": 1}


def test_repoint_requires_a_clear_unique_best() -> None:
    """两条同篇证据都几乎逐字命中（重叠块，0.97 对 1.00）→ 最佳与次佳拉不开，不改指向。"""
    eid_map = {1: _hit(1, "Unrelated chunk about attention layers."),
               5: _hit(5, _P1 + " Hmmx.", page=3), 6: _hit(6, _P1 + " Hmm.", page=4)}
    claims = [{"text": "t", "status": "supported", "support": [{"eid": "E1", "quote": _P1 + " Hmm."}]}]
    stats: dict = {}
    V._local_align_pass(claims, eid_map, stats)
    assert claims[0]["support"][0]["eid"] == "E1" and stats == {"align_residual": 1}


# ---------- 残余与重抽后的本地矫正 ----------

def test_secondary_citation_worded_differently_stays_for_reextraction() -> None:
    """探针里最常见的真残余：这条证据用**另一种措辞**说了同一个事实（Training took 3.5 days…），
    引文不是从这里摘的——字符串对齐救不了，如实留给模型按语义重抽，不伪造就地成功。"""
    eid_map = {3: _hit(3, f"{_P1} {_P2}", page=2),
               1: _hit(1, "On the WMT 2014 task the big model scores 28.4 BLEU. "
                          "Training took 3.5 days on 8 P100 GPUs. Even our base model is strong.")}
    claims = [{"text": "The big Transformer model's training took 3.5 days on 8 NVIDIA P100 GPUs.",
               "status": "supported",
               "support": [{"eid": "E3", "quote": _STITCHED}, {"eid": "E1", "quote": _STITCHED}]}]
    stats: dict = {}
    V._local_align_pass(claims, eid_map, stats)
    assert claims[0]["quote_status"] == "unverified" and stats == {"align_residual": 1}
    assert claims[0]["support"][1]["quote"] == _STITCHED


def test_post_reextract_local_pass_uses_v2_but_never_repoints(monkeypatch) -> None:
    """重抽之后的兜底矫正也走 v2（拼接/主体片段），但不做跨证据重指向——重抽本就是冲着这个 E#。
    这里关掉 LLM：首轮按 v1 留下残余，_reextract_pass 不真正触发重抽，只剩兜底矫正可观察。"""
    monkeypatch.setattr(V.llm, "available", lambda force=False: False)
    monkeypatch.setattr(V.settings, "quote_local_align_v2", False)   # 首轮只按句窗口
    eid_map = {1: _hit(1, f"{_P1} Each training step took about 0.4 seconds for the base model."),
               5: _hit(5, f"{_P1} {_P2}", page=3)}

    def _run(claim: dict) -> dict:
        V._local_align_pass([claim], eid_map, {})          # v1：留下残余
        assert claim["quote_status"] == "unverified"
        assert V._reextract_pass([claim], eid_map) is False   # 无 LLM → 没真正触发重抽
        return claim

    both = _run({"text": "t", "status": "supported",
                 "support": [{"eid": "E1", "quote": _STITCHED}, {"eid": "E5", "quote": _STITCHED}]})
    assert both["quote_status"] == "verified" and both["support"][0]["quote"] == _P1   # 兜底 core
    alone = _run({"text": "t", "status": "supported", "support": [{"eid": "E1", "quote": _STITCHED}]})
    assert alone["quote_status"] == "unverified"           # 单出处、只对上一半：仍如实未过线
    # 编号写错（引文逐字在 E5、不在 E1）：兜底矫正也不重指向
    eid_map[1] = _hit(1, "Unrelated chunk about attention layers.")
    slip = _run({"text": "t", "status": "supported", "support": [{"eid": "E1", "quote": _P1}]})
    assert slip["support"][0]["eid"] == "E1" and slip["quote_status"] == "unverified"
