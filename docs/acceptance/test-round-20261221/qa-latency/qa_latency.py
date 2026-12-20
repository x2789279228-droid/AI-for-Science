"""对话时延基线（TC-SYS-P003）：只读汇总演示库 qa_logs 里 qa / chat 模块的 LLM 调用时长。

口径与 /api/health 的 qa_perf 相同（api/app/services/health.py::_performance）：
  样本 = qa_logs.module ∈ {qa, chat} 且 latency_ms > 0；分位数 = 最近秩百分位；
  按 doc_mode 分列（另按 model 分列——早期版本未记录 model，列为空，单独成组以免混淆）。
本脚本不设门槛，只出数；窗口由参数显式给定，结果写 JSON。

**边界（如实）**：qa_logs.latency_ms 是该模块一次 LLM 调用的总时长（app/llm/client.py），
不是「首字延迟」——系统没有 TTFT 埋点，首字延迟无法从 qa_logs 得到。

用法（仓库根目录）：
  api/.venv/Scripts/python.exe docs/acceptance/test-round-20261221/qa-latency/qa_latency.py \
      --db data/scholar.db --out docs/acceptance/test-round-20261221/qa-latency/qa_latency.json
"""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
WINDOWS = (("24h", 1), ("7d", 7), ("30d", 30))
MIN_N_MODE = 10   # 与 health 口径一致：某模式样本 <10 不出分位数


def percentile(sorted_vals: list[float], p: float) -> float:
    """最近秩百分位（逐字同 app/services/health.py::_percentile；输入需升序）。"""
    if not sorted_vals:
        return 0.0
    idx = max(0, min(len(sorted_vals) - 1, math.ceil(p * len(sorted_vals)) - 1))
    return float(sorted_vals[idx])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default="data/scholar.db", help="演示库（只读打开）")
    ap.add_argument("--out", default="", help="结果 JSON 路径")
    args = ap.parse_args()

    con = sqlite3.connect(f"file:{Path(args.db).as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    now = time.time()
    db_meta = con.execute("SELECT COUNT(*) AS n, MAX(ts) AS last_ts FROM qa_logs").fetchone()
    out: dict = {
        "meta": {
            "db": args.db, "opened_readonly": True, "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "qa_logs_total": db_meta["n"],
            "qa_logs_last_ts": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(db_meta["last_ts"]))
            if db_meta["last_ts"] else None,
            "sample_rule": "module IN ('qa','chat') AND latency_ms > 0",
            "percentile": "nearest-rank (同 /api/health qa_perf)",
            "min_n_per_mode": MIN_N_MODE,
            "caveat": "latency_ms = 模块一次 LLM 调用总时长，非首字延迟（无 TTFT 埋点）",
        },
        "windows": {},
    }
    for label, days in WINDOWS:
        rows = con.execute(
            "SELECT COALESCE(NULLIF(doc_mode,''),'unknown') AS dm, "
            "COALESCE(NULLIF(model,''),'(未记录)') AS model, latency_ms "
            "FROM qa_logs WHERE ts >= ? AND module IN ('qa','chat') AND latency_ms > 0",
            (now - days * 86400,)).fetchall()
        allv = sorted(r["latency_ms"] for r in rows)
        by_mode: dict[str, list[float]] = defaultdict(list)
        by_mode_model: dict[tuple[str, str], list[float]] = defaultdict(list)
        for r in rows:
            by_mode[r["dm"]].append(float(r["latency_ms"]))
            by_mode_model[(r["dm"], r["model"])].append(float(r["latency_ms"]))

        def stat(vals: list[float]) -> dict:
            v = sorted(vals)
            enough = len(v) >= MIN_N_MODE
            return {"n": len(v),
                    "p50_ms": int(percentile(v, 0.50)) if enough else None,
                    "p95_ms": int(percentile(v, 0.95)) if enough else None,
                    "avg_ms": round(sum(v) / len(v)) if v else None,
                    "min_ms": v[0] if v else None, "max_ms": v[-1] if v else None,
                    "note": None if enough else f"样本 <{MIN_N_MODE}，不出分位数"}

        out["windows"][label] = {
            "overall": stat(allv),
            "by_mode": {dm: stat(v) for dm, v in sorted(by_mode.items())},
            "by_mode_model": [dict(doc_mode=dm, model=m, **stat(v))
                              for (dm, m), v in sorted(by_mode_model.items())],
        }
    con.close()

    def ms(v: int | None) -> str:
        return f"{v}ms" if v is not None else "—"

    head = (f"qa 时延基线 · {args.db}（只读；qa_logs 共 {db_meta['n']} 行，最近一条 "
            f"{out['meta']['qa_logs_last_ts']}）")
    lines = [head,
             ("注意：latency_ms 是 qa/chat 模块一次 LLM 调用的总时长，"
              "不是首字延迟（无 TTFT 埋点）")]
    for label, _d in WINDOWS:
        w = out["windows"][label]
        o = w["overall"]
        lines.append(f"[{label}] 合计 n={o['n']} · p50={ms(o['p50_ms'])} · p95={ms(o['p95_ms'])}")
        for row in w["by_mode_model"]:
            lines.append(f"    doc_mode={row['doc_mode']} model={row['model']} · n={row['n']} · "
                         f"p50={ms(row['p50_ms'])} · p95={ms(row['p95_ms'])}"
                         + (f"（{row['note']}）" if row["note"] else ""))
    text = "\n".join(lines)
    print(text)
    if args.out:
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"JSON → {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
