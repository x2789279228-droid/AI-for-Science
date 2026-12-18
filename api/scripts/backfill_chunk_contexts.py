"""LLM 上下文句补齐（分级索引 S4）：给长文档「同步段 + 目录层 + 后段」全部索引块
补 chunk_contexts（llm 档检索文本的上下文句）。

独立进程运行（用量大）：DAILY_LLM_LIMIT 默认 2000 会不够——运行时显式注入
  DAILY_LLM_LIMIT=6000 python scripts/backfill_chunk_contexts.py --paper p_xxx
幂等断点续跑：ensure_chunk_contexts 按 block_key 缓存、已有条目跳过、可中断重跑。
块集合与索引完全同口径：build_index_chunks(cap=sync)（同步段+目录层）+ 后段
页窗 chunk_docir([sync, hi))——不按全书粗算，避免 cap 边界块 key 漂移漏生成。

用法：cd api && DAILY_LLM_LIMIT=6000 uv run python scripts/backfill_chunk_contexts.py [--paper p_xxx] [--all-long]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from app import db
from app.config import DOCIR_DIR, settings
from app.rag.chunking import build_index_chunks, chunk_docir
from scripts.reindex_chunks import ensure_chunk_contexts


def _tail_chunks(docir: dict, lo: int, hi: int, descs: dict, reads: dict) -> list[dict]:
    window = {**docir,
              "blocks": [b for b in docir.get("blocks", []) if lo <= b.get("page", 0) < (hi or 10 ** 9)],
              "tables": [t for t in docir.get("tables", []) if lo <= t.get("page", 0) < (hi or 10 ** 9)],
              "figures": [f for f in docir.get("figures", []) if lo <= f.get("page", 0) < (hi or 10 ** 9)]}
    return chunk_docir(window, figure_descs=descs, formula_reads=reads)


def main() -> int:
    argv = sys.argv
    only = argv[argv.index("--paper") + 1] if "--paper" in argv else ""
    db.init_db()
    rows = db.query("SELECT id, title FROM papers WHERE status='active' ORDER BY created_at")
    targets = [(only, "")] if only else [(r["id"], r["title"]) for r in rows]
    sync_cap = max(int(settings.long_doc_sync_pages or 0), 1)
    target = int(settings.long_doc_index_pages or 0)
    grand_missing = 0
    for pid, title in targets:
        path = DOCIR_DIR / f"{pid}.json"
        if not path.is_file():
            continue
        docir = json.loads(path.read_text(encoding="utf-8"))
        if not (docir.get("meta") or {}).get("long_doc"):
            continue
        prow = db.query("SELECT title FROM papers WHERE id=?", (pid,))
        title = (prow[0]["title"] if prow else "") or title
        descs = {x["figure_id"]: x["descr"] for x in db.query(
            "SELECT figure_id, descr FROM figure_descs WHERE paper_id=?", (pid,))}
        reads = {x["block_id"]: x["reading"] for x in db.query(
            "SELECT block_id, reading FROM formula_reads WHERE paper_id=?", (pid,))}
        n_total = int(docir.get("meta", {}).get("page_count", 0) or 0)
        hi = min(target, n_total) if target > 0 else n_total
        chunks = build_index_chunks(docir, cap=sync_cap, figure_descs=descs, formula_reads=reads)
        chunks += _tail_chunks(docir, sync_cap, hi, descs, reads)
        existing = db.query("SELECT COUNT(DISTINCT block_key) c FROM chunk_contexts WHERE paper_id=?",
                            (pid,))
        print(f"{pid} · {title[:30]} · 索引块 {len(chunks)} · 已有上下文 {existing[0]['c']}")
        added, dropped = ensure_chunk_contexts(pid, title, chunks)
        grand_missing += added
        print(f"  上下文：新增 {added} · 护栏丢弃 {dropped}（断点续跑可重入）")
    print(f"== 汇总：新增上下文 {grand_missing} ==")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
