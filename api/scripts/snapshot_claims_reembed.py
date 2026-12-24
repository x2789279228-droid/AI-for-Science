"""phase-d 全量轮写路径事故取证（性能收口 2026-12-24）：**只读**快照。

背景：V2（claims 图谱）默认开后，另一会话起的 `eval_gold --profile full`（phase-d）在
生成阶段急剧变慢、嵌入端点大面积 429。根因是 rag/claims/store 的近似去重对每条未命中
精确别名的 claim 都把同论文池（≤400 条）整池重嵌，且这段在回答关键路径上。本脚本把
「日志里的调用尺寸序列」与「隔离库里的池子规模」对上，作为根因证据落盘：

- 运行日志（--run-log）：embed 调用尺寸序列、429 退避行数、批失败行数、/api/chat 次数；
- 隔离库（--db，以 mode=ro 打开，不写不锁）：artifacts / claims / claim_evidence 行数与
  时间跨度。

检索阶段的调用都是 n=1（查询向量）；其后为生成阶段。生成阶段的嵌入量 ÷ 回答数 =
每个回答打给嵌入端点的批次数（按批大小 8 折算）。

用法：cd api && python scripts/snapshot_claims_reembed.py \\
        --run-log ../docs/acceptance/phase-d-20261224_run.log \\
        --db ../docs/acceptance/phase-d-20261224/_isolated/scholar.db \\
        --out ../docs/acceptance/perf-closeout-20261224/live_phase_d_attribution.json
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import time
from pathlib import Path

_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_EMBED = re.compile(r"embed 启动 mode=(\w+) n=(\d+)")
_TS = re.compile(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")
BATCH = 8   # settings.embed_batch_size 默认值（方舟单批上限 10）


def _batches(texts: int) -> int:
    return -(-texts // BATCH)


def snapshot_log(path: Path) -> dict:
    raw = _ANSI.sub("", path.read_text(encoding="utf-8", errors="replace"))
    stamps = _TS.findall(raw)
    sizes = [int(m.group(2)) for m in _EMBED.finditer(raw)]
    # 检索阶段 = 开头连续的 n=1（查询向量）；首个 n≠1 之前
    first_gen = next((i for i, n in enumerate(sizes) if n != 1), len(sizes))
    retr, gen = sizes[:first_gen], sizes[first_gen:]
    return {
        "log": str(path), "log_mtime": time.strftime("%Y-%m-%d %H:%M:%S",
                                                   time.localtime(path.stat().st_mtime)),
        "first_ts": stamps[0] if stamps else None, "last_ts": stamps[-1] if stamps else None,
        "rate_limit_backoff_lines": raw.count("限流退避"),
        "batch_failed_lines": raw.count("三次重试仍败"),
        "chat_posts": raw.count("POST /api/chat"),
        "embed_calls_total": len(sizes), "embed_texts_total": sum(sizes),
        "retrieval_stage": {"calls": len(retr), "texts": sum(retr)},
        "generative_stage": {
            "calls": len(gen), "texts": sum(gen), "http_batches": _batches(sum(gen)),
            "max_n": max(gen) if gen else 0, "last_n": gen[-1] if gen else 0,
            "call_sizes": gen},
    }


def snapshot_db(path: Path) -> dict:
    con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=5)
    con.row_factory = sqlite3.Row
    try:
        span = con.execute("SELECT MIN(created_at) a, MAX(created_at) b FROM artifacts").fetchone()

        def _hm(ts: float | None) -> str | None:
            return time.strftime("%H:%M:%S", time.localtime(ts)) if ts else None
        has_vectors = con.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='claim_vectors'"
        ).fetchone()[0]
        return {
            "db": str(path),
            "artifacts": con.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0],
            "artifacts_by_type": [list(r) for r in con.execute(
                "SELECT type, COUNT(*) FROM artifacts GROUP BY type")],
            "artifacts_span": [_hm(span["a"]), _hm(span["b"])] if span else None,
            "claims_total": con.execute("SELECT COUNT(*) FROM claims").fetchone()[0],
            "claims_by_paper": [list(r) for r in con.execute(
                "SELECT paper_id, COUNT(*) n FROM claims GROUP BY paper_id ORDER BY n DESC")],
            "claim_evidence": con.execute("SELECT COUNT(*) FROM claim_evidence").fetchone()[0],
            "claim_aliases_by_method": [list(r) for r in con.execute(
                "SELECT method, COUNT(*) FROM claim_aliases GROUP BY method")],
            "claim_edges": con.execute("SELECT COUNT(*) FROM claim_edges").fetchone()[0],
            "has_claim_vectors_table": bool(has_vectors)}
    finally:
        con.close()


def main() -> int:
    ap = argparse.ArgumentParser(description="phase-d 写路径事故只读取证快照")
    ap.add_argument("--run-log", required=True)
    ap.add_argument("--db", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    log, db = snapshot_log(Path(args.run_log)), snapshot_db(Path(args.db))
    answers = sum(n for t, n in db["artifacts_by_type"] if t == "answer")
    gen = log["generative_stage"]
    derived = {
        "answers": answers,
        "http_batches_per_answer": round(gen["http_batches"] / answers, 1) if answers else None,
        "embed_texts_per_answer": round(gen["texts"] / answers, 1) if answers else None,
        "pool_size_at_capture": db["claims_total"],
        "note": ("生成阶段嵌入量按 answer 产物数摊平；last_n ≈ 池子规模+1（整池重嵌的签名："
                 "尺寸随池子逐条增长）。快照时刻运行可能仍在进行，数字随时间变化。"),
    }
    report = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "batch_size": BATCH,
              "log": log, "db": db, "derived": derived}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"回答 {answers} 个 · 池子 {db['claims_total']} 条 · 生成阶段嵌入 {gen['texts']} 条 "
          f"= {gen['http_batches']} 批次 · 每回答 {derived['http_batches_per_answer']} 批次 · "
          f"429 退避 {log['rate_limit_backoff_lines']} 行 · 批失败 {log['batch_failed_lines']} 行")
    print(f"已写出 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
