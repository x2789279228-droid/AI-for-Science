#!/usr/bin/env python
"""S6（修复一轮）：V1 证据清单重放——按 manifest 对 chunks 表重算，核对 SHA256。

取库里最近的真实 artifacts 行（默认 20 条），逐条做三件事：
1. 指纹：manifest_json 重新做稳定序列化 + SHA256（manifest_fingerprint），要与落库的
   manifest_sha256 一致——证明清单存盘后没被动过、且哈希是确定性的；
2. 证据重放：manifest.evidence 里每个 E# 的 chunk_id 到 chunks 表取回原文，重算
   text_sha256 / text_len / page / paper_id，要与清单里记的逐项一致——证明清单指向的
   就是库里现在这块证据，原文没变；
3. 论断支撑：每条 claim 的 support.chunk_id 在 chunks 表里存在。
任何一项不一致都逐条列出，不汇总成「大致一致」。

只读打开库，不写任何东西。用法：
  cd api && python scripts/eval_artifact_replay.py --db <scholar.db> --limit 20 --out <json>
库不够 20 条时如实报数并以退出码 2 结束（不算通过）。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.verification.manifest import manifest_fingerprint, text_sha256


def main() -> int:
    ap = argparse.ArgumentParser(description="S6：证据清单按 chunks 表重放")
    ap.add_argument("--db", required=True, help="scholar.db（只读打开）")
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    con = sqlite3.connect(f"file:{Path(args.db).as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    rows, total = [], 0
    try:
        has = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='artifacts'").fetchone()
        if has:
            total = con.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0]
            rows = con.execute("SELECT * FROM artifacts ORDER BY rowid DESC LIMIT ?", (args.limit,)).fetchall()
        results = []
        for r in rows:
            try:
                manifest = json.loads(r["manifest_json"])
            except (TypeError, ValueError):
                results.append({"artifact_id": r["id"], "error": "manifest_json 不是合法 JSON"})
                continue
            fp_ok = manifest_fingerprint(manifest) == r["manifest_sha256"]
            ev_ok = ev_bad = 0
            problems = []
            for eid, e in (manifest.get("evidence") or {}).items():
                c = con.execute("SELECT text, page, paper_id FROM chunks WHERE id = ?", (e.get("chunk_id"),)).fetchone()
                if c is None:
                    ev_bad += 1
                    problems.append(f"{eid}: chunk {e.get('chunk_id')} 不在 chunks 表")
                    continue
                got = {"text_sha256": text_sha256(c["text"]), "text_len": len(str(c["text"] or "")),
                       "page": c["page"], "paper_id": str(c["paper_id"] or "")}
                diff = [k for k in got if got[k] != e.get(k)]
                if diff:
                    ev_bad += 1
                    problems.append(f"{eid}: {diff} 对不上（库 page={got['page']} 清单 page={e.get('page')}）")
                else:
                    ev_ok += 1
            sup_bad = 0
            for cl in manifest.get("claims") or []:
                for s in cl.get("support") or []:
                    if not con.execute("SELECT 1 FROM chunks WHERE id = ?", (s.get("chunk_id"),)).fetchone():
                        sup_bad += 1
            results.append({"artifact_id": r["id"], "type": r["type"], "created_at": r["created_at"],
                            "fingerprint_ok": fp_ok, "evidence_entries": ev_ok + ev_bad,
                            "evidence_ok": ev_ok, "evidence_bad": ev_bad, "support_missing_chunk": sup_bad,
                            "problems": problems, "ok": fp_ok and ev_bad == 0 and sup_bad == 0})
    finally:
        con.close()
    n_ok = sum(1 for x in results if x.get("ok"))
    n_ev = sum(x.get("evidence_entries", 0) for x in results)
    n_ev_ok = sum(x.get("evidence_ok", 0) for x in results)
    report = {
        "db": str(args.db), "artifacts_in_db": total, "replayed": len(results), "requested": args.limit,
        "n_ok": n_ok, "n_fingerprint_ok": sum(1 for x in results if x.get("fingerprint_ok")),
        "evidence_entries": n_ev, "evidence_ok": n_ev_ok,
        "pass": bool(len(results) >= args.limit and n_ok == len(results)),
        "reading": ("fingerprint_ok 证明清单的哈希确定且存盘后未改；evidence_ok 证明清单里的 chunk_id 就是库里现在"
                    "这块证据（原文、页码、论文 id 逐项一致）。论断正文与引文的 hash 只能验证「清单自洽」，"
                    "原文不入清单，无法从库里重算——这是设计（只存引用与 hash）。"),
        "rows": results,
    }
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"已写出 {out}")
    print(f"库内 artifacts {total} · 重放 {len(results)} 条 · 整条一致 {n_ok} · 指纹一致 "
          f"{report['n_fingerprint_ok']} · 证据项 {n_ev_ok}/{n_ev} → {'通过' if report['pass'] else '未通过'}")
    for x in results:
        if not x.get("ok"):
            print(f"  [x] {x.get('artifact_id')}: {x.get('error') or x.get('problems')}")
    return 0 if report["pass"] else 2


if __name__ == "__main__":
    sys.exit(main())
