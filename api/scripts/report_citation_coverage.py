#!/usr/bin/env python
"""参考文献层覆盖率报告（深挖工程 1a.0，只读）。

输出（写 <out-dir>/before.json 或 after.json）：
- 各匹配方式的库内引用边数（legacy / strict / fuzzy，无向去重、剔自环）；
- references 的年份 / arXiv id / DOI 覆盖率；
- 断词残留数（`im- age` 类，标题/作者/载体）；
- 疑似「标题是作者串」条数；
- 被 ≥2 篇引用的背景星数（1a.3 口径：去空格键 + arXiv 基 id 合并）；
- 有后续论文的论文数（被库内更晚论文引用——「缝隙有后续」的确定性近似口径）。

`--contexts`：数字式引用语境复测（1b.0 重启条件用）——有语境的有向边数与句数。
（口径说明：只统计正文 `[n]` 数字式语境；作者–年份式不计，较 2026-11-30 探测的
25 边/28 句口径略窄，作为趋势指标可比。）

只读约束：SQLite 以 mode=ro&immutable=1 打开；重复运行结果一致（确定性排序）。

用法：cd api && uv run python scripts/report_citation_coverage.py \
        --db ../data-real/scholar.db --docir-dir ../data-real/docir \
        --out-dir ../docs/acceptance/citation-20261130 [--contexts]
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.rag.citation_match import (
    arxiv_base,
    build_lib_index,
    looks_like_authors,
    match_ref,
    norm_title,
)

_HYPHEN_BREAK = re.compile(r"(?<=[A-Za-z])-\s+(?=[a-z])")
_CITE_MARK = re.compile(r"\[(\d{1,3})\]")
_SENT_SPLIT = re.compile(r"[.。！？!?\n]")


def open_ro(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro&immutable=1", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def edge_counts(papers: list[dict], refs: list[dict]) -> dict:
    """三档匹配的无向去重边数 + 各档新增边（fuzzy 相对 legacy）。"""
    out = {}
    per_mode: dict[str, set] = {}
    for mode in ("legacy", "strict", "fuzzy"):
        index = build_lib_index(papers)
        edges: set = set()
        directed = set()
        for ref in refs:
            tgt, _ = match_ref(ref, index, mode)
            if tgt and tgt != ref["paper_id"]:
                edges.add(tuple(sorted((ref["paper_id"], tgt))))
                directed.add((ref["paper_id"], tgt))
        per_mode[mode] = edges
        out[mode] = {"undirected_edges": len(edges), "directed_pairs": len(directed)}
    out["fuzzy_minus_legacy"] = len(per_mode["fuzzy"] - per_mode["legacy"])
    out["strict_minus_legacy"] = len(per_mode["strict"] - per_mode["legacy"])
    return out


def coverage(refs: list[dict]) -> dict:
    n = len(refs) or 1
    hy = sum(1 for r in refs if any(
        _HYPHEN_BREAK.search(r.get(k) or "") for k in ("title", "authors", "venue")))
    hy_title = sum(1 for r in refs if _HYPHEN_BREAK.search(r.get("title") or ""))
    authors_title = sum(1 for r in refs if looks_like_authors(r.get("title") or ""))
    return {
        "refs_total": len(refs),
        "year_covered": round(sum(1 for r in refs if r.get("year")) / n, 4),
        "arxiv_covered": round(sum(1 for r in refs if (r.get("arxiv_id") or "").strip()) / n, 4),
        "doi_covered": round(sum(1 for r in refs if (r.get("doi") or "").strip()) / n, 4),
        "hyphen_residue_rows": hy,
        "hyphen_residue_title_rows": hy_title,
        "title_looks_like_authors": authors_title,
    }


def background_stars(papers: list[dict], refs: list[dict]) -> dict:
    """被 ≥2 篇库内论文引用的外部条目数（1a.3 口径：arXiv 基 id 优先合并，
    否则去空格归一键合并）。"""
    lib = build_lib_index(papers)
    citing: dict[str, set] = {}
    for ref in refs:
        tgt, _ = match_ref(ref, lib, "fuzzy")
        if tgt:                     # 库内引用不成背景星
            continue
        bases = [arxiv_base(m) for m in re.findall(
            r"(?:arxiv[:\s/]*)?(\d{4}\.\d{4,5})", (ref.get("raw") or "") + " "
            + (ref.get("title") or ""), re.IGNORECASE)]
        key = ("base:" + bases[0]) if bases else ("title:" + norm_title(ref.get("title") or ""))
        if key == "title:":
            continue
        citing.setdefault(key, set()).add(ref["paper_id"])
    stars = {k: v for k, v in citing.items() if len(v) >= 2}
    return {"stars_ge2": len(stars), "external_keys": len(citing)}


def newer_followups(papers: list[dict], refs: list[dict]) -> dict:
    """有后续论文的论文数：被库内**更晚入库**论文引用（确定性近似；年份口径
    以入库时间为准，未知年份按未知处理）。"""
    created = {p["id"]: i for i, p in enumerate(papers)}
    lib = build_lib_index(papers)
    has_newer = set()
    for ref in refs:
        tgt, _ = match_ref(ref, lib, "fuzzy")
        if tgt and tgt != ref["paper_id"] and created.get(ref["paper_id"], 0) > created.get(tgt, 0):
            has_newer.add(tgt)
    return {"papers_with_newer_followup": len(has_newer),
            "note": "近似口径：被更晚入库的库内论文引用；非发表年份口径"}


def contexts(db_path: Path, docir_dir: Path, papers: list[dict], refs: list[dict]) -> dict:
    """数字式引用语境复测（1b.0）：有语境的有向边数 / 语境句数。"""
    lib = build_lib_index(papers)
    body: dict[str, str] = {}
    for p in papers:
        f = docir_dir / f"{p['id']}.json"
        if not f.exists():
            continue
        d = json.loads(f.read_text(encoding="utf-8"))
        parts = []
        for b in d.get("blocks", []):
            sec = re.search(r"references|bibliography|参考文献", b.get("section_path") or "",
                            re.IGNORECASE)
            if not sec:
                parts.append(b.get("text") or "")
        body[p["id"]] = "\n".join(parts)
    edges_ctx = 0
    sentence_ctx = 0
    directed = set()
    for ref in refs:
        tgt, _ = match_ref(ref, lib, "fuzzy")
        if not tgt or tgt == ref["paper_id"]:
            continue
        directed.add((ref["paper_id"], tgt, ref.get("idx")))
    for src, tgt, idx in sorted(directed, key=lambda x: (x[0], x[1], x[2] or 0)):
        if idx is None:
            continue
        text = body.get(src, "")
        hits = [s for s in _SENT_SPLIT.split(text) if _CITE_MARK.search(s)
                and re.search(rf"\[{idx}\]", s)]
        if hits:
            edges_ctx += 1
            sentence_ctx += len(hits)
    return {"directed_edges_total": len(directed), "directed_edges_with_context": edges_ctx,
            "context_sentences_numeric": sentence_ctx,
            "scope": "数字式 [n] 语境（作者–年份式不计）"}


def main() -> int:
    ap = argparse.ArgumentParser(description="参考文献层覆盖率报告（只读）")
    ap.add_argument("--db", default="../data-real/scholar.db")
    ap.add_argument("--docir-dir", default="../data-real/docir")
    ap.add_argument("--out-dir", default="../docs/acceptance/citation-20261130")
    ap.add_argument("--name", default="before", help="输出文件名（before/after）")
    ap.add_argument("--contexts", action="store_true", help="附带数字式引用语境复测")
    args = ap.parse_args()

    db_path = Path(args.db)
    docir_dir = Path(args.docir_dir)
    conn = open_ro(db_path)
    papers = [dict(r) for r in conn.execute(
        "SELECT id, title, arxiv_id FROM papers WHERE status='active' "
        "AND docir_path IS NOT NULL AND docir_path != '' ORDER BY id")]
    refs = [dict(r) for r in conn.execute(
        'SELECT paper_id, idx, title, authors, venue, arxiv_id, doi, year, raw '
        'FROM "references" ORDER BY paper_id, idx')]
    conn.close()

    report = {
        "db": str(db_path),
        "papers": len(papers),
        "edges": edge_counts(papers, refs),
        "coverage": coverage(refs),
        "background_stars": background_stars(papers, refs),
        "newer_followups": newer_followups(papers, refs),
    }
    if args.contexts:
        report["contexts"] = contexts(db_path, docir_dir, papers, refs)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / f"{args.name}.json"
    dest.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"已写出 {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
