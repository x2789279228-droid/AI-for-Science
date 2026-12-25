#!/usr/bin/env python
"""修复一轮（G1–G4）：把「标注员 A（deepseek-v4.1-flash，阿里云百炼）」与「标注员 B（ZCode 会话内
逐条独立标注）」的标签合成金标文件，并登记两人一致性（Cohen's κ）。

**两名标注员都是模型，不是人工**——label_source 一律写「模型标注（非人工）」，证据等级
相应下调。流程：A、B 各自独立标 → 一致的条目定稿；不一致的条目必须由复核人在
labels_B 文件的 adjudicated 段写明定稿值与理由，否则本脚本拒绝生成。

子命令：
  conflicts         --items items.json --a labels_A.json --b labels_B.json --out scripts/goldset_conflicts.json
  memory_conflict   同上（items 由 cases.json 展开）
  translation_block 同上（三个布尔事实，逐事实算 κ）
  cell_anchor       --items goldset_cell_anchor.json --out scripts/goldset_cell_anchor.json
                      （期望格已用仓库 parse_md_table 逐字校验，结构校验即真值，无需 A/B）
  alignment         --items alignment.json --b labels_B.json（B 只标抽样块）--out scripts/goldset_translation_align.json

用法：cd api && python scripts/build_goldset_vfix.py <子命令> …
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LABEL_SOURCE = "模型标注（非人工）"
B_NAME = "ZCode 会话内逐条标注（GLM；模型，非人工）"


def _load(p: str):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def _load_many(p: str) -> list[dict]:
    """逗号分隔的多个 json 文件合并成一个列表（分批跑的标注结果按此拼接）。"""
    return [x for part in str(p).split(",") if part for x in _load(part.strip())]


def _labels_many(p: str) -> dict:
    out: dict = {}
    for part in str(p).split(","):
        if part:
            out.update(_load(part.strip()).get("labels") or {})
    return out


def cohen_kappa(xs: list, ys: list) -> float | None:
    """两个标注员在同一批条目上的 Cohen's κ（名义量）；无法计算（单一边缘）返回 None。"""
    pairs = [(x, y) for x, y in zip(xs, ys) if x is not None and y is not None]
    n = len(pairs)
    if n < 2:
        return None
    cats = sorted({v for p in pairs for v in p}, key=str)
    po = sum(1 for x, y in pairs if x == y) / n
    pe = sum((sum(1 for x, _ in pairs if x == c) / n) * (sum(1 for _, y in pairs if y == c) / n)
             for c in cats)
    return None if pe >= 1.0 else round((po - pe) / (1 - pe), 3)


def agreement(xs: list, ys: list) -> dict:
    both = [(x, y) for x, y in zip(xs, ys) if x is not None and y is not None]
    n = len(both)
    return {"n_compared": n, "raw_agreement": round(sum(1 for x, y in both if x == y) / n, 3) if n else None,
            "kappa": cohen_kappa([x for x, _ in both], [y for _, y in both])}


def _finalize(items: list[dict], la: dict, lb: dict, field: str, adjudicated: dict,
              allow_missing_b: bool = False) -> tuple[list[dict], dict]:
    """逐条定稿：A/B 一致 → 定稿；不一致 → 必须有 adjudicated 复核；B 未标（允许时）→ 以 A 为准并标 single_annotator。"""
    out, n_dis, n_single = [], 0, 0
    for it in items:
        a = (la.get(it["id"]) or {}).get(field)
        b = (lb.get(it["id"]) or {}).get(field)
        rec = {**it, "labels_a": la.get(it["id"]), "labels_b": lb.get(it["id"])}
        if a is None:
            raise SystemExit(f"{it['id']}: 标注员 A 缺标注（{field}）")
        if b is None and allow_missing_b:
            rec[field], rec["adjudicated"], rec["single_annotator"] = a, False, True
            n_single += 1
            out.append(rec)
            continue
        if b is None:
            raise SystemExit(f"{it['id']}: 缺标注（A={a} B={b}）")
        rec["single_annotator"] = False
        if a == b:
            rec[field], rec["adjudicated"] = a, False
        else:
            adj = adjudicated.get(it["id"])
            if not adj or adj.get(field) is None:
                raise SystemExit(f"{it['id']}: A/B 在 {field} 上不一致（A={a} B={b}），需在 adjudicated 段复核定稿")
            rec[field], rec["adjudicated"], rec["adjudication_reason"] = adj[field], True, adj.get("why", "")
            n_dis += 1
        out.append(rec)
    return out, {"n_disagreements": n_dis, "n_adjudicated": n_dis, "n_single_annotator": n_single}


