"""后段嵌入吞吐实测（分级索引 S0）：全量索引的 API 批数 / 耗时 / 限流行为。

目的：决定「后段正文索引」走同步还是后台作业（阈值：后段嵌入 >3 分钟 → 后台）。
做法：取真实 DocIR（只读）全书切块，选页码 ≥ --from-page 的后段块，按 index_chunks
的生产口径构造三套文本（text / title_section / llm 档 index 文本），再以 _embed_texts
同款批参数（批 8 + 429 退避 2/6/15s + 批间隔 0.3s）直连 embeddings 端点逐批计时。
--max-batches 截断实际请求量（预算控制），按批时长线性外推全程耗时；429 计数单独
留痕（限流是否随持续负载恶化是后台作业设计的关键输入）。

只读保证：真实库只读连接取 figure_descs / chunk_contexts / 论文标题；app 数据目录
重定向到临时目录（SCHOLAR_DATA_DIR 在 import app 前设置），不触碰 data/。
用法：cd api && uv run python scripts/measure_embed_throughput.py \
      --paper p_1264458b503d --from-page 120 --max-batches 250 \
      --out ../docs/acceptance/tiered-index-s0/embed_throughput.json
"""
from __future__ import annotations

import json
import os
import sqlite3
import statistics
import sys
import tempfile
import time
from pathlib import Path

# import app 前重定向数据目录（config 在 import 期读 env 并建目录）
os.environ.setdefault("SCHOLAR_DATA_DIR", tempfile.mkdtemp(prefix="embed_measure_"))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]   # scholar-agent/
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

BATCH = 8            # 与 embeddings._embed_texts 同参
BACKOFF_429 = (2.0, 6.0, 15.0)
GAP_SLEEP = 0.3


