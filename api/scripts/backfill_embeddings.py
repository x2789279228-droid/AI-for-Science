"""dense 向量回填（Round6-P1）：修复「入库时 embedding 失败 → 整篇 vec IS NULL →
dense 通道静默缺席」的历史损伤。

实测（2026-11-15）：21 篇在册论文中 11 篇 vec 全缺（~2000 chunk）；BM25 对纯中文
查询零召回（latin token 驱动），dense 是中文维度的唯一检索通道——缺向量的论文在
中文提问下必然检索劣化（compare 金标 Q1 首页版权块冒充命中的根因）。

幂等：只补 WHERE vec IS NULL 的行；批 16 走 indexing._embed_texts（含 429 退避）。
用法：cd api && uv run python scripts/backfill_embeddings.py [--dry]
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import db
from app.rag.indexing import _embed_texts, _pack


def _fill_column(dry: bool, col: str, src_col: str) -> tuple[int, int]:
    """只补 `col IS NULL` 的行（幂等、不清空既有向量）——批 16 走 _embed_texts。"""
    rows = db.query(
        f"SELECT id,text,{src_col} AS src FROM chunks WHERE {col} IS NULL "
        f"AND COALESCE({src_col},'') != '' ORDER BY paper_id,seq")
    if not rows:
        return 0, 0
    print(f"[{col}] 待回填 chunk={len(rows)}")
    if dry:
        return 0, 0
    done = fail = 0
    B = 16
    for b0 in range(0, len(rows), B):
        batch = rows[b0:b0 + B]
        vecs = _embed_texts([r["src"] or "" for r in batch])
        if not vecs or len(vecs) != len(batch):
            fail += len(batch)
            print(f"  [{col}] batch@{b0}: embed 失败（{len(batch)} 条跳过，稍后可重跑）", flush=True)
            continue
        # 逐批降级（S1-1）：失败位为 None → 跳过该行，其余照常回填（幂等重跑可补）
        ok_rows = [(r, v) for r, v in zip(batch, vecs) if v]
        with db.tx() as c:
            for r, v in ok_rows:
                c.execute(f"UPDATE chunks SET {col}=? WHERE id=?", (_pack(v), r["id"]))
        done += len(ok_rows)
        fail += len(batch) - len(ok_rows)
    return done, fail


def main() -> int:
    dry = "--dry" in sys.argv
    db.init_db()
    # 深挖工程 2.1/3.3：vec / vec_ctx（title 档）/ vec_ctx_llm（llm 档）三列都只补 NULL
    total_done = total_fail = 0
    for col, src in (("vec", "text"), ("vec_ctx", "text_index"), ("vec_ctx_llm", "text_index_llm")):
        d, f = _fill_column(dry, col, src)
        total_done += d
        total_fail += f
    done, fail = total_done, total_fail
    if not done and not fail:
        print("全库无缺向量 chunk，无需回填")
        return 0
    after = db.query("SELECT COUNT(*) c FROM chunks WHERE vec IS NULL")[0]["c"]
    total = db.query("SELECT COUNT(*) c FROM chunks")[0]["c"]
    still = {c: db.query(f"SELECT COUNT(*) c FROM chunks WHERE {c} IS NULL")[0]["c"]
             for c in ("vec", "vec_ctx", "vec_ctx_llm")}
    report = {"done": done, "failed": fail, "still_null": after, "total_chunks": total,
              "still_null_by_col": still,
              "coverage": round((total - after) / total, 3) if total else None,
              "time": time.strftime("%Y-%m-%d %H:%M:%S")}
    (Path(__file__).parent / "backfill_embeddings.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"回填完成 done={done} failed={fail} 剩余缺向量={after}/{total} "
          f"覆盖率={report['coverage']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
