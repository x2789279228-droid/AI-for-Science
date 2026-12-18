"""1a.3 连边夹具生成器（一次性，产物冻结进 api/tests/fixtures_citation_refs.json）。

从 data-real 抽出：20 篇论文标题行 + 全部（任一档）命中边对应的参考文献行 +
100 条随机未命中行（种子固定）。expected_legacy_edges 由**旧内联规则的独立拷贝**
计算（与 citation_match.legacy 互为对照）。
"""
from __future__ import annotations

import json
import random
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "api" / "tests" / "fixtures_citation_refs.json"
sys.path.insert(0, str(ROOT / "api"))
sys.path.insert(0, str(ROOT / "api" / "app"))

_ARXIV_LEGACY = re.compile(r"arXiv:(\d{4}\.\d{4,5})", re.IGNORECASE)


def legacy_target(ref: dict, by_arxiv: dict, by_title: dict) -> str | None:
    """旧内联规则的独立拷贝（tools._citation_graph 改造前）。"""
    if ref.get("arxiv_id") and ref["arxiv_id"] in by_arxiv:
        return by_arxiv[ref["arxiv_id"]]
    if ref.get("title"):
        m = _ARXIV_LEGACY.search(ref["title"])
        if m and m.group(1) in by_arxiv:
            return by_arxiv[m.group(1)]
        if ref["title"].strip().lower() in by_title:
            return by_title[ref["title"].strip().lower()]
    return None


def main() -> int:
    db = sqlite3.connect(f"file:{ROOT / 'data-real' / 'scholar.db'}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    papers = [dict(r) for r in db.execute(
        "SELECT id, title, arxiv_id FROM papers WHERE status='active' "
        "AND docir_path IS NOT NULL AND docir_path != '' ORDER BY id")]
    by_arxiv = {p["arxiv_id"]: p["id"] for p in papers if p.get("arxiv_id")}
    by_title = {p["title"].strip().lower(): p["id"] for p in papers if p.get("title")}
    refs = [dict(r) for r in db.execute(
        'SELECT paper_id, idx, title, arxiv_id, raw FROM "references" ORDER BY paper_id, idx')]
    db.close()

    sys.path.insert(0, str(ROOT / "api" / "app" / "rag"))
    from app.rag import citation_match as cm

    index = cm.build_lib_index(papers)
    hit_rows, miss_rows = [], []
    expected_legacy = set()
    edges_strict: dict[tuple, dict] = {}
    edges_fuzzy: dict[tuple, dict] = {}
    title_of = {p["id"]: p.get("title") or "" for p in papers}
    for ref in refs:
        tgt_legacy = legacy_target(ref, by_arxiv, by_title)
        t_s, m_s = cm.match_ref(ref, index, "strict")
        t_f, m_f = cm.match_ref(ref, index, "fuzzy")
        if tgt_legacy or t_s or t_f:
            hit_rows.append(ref)
            if tgt_legacy and tgt_legacy != ref["paper_id"]:
                expected_legacy.add(tuple(sorted((ref["paper_id"], tgt_legacy))))
            for tgt, mm, bag in ((t_s, m_s, edges_strict), (t_f, m_f, edges_fuzzy)):
                if tgt and tgt != ref["paper_id"]:
                    key = tuple(sorted((ref["paper_id"], tgt)))
                    bag.setdefault(key, {"source_title": title_of.get(ref["paper_id"], ""),
                                         "target_title": title_of.get(tgt, ""),
                                         "match": mm, "ref_title": (ref.get("title") or "")[:120]})
        else:
            miss_rows.append(ref)
    rng = random.Random(42)
    miss_sample = rng.sample(miss_rows, min(100, len(miss_rows)))
    out = {
        "note": "1a.3 连边夹具（生成器 _scratch/make_citation_fixture.py，冻结勿手改）；"
                "expected_legacy_edges 为旧内联规则独立拷贝的输出",
        "papers": papers,
        "refs_hit": hit_rows,
        "refs_miss_sample": miss_sample,
        "expected_legacy_edges": sorted(expected_legacy),
        "expected_strict_edges": {f"{a}|{b}": v for (a, b), v in sorted(edges_strict.items())},
        "expected_fuzzy_edges": {f"{a}|{b}": v for (a, b), v in sorted(edges_fuzzy.items())},
    }
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"papers={len(papers)} hit_rows={len(hit_rows)} miss_sample={len(miss_sample)} "
          f"legacy_edges={len(expected_legacy)} -> {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
