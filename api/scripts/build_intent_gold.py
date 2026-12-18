#!/usr/bin/env python
"""引用意图金标预标（深挖工程 1b.1）：从 data-real 语料分层抽 120 句，模型预标。

产出 api/scripts/citation_intent_gold.json：
- 每条含 paper_id / ref_idx / sentence / section / intent（**模型预标**）/ 来源标注；
- `reviewed_by` / `reviewed_at` 留空待人工盲审（方案 0.5 的人做事项）。
如实标注底线：intent 一律标 `prelabel_source: "模型预标"`，绝不冒充人工；
macro-F1 仅对人工复核后的金标有意义——当前为自评口径，验收记录如实注明。

分层：按章节族（intro/related/method/experiment/other）× 规则意图分层抽样。
用法：cd api && uv run python scripts/build_intent_gold.py [--n 120]
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from app import db
from app.agents.insights import _ref_context, _rule_intent, _scan_citation_refs
from app.rag.version_diff import load_docir_for

OUT = Path(__file__).resolve().parent / "citation_intent_gold.json"


def _sec_family(section: str) -> str:
    s = (section or "").lower()
    if "intro" in s or "related" in s or "background" in s:
        return "intro"
    if "method" in s or "model" in s or "approach" in s or "architect" in s:
        return "method"
    if "experiment" in s or "result" in s or "eval" in s:
        return "experiment"
    return "other"


def collect_mentions() -> list[dict]:
    """扫描语料正文引用语句（与 classify_citations 同一扫描器口径）。"""
    papers = [r["id"] for r in db.query(
        "SELECT id FROM papers WHERE status='active' AND docir_path IS NOT NULL "
        "AND docir_path != '' ORDER BY id")]
    out: list[dict] = []
    for pid in papers:
        docir = load_docir_for(pid) or {}
        rows = db.query('SELECT idx,title,arxiv_id,raw,authors,year FROM "references" '
                        "WHERE paper_id=?", (pid,))
        ctx = _ref_context(rows)
        for b in docir.get("blocks", []):
            if b.get("type") not in ("paragraph", "heading"):
                continue
            text = b.get("text") or ""
            if "[" not in text and "(" not in text and "et al" not in text.lower():
                continue
            section = b.get("section_path") or ""
            import re
            for sent in re.split(r"(?<=[.!?。！？；;])\s+", text):
                sent = sent.strip()
                if not sent:
                    continue
                for idx in _scan_citation_refs(sent, ctx):
                    out.append({"paper_id": pid, "ref_idx": idx,
                                "sentence": sent[:200], "section": section})
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="引用意图金标预标")
    ap.add_argument("--n", type=int, default=120)
    args = ap.parse_args()
    db.init_db()
    mentions = collect_mentions()
    print(f"语料引用语句 {len(mentions)} 条")
    # 分层：section 族 × 规则意图，层内随机（种子固定）
    strata: dict[tuple, list] = defaultdict(list)
    for m in mentions:
        intent = _rule_intent(m["sentence"], m["section"])
        strata[(_sec_family(m["section"]), intent)].append({**m, "_rule": intent})
    rng = random.Random(42)
    picked: list[dict] = []
    keys = sorted(strata)
    per = max(1, args.n // max(1, len(keys)))
    for k in keys:
        pool = strata[k][:]
        rng.shuffle(pool)
        picked.extend(pool[:per])
    if len(picked) < args.n:
        rest = [m for k in keys for m in strata[k] if m not in picked]
        rng.shuffle(rest)
        picked.extend(rest[:args.n - len(picked)])
    picked = picked[:args.n]

    # LLM 预标（同 classify_citations 的意图契约；分批 40）
    from app.agents.insights import _INTENT_WEIGHT
    from app.llm import client as llm
    from app.llm.prompts import resolve as _resolve
    from app.llm.schemas import CitationIntentList
    system, pv = _resolve("insights", "system_intent", "你是引用意图分析器。输出 JSON 分类。")
    llm_labels = {}
    if llm.available() and system:
        for start in range(0, len(picked), 40):
            batch = list(range(start, min(start + 40, len(picked))))
            lines = [f'{{"id":{i},"sentence":{json.dumps(picked[i]["sentence"], ensure_ascii=False)},'
                     f'"section":{json.dumps(picked[i]["section"], ensure_ascii=False)}}}'
                     for i in batch]
            data = llm.chat_json_validated(
                [{"role": "system", "content": system},
                 {"role": "user", "content": f"<mentions>\n[{', '.join(lines)}]\n</mentions>"}],
                CitationIntentList, retries=1, module="intent_gold",
                audit_prompt="intent_gold", prompt_version=pv, temperature=0.0)
            for c in (data or {}).get("intents", []):
                if c.get("intent") in _INTENT_WEIGHT:
                    llm_labels[int(c["idx"])] = c["intent"]
    items = []
    for i, m in enumerate(picked):
        intent = llm_labels.get(i) or m["_rule"]
        items.append({
            "id": f"ci{i + 1:03d}",
            "paper_id": m["paper_id"], "ref_idx": m["ref_idx"],
            "sentence": m["sentence"], "section": m["section"],
            "intent": intent,
            "prelabel_source": "模型预标（LLM+规则兜底）",
            "rule_intent": m["_rule"],
            "reviewed_by": "", "reviewed_at": None,
        })
    out = {
        "version": "intent-gold-1.0.0",
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        "label_space": ["background", "uses", "compares", "critiques", "perfunctory"],
        "note": "模型预标（非人工）——macro-F1 仅对人工复核后的金标有意义；"
                "当前数字为自评口径，reviewed_by 留空待盲审（方案 0.5）",
        "prompt_version": pv, "n": len(items),
        "strata": {" | ".join(k): len(v) for k, v in sorted(strata.items())},
        "items": items,
    }
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"已写出 {OUT}（{len(items)} 条，LLM 预标 {len(llm_labels)} / 规则兜底 "
          f"{len(items) - len(llm_labels)}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
