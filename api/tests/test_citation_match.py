r"""深挖工程 1a.3：连边消歧单测——legacy 逐条复现旧边集 / strict 基 id+归一标题 /
fuzzy 唯一最优 / match 注解。夹具 fixtures_citation_refs.json 冻结自 data-real。"""
from __future__ import annotations

import json
from pathlib import Path

from app.rag import citation_match as cm

FIXTURE = json.loads((Path(__file__).parent / "fixtures_citation_refs.json")
                     .read_text(encoding="utf-8"))


def _edge_sets(mode: str) -> set[tuple[str, str]]:
    index = cm.build_lib_index(FIXTURE["papers"])
    edges: set[tuple[str, str]] = set()
    for ref in FIXTURE["refs_hit"] + FIXTURE["refs_miss_sample"]:
        tgt, _m = cm.match_ref(ref, index, mode)
        if tgt and tgt != ref["paper_id"]:
            edges.add(tuple(sorted((ref["paper_id"], tgt))))
    return edges


def test_legacy_reproduces_old_edge_set():
    """legacy 档在夹具上复现旧内联规则的边集（逐条相等）。"""
    assert _edge_sets("legacy") == {tuple(e) for e in FIXTURE["expected_legacy_edges"]}


def test_strict_and_fuzzy_edge_sets_frozen():
    """strict/fuzzy 边集与冻结快照逐条相等（回归钉死；新增边复核清单见验收记录）。"""
    strict = _edge_sets("strict")
    fuzzy = _edge_sets("fuzzy")
    assert strict == {tuple(k.split("|")) for k in FIXTURE["expected_strict_edges"]}
    assert fuzzy == {tuple(k.split("|")) for k in FIXTURE["expected_fuzzy_edges"]}
    assert len(FIXTURE["expected_legacy_edges"]) == 50
    assert len(FIXTURE["expected_strict_edges"]) >= 71        # 验收线 ≥71
    assert len(FIXTURE["expected_fuzzy_edges"]) >= 79


def test_match_kinds_and_scores():
    kinds = {v["match"]["kind"] for v in FIXTURE["expected_fuzzy_edges"].values()}
    assert kinds <= {"arxiv", "title_norm", "fuzzy", "title"}
    assert all(v["match"]["score"] >= 0.92 for v in FIXTURE["expected_fuzzy_edges"].values())
    # fuzzy-only 命中必须标 fuzzy（可提示「按标题相似度匹配」）
    fuzzy_only = [v for v in FIXTURE["expected_fuzzy_edges"].values()
                  if v["match"]["kind"] == "fuzzy"]
    assert fuzzy_only   # 夹具里确有相似度命中的边


# ---------- 纯函数行为 ----------

def test_arxiv_base_strips_version():
    assert cm.arxiv_base("1706.03762v5") == "1706.03762"
    assert cm.arxiv_base("1706.03762") == "1706.03762"


def test_norm_title_strips_punct_and_case():
    assert cm.norm_title("BERT: Pre-training of\nDeep Bidirectional!") == \
        cm.norm_title("bert pretraining of deep bidirectional")
    assert cm.norm_title("Im- age Recognition") == cm.norm_title("image recognition")


def test_fuzzy_unique_best_required():
    """两个近似候选打平 → 未解析（宁缺勿滥）；单候选过阈 → 采纳。"""
    papers = [{"id": "p1", "title": "Deep residual learning for image recognition",
               "arxiv_id": ""},
              {"id": "p2", "title": "Deep residual learning for image recognition v2",
               "arxiv_id": ""}]
    index = cm.build_lib_index(papers)
    ref = {"title": "Deep residual learning for image recognition!", "arxiv_id": "", "raw": ""}
    pid, m = cm.match_ref(ref, index, "fuzzy")   # 全等走 title_norm（归一后同键）
    assert pid in ("p1", "p2") and m["kind"] == "title_norm"
    ref2 = {"title": "Deep residual learnng for imge recognition", "arxiv_id": "", "raw": ""}
    pid2, m2 = cm.match_ref(ref2, index, "fuzzy")
    assert pid2 is None and m2 == {}             # 两候选近似度打平 → 不采纳


def test_strict_arxiv_base_from_raw():
    """strict：arXiv 基 id 从 raw/title/arxiv_id 三处任一找到即连边（去版本号）。"""
    papers = [{"id": "p1", "title": "Attention Is All You Need", "arxiv_id": "1706.03762v5"}]
    index = cm.build_lib_index(papers)
    ref = {"title": "Gomez, Lukasz Kaiser, and Illia Polosukhin", "arxiv_id": "",
           "raw": "Vaswani et al. Attention is all you need. CoRR, abs/1706.03762, 2017."}
    pid, m = cm.match_ref(ref, index, "strict")
    assert pid == "p1" and m["kind"] == "arxiv"


def test_legacy_does_not_use_raw_or_base():
    """legacy 不搜 raw、不比基 id（旧规则一字不改）→ 同一条目不连边。"""
    papers = [{"id": "p1", "title": "Attention Is All You Need", "arxiv_id": "1706.03762v5"}]
    index = cm.build_lib_index(papers)
    ref = {"title": "Gomez, Lukasz Kaiser, and Illia Polosukhin", "arxiv_id": "",
           "raw": "Vaswani et al. Attention is all you need. CoRR, abs/1706.03762, 2017."}
    assert cm.match_ref(ref, index, "legacy")[0] is None
