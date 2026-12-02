#!/usr/bin/env python
"""核心题库自检（深挖工程 0.5）：goldset_core.json 的结构与引文逐字校验。

用法：cd api && uv run python scripts/verify_goldset.py [--goldset scripts/goldset_core.json]

校验规则（方案 0.5）：
1. 每条 evidence.quote 必须能在所标 block_ids 的文本里逐字找到（空白与断词归一后）；
2. 每条 expect.key_points 必须被引文或参考答案覆盖（归一后子串）；
3. id 唯一；8 类齐全且达到最低题量；覆盖 ≥ 5 篇论文。
变异测试见 tests/test_verify_goldset.py：故意改坏一条引文必须报错。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]   # scholar-agent/

CATEGORY_MIN = {"single_hop": 20, "table": 6, "multi_hop": 8, "compare": 5,
                "temporal": 11, "abstain_in_corpus": 8, "abstain_ood": 5,
                "paraphrase": 6,
                # 深挖工程 3.6：图 16 + 公式 8 + 数值读数陷阱 4
                "figure": 16, "formula": 8, "figure_trap": 4}
MIN_PAPERS = 5


def norm_verify(t: str) -> str:
    """空白与断词归一（方案 0.5 口径）：折叠空白 + 合并断词（`im- age` → `image`）。
    只做校验用途，不做展示。"""
    t = re.sub(r"\s+", " ", (t or "").strip()).lower()
    t = re.sub(r"(?<=[a-z])-\s+(?=[a-z])", "", t)     # 断词连字符 + 空格 → 合并
    return t


def _load_docir_texts(docir_dir: Path, paper: str) -> str:
    """一篇论文全部块文本 + 表格 markdown 拼接（校验按块定位，这里供 join 查找）。"""
    p = docir_dir / f"{paper}.json"
    if not p.exists():
        return ""
    d = json.loads(p.read_text(encoding="utf-8"))
    parts = [b.get("text") or "" for b in d.get("blocks", [])]
    parts += [t.get("markdown") or "" for t in d.get("tables", [])]
    return "\n".join(parts)


def _block_texts(docir_dir: Path, paper: str) -> dict[str, str]:
    p = docir_dir / f"{paper}.json"
    out: dict[str, str] = {}
    if not p.exists():
        return out
    d = json.loads(p.read_text(encoding="utf-8"))
    for b in d.get("blocks", []):
        out[b.get("id", "")] = b.get("text") or ""
    for t in d.get("tables", []):
        out[t.get("id", "")] = t.get("markdown") or ""
    return out


def _figure_caption(docir_dir: Path, paper: str, fid: str) -> str:
    p = docir_dir / f"{paper}.json"
    if not p.exists():
        return ""
    d = json.loads(p.read_text(encoding="utf-8"))
    for f in d.get("figures", []):
        if f.get("id") == fid:
            return f.get("caption") or ""
    return ""


def verify(entries: list[dict], docir_dir: Path) -> list[str]:
    """返回错误清单（空 = 全过）。纯函数，可被单测与变异测试复用。"""
    errors: list[str] = []
    seen_ids: set[str] = set()
    counts: dict[str, int] = {}
    papers: set[str] = set()
    for e in entries:
        eid = e.get("id", "")
        if eid in seen_ids:
            errors.append(f"{eid}: id 重复")
        seen_ids.add(eid)
        cat = e.get("category", "")
        counts[cat] = counts.get(cat, 0) + 1
        if cat not in CATEGORY_MIN:
            errors.append(f"{eid}: 未知类别 {cat}")
        expect = e.get("expect") or {}
        quotes = [ev.get("quote") or "" for ev in e.get("evidence") or []]
        # 1. 引文逐字（空白与断词归一后）出现在所标 block_ids 的文本里；
        #    图证据（带 figure_id）改为对图注逐字核对（3.6）
        for ev in e.get("evidence") or []:
            papers.add(ev.get("paper", ""))
            bids = ev.get("block_ids") or []
            quote = ev.get("quote") or ""
            if not quote:
                errors.append(f"{eid}: evidence 缺 quote")
                continue
            if ev.get("figure_id"):
                cap = _figure_caption(docir_dir, ev.get("paper", ""), ev["figure_id"])
                if not cap:
                    errors.append(f"{eid}: figure_id {ev['figure_id']} 不存在")
                elif norm_verify(quote) not in norm_verify(cap):
                    errors.append(f"{eid}: 引文未逐字命中图注 {ev['figure_id']}")
                continue
            if not bids:
                errors.append(f"{eid}: evidence 缺 block_ids")
                continue
            texts = _block_texts(docir_dir, ev.get("paper", ""))
            joined = norm_verify(" ".join(texts.get(b, "") for b in bids))
            if norm_verify(quote) not in joined:
                errors.append(f"{eid}: 引文未逐字命中 {ev.get('paper')}/{bids}")
        for pp in e.get("papers") or []:
            if str(pp).startswith("p_"):
                papers.add(pp)
        # 2. key_points 被引文或参考答案覆盖（仅 kind=answer/compare 需要要点）
        keys = expect.get("key_points")
        if expect.get("kind") in ("answer", "compare"):
            if not expect.get("reference_answer"):
                errors.append(f"{eid}: kind={expect.get('kind')} 缺 reference_answer")
            if not keys:
                errors.append(f"{eid}: kind={expect.get('kind')} 缺 key_points")
            hay = norm_verify(" ".join(quotes) + " " + (expect.get("reference_answer") or ""))
            for k in keys or []:
                if norm_verify(k) not in hay:
                    errors.append(f"{eid}: key_point 未被引文/参考答案覆盖: {k!r}")
    # 3. 类别齐全 + 最低题量
    for cat, n in CATEGORY_MIN.items():
        if counts.get(cat, 0) < n:
            errors.append(f"类别 {cat}: {counts.get(cat, 0)} < 最低 {n}")
    # 4. 覆盖 ≥5 篇论文
    real_papers = {p for p in papers if p and str(p).startswith("p_")}
    if len(real_papers) < MIN_PAPERS:
        errors.append(f"覆盖论文 {len(real_papers)} 篇 < {MIN_PAPERS}")
    return errors


def main() -> int:
    ap = argparse.ArgumentParser(description="核心题库自检")
    ap.add_argument("--goldset", default="scripts/goldset_core.json")
    ap.add_argument("--docir-dir", default=str(ROOT / "data-real" / "docir"))
    args = ap.parse_args()
    gold_path = Path(args.goldset)
    if not gold_path.is_absolute() and not gold_path.exists():
        # 相对路径先看 cwd，再看 scripts/ 目录（兼容从 api/ 或 api/scripts/ 启动）
        alt = Path(__file__).resolve().parent / Path(args.goldset).name
        gold_path = alt if alt.exists() else gold_path
    data = json.loads(gold_path.read_text(encoding="utf-8"))
    entries = data.get("questions", data) if isinstance(data, dict) else data
    errors = verify(entries, Path(args.docir_dir))
    from collections import Counter
    c = Counter(e.get("category") for e in entries)
    print(f"题目 {len(entries)} 条 · 类别 {dict(sorted(c.items()))}")
    if errors:
        print(f"✗ {len(errors)} 个问题：")
        for e in errors:
            print("  -", e)
        return 1
    print("✓ 全部通过（引文逐字 / key_points 覆盖 / id 唯一 / 类别题量 / 论文覆盖）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
