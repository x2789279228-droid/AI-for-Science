#!/usr/bin/env python
"""核心题库自检（深挖工程 0.5）：goldset_core.json 的结构与引文逐字校验。

用法：cd api && uv run python scripts/verify_goldset.py [--goldset scripts/goldset_core.json]

校验规则（方案 0.5）：
1. 每条 evidence.quote 必须能在所标 block_ids 的文本里逐字找到（空白与断词归一后）；
2. 每条 expect.key_points 必须被引文或参考答案覆盖（归一后子串）；
   expect.kind 必填；temporal 必须 time_window、compare 必须 compare；
3. id 唯一；8 类齐全且达到最低题量；覆盖 ≥ 5 篇论文。
变异测试见 tests/test_verify_goldset.py：故意改坏一条引文必须报错。
"""
from __future__ import annotations

import argparse
import json
import os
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
# 快照语料的别名选择器表（与 eval_gold._PAPER_SELECTORS 同源；避免两处漂移）
PAPER_SELECTORS = {
    "attention": "attention is all you need", "bert": "bert:", "roberta": "roberta",
    "gpt3": "language models are few-shot", "electra": "electra",
    "vit": "an image is worth", "longformer": "longformer", "bigbird": "big bird",
    "reformer": "reformer", "albert": "albert", "flash": "flashattention",
    "scaling": "scaling laws", "bart": "bart:", "lora": "lora:",
    "preln": "layer normalization", "megatron": "megatron-lm", "t5": "exploring the limits",
    "xlnet": "xlnet", "deberta": "deberta", "udl": "understanding deep learning",
}
# 允许零题的论文（选择器或别名；默认空——20 篇快照每篇都应有题）
PAPER_EXEMPT: set[str] = set()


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


def resolve_selector(sel: str, titles: dict[str, str]) -> str:
    """选择器 → docir 论文（p_ 前缀按 id 直取；别名按标题前缀）——与 eval_gold 同口径。"""
    if sel.startswith("p_"):
        return sel if sel in titles else ""
    want = PAPER_SELECTORS.get(sel, sel).lower()
    for pid, title in titles.items():
        if (title or "").lower().startswith(want):
            return pid
    return ""


def verify(entries: list[dict], docir_dir: Path, subset: bool = False) -> list[str]:
    """返回错误清单（空 = 全过）。纯函数，可被单测与变异测试复用。"""
    errors: list[str] = []
    seen_ids: set[str] = set()
    counts: dict[str, int] = {}
    papers: set[str] = set()
    # 快照标题索引（选择器可解析性校验 + 全覆盖校验的数据源）
    titles: dict[str, str] = {}
    if docir_dir.exists():
        for p in sorted(docir_dir.glob("p_*.json")):
            try:
                meta = (json.loads(p.read_text(encoding="utf-8")).get("meta") or {})
                titles[p.stem] = meta.get("title") or ""
            except (OSError, ValueError):
                titles[p.stem] = ""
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
        # 0b. expect.kind 必填：eval_gold 对缺失 kind 默认按普通问答题判卷（twin_09 教训）；
        #     temporal 只能走时间窗段，compare 只能走对比段。
        kind = expect.get("kind")
        if not kind:
            errors.append(f"{eid}: expect.kind 缺失（eval_gold 会按普通问答题判卷）")
        elif cat == "temporal" and kind != "time_window":
            errors.append(f"{eid}: temporal 的 expect.kind 必须是 time_window（实为 {kind!r}）")
        elif cat == "compare" and kind != "compare":
            errors.append(f"{eid}: compare 的 expect.kind 必须是 compare（实为 {kind!r}）")
        quotes = [ev.get("quote") or "" for ev in e.get("evidence") or []]
        # 0. papers 选择器必须可解析——不可解析的题会被评测静默丢弃（twin_09 教训）
        for pp in e.get("papers") or []:
            if not resolve_selector(str(pp), titles):
                errors.append(f"{eid}: papers 选择器不可解析：{pp!r}（快照里无 id/标题前缀命中）")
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
            else:
                hit = resolve_selector(str(pp), titles)
                if hit:
                    papers.add(hit)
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
    # 3. 类别齐全 + 最低题量（--subset 专项子集跳过：只做引文/结构校验）
    if not subset:
        for cat, n in CATEGORY_MIN.items():
            if counts.get(cat, 0) < n:
                errors.append(f"类别 {cat}: {counts.get(cat, 0)} < 最低 {n}")
        # 4. 覆盖 ≥5 篇论文
        real_papers = {p for p in papers if p and str(p).startswith("p_")}
        if len(real_papers) < MIN_PAPERS:
            errors.append(f"覆盖论文 {len(real_papers)} 篇 < {MIN_PAPERS}")
        # 4b. 快照全覆盖（豁免名单除外）——零题论文的检索/生成退化完全不可见（twin_09 同源教训）
        if titles:
            zero = [pid for pid in titles
                    if pid not in real_papers and pid not in PAPER_EXEMPT]
            if zero:
                errors.append(f"快照论文零题覆盖 {len(zero)} 篇：{sorted(zero)}"
                              f"（补题或加 PAPER_EXEMPT 豁免）")
    return errors


def review_stats(entries: list[dict]) -> dict:
    """人工复核进度（T2-2）：复核率只报告不拦门禁；GOLDSET_REQUIRE_REVIEW=1 时成门禁。"""
    total = len(entries)
    reviewed = sum(1 for e in entries if e.get("reviewed_by"))
    return {"total": total, "reviewed": reviewed,
            "ratio": round(reviewed / total, 3) if total else 0.0}


def main() -> int:
    ap = argparse.ArgumentParser(description="核心题库自检")
    ap.add_argument("--goldset", default="scripts/goldset_core.json")
    ap.add_argument("--docir-dir", default=str(ROOT / "data-real" / "docir"))
    ap.add_argument("--subset", action="store_true",
                    help="专项子集口径：只做引文逐字/结构校验，跳过类别题量与论文覆盖政策"
                         "（如 goldset_longdoc.json 单篇后段主题集）")
    args = ap.parse_args()
    gold_path = Path(args.goldset)
    if not gold_path.is_absolute() and not gold_path.exists():
        # 相对路径先看 cwd，再看 scripts/ 目录（兼容从 api/ 或 api/scripts/ 启动）
        alt = Path(__file__).resolve().parent / Path(args.goldset).name
        gold_path = alt if alt.exists() else gold_path
    data = json.loads(gold_path.read_text(encoding="utf-8"))
    entries = data.get("questions", data) if isinstance(data, dict) else data
    errors = verify(entries, Path(args.docir_dir), subset=args.subset)
    from collections import Counter
    c = Counter(e.get("category") for e in entries)
    rs = review_stats(entries)
    print(f"题目 {len(entries)} 条 · 类别 {dict(sorted(c.items()))}")
    print(f"人工复核：{rs['reviewed']}/{rs['total']}（{rs['ratio']:.0%}）"
          + ("——GOLDSET_REQUIRE_REVIEW=1 时 <80% 视为错误" if rs["ratio"] < 0.8 else ""))
    if rs["ratio"] < 0.8 and os.environ.get("GOLDSET_REQUIRE_REVIEW") == "1":
        errors.append(f"人工复核率 {rs['ratio']:.0%} < 80%（GOLDSET_REQUIRE_REVIEW=1）")
    if errors:
        print(f"✗ {len(errors)} 个问题：")
        for e in errors:
            print("  -", e)
        return 1
    print("✓ 全部通过（引文逐字 / key_points 覆盖 / id 唯一 / 类别题量 / 论文覆盖 / 选择器可解析）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
