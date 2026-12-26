"""dense 向量回填（Round6-P1）：修复「入库时 embedding 失败 → 整篇 vec IS NULL →
dense 通道静默缺席」的历史损伤。

实测（2026-11-15）：21 篇在册论文中 11 篇 vec 全缺（~2000 chunk）；BM25 对纯中文
查询零召回（latin token 驱动），dense 是中文维度的唯一检索通道——缺向量的论文在
中文提问下必然检索劣化（compare 金标 Q1 首页版权块冒充命中的根因）。

幂等：只补 WHERE vec IS NULL 的行；批 16 走 indexing._embed_texts（含 429 退避）。

四通道检索（2026-12-22）新增 --reembed：换文本嵌入引擎后的按篇重嵌。账本（embed_ledger）
型号 ≠ 当前引擎的论文，以及没有账本行但既有向量维度 ≠ 当前引擎的旧论文（拆分前入库的库），
三档索引列 + paper_vec 原地重算，按论文推进、可中断续跑，完成后把账本写成当前引擎。**换引擎不自动触发重嵌**（全库重嵌受嵌入端点配额制约），由本脚本显式执行。
用法：
  cd api && uv run python scripts/backfill_embeddings.py [--dry]                  # 只补空值
  cd api && uv run python scripts/backfill_embeddings.py --reembed [--paper ID] [--dry]
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import db
from app.config import settings
from app.rag.indexing import (
    _embed_texts,
    _pack,
    engine_dim,
    engine_status,
    ledger_model,
    record_ledger,
)

_COLS = (("vec", "text"), ("vec_ctx", "text_index"), ("vec_ctx_llm", "text_index_llm"))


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


def stale_papers(only: str = "", dim: int | None = None) -> list[str]:
    """需要重嵌的论文：
    - 账本型号 ≠ 当前引擎；
    - 无账本行（拆分前入库的旧论文）但既有向量维度 ≠ 当前引擎维度 dim——换了一个不同维度的
      模型，旧向量一定不可用（dense 按维度整篇跳过），必须重嵌；
    - 无账本行且维度相同（或 dim 未知）的旧论文不自动选——可能是同维不同模型，也可能是同模型，
      由 --paper 显式指定。--paper 指定时 regardless。"""
    model = settings.embedding_model
    out: list[str] = []
    for r in db.query(
            "SELECT p.id, (SELECT LENGTH(vec) FROM chunks c WHERE c.paper_id=p.id AND c.vec IS NOT NULL "
            "LIMIT 1) AS vlen FROM papers p WHERE p.status='active' ORDER BY p.created_at"):
        if only:
            if r["id"] == only:
                out.append(r["id"])
            continue
        m = ledger_model(r["id"], "vec")
        dim_mismatch = bool(not m and dim and r["vlen"] and r["vlen"] // 4 != dim)
        if (m and m != model) or dim_mismatch:
            out.append(r["id"])
    return out


def reembed_paper(dry: bool, paper_id: str) -> tuple[int, int, int]:
    """一篇论文的三档索引列 + paper_vec 原地重算；返回 (done, fail, paper_vec 是否更新)。"""
    rows = db.query("SELECT id,text,text_index,text_index_llm FROM chunks WHERE paper_id=? "
                    "ORDER BY seq", (paper_id,))
    if not rows:
        return 0, 0, 0
    n = len(rows) * len(_COLS)
    if dry:
        return 0, n, 0
    done = fail = 0
    # 批大小随引擎配置（EMBED_BATCH_SIZE；旧默认 8/16，换大上限端点可一次多嵌）
    B = max(1, int(settings.embed_batch_size or 16))
    for col, src in _COLS:
        for b0 in range(0, len(rows), B):
            batch = rows[b0:b0 + B]
            vecs = _embed_texts([r[src] or "" for r in batch])
            if not vecs or len(vecs) != len(batch):
                fail += len(batch)
                continue
            ok = [(r["id"], v) for r, v in zip(batch, vecs) if v]
            with db.tx() as c:
                for cid, v in ok:
                    c.execute(f"UPDATE chunks SET {col}=? WHERE id=?", (_pack(v), cid))
            done += len(ok)
            fail += len(batch) - len(ok)
    pv = 0
    prow = db.query("SELECT title, abstract FROM papers WHERE id=?", (paper_id,))
    if prow:
        vec_text = f"{prow[0]['title'] or ''}\n{prow[0]['abstract'] or ''}".strip()
        if vec_text:
            vecs = _embed_texts([vec_text])
            if vecs and vecs[0]:
                with db.tx() as c:
                    c.execute("UPDATE papers SET paper_vec=? WHERE id=?", (_pack(vecs[0]), paper_id))
                pv = 1
            else:
                fail += 1
    record_ledger(paper_id)   # 账本写成当前引擎（剩余空位由默认模式补）
    return done, fail, pv


def main() -> int:
    dry = "--dry" in sys.argv
    reembed = "--reembed" in sys.argv
    only = ""
    if "--paper" in sys.argv:
        only = sys.argv[sys.argv.index("--paper") + 1] if sys.argv.index("--paper") + 1 < len(sys.argv) else ""
    db.init_db()
    if reembed:
        dim = None if only else engine_dim(probe=True)   # 旧库没有账本：靠 1 次探针定维度
        pids = stale_papers(only, dim)
        print(f"当前文本引擎 {settings.embedding_model}（{dim or '?'} 维）；待重嵌论文 {len(pids)} 篇"
              + ("（--dry 只计数）" if dry else ""))
        total_done = total_fail = total_pv = 0
        t0 = time.time()
        for i, pid in enumerate(pids, 1):
            d, f, pv = reembed_paper(dry, pid)
            total_done += d
            total_fail += f
            total_pv += pv
            print(f"  [{i}/{len(pids)}] {pid} vectors={d} fail={f} paper_vec={'ok' if pv else '-'} "
                  f"({time.time() - t0:.0f}s)", flush=True)
        st = {k: v for k, v in engine_status().items() if k != "stale_papers"}
        print(f"重嵌完成 vectors={total_done} fail={total_fail} paper_vec={total_pv} · 账本 {st}")
        (Path(__file__).parent / "backfill_embeddings.json").write_text(json.dumps(
            {"mode": "reembed", "model": settings.embedding_model, "papers": len(pids),
             "vectors": total_done, "failed": total_fail, "paper_vec": total_pv,
             "ledger": st, "elapsed_s": round(time.time() - t0, 1),
             "time": time.strftime("%Y-%m-%d %H:%M:%S")}, ensure_ascii=False, indent=2),
            encoding="utf-8")
        return 0
    # 深挖工程 2.1/3.3：vec / vec_ctx（title 档）/ vec_ctx_llm（llm 档）三列都只补 NULL
    total_done = total_fail = 0
    for col, src in _COLS:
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
