#!/usr/bin/env python
"""R0 连通性冒烟：3 道单跳题真跑一遍，确认 LLM、重排、库、文档都通。

与 eval_gold 同一套隔离口径：先把 data-real（或 --src）的库与文档复制到 <out>/_isolated/ 并把
SCHOLAR_DATA_DIR 指过去（必须在导入任何 app 模块之前），再建 TestClient，按 eval_gold.qa_round
发题（use_memory=False、eval_run=True）。判据：
- 直连探测：LLM 真实 ping（llm.available(force=True)）、重排端点发一条最小请求（没配 key 记 None）；
- 3 题都拿到非空回答（mode=generative）；
- 护栏串里没有 rerank_degraded / timeout / llm_call_failed。
重排 / LLM 报 SSL 或连接错误是本机代理的问题：跑之前把 provider 域名加进 NO_PROXY（见 README）。

用法：cd api && python scripts/eval_r0_smoke.py --out ../docs/acceptance/vfix-round1-20261225/r0
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

API_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(API_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

# Attention 论文（p_5e84333e8e1d）的三道单跳事实题：一跳检索 + 生成，不涉及表格 / 多篇
TASKS = [
    {"id": "sh_en_gpu", "paper_id": "p_5e84333e8e1d",
     "question": "How many GPUs were the base models trained on?"},
    {"id": "sh_en_days", "paper_id": "p_5e84333e8e1d",
     "question": "How long did the big model train for?"},
    {"id": "sh_en_bleu", "paper_id": "p_5e84333e8e1d",
     "question": "What BLEU score did the big model achieve on EN-DE?"},
]
BAD_GUARDRAILS = ("rerank_degraded", "timeout", "llm_call_failed")


def _git(*a: str) -> str:
    try:
        return subprocess.check_output(["git", *a], cwd=API_DIR.parent, text=True,
                                       stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def main() -> int:
    ap = argparse.ArgumentParser(description="R0：连通性冒烟（3 道单跳题真跑）")
    ap.add_argument("--out", default=str(API_DIR.parent / "docs" / "acceptance"
                                         / "vfix-round1-20261225" / "r0"))
    ap.add_argument("--src", default=r"D:\传智杯\scholar-agent\data-real", help="data-real 目录（只读源）")
    args = ap.parse_args()
    import eval_gold

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    iso = eval_gold._setup_isolation(out, src=Path(args.src))
    print(f"[isolate] SCHOLAR_DATA_DIR → {iso}")
    from fastapi.testclient import TestClient

    from app import db
    from app.main import app
    db.init_db()
    client = TestClient(app)
    # 直连探测：LLM 真实 ping、重排端点发一条最小请求。问答默认不在非深度思考下重排（RERANK_MODE=deep），
    # 只看问答护栏里的 rerank_degraded 证明不了重排端点是通的。
    from app.llm import client as llm
    from app.rag.indexing import rerank as rerank_mod
    probes = {"llm": bool(llm.available(force=True))}
    if rerank_mod.rerank_available():
        rr = rerank_mod.rerank_hits(
            "number of GPUs used for training",
            [{"text": "The model was trained on 8 P100 GPUs for 12 hours."},
             {"text": "We evaluate on WMT 2014 English-German."}], top_k=2, timeout=15.0)
        probes["rerank"] = rr is not None and not rerank_mod._RERANK_LAST_ERROR
        probes["rerank_error"] = rerank_mod._RERANK_LAST_ERROR or None
        probes["rerank_top_score"] = (rr or [{}])[0].get("rerank") if rr else None
    else:
        probes["rerank"] = None
        probes["rerank_error"] = "RERANK_API_KEY 未配置"
    print(f"[probe] {json.dumps(probes, ensure_ascii=False)}")
    rows, t0 = [], time.time()
    for t in TASKS:
        final, _conv, trace = eval_gold.qa_round(client, t["paper_id"], t["question"], tag=f"r0_{t['id']}")
        guardrails = [str(g) for g in (final.get("guardrails") or [])]
        bad = [g for g in guardrails if any(g.startswith(b) for b in BAD_GUARDRAILS)]
        answer = str(final.get("answer") or "")
        row = {"id": t["id"], "question": t["question"], "paper_id": t["paper_id"],
               "mode": final.get("mode"), "elapsed_s": trace.get("elapsed_s"),
               "guardrails": guardrails, "bad_guardrails": bad,
               "rerank": trace.get("rerank"), "llm_calls": trace.get("llm_calls"),
               "prompt_tokens": trace.get("prompt_tokens"),
               "completion_tokens": trace.get("completion_tokens"),
               "answer_head": answer[:240],
               "ok": bool(answer.strip()) and final.get("mode") == "generative" and not bad}
        rows.append(row)
        print(f"  {t['id']}: ok={row['ok']} · {row['elapsed_s']}s · mode={row['mode']} · "
              f"llm_calls={row['llm_calls']} · rerank={json.dumps(row['rerank'], ensure_ascii=False)} · "
              f"护栏 {guardrails}")
    reranked = sum(int((r.get("rerank") or {}).get("reranked") or 0) for r in rows)
    passed = (all(r["ok"] for r in rows) and probes["llm"]
              and (probes["rerank"] is not False))
    report = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "git_head": _git("rev-parse", "--short", "HEAD") or None,
        "dirty": bool(_git("status", "--porcelain")),
        "definition": ("直连探测（LLM 真实 ping、重排端点最小请求）通过，且 3 道单跳题真跑：非空回答"
                       f"（mode=generative）、护栏串里没有 {' / '.join(BAD_GUARDRAILS)}。"
                       "未配置 RERANK_API_KEY 时重排探测记 None、不判失败。"),
        "bad_guardrails": list(BAD_GUARDRAILS), "isolated_dir": str(iso), "probes": probes,
        "pass": passed, "n": len(rows), "reranked_total": reranked,
        "elapsed_s": round(time.time() - t0, 1),
        "llm_calls": sum(int(r.get("llm_calls") or 0) for r in rows), "rows": rows,
    }
    (out / "r0_smoke.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"R0 {'通过' if passed else '未通过'} · {len(rows)} 题 · 用时 {report['elapsed_s']}s · "
          f"重排命中合计 {reranked} · LLM 调用 {report['llm_calls']}")
    print(f"已写出 {out / 'r0_smoke.json'}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
