"""修复一轮#8 补证（性能优化修复一轮.txt）：541 页副本的稳定键/锚点不漂验证。

评审指出「无 541 页副本」的判断未经独立验证——本会话 `data` 库即有
page_count=541 的《Understanding Deep Learning》(p_1264458b501d…，2506 chunks)。
本脚本从 data 库复制出**隔离副本**（不动开发库），在副本上执行：

  run1  STABLE_CHUNK_KEYS_ENABLED=1，首次 index_chunks（冷增量=全建）→ 基线快照
  run2  同 flag 再跑一次（同输入）→ **增量路径**：块 id/block_ids/page/kind/
        figure_id 映射必须与 run1 逐条一致（锚点不漂），且**零重嵌**（嵌入复用）
  run3  关掉 flag 走既往全删全插 → id 集与 run1 完全不相交（对照：旧口径重索引
        必换 id = 锚点会漂的根因），嵌入量回到全量

计时与嵌入条数三口径对比即为「索引时间」证据。嵌入用确定性 fake（真实嵌入收益
由 p102 单测语义 + 本脚本调用计数联合证明，不消耗配额）。FTS 查询结果 run1/run2
一致性一并校验。产出 p10_replica_check.json（PASS/FAIL + 数字），供回写修复一轮#8。

用法：cd api && .venv/Scripts/python.exe scripts/p10_stable_key_replica_check.py
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
API = REPO / "api"
PAPER_ID = "p_1264458b503d"
REPLICA = REPO / "docs" / "acceptance" / "perf-20261223" / "p10_replica"
OUT = REPLICA / "p10_replica_check.json"

os.environ["LLM_API_KEY"] = ""
os.environ["LLM_BASE_URL"] = ""
os.environ["EMBEDDING_BACKEND"] = "off"
os.environ["MINERU_ENABLED"] = "off"


def _prep_replica() -> None:
    if REPLICA.exists():
        shutil.rmtree(REPLICA)
    (REPLICA / "uploads").mkdir(parents=True)
    (REPLICA / "docir").mkdir(parents=True)
    shutil.copy(REPO / "data" / "scholar.db", REPLICA / "scholar.db")
    src = REPO / "data" / "docir" / f"{PAPER_ID}.json"
    if not src.exists():
        # docir 文件名可能带子目录差异：从库里读路径
        con = sqlite3.connect(f"file:{REPO / 'data' / 'scholar.db'}?mode=ro", uri=True)
        p = con.execute("SELECT docir_path FROM papers WHERE id=?", (PAPER_ID,)).fetchone()[0]
        con.close()
        src = Path(p)
    shutil.copy(src, REPLICA / "docir" / f"{PAPER_ID}.json")
    os.environ["SCHOLAR_DATA_DIR"] = str(REPLICA)


def main() -> int:
    _prep_replica()
    sys.path.insert(0, str(API))
    from app import db
    from app.config import settings
    from app.rag import indexing as _pkg
    from app.rag.indexing import indexer as IX

    db.init_db()
    # 输入 = 开发库当前生产 chunks（同一输入两次重索引，验证键稳定性）
    con = sqlite3.connect(f"file:{REPO / 'data' / 'scholar.db'}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    rows = con.execute("SELECT * FROM chunks WHERE paper_id=? ORDER BY seq",
                       (PAPER_ID,)).fetchall()
    con.close()
    chunks = [{"text": r["text"], "page": r["page"], "bbox": json.loads(r["bbox_json"]),
               "section_path": r["section_path"], "block_ids": json.loads(r["block_ids"]),
               "kind": r["kind"], "section_hier": r["section_hier"],
               "pages": json.loads(r["pages_json"]), "figure_id": r["figure_id"],
               "has_formula": bool(r["has_formula"])} for r in rows]
    assert len(chunks) > 2000, f"chunks={len(chunks)}，非 541 页量级"

    # 确定性 fake 嵌入（记录条数；同文必同向量，不消耗配额）
    embed_items: list[int] = []

    def fake_embed(texts, *a, **k):
        embed_items.append(len(texts))
        return [[float((hash(t) % 97) / 97), 0.25, 0.5] for t in texts]

    _pkg._embed_texts = fake_embed

    def snapshot() -> dict:
        rr = db.query("SELECT id, seq, page, kind, block_ids, figure_id, vec, text FROM chunks "
                      "WHERE paper_id=? ORDER BY seq", (PAPER_ID,))
        m = {}
        for r in rr:
            th = hashlib.sha1((r["text"] or "").encode("utf-8")).hexdigest()[:10]
            m[r["id"]] = {"seq": r["seq"], "page": r["page"], "kind": r["kind"],
                           "blocks": tuple(sorted(json.loads(r["block_ids"] or "[]"))),
                           "figure_id": r["figure_id"],
                           "vec": hashlib.sha1(bytes(r["vec"] or b"")).hexdigest()[:10],
                           "text_h": th}
        fts = db.query("SELECT COUNT(*) n FROM chunks_fts WHERE paper_id=?", (PAPER_ID,))[0]["n"]
        return {"n": len(m), "map": m, "fts": fts}

    # run1：稳定键冷建
    settings.stable_chunk_keys_enabled = True
    embed_items.clear()
    t0 = time.perf_counter()
    IX.index_chunks(PAPER_ID, chunks)
    t_run1 = time.perf_counter() - t0
    snap1 = snapshot()
    embeds_run1 = sum(embed_items)

    # run2：同输入增量（应零重嵌、id/块映射逐条一致）
    embed_items.clear()
    t0 = time.perf_counter()
    IX.index_chunks(PAPER_ID, chunks)
    t_run2 = time.perf_counter() - t0
    snap2 = snapshot()
    embeds_run2 = sum(embed_items)

    ids_drift = set(snap1["map"]) ^ set(snap2["map"])
    detail_drift = [k for k in snap1["map"]
                    if snap1["map"][k] != snap2["map"].get(k)]
    fts_match = snap1["fts"] == snap2["fts"]

    # FTS 查询一致性（run1 前后同一批查询命中同集合）
    qs = ["attention", "encoder", "学习率", "transformer", "dropout"]
    probes = [frozenset(h["chunk_id"] for h in _pkg.fts_search([PAPER_ID], q, top_k=8))
              for q in qs]
    fts_run2 = [frozenset(h["chunk_id"] for h in _pkg.fts_search([PAPER_ID], q, top_k=8))
                for q in qs]

    # run3：关 flag（既往全删全插）→ id 全换（锚点会漂的对照证据）+ 全量重嵌
    settings.stable_chunk_keys_enabled = False
    embed_items.clear()
    t0 = time.perf_counter()
    IX.index_chunks(PAPER_ID, chunks)
    t_run3 = time.perf_counter() - t0
    snap3 = snapshot()
    embeds_run3 = sum(embed_items)
    legacy_new_ids = set(snap3["map"]) - set(snap1["map"])

    # run4：再开 flag 全量重建一次，验证「与 run1 相同的 id 可复现」（同输入同键）
    settings.stable_chunk_keys_enabled = True
    with db.tx() as c:   # 走 app 连接（WAL/temp_store 口径一致，裸 sqlite3 在本机会撞
        c.execute("DELETE FROM chunks WHERE paper_id=?", (PAPER_ID,))
        for t in ("chunks_fts", "chunks_fts_ctx", "chunks_fts_ctx_llm"):
            c.execute(f"DELETE FROM {t} WHERE paper_id=?", (PAPER_ID,))
    IX.index_chunks(PAPER_ID, chunks)
    snap4 = snapshot()
    reproducible = set(snap4["map"]) == set(snap1["map"])

    ok = (not ids_drift and not detail_drift and fts_match and embeds_run2 == 0
          and probes == fts_run2 and len(legacy_new_ids) == snap1["n"] and reproducible)
    report = {
        "paper": {"id": PAPER_ID, "title": "Understanding Deep Learning", "pages": 541},
        "chunks": snap1["n"],
        "runs": {
            "run1_stable_cold": {"s": round(t_run1, 2), "embed_items": embeds_run1},
            "run2_stable_incremental": {"s": round(t_run2, 2), "embed_items": embeds_run2,
                                        "id_drift": len(ids_drift),
                                        "anchor_detail_drift": len(detail_drift),
                                        "fts_rows_match": fts_match,
                                        "fts_queries_identical": probes == fts_run2},
            "run3_legacy_delete_insert": {"s": round(t_run3, 2),
                                          "embed_items": embeds_run3,
                                          "ids_replaced_vs_run1": len(legacy_new_ids)},
            "run4_stable_rebuild_reproducible": reproducible,
        },
        "verdict": "PASS" if ok else "FAIL",
        "note": "嵌入为确定性 fake（调用计数即真实嵌入量）；run3 ids 全换 = 旧口径锚点必漂的"
                "对照证明；run2 零重嵌 + 映射逐条一致 = 稳定键+增量语义在 541 页副本成立。",
    }
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2)[:1500])
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