def _bool_key(items: list[dict], a: dict, b: dict) -> dict:
    return agreement([bool((a.get(i["id"]) or {}).get("is_conflict")) for i in items],
                     [bool((b.get(i["id"]) or {}).get("is_conflict")) for i in items])


def cmd_conflicts(args: argparse.Namespace, memory: bool = False) -> int:
    items, A, B = _load_many(args.items), _labels_many(args.a), _load(args.b)
    lb = B.get("labels", {})
    if memory:   # cases.json 展开：每对 (记忆, 论断) 一条
        flat = []
        for c in items:
            for j, cl in enumerate(c["claims"], 1):
                flat.append({"id": f"{c['case_id']}-{j}", "case_id": c["case_id"], "topic": c.get("topic", ""),
                             "text_a": c["memory"], "text_b": cl})
        items = flat
    final, dis = _finalize(items, A, lb, "is_conflict", B.get("adjudicated", {}))
    adj_all = B.get("adjudicated", {})
    for f in final:
        # kind 只是细分类，不参与一致性判定：复核过的以复核为准，否则取 A、再退 B
        f["kind"] = ((adj_all.get(f["id"]) or {}).get("kind") if f["adjudicated"] else None) \
            or (A.get(f["id"]) or {}).get("kind") or (lb.get(f["id"]) or {}).get("kind") or "unspecified"
    gold = {
        "name": "goldset_memory_conflict" if memory else "goldset_conflicts",
        "version": "v1", "created": "2026-12-25", "label_source": LABEL_SOURCE,
        "definition": args.definition or ("两条论断说的同一主体、同一指标、同一条件，但给出的值不同 → 冲突；"
                                          "主体不同、同值改述、等价写法、版本/条件不同、一肯一否、指标不同 → 不冲突"),
        "annotators": {"A": "deepseek-v4.1-flash（阿里云百炼；模型，非人工）",
                       "B": B.get("annotator") or B_NAME},
        "annotator_agreement": _bool_key(items, A, lb), **dis,
        "n": len(final), "n_conflict": sum(1 for f in final if f["is_conflict"]),
        "by_source": {s: {"n": sum(1 for f in final if f.get("source", "") == s),
                          "n_conflict": sum(1 for f in final if f.get("source", "") == s and f["is_conflict"])}
                      for s in sorted({f.get("source", "") for f in final})} if not memory else {},
        "items": final,
    }
    Path(args.out).write_text(json.dumps(gold, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[{gold['name']}] {len(final)} 对 · 冲突 {gold['n_conflict']} · A/B 原始一致 "
          f"{gold['annotator_agreement']['raw_agreement']} · κ {gold['annotator_agreement']['kappa']} · "
          f"复核定稿 {dis['n_adjudicated']} → {args.out}")
    return 0


def cmd_translation_block(args: argparse.Namespace) -> int:
    items, A, B = _load_many(args.items), _labels_many(args.a), _load(args.b)
    lb = B.get("labels", {})
    final = [dict(i) for i in items]
    report, n_single = {}, 0
    for field in ("numbers_preserved", "entities_preserved", "negation_preserved"):
        final, dis = _finalize(final, A, lb, field, B.get("adjudicated", {}), allow_missing_b=True)
        n_single = dis["n_single_annotator"]
        report[field] = {**agreement([(A.get(i["id"]) or {}).get(field) for i in items],
                                     [(lb.get(i["id"]) or {}).get(field) for i in items]),
                         "n_adjudicated": dis["n_adjudicated"],
                         "n_false_in_gold": sum(1 for f in final if f[field] is False)}
    # None（B 未标）原样传入 agreement()，由它过滤——不能先转 bool，否则未标会被算成不一致
    facts = ("numbers_preserved", "entities_preserved", "negation_preserved")
    xs = [(A.get(i["id"]) or {}).get(f) for i in items for f in facts]
    ys = [(lb.get(i["id"]) or {}).get(f) for i in items for f in facts]
    gold = {
        "name": "goldset_translation_block", "version": "v1", "created": "2026-12-25",
        "label_source": LABEL_SOURCE,
        "definition": "三个事实：numbers_preserved（原文数值都在译文里且译文未新增数值，等价写法算一致）；"
                      "entities_preserved（专名保留或通用译名）；negation_preserved（否定陈述仍是否定，"
                      "译文不得新增否定）。原文无此类内容时该事实为 true。",
        "annotators": {"A": "deepseek-v4.1-flash（阿里云百炼；模型，非人工）",
                       "B": B.get("annotator") or B_NAME},
        "coverage": B.get("coverage", ""),
        "annotator_agreement": {"overall": agreement(xs, ys), "per_fact": report},
        "n": len(final), "papers": sorted({f["paper_id"] for f in final}),
        "n_single_annotator": n_single,
        "n_b_checked": len(items) - n_single,
        "perturbed": _load_many(args.mutants) if getattr(args, "mutants", None) else [],
        "items": final,
    }
    Path(args.out).write_text(json.dumps(gold, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[goldset_translation_block] {len(final)} 块（B 复核 {len(items) - n_single}）· 三事实合计 κ "
          f"{gold['annotator_agreement']['overall']['kappa']}"
          f"（原始一致 {gold['annotator_agreement']['overall']['raw_agreement']}）"
          f"· 扰动 {len(gold['perturbed'])} 条 → {args.out}")
    for k, v in report.items():
        print(f"   {k}: κ {v['kappa']} · 复核定稿 {v['n_adjudicated']} · 金标 false {v['n_false_in_gold']}")
    return 0


def cmd_cell_anchor(args: argparse.Namespace) -> int:
    items = _load(args.items)
    gold = {
        "name": "goldset_cell_anchor", "version": "v1", "created": "2026-12-25",
        "label_source": LABEL_SOURCE + "；期望格经 parse_md_table 在表格块正文上逐字校验",
        "definition": "对表格块提问维度 dimension 时，正确的单元格是 (row, col)（行 0 基不含表头，列 0 基）。",
        "annotators": {"A": "deepseek-v4.1-flash 出维度与期望格（阿里云百炼；模型，非人工）",
                       "check": "cell_text 必须逐字等于 rows[row][col]，否则剔除"},
        "n": len(items), "papers": sorted({i["paper_id"] for i in items}), "items": items,
    }
    Path(args.out).write_text(json.dumps(gold, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[goldset_cell_anchor] {len(items)} 条 · {len(gold['papers'])} 篇 → {args.out}")
    return 0


def cmd_alignment(args: argparse.Namespace) -> int:
    items, B = _load(args.items), _load(args.b)
    lb = B.get("labels", {})
    gold_items, n_pairs, checked, exact = [], 0, 0, 0
    for it in items:
        b = lb.get(it["id"])
        rec = {**it, "labels_b": b}
        if b is not None:
            checked += 1
            same = {str(k): sorted(v) for k, v in b["mapping"].items()} == \
                   {str(k): sorted(v) for k, v in it["mapping"].items()}
            if not same and not (B.get("adjudicated") or {}).get(it["id"]):
                raise SystemExit(f"{it['id']}: A/B 映射不一致，需在 adjudicated 段复核定稿")
            if not same:
                adj = B["adjudicated"][it["id"]]
                rec["mapping"], rec["adjudicated"] = {str(k): v for k, v in adj["mapping"].items()}, True
            exact += int(same)
        gold_items.append(rec)
        n_pairs += sum(len(v or []) for v in it["mapping"].values())
    gold = {
        "name": "goldset_translation_align", "version": "v1", "created": "2026-12-25",
        "label_source": LABEL_SOURCE,
        "definition": "参考切分见 scripts/eval_translation_align.py 的 split_src/split_dst（与被测实现的切分"
                      "无关）；mapping：英文句序号 → 对应的中文句序号列表（可空、可多对）。",
        "annotators": {"A": "deepseek-v4.1-flash（阿里云百炼；模型，非人工）", "B": B.get("annotator") or B_NAME},
        "annotator_agreement": {"n_blocks_checked_by_B": checked, "n_blocks_identical": exact,
                                "block_identical_rate": round(exact / checked, 3) if checked else None},
        "n_blocks": len(gold_items), "n_pairs": n_pairs, "items": gold_items,
    }
    Path(args.out).write_text(json.dumps(gold, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[goldset_translation_align] {len(gold_items)} 块 · 参考句对 {n_pairs} · B 复核 {checked} 块"
          f"（完全一致 {exact}）→ {args.out}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="修复一轮：合成金标并登记 A/B 一致性")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in (("conflicts", lambda a: cmd_conflicts(a)), ("memory_conflict", lambda a: cmd_conflicts(a, True)),
                     ("translation_block", cmd_translation_block), ("cell_anchor", cmd_cell_anchor),
                     ("alignment", cmd_alignment)):
        s = sub.add_parser(name)
        s.add_argument("--items", required=True)
        if name != "cell_anchor":
            s.add_argument("--b", required=True, help="标注员 B（ZCode）标签 json")
        if name in ("conflicts", "memory_conflict", "translation_block"):
            s.add_argument("--a", required=True, help="标注员 A（deepseek）标签 json，逗号分隔可多个")
        if name == "translation_block":
            s.add_argument("--mutants", default="", help="确定性扰动集 mutants.json（标签由构造给定）")
        s.add_argument("--definition", default="")
        s.add_argument("--out", required=True)
        s.set_defaults(fn=fn)
    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
