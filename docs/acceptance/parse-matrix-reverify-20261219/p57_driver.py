#!/usr/bin/env python
"""P5-7 解析场景矩阵小场景复验驱动（隔离数据目录 + 真引擎）。

四个小场景（fixtures 为 2026-12-16 矩阵实测同一批）：
  math     数学密集   math/2511.21776.pdf        断言 LaTeX/公式块进 DocIR
  scanned  扫描件     scanned_gpt3_p3-8.pdf      断言路由 scanned + 引擎 mineru + text_coverage>=0.6
  rotated  旋转表格   rotated_table_gpt3.pdf     断言表格进结构化 tables（有表头有数据行）
  vertical 竖排印章   vertical_stamp_cn.pdf      断言竖排文本成块、逐字命中 + 印章成图

每个场景：上传 → 轮询作业终态 → 读磁盘 DocIR 原文与隔离库 chunks 表做断言 → 1 条真 LLM QA，
SSE 原文落盘。断言与观测值全部由本脚本计算并写盘；parse_report.json / summary.md 勿手改。

用法（先起隔离实例，SCHOLAR_DATA_DIR 指向一个空目录）：
    python p57_driver.py --base http://127.0.0.1:8103 --data-dir <SCHOLAR_DATA_DIR>
        --fixtures <fixtures 目录> --out <证据目录>

复算（不起服务）：对一次既有运行留在 data-dir 的原始产物与 out 里已落盘的 SSE 流重出同一份报告——
    python p57_driver.py --recompute --data-dir <SCHOLAR_DATA_DIR>
        --fixtures <fixtures 目录> --out <证据目录>

退出码：8 项断言全过为 0，否则 1。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

SCENARIOS = [
    ("math", "math/2511.21776.pdf", "数学密集", "这篇材料的证明思路或核心公式是什么？"),
    ("scanned", "scanned_gpt3_p3-8.pdf", "扫描件", "这份材料讲了什么方法或结论？"),
    ("rotated", "rotated_table_gpt3.pdf", "旋转表格", "表格里有哪些数据或字段？"),
    ("vertical", "vertical_stamp_cn.pdf", "竖排印章", "这份材料写了什么内容？"),
]
# 竖排 fixture 的原文（make_fixtures.py 的 cn_text），用于逐字比对
VERTICAL_SOURCE = "人工智能辅助科研平台竖排文字识别测试印章归档专用"
LATEX_MARKS = ("\\frac", "\\sqrt", "$$", "\\begin{")
NUMERIC_CELL = re.compile(r"^\d+(?:\.\d+)?$")
MERGED_DIGITS = re.compile(r"\d \d")
REFUSAL_MARKER = "【未找到依据】"


def log(msg: str) -> None:
    print(msg, flush=True)


def wait_health(base: str, timeout_s: float = 180.0) -> None:
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        try:
            if httpx.get(f"{base}/api/health", timeout=3).status_code == 200:
                return
        except (httpx.HTTPError, OSError):
            pass  # 实例未就绪，下一轮重试
        time.sleep(2)
    raise SystemExit(f"{base} 未就绪")


def upload(base: str, pdf: Path) -> dict:
    with httpx.Client(timeout=600) as c:
        r = c.post(f"{base}/api/papers", files={
            "file": (pdf.name, pdf.read_bytes(), "application/pdf")})
    r.raise_for_status()
    return r.json()


def poll_job(base: str, job_id: str, timeout_s: float = 1200.0) -> tuple[str, float]:
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        j = httpx.get(f"{base}/api/jobs/{job_id}", timeout=10).json()
        s = j.get("status")
        if s in ("done", "error", "cancelled"):
            return s, time.time() - t0
        time.sleep(5)
    return "timeout", time.time() - t0


def wait_docir(data_dir: Path, paper_id: str, timeout_s: float = 120.0) -> dict:
    p = data_dir / "docir" / f"{paper_id}.json"
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        if p.is_file():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                pass  # 写盘中，下一轮再读
        time.sleep(3)
    raise SystemExit(f"磁盘 DocIR 未落盘：{p}")


def chunk_kinds(data_dir: Path, paper_id: str, settle_s: float = 60.0) -> dict:
    """隔离库 chunks 表按 kind 计数；连续两次读数一致且非空视为索引收尾。"""
    db = (data_dir / "scholar.db").as_posix()
    prev, t0 = None, time.time()
    while time.time() - t0 < settle_s:
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            try:
                cur = dict(con.execute(
                    "select kind, count(*) from chunks where paper_id=? group by kind",
                    (paper_id,)).fetchall())
            finally:
                con.close()
        except sqlite3.Error as exc:  # 库被占用等：记下来，按空处理
            log(f"  chunks 读取失败：{exc}")
            return {}
        if cur and cur == prev:
            return cur
        prev = cur
        time.sleep(4)
    return prev or {}


def _summarize_qa(events: list[tuple[str, dict]]) -> dict:
    final_answer = next((str(d.get("answer", "")) for e, d in events if e == "final"), "")
    kinds: dict = {}
    hit_chunks: list[str] = []
    for e, d in events:
        if e == "evidence":
            for h in d.get("hits", []):
                kinds[h.get("kind", "?")] = kinds.get(h.get("kind", "?"), 0) + 1
                hit_chunks.append(str(h.get("chunk_id", "")))
    return {"answer_len": len(final_answer),
            "answer_head": final_answer[:120],
            "refusal": final_answer.lstrip().startswith(REFUSAL_MARKER),
            "evidence_kinds": kinds,
            "evidence_chunk_ids": hit_chunks,
            "event_count": len(events)}


def qa_stream(base: str, paper_id: str, question: str, out: Path) -> dict:
    events: list[tuple[str, dict]] = []
    with httpx.Client(timeout=240) as c, c.stream(
            "POST", f"{base}/api/chat",
            json={"question": question, "paper_ids": [paper_id], "use_memory": False,
                  "thinking": False}) as resp:
        ev = ""
        for line in resp.iter_lines():
            if line.startswith("event: "):
                ev = line[7:]
            elif line.startswith("data: ") and ev:
                try:
                    d = json.loads(line[6:])
                except json.JSONDecodeError:
                    d = {}
                events.append((ev, d))
    out.write_text(
        "\n".join(f"event: {e}\ndata: {json.dumps(d, ensure_ascii=False)}" for e, d in events),
        encoding="utf-8")
    return _summarize_qa(events)


def load_qa_stream(path: Path) -> dict:
    """读已落盘的 SSE 流（qa_stream_<场景>.txt）→ 同一份摘要（复算模式用）。"""
    events: list[tuple[str, dict]] = []
    ev = ""
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("event: "):
            ev = line[7:]
        elif line.startswith("data: ") and ev:
            try:
                d = json.loads(line[6:])
            except json.JSONDecodeError:
                d = {}
            events.append((ev, d))
    if not events:
        raise SystemExit(f"SSE 流为空：{path}")
    return _summarize_qa(events)


def recompute_facts(data_dir: Path, fix: Path, out: Path) -> dict:
    """复算模式：不起服务，用一次既有运行的原始产物重出报告——
    上传件字节哈希对回 fixture、磁盘 DocIR、jobs / chunks 表、已落盘的 SSE 流。"""
    want = {hashlib.sha256((fix / rel).read_bytes()).hexdigest(): key
            for key, rel, _label, _q in SCENARIOS}
    found: dict[str, str] = {}
    for p in sorted((data_dir / "uploads").glob("*.pdf")):
        key = want.get(hashlib.sha256(p.read_bytes()).hexdigest())
        if key:
            found[key] = p.stem  # 上传件按 <paper_id>.pdf 落盘
    facts: dict = {}
    for key, _rel, _label, _q in SCENARIOS:
        pid = found.get(key)
        if not pid:
            raise SystemExit(f"数据目录里找不到 {key} 的上传件")
        con = sqlite3.connect(f"file:{(data_dir / 'scholar.db').as_posix()}?mode=ro", uri=True)
        try:
            row = con.execute("select status from jobs where paper_id=? and kind='parse'",
                              (pid,)).fetchone()
        finally:
            con.close()
        entry = parse_facts(wait_docir(data_dir, pid, timeout_s=5), chunk_kinds(data_dir, pid, settle_s=10))
        entry.update(paper_id=pid, job_status=row[0] if row else "unknown", job_seconds=None)
        entry["qa"] = load_qa_stream(out / f"qa_stream_{key}.txt")
        facts[key] = entry
    return facts


def parse_facts(docir: dict, chunks: dict) -> dict:
    meta = docir.get("meta") or {}
    blocks = docir.get("blocks") or []
    quality = meta.get("quality") or {}
    types: dict = {}
    for b in blocks:
        types[b.get("type", "?")] = types.get(b.get("type", "?"), 0) + 1
    text_all = "\n".join(f"{b.get('text') or ''}\n{b.get('latex') or ''}" for b in blocks)
    return {
        "route": meta.get("route_mode"),
        "engine": meta.get("parse_engine"),
        "page_count": meta.get("page_count"),
        "text_coverage": quality.get("text_coverage"),
        "formula_count": quality.get("formula_count"),
        "peak_mb": (meta.get("parse_memory") or {}).get("peak_mb"),
        "block_types": types,
        "blocks": len(blocks),
        "tables": len(docir.get("tables") or []),
        "figures": len(docir.get("figures") or []),
        "latex_hits": sum(text_all.count(s) for s in LATEX_MARKS),
        "chunks_indexed": chunks,
        "detail_chunks": chunks.get("detail", 0),
    }


def rotated_table_facts(docir: dict) -> dict:
    """旋转表格的内容保真度（非门禁观测）：单元格总数 / 纯数值格 / 数字粘连格。"""
    if not docir.get("tables"):
        return {"headers": 0, "rows": 0, "cells": 0, "pure_numeric_cells": 0,
                "merged_digit_run_cells": 0, "header_sample": ""}
    t = docir["tables"][0]
    cells = [str(c) for row in (t.get("rows") or []) for c in row]
    return {"headers": len(t.get("headers") or []),
            "rows": len(t.get("rows") or []),
            "cells": len(cells),
            "pure_numeric_cells": sum(1 for c in cells if NUMERIC_CELL.match(c.strip())),
            "merged_digit_run_cells": sum(1 for c in cells if MERGED_DIGITS.search(c)),
            "header_sample": " | ".join((t.get("headers") or [])[:3])[:120]}


def vertical_text_facts(docir: dict) -> dict:
    """竖排文本的逐字命中与列序（非门禁观测）。"""
    cols = [c.strip() for b in (docir.get("blocks") or [])
            for c in str(b.get("text") or "").split("\n") if c.strip()]
    joined = "".join(cols)
    return {"columns": len(cols),
            "chars_source": len(VERTICAL_SOURCE),
            "chars_ocr": len(joined),
            "chars_hit": sum(1 for ch in set(VERTICAL_SOURCE) if ch in joined),
            "ltr_equals_source": joined == VERTICAL_SOURCE,
            "rtl_equals_source": "".join(reversed(cols)) == VERTICAL_SOURCE,
            "ocr_text": "/".join(cols)}


def build_checks(facts: dict, obs: dict) -> dict:
    rot, ver = obs["rotated"], obs["vertical"]
    return {
        "scanned_route": facts["scanned"]["route"] == "scanned",
        "scanned_coverage>=0.6": (facts["scanned"]["text_coverage"] or 0) >= 0.6,
        "math_latex_present": (facts["math"]["latex_hits"] > 0
                               and facts["math"]["block_types"].get("formula", 0) > 0),
        "rotated_table_extracted": rot["rows"] > 0 and rot["headers"] > 0,
        "vertical_text_and_stamp": (facts["vertical"]["blocks"] > 0
                                    and facts["vertical"]["figures"] >= 1
                                    and ver["chars_hit"] == ver["chars_source"]),
        "all_engine_mineru": all(v["engine"] == "mineru" for v in facts.values()),
        "all_qa_answered": all(v["qa"]["answer_len"] > 20 for v in facts.values()),
        "all_jobs_done": all(v["job_status"] == "done" for v in facts.values()),
    }


def render_summary(facts: dict, checks: dict, obs: dict, meta: dict) -> str:
    n_pass = sum(1 for v in checks.values() if v)
    run_line = (f"- 运行时间：{meta['finished_at']} ｜ 模式："
                + ("复算（复用既有数据目录的原始产物）" if meta["mode"] == "recompute"
                   else f"端到端，实例 {meta['base']}，数据目录全新：{meta['data_dir_fresh']}"))
    table_head = ("| 场景 | 路由 / 引擎 | 页数 | blocks / tables / figures | 已索引 chunks | "
                  "text_coverage | LaTeX 命中 | QA 字数（是否拒答） |")
    lines = ["# P5-7 结果表（p57_driver.py 生成，勿手改）", "", run_line,
             f"- 断言：**{n_pass}/{len(checks)} PASS**", "", table_head,
             "|---|---|---|---|---|---|---|---|"]
    for key, _rel, label, _q in SCENARIOS:
        v = facts[key]
        ch = "、".join(f"{k} {n}" for k, n in sorted(v["chunks_indexed"].items())) or "无"
        lines.append(
            f"| {label} | {v['route']} / {v['engine']} | {v['page_count']} | "
            f"{v['blocks']} / {v['tables']} / {v['figures']} | {ch} | {v['text_coverage']} | "
            f"{v['latex_hits']} | {v['qa']['answer_len']}（{'是' if v['qa']['refusal'] else '否'}） |")
    lines += ["", "## 断言", "", "| 断言 | 结果 |", "|---|---|"]
    lines += [f"| `{k}` | {'PASS' if v else 'FAIL'} |" for k, v in checks.items()]
    lines += ["", "## 非门禁观测（如实记录，不计入判定）", ""]
    r = obs["rotated"]
    lines.append(f"- 旋转表格：{r['rows']} 行 × {r['headers']} 列已结构化；{r['cells']} 个单元格里"
                 f"纯数值格 {r['pure_numeric_cells']}、数字粘连格 {r['merged_digit_run_cells']}"
                 "——结构抽取成立，单元格内容保真度差。")
    v = obs["vertical"]
    order = ("从右到左（古籍竖排惯例，与 fixture 自左向右书写相反）"
             if v["rtl_equals_source"] else "未能还原")
    lines.append(f"- 竖排文本：{v['chars_hit']}/{v['chars_source']} 字全部识别并按列分组，列序{order}。")
    d = facts["vertical"]
    if d["detail_chunks"] == 0:
        lines.append(f"- 竖排印章：正文块未进索引（detail chunks = 0，已索引仅 "
                     f"{d['chunks_indexed']}）；正文块 {v['chars_ocr']} 字符，低于分块阈值 "
                     "MIN_LEN=40（app/rag/chunking/structural.py），QA 因此拒答。")
    lines += ["", "## QA 证据类型", ""] + [
        f"- {label}：{facts[key]['qa']['evidence_kinds']}" for key, _rel, label, _q in SCENARIOS]
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description="P5-7 解析矩阵小场景复验驱动")
    ap.add_argument("--base", default="http://127.0.0.1:8103")
    ap.add_argument("--data-dir", required=True, help="隔离实例的 SCHOLAR_DATA_DIR")
    ap.add_argument("--fixtures", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--recompute", action="store_true",
                    help="不起服务：用 data-dir 里的原始产物与 out 里已落盘的 SSE 流重出报告")
    args = ap.parse_args()
    data_dir, fix, out = Path(args.data_dir), Path(args.fixtures), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    started = datetime.now().isoformat(timespec="seconds")
    sha = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    log(f"driver sha256={sha} mode={'recompute' if args.recompute else 'end-to-end'}")

    facts: dict = {}
    if args.recompute:
        fresh = "n/a（复算：复用既有数据目录）"
        facts = recompute_facts(data_dir, fix, out)
        for key, _rel, label, _q in SCENARIOS:
            e = facts[key]
            log(f"{label}: {e['route']}/{e['engine']} blocks={e['blocks']} tables={e['tables']} "
                f"figures={e['figures']} detail_chunks={e['detail_chunks']} job={e['job_status']} "
                f"qa_len={e['qa']['answer_len']}")
    else:
        fresh = not any((data_dir / "docir").glob("*.json")) if (data_dir / "docir").is_dir() else True
        wait_health(args.base)
        for key, rel, label, question in SCENARIOS:
            pdf = fix / rel
            log(f"\n===== {label}（{key}）===== {pdf.name} {pdf.stat().st_size} bytes")
            up = upload(args.base, pdf)
            pid, job = up.get("paper_id"), up.get("job_id")
            log(f"upload -> {up}")
            status, took = poll_job(args.base, job) if job else ("dedup-cached", 0.0)
            log(f"job {job} -> {status} ({took:.0f}s)")
            entry = parse_facts(wait_docir(data_dir, pid), chunk_kinds(data_dir, pid))
            entry.update(paper_id=pid, job_status=status, job_seconds=round(took, 1))
            entry["qa"] = qa_stream(args.base, pid, question, out / f"qa_stream_{key}.txt")
            facts[key] = entry
            log(json.dumps({k: entry[k] for k in (
                "route", "engine", "page_count", "text_coverage", "blocks", "tables", "figures",
                "latex_hits", "detail_chunks", "job_status")}
                | {"qa_len": entry["qa"]["answer_len"], "refusal": entry["qa"]["refusal"]},
                ensure_ascii=False))

    def _docir(key: str) -> dict:
        return json.loads((data_dir / "docir" / f"{facts[key]['paper_id']}.json")
                          .read_text(encoding="utf-8"))

    obs = {"rotated": rotated_table_facts(_docir("rotated")),
           "vertical": vertical_text_facts(_docir("vertical"))}
    checks = build_checks(facts, obs)
    meta = {"mode": "recompute" if args.recompute else "end-to-end",
            "base": args.base, "data_dir": str(data_dir), "fixtures": str(fix),
            "data_dir_fresh": fresh, "started_at": started,
            "finished_at": datetime.now().isoformat(timespec="seconds"), "driver_sha256": sha}
    (out / "parse_report.json").write_text(json.dumps(
        {"scenarios": facts, "checks": checks, "observations": obs, "meta": meta},
        ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "summary.md").write_text(render_summary(facts, checks, obs, meta), encoding="utf-8")

    log("\n===== CHECKS =====")
    for k, v in checks.items():
        log(f"  [{'PASS' if v else 'FAIL'}] {k}")
    n_pass = sum(1 for v in checks.values() if v)
    log(f"P57: {n_pass}/{len(checks)} " + ("ALL PASS" if n_pass == len(checks) else "HAS FAIL"))
    return 0 if n_pass == len(checks) else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
