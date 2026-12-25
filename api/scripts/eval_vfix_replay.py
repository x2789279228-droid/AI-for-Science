#!/usr/bin/env python
"""纵向拓展修复一轮 · 离线重放基线/修后对照脚本（0 次 LLM，不写库）。

对归档全量轮的 per_question 重放当前代码的真实函数，产出 before.json / after.json：
- conflicts：per_question[].claims 跑 app.rag.sufficiency.detect_conflicts → 总对数/被标题数/逐对清单；
- polarity：全部 claims 过 polarity_of → negative 占比 + 仅因常见非否定词被判 negative 的条数与样例；
- claim_ids：原始文本数值不同但归一后 ID 相同的条数与样例；
- compare_cells：读归档 compare.cell_quote_detail 的 provenance 与失败格；再用 data-real 库
  只读取真实 chunk 文本重放 _align_dimension，按 eval 的 cell_quote_coverage 口径算离线覆盖率；
- number_not_in_evidence：被标的题数（guardrail）与数字个数（guardrail 计数，= L3 标记数）。

用法（在 api 目录）：
  ./.venv/Scripts/python.exe -X utf8 scripts/eval_vfix_replay.py \
      --eval ../docs/acceptance/perf-closeout-20261224/eval-full/eval_gold.json \
      --out ../docs/acceptance/vfix-round1-20261225/before.json
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_REAL = Path(r"D:/传智杯/scholar-agent/data-real/scholar.db")

_NON_NEG_WORDS = ("非常", "未来", "无论", "除非", "不断", "不仅", "不久", "不少",
                  "无非", "无比")
_RAW_NUM_RE = re.compile(r"\d+(?:\.\d+)?%?")


def _read_json(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


def _carry_known_gaps(out: dict, out_path: Path) -> dict:
    """after.json 的 known_gaps 是人工登记段（计划 §5：达不到的线写进 known_gaps），
    重放脚本只产出数字——重跑时把旧文件里的这一段原样带上，不冲掉。"""
    if not out_path.exists():
        return out
    try:
        prev = json.loads(out_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return out
    for key in ("known_gaps", "known_gaps_source"):
        if key in prev and key not in out:
            out[key] = prev[key]
    return out


def _mask_non_neg(text: str) -> str:
    t = str(text or "")
    for w in _NON_NEG_WORDS:
        t = t.replace(w, "□")
    return t


def eval_conflicts(pq: list[dict]) -> dict:
    from app.rag.sufficiency import detect_conflicts
    per_q: list[dict] = []
    total = 0
    for q in pq:
        cs = detect_conflicts(q.get("claims") or [])
        if not cs:
            continue
        total += len(cs)
        per_q.append({
            "question": q.get("question", ""),
            "tag": q.get("tag", ""),
            "pairs": [{"text_a": c.get("text_a"), "text_b": c.get("text_b"),
                       "confidence": c.get("confidence"),
                       "claim_a": c.get("claim_a"), "claim_b": c.get("claim_b")}
                      for c in cs],
        })
    per_q.sort(key=lambda x: -len(x["pairs"]))
    return {"pairs": total, "questions": len(per_q), "per_question": per_q}


def eval_polarity(pq: list[dict]) -> dict:
    from app.rag.claims.extract import polarity_of
    claims = [c for q in pq for c in (q.get("claims") or [])]
    neg_total = 0
    nonneg_only: list[str] = []
    for c in claims:
        text = str(c.get("text") or "")
        pol = polarity_of(text)
        if pol != "negative":
            continue
        neg_total += 1
        if polarity_of(_mask_non_neg(text)) == "positive":
            nonneg_only.append(text)
    n = len(claims)
    return {
        "claims": n,
        "negative": neg_total,
        "negative_ratio": round(neg_total / n, 3) if n else 0.0,
        "nonneg_only_count": len(nonneg_only),
        "nonneg_only_samples": nonneg_only[:10],
    }


def eval_claim_ids(pq: list[dict]) -> dict:
    from app.rag.claims.extract import claim_id_for, normalize_claim_text, polarity_of
    groups: dict[str, list[tuple[str, tuple[str, ...]]]] = {}
    for q in pq:
        for c in (q.get("claims") or []):
            text = str(c.get("text") or "")
            norm = normalize_claim_text(text)
            cid = claim_id_for(norm, "", polarity_of(text))
            raws = tuple(_RAW_NUM_RE.findall(text.replace(",", "")))
            groups.setdefault(cid, []).append((text, raws))
    collisions: list[dict] = []
    for cid, items in groups.items():
        raw_sets = {it[1] for it in items}
        # 原始数值不同：比较数值 token 集合（忽略出现次序）
        if len({frozenset(s) for s in raw_sets}) > 1:
            collisions.append({
                "claim_id": cid,
                "texts": [it[0][:200] for it in items],
                "raw_numbers": [sorted(it[1]) for it in items],
            })
    return {
        "groups": len(groups),
        "collisions": len(collisions),
        "samples": collisions[:10],
    }


def _replay_compare_cells(archive_compare: dict, data_real: Path) -> dict:
    """用真实 chunk 文本重放 _align_dimension，按 eval 口径算离线覆盖率。

    block_text 取归档 cell_quote_detail 里 eval 当时用于测覆盖的同一段文本
    （DocIR 表 markdown 归一后、±2 邻块拼接），保证修前/修后同一把尺。"""
    import eval_gold as eg

    from app.agents.tools.impls import _align_dimension

    detail = archive_compare.get("cell_quote_detail") or []
    failed = [d for d in detail if not d.get("pass")]
    con = None
    if data_real.exists():
        con = sqlite3.connect(f"file:{data_real}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
    replay: list[dict] = []
    try:
        # 只重放失败格（2 格，对应第 3 题「模型层数与参数量」）。
        for d in failed:
            cid = d.get("chunk_id") or ""
            old_quote = d.get("quote") or ""
            if con is None:
                replay.append({"chunk_id": cid, "error": "data-real 缺失"})
                continue
            row = con.execute("SELECT id, paper_id, seq, text FROM chunks WHERE id = ?",
                              (cid,)).fetchone()
            if row is None:
                replay.append({"chunk_id": cid, "error": "chunk 不存在"})
                continue
            chunk_text = row["text"]
            paper_id = row["paper_id"]
            # 归档里 cell 所属维度行：从 questions_detail 的 compare_table 找不到页面表，
            # 用该失败格所在题对应的金标维度（3 题中唯一含表格 chunk 的是「层数与参数量」）
            aspect = "对比这两篇论文的模型层数与参数量"
            ev = [{"aspect": aspect, "paper_id": paper_id, "kind": "table",
                   "text": chunk_text, "chunk_id": cid, "page": d.get("page", 1),
                   "section_path": "", "block_ids": [], "bbox": [], "score": 1.0}]
            out = _align_dimension(ev, [paper_id])
            new_quote = ""
            cell_extra: dict = {}
            for r in out.get("rows", []):
                for c in r.get("cells", []):
                    if c.get("found"):
                        new_quote = c.get("quote") or ""
                        cell_extra = {k: c.get(k) for k in
                                      ("cell_row", "cell_col", "cell_text",
                                       "cell_anchor_fallback") if k in c}
            block_text = d.get("block_text") or ""
            old_cov = round(eg.cell_quote_coverage(old_quote, block_text), 3)
            new_cov = round(eg.cell_quote_coverage(new_quote, block_text), 3)
            replay.append({
                "chunk_id": cid, "paper_id": paper_id,
                "label": d.get("label"),
                "old_quote": old_quote[:200], "old_coverage": old_cov,
                "new_quote": new_quote[:200], "new_coverage": new_cov,
                "pass": new_cov >= 0.85,
                "has_table_prefix": "[表格" in new_quote,
                "fallback": bool(cell_extra.get("cell_anchor_fallback")),
                **cell_extra,
            })
    finally:
        if con is not None:
            con.close()
    return {
        "archive_provenance": archive_compare.get("cell_quote_provenance"),
        "archive_failed": [{"chunk_id": d.get("chunk_id"), "label": d.get("label"),
                            "coverage": d.get("coverage")} for d in failed],
        "replay": replay,
    }


def eval_number_not_in_evidence(pq: list[dict]) -> dict:
    q_marked = 0
    n_nums = 0
    claims_marked = 0
    surviving = 0
    by_tag: dict[str, int] = {}
    for q in pq:
        hit = False
        for g in (q.get("guardrails") or []):
            if str(g).startswith("number_not_in_evidence:"):
                hit = True
                n_nums += int(str(g).split(":", 1)[1] or 0)
        if hit:
            q_marked += 1
            by_tag[q.get("tag", "")] = by_tag.get(q.get("tag", ""), 0) + 1
        for c in (q.get("claims") or []):
            if c.get("unverified_numbers"):
                claims_marked += 1
                surviving += len(c.get("unverified_numbers") or [])
    return {
        "questions": q_marked,
        "numbers": n_nums,
        "questions_by_tag": by_tag,
        "claims_with_unverified_numbers_after_judge": claims_marked,
        "unverified_number_tokens_after_judge": surviving,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="纵向拓展修复一轮 · 离线重放对照")
    ap.add_argument("--eval", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--data-real", default=str(DEFAULT_DATA_REAL))
    args = ap.parse_args()

    eval_path = Path(args.eval)
    data = _read_json(eval_path)
    pq = data.get("per_question") or []
    out = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "eval": str(eval_path),
        "n_questions": len(pq),
        "conflicts": eval_conflicts(pq),
        "polarity": eval_polarity(pq),
        "claim_ids": eval_claim_ids(pq),
        "compare_cells": _replay_compare_cells(data.get("compare") or {},
                                               Path(args.data_real)),
        "number_not_in_evidence": eval_number_not_in_evidence(pq),
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out = _carry_known_gaps(out, out_path)
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    c, p, i, cc, nn = (out["conflicts"], out["polarity"], out["claim_ids"],
                       out["compare_cells"], out["number_not_in_evidence"])
    print(f"conflicts={c['pairs']} 对/{c['questions']} 题 · polarity negative="
          f"{p['negative']}/{p['claims']} ({p['negative_ratio']}) · nonneg_only="
          f"{p['nonneg_only_count']} · claim_id collisions={i['collisions']} · "
          f"cell_quote={cc['archive_provenance']} replay="
          f"{[(r.get('chunk_id'), r.get('new_coverage')) for r in cc['replay']]} · "
          f"number_not_in_evidence={nn['questions']} 题/{nn['numbers']} 个")
    print(f"已写出 {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