def _build_passes(pid: str, from_page: int) -> tuple[list[list[str]], dict]:
    """真实 DocIR + 库内派生数据 → 生产口径的三套文本（只读）。"""
    import json as _json

    from app.rag.chunking import build_index_text, chunk_block_key, chunk_docir

    src = ROOT / "data"
    docir = _json.loads((src / "docir" / f"{pid}.json").read_text(encoding="utf-8"))
    con = sqlite3.connect(f"file:{(src / 'scholar.db').as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    title = (con.execute("SELECT title FROM papers WHERE id=?", (pid,)).fetchone()
             or {"title": ""})["title"] or ""
    descs = {r["figure_id"]: r["descr"] for r in con.execute(
        "SELECT figure_id, descr FROM figure_descs WHERE paper_id=?", (pid,))}
    ctx_map = {r["block_key"]: r["context"] for r in con.execute(
        "SELECT block_key, context FROM chunk_contexts WHERE paper_id=?", (pid,))}
    con.close()

    all_chunks = chunk_docir(docir, figure_descs=descs)
    tail = [c for c in all_chunks if c.get("page", 0) >= from_page]
    passes: list[list[str]] = [[], [], []]
    for ch in tail:
        hier = ch.get("section_hier") or ch.get("section_path") or ""
        extra = ch.get("index_extra") or ""
        ctx = ctx_map.get(chunk_block_key(ch.get("block_ids") or [], ch["text"])) or ""
        passes[0].append(ch["text"])
        passes[1].append(build_index_text(title, hier, ch["text"], None, extra))
        passes[2].append(build_index_text(title, hier, ch["text"], ctx or None, extra))
    meta = {"n_all_chunks": len(all_chunks), "n_tail_chunks": len(tail),
            "tail_pages": sorted({c["page"] for c in tail})[:1]
            + (["…", max(c["page"] for c in tail)] if tail else []),
            "chars_per_pass": [sum(len(t) for t in p) for p in passes],
            "batches_planned": [sum(len(t) for t in p) // BATCH + 1 for p in passes],
            "model": None}
    return passes, meta


def _run(passes: list[list[str]], max_batches: int) -> dict:
    """生产同参批循环（批 8 / 429 退避 2-6-15s / 批间隔 0.3s），逐批计时与限流计数。"""
    import httpx

    from app.config import settings

    url = f"{settings.embedding_base_url.rstrip('/')}/embeddings"
    headers = {"Authorization": f"Bearer {settings.embedding_api_key}"}
    lat: list[float] = []
    n429 = n_err = n_ok = n_retry = 0
    planned = [len(p) // BATCH + 1 for p in passes]
    total_planned = sum(planned)
    cap = min(max_batches, total_planned)
    t0 = time.time()
    ran = 0
    for pi, texts in enumerate(passes):
        for i in range(0, len(texts), BATCH):
            if ran >= cap:
                break
            batch = texts[i:i + BATCH]
            ok = False
            for attempt in range(3):
                tb = time.time()
                try:
                    resp = httpx.post(url, headers=headers,
                                      json={"model": settings.embedding_model, "input": batch},
                                      timeout=120)
                    dt = time.time() - tb
                    if resp.status_code == 429:
                        n429 += 1
                        n_retry += 1
                        wait = BACKOFF_429[min(attempt, len(BACKOFF_429) - 1)]
                        print(f"  batch {ran}: 429 → 退避 {wait}s（attempt {attempt}）", flush=True)
                        time.sleep(wait)
                        continue
                    resp.raise_for_status()
                    lat.append(dt)
                    n_ok += 1
                    ok = True
                    break
                except Exception as e:  # noqa: BLE001 —— 与生产同口径的异常退避
                    n_err += 1
                    n_retry += 1
                    print(f"  batch {ran}: {type(e).__name__}: {str(e)[:80]}", flush=True)
                    time.sleep(1.0 * (attempt + 1))
            ran += 1
            if not ok:
                print(f"  batch {ran}: 三次重试仍败 → 与生产一致按失败计", flush=True)
            elif ran % 25 == 0:
                el = time.time() - t0
                print(f"  … {ran}/{cap} 批 · {el:.0f}s · "
                      f"批均 {statistics.mean(lat):.2f}s · 429×{n429} err×{n_err}", flush=True)
            time.sleep(GAP_SLEEP)
        if ran >= cap:
            break
    elapsed = time.time() - t0
    per_batch_eff = elapsed / max(ran, 1)
    return {"batches_run": ran, "batches_planned_total": total_planned,
            "batch_size": BATCH,
            "ok": n_ok, "rate_429": n429, "errors": n_err, "retries": n_retry,
            "effective_items_per_min": round(n_ok * BATCH / elapsed * 60, 1) if elapsed else 0.0,
            "elapsed_s": round(elapsed, 1),
            "latency_mean_s": round(statistics.mean(lat), 3) if lat else None,
            "latency_p50_s": round(statistics.median(lat), 3) if lat else None,
            "latency_p95_s": round(sorted(lat)[int(len(lat) * 0.95) - 1], 3) if lat else None,
            "per_batch_effective_s": round(per_batch_eff, 3),
            "extrapolated_total_batches": total_planned,
            "extrapolated_total_s": round(per_batch_eff * total_planned, 1)}


def main() -> int:
    argv = sys.argv
    pid = argv[argv.index("--paper") + 1] if "--paper" in argv else "p_1264458b503d"
    from_page = int(argv[argv.index("--from-page") + 1]) if "--from-page" in argv else 120
    max_batches = int(argv[argv.index("--max-batches") + 1]) if "--max-batches" in argv else 250
    out = argv[argv.index("--out") + 1] if "--out" in argv else ""
    batch = int(argv[argv.index("--batch") + 1]) if "--batch" in argv else 8

    from app.config import settings

    global BATCH
    BATCH = max(1, batch)
    passes, meta = _build_passes(pid, from_page)
    meta["model"] = settings.embedding_model
    meta["backend_mode"] = settings.embedding_backend
    meta["batch_size"] = BATCH
    print(f"paper={pid} 全书 {meta['n_all_chunks']} 块 · 后段(≥p{from_page}) "
          f"{meta['n_tail_chunks']} 块 · 三套文本字符 {meta['chars_per_pass']} · "
          f"计划批数 {meta['batches_planned']}（实测上限 {max_batches}）", flush=True)
    if settings.embedding_backend == "off" or not settings.embedding_api_key:
        print("❌ embedding 后端未启用（EMBEDDING_BACKEND/key 缺失），无法实测", flush=True)
        return 2
    r = _run(passes, max_batches)
    report = {"paper_id": pid, "from_page": from_page, "max_batches": max_batches,
              **meta, **r, "generated_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    print(json.dumps({k: v for k, v in report.items()
                      if k not in ("tail_pages", "chars_per_pass", "batches_planned")},
                     ensure_ascii=False, indent=1), flush=True)
    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"JSON → {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
