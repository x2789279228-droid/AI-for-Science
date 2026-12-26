#!/usr/bin/env python
"""V6 长文可验证写作评测：goldset_writing.json 10 个写作任务 → 写作流水（计划→合并
校验起草→一轮批量改写+本地复核→待核对迁移）。

两种模式（二选一，互斥）：
- --dry：校验金标 + 桩模型跑通流水（llm.chat / hybrid_search / 白名单全部打桩），
  **0 次真实调用**——验证金标结构、指标口径与流水完整性；数字全部是合成数据，
  只证明「能跑、口径对」，不代表真实质量（报告中 evidence_level 如实标注）。
- --live：真跑（隔离库：eval_gold._setup_isolation 先于 import app），由主控执行。
  统计每任务：LLM 调用数（qa_logs 增量，按 module/节归集）、时延 p50/最大、
  句子支撑率（正文口径）、待核对句数、要点覆盖率、每节状态、篇幅偏差；
  并用**未改动的 V1 总线路径**（llm_claims→verify_claims）对每节终稿做独立判卷
  （每节 +2 次调用的评测成本，与流水自身的合并校验调用分开计数）。

对照方针 V6 验收线逐条判定（结果写入 eval_writing.json 的 lines 判定表）。

用法：cd api && python scripts/eval_writing.py --out ../docs/acceptance/<dir> (--dry|--live)
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parents[2]
# 方针 V6 验收线（逐条判定写进报告；--dry 里凡是依赖真实 LLM 的线一律标「待真跑」）
LINES = {
    "unsupported_rate_indep_max": 0.10,   # 独立判卷未支持率 ≤0.10（--live 才有）
    "unsupported_rate_self_max": 0.05,    # 自检未支持率 ≤0.05（正文口径）
    "citation_coverage_min": 0.90,        # 引用覆盖 ≥0.90（正文论断有有效证据锚点比例）
    "invalid_citations_max": 0,           # 无效引用 0（终稿 [E#]/[R#] 全部有效）
    "evidence_ge3_ratio_min": 1.0,        # 每节证据 ≥3 条比例 100%
    "words_dev_max": 0.20,                # 篇幅目标 ±20%
    "section_calls_max": 3,               # 每节 LLM 调用 ≤3
    "section_latency_s_max": 30,          # 每节 ≤30s
    "task_latency_s_max": 300,            # 整篇 ≤5 分钟
}

_CJK = re.compile(r"[\u4e00-\u9fff]")


def word_count(text: str) -> int:
    """字数口径：CJK 字符逐个计 + 连续拉丁/数字串计一个词（与中英文混排稿一致）。"""
    cjk = len(_CJK.findall(text))
    latin = len(re.findall(r"[A-Za-z0-9][A-Za-z0-9\-]*", text))
    return cjk + latin


def validate_goldset(gold: dict) -> list[str]:
    """金标结构校验（两种模式都先跑）：必填字段 / 论文 id 形状 / 要点变体非空。"""
    errs: list[str] = []
    tasks = gold.get("tasks") or []
    if len(tasks) != 10:
        errs.append(f"任务数应为 10，实得 {len(tasks)}")
    seen_ids: set[str] = set()
    for t in tasks:
        tid = t.get("id") or ""
        if not tid or tid in seen_ids:
            errs.append(f"任务 id 缺失或重复：{tid!r}")
        seen_ids.add(tid)
        if not t.get("idea"):
            errs.append(f"{tid}: 缺 idea")
        papers = t.get("papers") or []
        if not (1 <= len(papers) <= 4):
            errs.append(f"{tid}: papers 应 1-4 篇，实得 {len(papers)}")
        for p in papers:
            if not re.fullmatch(r"p_[0-9a-f]{12}", str(p)):
                errs.append(f"{tid}: 论文 id 形状不对：{p}")
        if not (t.get("target_words") or 0) >= 100:
            errs.append(f"{tid}: target_words 缺失或过小")
        mc = t.get("must_cover") or []
        if not mc:
            errs.append(f"{tid}: 缺 must_cover")
        for i, pt in enumerate(mc):
            if isinstance(pt, dict) or not pt:
                errs.append(f"{tid}: must_cover[{i}] 应为非空列表（变体 OR）")
        if t.get("authored_by") != "agent(design)":
            errs.append(f"{tid}: authored_by 应如实为 agent(design)")
    return errs


def _body_text(sections: list[dict]) -> str:
    """正文口径：非 References 节的 content（不含待核对清单——那是移出正文的部分）。"""
    return "\n".join(s.get("content") or "" for s in sections
                     if s.get("title") != "References")


def _citation_stats(sections: list[dict], whitelist_size: int) -> dict:
    """句子级引用覆盖 + 终稿无效引用扫描（双口径都按节算）：
    - 句子引用覆盖：带 ≥1 个有效 [E#] 的正文句 / 正文句（有效 = 1..该节证据数，
      eid_map 是 1..N 顺序编号）；
    - 无效引用：[E#] 超该节证据包 + [R#] 超白名单（消毒后应恒 0——这里是对
      「消毒确实兜住了」的程序性复核，验收线「无效引用 0」）。"""
    from app.agents.copilot import _E_MARK, _R_MARK
    cited = total = 0
    invalid = 0
    for s in sections:
        txt = s.get("content") or ""
        veids = set(range(1, (s.get("evidence_count") or 0) + 1))
        vrefs = set(range(1, whitelist_size + 1))
        sents = [x for x in re.split(r"(?<=[。！？.!?])\s*|\n+", txt) if x.strip()]
        total += len(sents)
        cited += sum(1 for x in sents
                     if any(n in veids for n in (int(m) for m in _E_MARK.findall(x))))
        invalid += sum(1 for m in _E_MARK.finditer(txt) if int(m.group(1)) not in veids)
        invalid += sum(1 for m in _R_MARK.finditer(txt) if int(m.group(1)) not in vrefs)
    return {"cited": cited, "total": total, "invalid": invalid}


def _task_metrics(task: dict, out: dict, *, mode: str) -> dict:
    """一次任务的指标汇总（dry/live 共用口径）。out = draft_verified_sections 返回。"""
    sections = [s for s in out.get("sections") or [] if s.get("title") != "References"]
    body = _body_text(out.get("sections") or [])
    all_claims = [c for s in sections for c in (s.get("claims") or [])]
    body_claims = [c for c in all_claims if not c.get("pending_review")]
    n_sup = sum(1 for c in body_claims if c.get("status") == "supported")
    n_unsup = sum(1 for c in body_claims if c.get("status") == "unsupported")
    pending_n = sum(len(s.get("pending_review") or []) for s in sections)
    anchors = sum(1 for c in body_claims if c.get("support"))
    cstat = _citation_stats(sections, (out.get("references") or {}).get("whitelist_size") or 0)
    words = word_count(body)
    target = task.get("target_words") or 0
    blob = body.lower()
    covered = sum(1 for pt in (task.get("must_cover") or [])
                  if any(str(v).lower() in blob for v in pt))
    per_section = []
    for s in sections:
        cov = s.get("coverage") or {}
        per_section.append({
            "title": s.get("title"), "status": s.get("status"),
            "evidence_count": s.get("evidence_count"),
            "claims_n": cov.get("claims_n", 0), "supported_n": cov.get("supported_n", 0),
            "unsupported_n": cov.get("unsupported_n", 0),
            "needs_check_n": cov.get("needs_check_n", 0),
            "pending_review_n": len(s.get("pending_review") or []),
            "rewritten_n": cov.get("rewritten_n", 0),
            "llm_calls": (out.get("_calls_by_section") or {}).get(s.get("title"), 0),
            "latency_s": (out.get("_latency_by_section") or {}).get(s.get("title")),
        })
    return {
        "id": task["id"], "idea": task["idea"], "papers": task["papers"], "mode": mode,
        "plan_s": out.get("_plan_s"), "draft_s": out.get("_draft_s"),
        "total_s": round((out.get("_plan_s") or 0) + (out.get("_draft_s") or 0), 1),
        "llm_calls_total": out.get("_llm_calls", 0),
        "llm_calls_by_module": out.get("_calls_by_module") or {},
        "guardrails": out.get("guardrails") or [],
        "n_sections": len(sections),
        "section_status": {s.get("title"): s.get("status") for s in sections},
        "evidence_ge3": sum(1 for s in sections if (s.get("evidence_count") or 0) >= 3),
        "claims_body": len(body_claims), "supported_body": n_sup,
        "unsupported_body": n_unsup,
        "support_rate_body": round(n_sup / len(body_claims), 3) if body_claims else None,
        "unsupported_rate_body": round(n_unsup / len(body_claims), 3) if body_claims else None,
        "citation_coverage": round(anchors / len(body_claims), 3) if body_claims else None,
        "sentence_cited_rate": round(cstat["cited"] / cstat["total"], 3)
                               if cstat["total"] else None,
        "pending_review_n": pending_n,
        "pending_removed_n": sum(1 for s in sections for e in (s.get("pending_review") or [])
                                 if e.get("removed")),
        "words": words, "target_words": target,
        "words_dev": round(abs(words - target) / target, 3) if target else None,
        "must_cover_hit": covered, "must_cover_total": len(task.get("must_cover") or []),
        "must_cover_rate": round(covered / len(task["must_cover"]), 3)
                           if task.get("must_cover") else None,
        "invalid_citations": cstat["invalid"],
        "cross_section_marks": len((out.get("cross_section") or {}).get("marks") or []),
        "sections": per_section,
    }


def _run_task(task: dict, *, live: bool) -> tuple[dict, dict | None]:
    """跑单任务：writing_plan → draft_verified_sections。
    dry：桩模型 + 桩检索 + 桩白名单（计数器随桩走）；live：隔离库真实检索/白名单/LLM，
    调用数从 qa_logs 审计前缀归集（起草/校验/改写的 audit_prompt 都带 idea 前缀）。"""
    import app.agents.copilot as cp

    t0 = time.time()
    plan = cp.writing_plan(task["idea"], task["papers"], sections=task.get("sections"),
                           target_words=task.get("target_words"))
    plan_s = round(time.time() - t0, 1)

    lat: dict[str, float] = {}
    cur = {"name": None, "t0": None}

    def prog(name: str) -> None:
        now = time.time()
        if cur["name"]:
            key = cur["name"].split("·")[0]   # 「X·改写」并回 X 节（改写属于该节耗时）
            lat[key] = round(lat.get(key, 0.0) + now - cur["t0"], 1)
        cur["name"], cur["t0"] = name, now

    t1 = time.time()
    out = cp.draft_verified_sections(task["idea"], task["papers"], plan["sections"],
                                     target_words=task.get("target_words"),
                                     progress=prog)
    draft_s = round(time.time() - t1, 1)
    if cur["name"]:
        lat[cur["name"].split("·")[0]] = round(
            lat.get(cur["name"].split("·")[0], 0.0) + time.time() - cur["t0"], 1)
    out["_plan_s"], out["_draft_s"] = plan_s, draft_s
    out["_latency_by_section"] = lat
    if out.get("error"):
        return {"id": task["id"], "error": out["error"], "plan_s": plan_s}, None

    if live:
        from app import db
        pref = task["idea"][:60]
        qrows = db.query("SELECT question FROM qa_logs WHERE question LIKE ?",
                         (f"{pref}%",))
        out["_llm_calls"] = len(qrows)
        by_sec: dict[str, int] = {}
        for r in qrows:
            q = r["question"] or ""
            rest = q[len(pref):]
            if rest.startswith("/"):
                by_sec[rest[1:].split("/")[0]] = by_sec.get(rest[1:].split("/")[0], 0) + 1
        out["_calls_by_section"] = by_sec
        out["_calls_by_module"] = {"total_via_qa_logs": len(qrows)}
    else:
        calls = getattr(cp, "_dry_calls", None) or {}
        out["_llm_calls"] = calls.get("n", 0)
        out["_calls_by_module"] = dict(calls.get("by_module") or {})
        out["_calls_by_section"] = dict(calls.get("by_section") or {})
    return out, plan


def main() -> int:
    ap = argparse.ArgumentParser(description="V6 长文可验证写作评测（10 任务设计金标）")
    ap.add_argument("--goldset", default=str(Path(__file__).resolve().parent /
                                              "goldset_writing.json"))
    ap.add_argument("--out", required=True)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry", action="store_true", help="校验金标 + 桩模型跑通流水（0 次真实调用）")
    mode.add_argument("--live", action="store_true", help="真跑（隔离库；由主控执行）")
    ap.add_argument("--no-independent", action="store_true",
                    help="live 模式跳过独立判卷（省每节 2 次调用；默认开启判卷）")
    args = ap.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    gold = json.loads(Path(args.goldset).read_text(encoding="utf-8"))
    errs = validate_goldset(gold)
    if errs:
        print("金标校验失败：")
        for e in errs:
            print("  -", e)
        return 2
    print(f"金标校验通过：{len(gold['tasks'])} 任务，authored_by={gold.get('evidence_level', '')[:40]}…")

    if args.live:
        # 隔离库必须在导入任何 app 模块之前就位（config 首次导入读 env）
        import eval_gold
        eval_gold._setup_isolation(out_dir)
    else:
        # dry：数据目录指向一次性临时目录（流水不依赖真实语料——检索/白名单全打桩）
        import os
        import tempfile
        os.environ["SCHOLAR_DATA_DIR"] = str(Path(tempfile.mkdtemp()) / "eval_writing_dry")

    from app import db
    db.init_db()
    import app.agents.copilot as cp

    if args.dry:
        _install_dry_stubs(cp, gold)

    rows: list[dict] = []
    indep_rows: list[dict] = []
    for task in gold["tasks"]:
        print(f"  [{task['id']}] {task['idea'][:36]}…", flush=True)
        if args.dry:
            # 桩计数器按任务归零（否则跨任务累积，每节调用数线就失真了）
            cp._dry_calls.update(n=0, by_module={}, by_section={}, cur="")
        out, plan = _run_task(task, live=args.live)
        if out.get("error"):
            rows.append(out)
            print(f"    ✗ error: {out['error']}", flush=True)
            continue
        m = _task_metrics(task, out, mode="live" if args.live else "dry")
        rows.append(m)
        # 每节终稿存档（人工查看 3 份产物的素材；文件名带任务 id）
        (out_dir / f"draft_{task['id']}.md").write_text(
            out.get("content_md") or "", encoding="utf-8")
        if args.live and not args.no_independent:
            indep = _judge_independent(task, plan, out)
            indep_rows.append(indep)
            m["unsupported_rate_indep"] = indep["unsupported_rate"]
            m["llm_calls_indep"] = indep["llm_calls"]
        print(f"    调用 {m['llm_calls_total']} · {m['total_s']}s · 正文 {m['words']}字"
              f"（目标 {m['target_words']}±20%）· 支撑率 {m['support_rate_body']}"
              f" · 待核对 {m['pending_review_n']} · 要点 {m['must_cover_hit']}"
              f"/{m['must_cover_total']} · 引用覆盖 {m['citation_coverage']}", flush=True)

    report = _build_report(gold, rows, indep_rows, live=bool(args.live))
    dest = out_dir / "eval_writing.json"
    dest.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n已写出 {dest}")
    _print_lines(report)
    return 0


# ---------- dry 桩（0 次真实调用；计数器随桩走） ----------

def _install_dry_stubs(cp, gold: dict) -> None:
    """dry 专用：llm.chat（按 module 生成确定性文本）/ available / hybrid_search /
    build_reference_whitelist 全部打桩；计数器挂在 cp 模块上供 _run_task 读取。"""
    import json as _json
    import re as _re

    from app.llm import client as llm

    calls = {"n": 0, "by_module": {}, "by_section": {}, "cur": ""}
    cp._dry_calls = calls   # type: ignore[attr-defined] —— dry 模式专用计数器

    def fake_chat(messages, **kwargs):
        module = kwargs.get("module", "")
        calls["n"] += 1
        calls["by_module"][module] = calls["by_module"].get(module, 0) + 1
        content = messages[-1]["content"]
        if module == "copilot_plan":
            secs = _re.findall(r"章节：(.+)", content)
            titles = [t for t in (secs[0].split("、") if secs else []) if t]
            return {"text": _json.dumps({
                "perspectives": ["桩视角：证据综合", "桩视角：方法对比"],
                "sections": [{"title": t, "questions": [f"桩子问题：{t} 要点"]}
                             for t in titles]}, ensure_ascii=False)}
        if module == "copilot_writing_v6":
            sec = ""
            for ln in content.splitlines():
                if ln.startswith("章节："):
                    sec = ln.split("：", 1)[1].strip()
                    break
            calls["cur"] = sec   # 同节后续 check/rewrite 调用按节归集（单线程顺序执行）
            calls["by_section"][sec] = calls["by_section"].get(sec, 0) + 1
            return {"text": (f"{sec} 章节：transformer attention 是可扩展的结构 [E1]。"
                             "它把序列映射为表示 [E2]。This yields 8 NVIDIA P100 GPUs [E1]。"
                             "掩码语言模型 预训练 用于 BERT [E3]。"
                             "The moon is made of green cheese [E2]。"
                             "未检索到 相关的 量子 读数。")}
        if module in ("copilot_writing_check", "copilot_writing_rewrite"):
            cur_sec = calls.get("cur") or ""
            calls["by_section"][cur_sec] = calls["by_section"].get(cur_sec, 0) + 1
            if module == "copilot_writing_check":
                draft = content.split("<draft>", 1)[-1].split("</draft>", 1)[0]
                specs = []
                for i, sent in enumerate(s for s in
                                         _re.split(r"(?<=[。！？.!?])\s*", draft) if s.strip()):
                    txt = _re.sub(r"\[E\d+\]", "", sent).strip() or sent
                    low = txt.lower()
                    sup = ("no" if ("量子" in txt or "moon" in low or "cheese" in low)
                           else "yes")
                    specs.append({"text": txt, "evidence_ids": [1 + i % 3],
                                  "quote": "transformer attention", "support": sup})
                return {"text": _json.dumps({"claims": specs}, ensure_ascii=False)}
            n = len([ln for ln in content.splitlines() if ln.startswith("- ")])
            # 桩改写句不带 [E#] → 本地复核不过 → 走待核对迁移（把 D1 路径也跑通）
            return {"text": "\n".join("- 保守改写句：该断言改写后仍无直接引文支撑。"
                                      for _ in range(n))}
        return {"text": ""}

    llm.chat = fake_chat   # type: ignore[assignment] —— dry 模式全局桩
    llm.available = lambda: True   # type: ignore[assignment]
    cp.hybrid_search = lambda pids, q, top_k=5: {"hits": [   # type: ignore[assignment]
        {"paper_id": pids[i % max(1, len(pids))], "chunk_id": f"{pids[0][:6]}_{q[:8]}_{i}",
         "text": f"transformer attention evidence {i}: the model was trained on "
                 f"8 NVIDIA P100 GPUs with masked language model pre-training.",
         "page": i, "section_path": "Method"} for i in range(4)]}
    cp.build_reference_whitelist = lambda paper_ids: [   # type: ignore[assignment]
        {"ref_id": i + 1, "title": f"Stub Reference {i} (dry)", "year": 2024 - i,
         "authors": "", "venue": "", "arxiv_id": "", "doi": "", "missing_fields": []}
        for i in range(6)]


# ---------- live 独立判卷 ----------

def _judge_independent(task: dict, plan: dict, out: dict) -> dict:
    """未改动 V1 总线（llm_claims→verify_claims）对每节终稿重判。
    证据取该节计划里的 evidence（与流水同一证据包口径）；每节 +2 次调用
    （评测成本，与流水自身的调用分开计数，不混入流水调用数）。"""
    from app.verification import bus as verification_bus
    by_title = {p["title"]: p for p in plan["sections"]}
    tot = unsup = 0
    judged = 0
    per_sec: dict[str, float | None] = {}
    for s in out.get("sections") or []:
        if s.get("title") == "References" or s.get("status") != "done":
            continue
        hits = (by_title.get(s["title"]) or {}).get("evidence") or []
        if not hits:
            per_sec[s["title"]] = None
            continue
        res = verification_bus.verify_artifact("answer", s.get("content") or "", hits)
        judged += 1
        body_claims = [c for c in res.claims if not c.get("pending_review")]
        n = len(body_claims)
        bad = sum(1 for c in body_claims if c.get("status") == "unsupported")
        tot += n
        unsup += bad
        per_sec[s["title"]] = round(bad / n, 3) if n else None
    return {"task": task["id"], "claims": tot, "unsupported": unsup,
            "unsupported_rate": round(unsup / tot, 3) if tot else None,
            "per_section": per_sec, "llm_calls": 2 * judged}


# ---------- 汇总与验收线判定 ----------

def _build_report(gold: dict, rows: list[dict], indep_rows: list[dict],
                  live: bool) -> dict:
    ok_rows = [r for r in rows if not r.get("error")]
    lat_all = [r["total_s"] for r in ok_rows if r.get("total_s") is not None]
    sec_lat = [s["latency_s"] for r in ok_rows for s in r.get("sections", [])
               if s.get("latency_s") is not None]
    sec_calls = [s["llm_calls"] for r in ok_rows for s in r.get("sections", [])
                 if s.get("llm_calls") is not None]

    def _agg(key: str) -> float | None:
        vals = [r[key] for r in ok_rows if r.get(key) is not None]
        return round(sum(vals) / len(vals), 3) if vals else None

    ev_level = ("真实跑批（隔离库）：流水指标来自 qa_logs 审计与产物统计；独立判卷复用"
                "未改动的 V1 总线路径——goldset 证据等级 agent(design)（设计标签，"
                "人工复核栏为空）" if live else
                "合成（桩模型）：--dry 只验证金标结构与流水口径，0 次真实调用，"
                "以下数字不代表真实质量")
    report = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "mode": "live" if live else "dry",
        "goldset": gold.get("version"),
        "evidence_level": ev_level,
        "n_tasks": len(gold["tasks"]),
        "n_ok": len(ok_rows),
        "n_error": len(rows) - len(ok_rows),
        "llm_calls_total": sum(r.get("llm_calls_total") or 0 for r in ok_rows)
                          + sum(r.get("llm_calls_indep") or 0 for r in ok_rows),
        "latency": {"task_p50_s": round(statistics.median(lat_all), 1) if lat_all else None,
                    "task_max_s": round(max(lat_all), 1) if lat_all else None,
                    "section_p50_s": round(statistics.median(sec_lat), 1) if sec_lat else None,
                    "section_max_s": round(max(sec_lat), 1) if sec_lat else None},
        "agg": {"support_rate_body_avg": _agg("support_rate_body"),
                "unsupported_rate_body_avg": _agg("unsupported_rate_body"),
                "unsupported_rate_indep_avg": _agg("unsupported_rate_indep"),
                "citation_coverage_avg": _agg("citation_coverage"),
                "sentence_cited_rate_avg": _agg("sentence_cited_rate"),
                "must_cover_rate_avg": _agg("must_cover_rate"),
                "pending_review_total": sum(r.get("pending_review_n") or 0 for r in ok_rows),
                "pending_removed_total": sum(r.get("pending_removed_n") or 0 for r in ok_rows),
                "words_dev_avg": _agg("words_dev"),
                "evidence_ge3_ratio": round(sum(1 for r in ok_rows
                                                if r["evidence_ge3"] == r["n_sections"])
                                            / max(1, len(ok_rows)), 3)},
        "lines": dict(LINES),
        "rows": rows,
        "independent_judge": indep_rows or None,
    }
    # 验收线逐条判定
    agg = report["agg"]
    is_dry = not live
    def _judge(name: str, val, ok: bool, dry_pending: bool = False) -> None:
        report[f"line_{name}"] = ("待真跑" if (is_dry and dry_pending)
                                  else ("达标" if ok else "未达标"))
    u_body = agg.get("unsupported_rate_body_avg")
    _judge("self_unsupported_le_0.05", u_body,
           u_body is not None and u_body <= LINES["unsupported_rate_self_max"])
    cov = agg.get("citation_coverage_avg")
    _judge("citation_coverage_ge_0.90", cov,
           cov is not None and cov >= LINES["citation_coverage_min"])
    inv = sum(r.get("invalid_citations") or 0 for r in ok_rows)
    _judge("invalid_citations_eq_0", inv, inv <= LINES["invalid_citations_max"])
    eg3 = agg.get("evidence_ge3_ratio")
    _judge("evidence_ge3_ratio_eq_1.0", eg3,
           eg3 is not None and eg3 >= LINES["evidence_ge3_ratio_min"])
    wd = agg.get("words_dev_avg")
    # 篇幅取决于真实 LLM 输出长度，dry 的桩稿不具代表性 → 待真跑
    _judge("words_within_20pct", wd, wd is not None and wd <= LINES["words_dev_max"],
           dry_pending=True)
    mc = agg.get("must_cover_rate_avg")
    report["line_must_cover"] = f"{mc}（设计要点命中率，参考项非门禁）"
    sc = max(sec_calls) if sec_calls else None
    # 每节调用数是流水结构属性（桩计数=真实分派次数），dry 也可判；时延只有 live 才有意义
    _judge("section_calls_le_3", sc, sc is not None and sc <= LINES["section_calls_max"])
    sl = sec_lat and max(sec_lat)
    tl = lat_all and max(lat_all)
    _judge("section_latency_le_30s", sl, bool(sl and sl <= LINES["section_latency_s_max"]),
           dry_pending=True)
    _judge("task_latency_le_300s", tl, bool(tl and tl <= LINES["task_latency_s_max"]),
           dry_pending=True)
    u_indep = agg.get("unsupported_rate_indep_avg")
    _judge("indep_unsupported_le_0.10", u_indep,
           u_indep is not None and u_indep <= LINES["unsupported_rate_indep_max"],
           dry_pending=True)
    report["resume_line"] = ("断点续跑（字节一致 + 已完成节 0 次 LLM）由单测覆盖："
                             "tests/test_writing_resume.py::test_kill_at_section3_resume_"
                             "keeps_first_two_sections（本地执行，非本脚本口径）")
    report["human_review_line"] = "人工看 3 份产出（结构/连贯/有据/有用 ≥3/5）：待人工——draft_*.md 已存档供评阅"
    return report


def _print_lines(report: dict) -> None:
    keys = [k for k in report if k.startswith("line_")]
    print("验收线判定：")
    for k in sorted(keys):
        print(f"  {k[5:]:32} {report[k]}")


if __name__ == "__main__":
    sys.exit(main())
