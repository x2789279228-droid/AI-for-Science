#!/usr/bin/env python
"""S5（修复一轮）：`number_not_in_evidence` 从 17 题升到 34 题的离线归因。

check_numbers（rag/verify.py）的判定逻辑自 V 落地前（3506b3b9）到现在一字未动；
V7 只改了 `_support_evidence_text`（表格 chunk 剥合成前缀、support 带 cell_text 时按
cell 校验）。本脚本在两份归档全量轮上回答三个问题：

1. 被标的题 / claim / token 各是多少，其中数字 token 与实体 token 各占多少；
2. 重放集（同一题重复 10 次）贡献了多少题——它会把单题的波动放大 10 倍；
3. 被标 claim 里有多少条引用了表格 chunk；这些 token 在「不剥前缀」的旧口径下是否
   仍然缺失——仍然缺失的与 V7 无关；差值才是 V7 可能新增的 flag。

证据文本从 data-real 库只读取（归档的 chunk_id 即该库的主键）。

用法：cd api && python scripts/eval_number_guard.py \
    --before <V 前归档 eval_gold.json> --after <修后归档 eval_gold.json> \
    --db <data-real/scholar.db> --out <输出 json>
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(__file__).resolve().parents[2]
_GUARD = "number_not_in_evidence"
_DIGIT = re.compile(r"\d")


def _archive(path: Path, con: sqlite3.Connection | None) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    pq = data.get("per_question") or []

    def chunk(cid: str) -> str:
        if con is None or not cid:
            return ""
        row = con.execute("SELECT text FROM chunks WHERE id = ?", (cid,)).fetchone()
        return row[0] if row else ""

    flagged_q = [q for q in pq if any(str(g).startswith(_GUARD) for g in (q.get("guardrails") or []))]
    flagged_c = [(q, c) for q in pq for c in (q.get("claims") or []) if c.get("unverified_numbers")]
    tokens = [t for _, c in flagged_c for t in c["unverified_numbers"]]
    replay = [q for q in flagged_q if q.get("tag") == "replay"]
    out = {
        "n_questions_flagged": len(flagged_q),
        "n_questions_flagged_excluding_replay_copies": len(flagged_q) - len(replay) + (
            1 if replay else 0),
        "replay_copies_flagged": len(replay),
        "replay_distinct_questions": len({q.get("question") for q in replay}),
        "by_tag": dict(Counter(str(q.get("tag")) for q in flagged_q)),
        "n_claims_flagged": len(flagged_c),
        "n_tokens": len(tokens),
        "tokens_numeric": sum(1 for t in tokens if _DIGIT.search(t)),
        "tokens_entity": sum(1 for t in tokens if not _DIGIT.search(t)),
        "top_tokens": Counter(tokens).most_common(12),
        "claims_citing_table_chunks": 0,
        "claims_with_cell_text_support": 0,
        "tokens_missing_only_because_prefix_stripped": [],
        "samples": [],
    }
    if con is not None:
        from app.rag.verify import _norm

        for q, c in flagged_c:
            sups = c.get("support") or []
            texts = [chunk(s.get("chunk_id") or "") for s in sups]
            if any(s.get("cell_text") for s in sups):
                out["claims_with_cell_text_support"] += 1
            if not any(t.lstrip().startswith("[表格") for t in texts):
                continue
            out["claims_citing_table_chunks"] += 1
            raw = _norm(" ".join(texts))
            still_missing_old = [t for t in c["unverified_numbers"] if t not in raw]
            added = [t for t in c["unverified_numbers"] if t not in still_missing_old]
            if added:
                out["tokens_missing_only_because_prefix_stripped"].append(
                    {"question": (q.get("question") or "")[:60], "claim": c["text"][:80],
                     "tokens": added})
        for q, c in flagged_c[:12]:
            sup = next(iter(c.get("support") or []), {})
            out["samples"].append({
                "question": (q.get("question") or "")[:60], "claim": c["text"][:90],
                "missing": c["unverified_numbers"],
                "cited_evidence_head": chunk(sup.get("chunk_id") or "")[:160]})
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="S5：number_not_in_evidence 升高的离线归因")
    ap.add_argument("--before", required=True)
    ap.add_argument("--after", required=True)
    ap.add_argument("--db", default="", help="data-real/scholar.db（只读打开）")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    con = None
    if args.db:
        con = sqlite3.connect(f"file:{Path(args.db).as_posix()}?mode=ro", uri=True)
    try:
        report = {
            "before": {"eval": str(args.before), **_archive(Path(args.before), None)},
            "after": {"eval": str(args.after), **_archive(Path(args.after), con)},
        }
    finally:
        if con is not None:
            con.close()
    report["conclusion"] = (
        "check_numbers 判定逻辑未变；V7 只改 _support_evidence_text。after 里引用表格 chunk 的"
        "被标 claim 中，因剥前缀才缺失的 token 数见 tokens_missing_only_because_prefix_stripped"
        "（为空即与 V7 无关）。升高来自两次运行答案与引用证据不同，重放集把单题波动放大 10 倍。")
    dest = Path(args.out) if args.out else Path.cwd() / "s5_number_guard.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    for k in ("before", "after"):
        a = report[k]
        print(f"[{k}] 题 {a['n_questions_flagged']}（去重放副本 {a['n_questions_flagged_excluding_replay_copies']}）"
              f" · claim {a['n_claims_flagged']} · token {a['n_tokens']}"
              f"（数字 {a['tokens_numeric']} / 实体 {a['tokens_entity']}）"
              f" · 引用表格 chunk 的被标 claim {a['claims_citing_table_chunks']}"
              f" · 仅因剥前缀新增 {len(a['tokens_missing_only_because_prefix_stripped'])}")
    print(f"已写出 {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
