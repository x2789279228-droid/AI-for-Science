"""块锚点只读审计（分级索引 S0 固化）：页码标注偏差 / 跨页拼接块 / 概览块错位 / 索引页覆盖。

背景（分级索引实测，docs/acceptance/tiered-index-s0/）：
  ① 重叠尾巴继承：chunk_docir 把上一块尾部 100 字符连 id 带入下一块（Round6 重叠锚），
     极端情况下页码沿链继承——UDL 全书视图 Summary 一节 143 块标 p50、正文在 p125+；
  ② 同名章节拼块：section_path 以标题字符串为键，导言小节与后文整章同名（UDL
     "Unsupervised learning" 导言 p20 vs 第 12 章 p282），全书索引后同一分组的块
     跨 200+ 页拼接，概览块页码随之错位（标注 282、正文 20-21）；
  ③ 现网损伤存量：data 库 3332 个带锚块中 1325 个页码标注≠正文首页（>3 页 194）。
本脚本只读 scholar.db / data-real/scholar.db 与 DocIR，不改任何数据，作为 S1 锚点
修复与分级索引验收的统一量尺（--gate 供门禁：偏差/拼块/错位必须归零）。

用法：cd api && uv run python scripts/audit_chunk_anchors.py
      [--db data|data-real|all] [--paper p_xxx] [--samples N] [--json OUT] [--gate]
退出码：--gate 且各项归零检查不通过 → 1。
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]   # scholar-agent/
FAR_GAP = 3          # 页码偏差 >3 页计入 far（≤3 视为块级页取整噪声）
STITCH_GAP = 20      # 同一块真实正文页跨度 >20 计入拼块（同名章节跨页拼接特征）


def _audit_paper_impl(con: sqlite3.Connection, docir_dir: Path, pid: str) -> dict | None:
    path = docir_dir / f"{pid}.json"
    if not path.is_file():
        return None
    docir = json.loads(path.read_text(encoding="utf-8"))
    # id→页映射覆盖三个 id 空间：正文块 b* / 表 t* / 图 f*（表/图块引用各自 id，
    # 旧口径只映射正文块会把 18 个表块锚误判为悬空——分级索引 S4 实证）
    bpage: dict[str, int] = {}
    for b in docir.get("blocks", []):
        if b.get("id"):
            bpage[b["id"]] = b.get("page", 0)
    for t in docir.get("tables", []):
        if t.get("id"):
            bpage.setdefault(t["id"], t.get("page", 0))
    for f in docir.get("figures", []):
        if f.get("id"):
            bpage.setdefault(f["id"], f.get("page", 0))
    rows = con.execute(
        "SELECT page, kind, block_ids FROM chunks WHERE paper_id=?", (pid,)).fetchall()

    n = anchored = mismatch = far_fwd = far_bwd = stitched = summary_bad = 0
    missing_ids = 0
    max_labeled = -1
    max_body = -1
    samples: dict[str, list[str]] = {"far_fwd": [], "far_bwd": [], "stitched": [], "summary": []}

    for page, kind, bids_raw in rows:
        n += 1
        page = int(page or 0)
        max_labeled = max(max_labeled, page)
        ids = json.loads(bids_raw or "[]")
        # 排除伪块锚（S1-2 重叠尾巴：首 id 指上一 chunk 尾块，页码早于内容页是
        # 合法继承——页锚本身取真实内容首块页）。判定：首 id 页 < 其余最小页时剔除。
        ids = list(ids)
        if len(ids) > 1 and ids[0] in bpage and bpage[ids[0]] < min(
                (bpage[i] for i in ids[1:] if i in bpage), default=10 ** 9):
            ids_body = ids[1:]
        else:
            ids_body = ids
        real = sorted({bpage[i] for i in ids_body if i in bpage})
        missing_ids += len([i for i in ids if i not in bpage])
        if not real:
            continue
        anchored += 1
        max_body = max(max_body, max(real))
        gap_f = min(real) - page          # >0：标注早于正文（继承/拼块特征）
        gap_b = page - min(real)          # >0：标注晚于正文（概览错位特征）
        span = max(real) - min(real)
        if page != min(real):
            mismatch += 1
        if gap_f > FAR_GAP:
            far_fwd += 1
            if len(samples["far_fwd"]) < 6:
                samples["far_fwd"].append(f"p{pid[-6:]} 标注{page} 正文{real[:4]} span{span} kind={kind}")
        if gap_b > FAR_GAP:
            far_bwd += 1
            if len(samples["far_bwd"]) < 6:
                samples["far_bwd"].append(f"p{pid[-6:]} 标注{page} 正文{real[:4]} kind={kind}")
        if span > STITCH_GAP:
            stitched += 1
            if len(samples["stitched"]) < 6:
                samples["stitched"].append(f"p{pid[-6:]} §标注{page} 正文[{min(real)},{max(real)}] kind={kind}")
        if kind == "summary" and (gap_f > FAR_GAP or gap_b > FAR_GAP or span > STITCH_GAP):
            summary_bad += 1
            if len(samples["summary"]) < 6:
                samples["summary"].append(f"p{pid[-6:]} §标注{page} 正文{real[:4]}")

    page_count = int(docir.get("meta", {}).get("page_count", 0))
    cov = round(100.0 * (max_labeled + 1) / max(page_count, 1), 1) if max_labeled >= 0 else 0.0
    return {
        "paper_id": pid, "title": docir.get("meta", {}).get("title", "")[:36],
        "page_count": page_count, "long_doc": bool(docir.get("meta", {}).get("long_doc")),
        "chunks": n, "anchored": anchored,
        "page_mismatch": mismatch, "far_fwd": far_fwd, "far_bwd": far_bwd,
        "stitched": stitched, "summary_misplaced": summary_bad,
        "missing_block_refs": missing_ids,
        "index_max_page": max_labeled, "body_max_page": max_body,
        "coverage_pct": cov, "samples": samples,
    }


def _iter_papers(db_path: Path) -> list[str]:
    con = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    rows = con.execute("SELECT id FROM papers WHERE status='active'").fetchall()
    con.close()
    return [r[0] for r in rows]


def main() -> int:
    argv = sys.argv
    which = argv[argv.index("--db") + 1] if "--db" in argv else "all"
    only = argv[argv.index("--paper") + 1] if "--paper" in argv else ""
    n_samples = int(argv[argv.index("--samples") + 1]) if "--samples" in argv else 0
    json_out = argv[argv.index("--json") + 1] if "--json" in argv else ""
    gate = "--gate" in argv
    dbs = ["data", "data-real"] if which == "all" else [which]

    report: dict = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "thresholds": {"far_gap": FAR_GAP, "stitch_gap": STITCH_GAP}, "dbs": {}}
    total_fail = 0
    for name in dbs:
        db_path = ROOT / name / "scholar.db"
        docir_dir = ROOT / name / "docir"
        if not db_path.is_file():
            print(f"[{name}] 无库，跳过")
            continue
        papers = [only] if only else _iter_papers(db_path)
        rows_out = []
        for pid in papers:
            con = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
            con.row_factory = sqlite3.Row
            r = _audit_paper_impl(con, docir_dir, pid)
            con.close()
            if r:
                rows_out.append(r)
        tot = {k: sum(r[k] for r in rows_out)
               for k in ("chunks", "anchored", "page_mismatch", "far_fwd", "far_bwd",
                         "stitched", "summary_misplaced", "missing_block_refs")}
        fails = tot["far_fwd"] + tot["far_bwd"] + tot["stitched"] + tot["summary_misplaced"]
        total_fail += fails
        print(f"\n== [{name}] papers={len(rows_out)} | chunks={tot['chunks']} "
              f"anchored={tot['anchored']} | 页码不一致={tot['page_mismatch']} "
              f"(标注早>3页 {tot['far_fwd']} / 标注晚>3页 {tot['far_bwd']}) | "
              f"拼块={tot['stitched']} | 概览错位={tot['summary_misplaced']} | "
              f"悬空块引用={tot['missing_block_refs']} {'❌' if fails else '✅'}")
        for r in sorted(rows_out, key=lambda x: -x["page_count"]):
            print(f"  {r['paper_id'][:22]:24s} 页{r['page_count']:>4} long={int(r['long_doc'])} "
                  f"chunks={r['chunks']:>5} 覆盖{r['coverage_pct']:>5.1f}% "
                  f"max页={r['index_max_page']:>3}/{r['body_max_page']:>3} "
                  f"不齐={r['page_mismatch']:>4} 早>{FAR_GAP}={r['far_fwd']:>3} "
                  f"晚>{FAR_GAP}={r['far_bwd']:>3} 拼={r['stitched']:>2} 概览错={r['summary_misplaced']:>2} "
                  f"| {r['title']}")
        if n_samples:
            agg: dict[str, list[str]] = {}
            for r in rows_out:
                for cat, items in r["samples"].items():
                    agg.setdefault(cat, []).extend(items)
            for cat, items in agg.items():
                if items:
                    print(f"  -- 样例[{cat}]（前 {n_samples}）")
                    for s in items[:n_samples]:
                        print(f"     {s}")
        report["dbs"][name] = {"totals": tot, "papers": rows_out}

    if json_out:
        Path(json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(json_out).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\nJSON → {json_out}")
    if gate:
        print(f"\nGATE: {'FAIL' if total_fail else 'PASS'}（far/拼块/概览错位合计 {total_fail}，必须为 0）")
        return 1 if total_fail else 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
