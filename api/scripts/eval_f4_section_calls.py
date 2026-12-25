#!/usr/bin/env python
"""F4 注意事项的实测：写作（V6）每节 LLM 调用数。

方案 V6 写「每节 LLM 调用 ≤3」。现在每节的结构是「起草 → 抽取论断 → 判卷 → 未支持句定向改写
（最多 2 轮，每轮改写 + 重新校验）」，大概率超。这里只实测并如实记录，不改口径、不砍校验。

做法：隔离库（与 eval_gold 同一套：data-real 复制到 <out>/_isolated/，SCHOLAR_DATA_DIR 指过去），
给 LLM 客户端的 chat 调用包一层计数（按 module 归类、按当前节归属），copilot.writing_plan 出提纲和
证据池，copilot.draft_verified_sections 起草默认 6 节。progress 回调标出每节起点。

用法：cd api && python scripts/eval_f4_section_calls.py --out ../docs/acceptance/<round>/f4_section_calls
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import uuid
from collections import Counter
from pathlib import Path

API_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(API_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))


def _git(*a: str) -> str:
    try:
        return subprocess.check_output(["git", *a], cwd=API_DIR.parent, text=True,
                                       stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def main() -> int:
    ap = argparse.ArgumentParser(description="F4：写作每节 LLM 调用数实测")
    ap.add_argument("--out", default=str(API_DIR.parent / "docs" / "acceptance"
                                         / "vfix-round1-20261225" / "f4_section_calls"))
    ap.add_argument("--src", default=r"D:\传智杯\scholar-agent\data-real", help="data-real 目录（只读源）")
    ap.add_argument("--idea", default="高效注意力机制的演进：从标准自注意力到 FlashAttention 的显存优化")
    ap.add_argument("--papers", default="p_5e84333e8e1d,p_94db928f9476",
                    help="逗号分隔的 paper_id（Attention is All You Need / FlashAttention）")
    ap.add_argument("--sections", default="", help="逗号分隔的章节名；留空 = copilot.DEFAULT_SECTIONS")
    args = ap.parse_args()
    import eval_gold

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    iso = eval_gold._setup_isolation(out, src=Path(args.src))
    print(f"[isolate] SCHOLAR_DATA_DIR → {iso}")

    from app import db
    from app.agents import copilot
    from app.config import settings
    from app.llm import client as llm
    db.init_db()

    calls: list[dict] = []
    cur = {"sec": "__plan__"}
    titles: set[str] = set()
    orig = llm.chat

    def counted(messages, *a, **k):
        res = orig(messages, *a, **k)
        calls.append({"module": str(k.get("module") or ""), "sec": cur["sec"],
                      "ok": not (isinstance(res, dict) and res.get("error")),
                      "prompt_tokens": int(res.get("prompt_tokens") or 0) if isinstance(res, dict) else 0,
                      "completion_tokens": int(res.get("completion_tokens") or 0) if isinstance(res, dict) else 0})
        return res

    llm.chat = counted

    def progress(name: str) -> None:
        # 改写轮的进度串是「章节名·改写#n」，按前缀归到同一节
        for t in titles:
            if name == t or name.startswith(f"{t}·"):
                cur["sec"] = t
                return

    paper_ids = [p.strip() for p in args.papers.split(",") if p.strip()]
    sections = [s.strip() for s in args.sections.split(",") if s.strip()] or None
    t0 = time.time()
    plan = copilot.writing_plan(args.idea, paper_ids, sections=sections)
    n_plan = len(calls)
    titles.update(s["title"] for s in plan.get("sections") or [])
    draft = copilot.draft_verified_sections(args.idea, paper_ids, plan.get("sections") or [],
                                            draft_id=f"f4_{uuid.uuid4().hex[:8]}", progress=progress)
    llm.chat = orig
    rows = []
    for sec in draft.get("sections") or []:
        cs = [c for c in calls if c["sec"] == sec["title"]]
        rows.append({"title": sec["title"], "status": sec.get("status"),
                     "evidence_count": sec.get("evidence_count"),
                     "claims_n": (sec.get("coverage") or {}).get("claims_n"),
                     "supported_n": (sec.get("coverage") or {}).get("supported_n"),
                     "unsupported_n": (sec.get("coverage") or {}).get("unsupported_n"),
                     "llm_calls": len(cs),
                     "by_module": dict(Counter(c["module"] for c in cs)),
                     "prompt_tokens": sum(c["prompt_tokens"] for c in cs),
                     "completion_tokens": sum(c["completion_tokens"] for c in cs)})
    drafted_rows = [r for r in rows if r["status"] == "done"]
    per = [r["llm_calls"] for r in drafted_rows]
    other = [c for c in calls if c["sec"] == "__plan__"][n_plan:]
    report = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "git_head": _git("rev-parse", "--short", "HEAD") or None,
        "dirty": bool(_git("status", "--porcelain")),
        "definition": ("copilot.writing_plan + draft_verified_sections 真跑一遍，llm.chat 每次调用按「当前节」"
                       "归属（progress 回调标节起点；改写轮归同一节）。per_section 只统计真正起草的节"
                       "（status=done）。方案口径「每节 LLM 调用 ≤3」，这里只实测不改口径。"),
        "idea": args.idea, "paper_ids": paper_ids, "sections": [s["title"] for s in plan.get("sections") or []],
        "settings": {"semantic_judge": getattr(settings, "semantic_judge", None),
                     "verification_manifest": getattr(settings, "verification_manifest", None),
                     "llm_model": getattr(settings, "llm_model", "")},
        "plan_guardrails": plan.get("guardrails"), "draft_guardrails": draft.get("guardrails"),
        "n_plan_calls": n_plan, "n_unattributed_calls": len(other),
        "per_section": per, "max": max(per) if per else None,
        "mean": round(sum(per) / len(per), 2) if per else None,
        "sections_over_3": sum(1 for n in per if n > 3), "n_sections": len(per),
        "total_calls": len(calls), "total_prompt_tokens": sum(c["prompt_tokens"] for c in calls),
        "total_completion_tokens": sum(c["completion_tokens"] for c in calls),
        "elapsed_s": round(time.time() - t0, 1), "rows": rows,
        "reading": ("每节 = 起草 1 次 + 抽取论断 + 判卷 + 改写轮（每轮改写 1 次 + 重新校验）；"
                    "没有未支持句的节只有前两三步。"),
    }
    (out / "f4_section_calls.json").write_text(json.dumps(report, ensure_ascii=False, indent=1),
                                               encoding="utf-8")
    for r in rows:
        print(f"  {r['title']}: {r['status']} · LLM 调用 {r['llm_calls']} · {r['by_module']} · "
              f"论断 {r['claims_n']}（未支持 {r['unsupported_n']}）")
    print(f"提纲阶段 {n_plan} 次 · 每节最多 {report['max']} · 均值 {report['mean']} · "
          f"超过 3 次的节 {report['sections_over_3']}/{report['n_sections']} · "
          f"合计 {report['total_calls']} 次 · 用时 {report['elapsed_s']}s")
    print(f"已写出 {out / 'f4_section_calls.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
