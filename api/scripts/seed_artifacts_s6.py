#!/usr/bin/env python
"""S6（修复一轮）的造数步骤：用假 LLM 造 ≥20 个真实 seal（0 次外部调用）。

计划口径：S6 需要 ≥20 个真实 artifacts 行——用 R3/R4 的隔离库生成；没跑 R4 就用假 LLM
生成 20 个 seal。本脚本走后者：把 data-real 复制成隔离库（同 eval_gold 的隔离口径，
必须在导入 app 之前设好 SCHOLAR_DATA_DIR），从 chunks 表取 N 个真实块当证据，
stub 掉 llm_claims / verify_claims（同 tests/test_verification_bus.py 的 _stub_llm），
逐个 verify_artifact → seal_artifact。证据是库里真实的 chunk，所以 manifest 里的
chunk_id / text_sha256 / page / paper_id 都能在 chunks 表上重算。

产物是隔离目录里的 scholar.db；接着跑 eval_artifact_replay.py --db <该库>。
用法：cd api && python scripts/seed_artifacts_s6.py --out <目录> [--n 20]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

API_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(API_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))


def main() -> int:
    ap = argparse.ArgumentParser(description="S6：用假 LLM 造 20 个 seal")
    ap.add_argument("--out", required=True, help="隔离目录的父目录（会建 <out>/_isolated）")
    ap.add_argument("--src", default=r"D:\传智杯\scholar-agent\data-real")
    ap.add_argument("--n", type=int, default=20)
    args = ap.parse_args()
    import eval_gold

    iso = eval_gold._setup_isolation(Path(args.out), src=Path(args.src))
    print(f"[isolate] SCHOLAR_DATA_DIR → {iso}")
    from app import db
    from app.verification import bus

    db.init_db()

    def fake_llm_claims(text, hits):
        h = hits[0]
        return ([{"text": f"论断：{str(h.get('text') or '')[:30]}",
                  "status": "supported",
                  "support": [{"eid": "E1", "page": h.get("page"), "chunk_id": h.get("chunk_id"),
                               "quote": str(h.get("text") or "")[:40]}]}],
                {1: dict(h)})

    def fake_verify(claims, eid_map, timings=None):
        if timings is not None:
            timings["l2_local"] = 1
        return claims, []

    bus.llm_claims = fake_llm_claims
    bus.verify_claims = fake_verify
    rows = db.query("SELECT id, text, page, section_path, paper_id FROM chunks "
                    "WHERE length(text) > 300 ORDER BY id LIMIT ?", (args.n,))
    ids = []
    for i, r in enumerate(rows, 1):
        hits = [{"text": r["text"], "page": r["page"], "section_path": r["section_path"],
                 "chunk_id": r["id"], "paper_id": r["paper_id"]}]
        res = bus.verify_artifact("answer", f"第 {i} 个产物：基于证据的回答。", hits,
                                  paper_ids=[r["paper_id"]], model="stub", prompt_version="s6")
        aid = bus.seal_artifact(res, text=f"第 {i} 个产物：基于证据的回答。", eid_map=res.eid_map,
                                thread_id=f"s6-seed-{i}", paper_ids=[r["paper_id"]],
                                model="stub", prompt_version="s6", eval_run=True)
        ids.append(aid)
    n = db.query("SELECT COUNT(*) AS n FROM artifacts")[0]["n"]
    print(f"sealed {len(ids)} · artifacts 表现有 {n} 行 · 库：{iso / 'scholar.db'}")
    return 0 if len(ids) >= args.n else 2


if __name__ == "__main__":
    sys.exit(main())
