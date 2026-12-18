"""全量重建 chunk 索引（v2.3.0 分块改造配套）：从已存 DocIR 重跑 chunk_docir
→ 删旧 chunks（含 FTS）→ index_chunks 重嵌入。

背景：分块改进只对新上传文档生效——表格块带标题/章节/上文、枚举/SOP 块逐项拆细
（"底放冰块隔冰打奶盖"类关键句原先被并进 ~900 字大块）。已入库文档需本脚本
重建才能受益。嵌入走 .env 配置的后端（方舟套餐内），每篇 ~数百块、批 8 限速。

幂等：按 paper_id 删旧插新（index_chunks 自带 DELETE）；DocIR 缺失的论文跳过
并如实列出（其旧 chunks 保持不动）。

深挖工程 2.1/2.3：`--with-context` 一次把新旧两套索引都建好（2.4 三变体 A/B
切换只改配置、不用重建）——先为缺失块生成 LLM 上下文句（2 线程、逐条落库
chunk_contexts、可中断续跑），再以 with_context 落双套索引。
用法：cd api && uv run python scripts/reindex_chunks.py [--dry] [--paper p_xxx] [--with-context]
"""
from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import db
from app.config import DOCIR_DIR, settings
from app.rag.chunking import build_index_chunks, chunk_block_key, chunk_context_llm
from app.rag.indexing import index_chunks


def ensure_chunk_contexts(pid: str, title: str, chunks: list[dict]) -> tuple[int, int]:
    """2.3 LLM 上下文句：缺失块生成（2 线程、逐条落库、断点续跑）。返回 (新增, 丢弃)。"""
    todo = []
    for ch in chunks:
        key = chunk_block_key(ch.get("block_ids") or [], ch["text"])
        todo.append((key, ch))
    existing = {r["block_key"] for r in db.query(
        "SELECT block_key FROM chunk_contexts WHERE paper_id=?", (pid,))}
    missing = [(k, ch) for k, ch in todo if k not in existing]
    if not missing:
        return 0, 0

    def _one(item):
        key, ch = item
        hier = ch.get("section_hier") or ch.get("section_path") or ""
        ctx, dropped = chunk_context_llm(ch["text"], title, hier)
        if ctx or dropped:
            with db.tx() as c:
                c.execute(
                    "INSERT OR REPLACE INTO chunk_contexts(paper_id, block_key, prompt_version,"
                    " model, context, guard_dropped, created_at) VALUES(?,?,?,?,?,?,?)",
                    (pid, key, "llm", settings.llm_model or "", ctx, int(dropped), db.now()))
            return 1, int(dropped)
        return 0, 0   # LLM 不可用/契约失败：不落库，下次续跑补

    added = dropped = 0
    with ThreadPoolExecutor(max_workers=2) as ex:
        for a, d in ex.map(_one, missing):
            added += a
            dropped += d
    return added, dropped


def main() -> int:
    dry = "--dry" in sys.argv
    with_context = "--with-context" in sys.argv
    only = ""
    if "--paper" in sys.argv:
        only = sys.argv[sys.argv.index("--paper") + 1]
    db.init_db()
    rows = db.query("SELECT id, title FROM papers WHERE status='active' ORDER BY created_at")
    if only:
        rows = [r for r in rows if r["id"] == only]
    total_old = total_new = rebuilt = skipped = 0
    for r in rows:
        pid = r["id"]
        path = DOCIR_DIR / f"{pid}.json"
        title = r["title"] or ""   # SELECT 恒取 title 列
        if not path.is_file():
            print(f"SKIP {pid} · {title[:30]} · 无 DocIR（{path.name}），旧索引保持")
            skipped += 1
            continue
        docir = json.loads(path.read_text(encoding="utf-8"))
        # 与入库管线完全同口径（build_index_chunks，S2）：长文档正文截到同步段页数、
        # 全书目录层入索引；重建时描述/读法已在库 → 全量注入（含图块文本）
        cap = max(int(settings.long_doc_sync_pages or 0), 1) \
            if (docir.get("meta") or {}).get("long_doc") else None
        # 深挖工程 3.2/3.4：图描述与公式读法随重建注入索引文本（展示不变）
        descs = {x["figure_id"]: x["descr"] for x in db.query(
            "SELECT figure_id, descr FROM figure_descs WHERE paper_id=?", (pid,))}
        reads = {x["block_id"]: x["reading"] for x in db.query(
            "SELECT block_id, reading FROM formula_reads WHERE paper_id=?", (pid,))}
        chunks = build_index_chunks(docir, cap=cap, figure_descs=descs, formula_reads=reads)
        old_n = db.query("SELECT COUNT(*) c FROM chunks WHERE paper_id=?", (pid,))[0]["c"]
        print(f"{'DRY ' if dry else ''}{pid} · {title[:30]} · "
              f"chunks {old_n} → {len(chunks)}")
        total_old += old_n
        total_new += len(chunks)
        if dry:
            continue
        if with_context:
            added, dropped = ensure_chunk_contexts(pid, title, chunks)
            print(f"     contexts: 新增 {added} · 护栏丢弃 {dropped}"
                  f"（chunk_contexts 缓存可续跑）")
        n = index_chunks(pid, chunks, with_context=with_context)
        rebuilt += 1
        print(f"     done: {n} chunks indexed (vec backend on)")
    print(f"\n== {'DRY ' if dry else ''}汇总：{rebuilt} 篇重建 · {skipped} 篇跳过 · "
          f"chunks {total_old} → {total_new} ==")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
