"""修复二轮#5（性能优化修复二轮.txt）：P4 中文快路径 ZH_FASTPATH_ENABLED=0/1 配对质量 A/B。

二轮审查指出：危险误判 0/116 只证明「不把复杂题误判单跳」；快路径命中的题跳过了
planner 改写，其答案/检索质量没有与关闭态做过同题配对——full eval 里混着其它改动，
无法归因。本脚本在隔离库（data-real 副本，与 eval_gold 同法）上对**快路径命中的
中文金标题**做两臂配对：

  on 臂  = zh_fastpath_enabled=True（现网默认，跳过 Router/Planner LLM）；
  off 臂 = zh_fastpath_enabled=False（同题全链路，Router+Planner 改写照跑）。

指标（同题差值 + 汇总）：recall@5（retrieval 事件 chunk_id → 库 block_ids，块 id/引文
判定复用 eval_gold.hit_by_block_or_quote）、claim supported 率、quote_unverified 率、
anchor_precision（verified support 块级 quote 覆盖 ≥0.85，与 generative 同口径）、
端到端耗时。真 LLM 生成（.env 端点），4 并发。产出 zh_fastpath_ab.json。

用法：cd api && .venv/Scripts/python.exe scripts/eval_zh_fastpath_ab.py
"""
from __future__ import annotations

import json
import os
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
API = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(API))
sys.path.insert(0, str(API / "scripts"))

OUT_DIR = REPO / "docs" / "acceptance" / "perf-20261223" / "zh_fastpath_ab"
OUT = OUT_DIR / "zh_fastpath_ab.json"

os.environ.setdefault("MINERU_ENABLED", "off")
os.environ.setdefault("ANSWER_CACHE_ENABLED", "0")   # 配对两臂必须各自真跑，缓存会短路第二臂
os.environ["LLM_THINKING_DISABLED"] = "0"            # 与修复#1 质量门禁同口径：默认配置（env 钉死，防 .env 漂移）

import eval_gold as EG  # stdlib-only 顶层；app 导入在其函数体内
from eval_gold import hit_by_block_or_quote, load_goldset, resolve_goldset_papers


def _pick_fastpath_entries(entries: list[dict]) -> list[dict]:
    """快路径命中题 = 单篇中文短问题（router 谓词逐字一致，含 len(paper_ids)<=1 护栏）。"""
    from app.agents.nodes.router import _is_fast_question_zh
    picked = []
    for e in entries:
        ev = e.get("evidence") or []
        pids = resolve_goldset_papers(e.get("papers") or [])
        if not ev or len(pids) != 1:
            continue
        if _is_fast_question_zh(e["question"]):
            picked.append(e)
    return picked


def _block_maps(pids: list[str]) -> tuple[dict, dict]:
    """chunk_id → block_ids 映射（recall 复算）+ block_id → 归一化文本（anchor 复算）。"""
    from app import db
    from app.rag.verify import _norm as _norm_txt
    from app.rag.version_diff import load_docir_for
    chunk2blocks: dict[str, list[str]] = {}
    qm = ",".join("?" * len(pids))
    for r in db.query(f"SELECT id, block_ids FROM chunks WHERE paper_id IN ({qm})", tuple(pids)):
        try:
            chunk2blocks[r["id"]] = json.loads(r["block_ids"] or "[]")
        except ValueError:
            chunk2blocks[r["id"]] = []
    block_text: dict[str, str] = {}
    for pid in pids:
        for b in (load_docir_for(pid) or {}).get("blocks", []):
            block_text[b.get("id", "")] = _norm_txt(b.get("text", ""))
    return chunk2blocks, block_text


def _chat_once(client, q: str, pid: str, conv: str):
    """单次流式问答，返回 (final, retrieval 事件)。空 final（并发下偶发吞流）由调用方重试。"""
    final, retr_ev = None, None
    with client.stream("POST", "/api/chat",
                       json={"question": q, "paper_ids": [pid], "conversation_id": conv,
                             "agent": "reader", "doc_mode": "paper", "use_memory": False, "eval_run": True}) as r:
        assert r.status_code == 200, f"HTTP {r.status_code}"
        event = ""
        for line in r.iter_lines():
            if line.startswith("event: "):
                event = line[7:].strip()
            elif line.startswith("data: ") and event:
                d = json.loads(line[6:])
                if event == "final":
                    final = d
                elif event == "retrieval":
                    retr_ev = d
    return final, retr_ev


def _one(client, e: dict, arm: str, seq: int, chunk2blocks, block_text) -> dict:
    from app.rag.verify import quote_coverage as _qcov
    q = e["question"]
    ev = e.get("evidence") or []
    pid = resolve_goldset_papers(e.get("papers") or [])[0]
    t0 = time.time()
    conv = f"zhab_{arm}_{seq}_{uuid4hex()}"
    final, retr_ev = _chat_once(client, q, pid, conv)
    # 首轮实测：4 并发下偶发 0.6s 空响应（SSE 流被吞，无 final/无 claims）——
    # 空响应重试一次，并把 retry 标记带出（避免脏行污染配对聚合）。
    retried = False
    if not final or (not (final or {}).get("answer") and not (final or {}).get("claims")):
        retried = True
        conv = f"zhab_{arm}_{seq}_{uuid4hex()}"
        final, retr_ev = _chat_once(client, q, pid, conv)
    final = final or {}
    # recall@5：SSE hits 无 block_ids，经库映射补齐后用金标同款判定
    hits = (retr_ev or {}).get("hits") or []
    full_hits = [{"block_ids": chunk2blocks.get(h.get("chunk_id"), []),
                  "text": h.get("text", "")} for h in hits[:8]]
    rank = next((i for i, h in enumerate(full_hits, 1)
                 if hit_by_block_or_quote(ev, h)), 0)
    claims = final.get("claims", [])
    n_cl = len(claims)
    n_sup = sum(1 for c in claims if c.get("status") == "supported")
    q_claims = [c for c in claims if c.get("quote_status") is not None]
    q_unver = sum(1 for c in q_claims if c.get("quote_status") != "verified")
    prec_n = prec_ok = 0
    for c in claims:
        if c.get("quote_status") != "verified":
            continue
        for s in c.get("support", []):
            bid, quote = s.get("block_id"), s.get("quote", "")
            if not bid:
                continue
            prec_n += 1
            texts = [block_text.get(bid, "")]
            if not texts[0]:
                continue
            prec_ok += int(_qcov(quote, texts[0]) >= 0.85)
    fast = any((c.get("payload") or {}).get("fast_path")
               for c in final.get("trace") or [] if c.get("node") == "router")
    return {"id": e["id"], "category": e["category"], "arm": arm,
            "elapsed_s": round(time.time() - t0, 1), "fast_path_engaged": fast,
            "retried": retried,
            "recall_rank": rank, "hit5": bool(rank and rank <= 5),
            "n_claims": n_cl, "n_supported": n_sup,
            "supported_ratio": round(n_sup / n_cl, 3) if n_cl else None,
            "quote_claims": len(q_claims), "quote_unverified": q_unver,
            "anchor_prec_n": prec_n, "anchor_prec_ok": prec_ok,
            "mode": final.get("mode"), "conversation_id": conv}


def uuid4hex() -> str:
    import uuid
    return uuid.uuid4().hex[:8]


def main() -> int:
    EG._setup_isolation(OUT_DIR)          # env SCHOLAR_DATA_DIR → 隔离副本（导入 app 前调用）
    from fastapi.testclient import TestClient

    from app.config import settings
    from app.main import app

    entries = _pick_fastpath_entries(
        load_goldset(API / "scripts" / "goldset_core.json"))
    if not entries:
        print("金标库中无快路径命中题（检查 router 谓词/题库）")
        return 2
    pids = sorted({resolve_goldset_papers(e.get("papers") or [])[0] for e in entries})
    chunk2blocks, block_text = _block_maps(pids)
    print(f"快路径命中题 n={len(entries)}（篇 {len(pids)}）；臂 A=on 默认、臂 B=off")

    client = TestClient(app)
    results: dict[str, list[dict]] = {}
    for arm, flag in (("on", True), ("off", False)):
        settings.zh_fastpath_enabled = flag
        rows: list[dict] = []
        with ThreadPoolExecutor(max_workers=2) as pool:   # 4 并发曾现吞流空响应，降 2 + 空响应重试
            futs = [pool.submit(_one, client, e, arm, i, chunk2blocks, block_text)
                    for i, e in enumerate(entries)]
            rows = [f.result() for f in futs]
        results[arm] = rows
        print(f"[arm {arm}] 完成 {len(rows)} 题，fast_path 命中 "
              f"{sum(1 for r in rows if r['fast_path_engaged'])}")

    def _agg(rows: list[dict]) -> dict:
        n = len(rows)
        prec_n = sum(r["anchor_prec_n"] for r in rows)
        prec_ok = sum(r["anchor_prec_ok"] for r in rows)
        qc = sum(r["quote_claims"] for r in rows)
        qu = sum(r["quote_unverified"] for r in rows)
        lats = sorted(r["elapsed_s"] for r in rows)
        return {"n": n,
                "hit5_rate": round(sum(1 for r in rows if r["hit5"]) / n, 3),
                "supported_ratio_mean": round(statistics.mean(
                    [r["supported_ratio"] for r in rows if r["supported_ratio"] is not None]), 3),
                "quote_unverified_rate": round(qu / qc, 3) if qc else None,
                "anchor_precision": round(prec_ok / prec_n, 3) if prec_n else None,
                "latency_p50_s": lats[n // 2], "latency_min_s": lats[0], "latency_max_s": lats[-1]}
    pairs = list(zip(results["on"], results["off"]))   # 两臂同序（pool.map 保序），同题配对
    d_recall = sum(1 for a, b in pairs if a["hit5"] != b["hit5"])
    d_sup = [round((a["supported_ratio"] or 0) - (b["supported_ratio"] or 0), 3)
             for a, b in pairs]
    d_anchor = sum(1 for a, b in pairs
                   if (a["anchor_prec_ok"], a["anchor_prec_n"]) != (b["anchor_prec_ok"], b["anchor_prec_n"]))
    report = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "entries": [{"id": e["id"], "category": e["category"], "question": e["question"]}
                    for e in entries],
        "arms": {"on": _agg(results["on"]), "off": _agg(results["off"])},
        "pairwise": {"recall_flip_questions": d_recall,
                     "supported_ratio_delta_mean": round(statistics.mean(d_sup), 3) if d_sup else 0,
                     "anchor_count_changed_questions": d_anchor,
                     "fast_path_engaged_on_arm": sum(1 for r in results["on"]
                                                     if r["fast_path_engaged"]),
                     "fast_path_engaged_off_arm": sum(1 for r in results["off"]
                                                      if r["fast_path_engaged"])},
        "detail": {"on": results["on"], "off": results["off"]},
        "note": "on=现网默认（跳过 Router/Planner LLM）；off=同题全链路。n 为快路径命中题数"
                "（小样本，差值按题配对读，不做显著性外推）；recall@5 复算锚定块 id/引文。"}
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"arms": report["arms"], "pairwise": report["pairwise"]},
                     ensure_ascii=False, indent=2))
    print(f"已写出 {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
