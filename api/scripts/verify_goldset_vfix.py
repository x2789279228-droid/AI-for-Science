#!/usr/bin/env python
"""修复一轮金标静态自检（G1–G4）：标签取值合法、正例侧数量达标、引用的块/表格块真实存在。

不调模型、不改任何文件；任何一项不达标 → 退出码 1。检查项：
- conflicts：≥40 对，归档 ≥25、构造 ≥15；is_conflict 为布尔；kind 在合法集合内；A/B 一致性已登记
- memory_conflict：≥20 例；逐对 is_conflict 为布尔；冲突对 ≥10（精确率要有定义，得有规则抓得到的对）
- cell_anchor：≥30 条；期望格用表格块正文重算 rows[row][col] == cell_text（逐字）
- translation_block：≥50 块；src 与 dev 库 docir 块原文一致且 src_hash 命中；扰动 ≥100 条且 dst 确实被改动
- translation_align：≥25 块、≥100 句对；映射覆盖全部英文句、中文句号在范围内；src/dst 与 docir 一致

用法：cd api && python scripts/verify_goldset_vfix.py [--dev-db …] [--real-db …]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "api" / "scripts"
KINDS = {"same_subject_value_diff", "paraphrase_same_value", "unit_equiv", "version_diff", "condition_diff",
         "cross_entity", "negation", "different_metric", "unspecified"}
FACTS = ("numbers_preserved", "entities_preserved", "negation_preserved")
fails: list[str] = []


def check(ok: bool, msg: str) -> None:
    print(("  ok   " if ok else "  FAIL ") + msg)
    if not ok:
        fails.append(msg)


def _gold(name: str) -> dict:
    return json.loads((SCRIPTS / name).read_text(encoding="utf-8"))


def _docir(dev_db: Path, paper_id: str) -> dict[str, str]:
    f = dev_db.parent / "docir" / f"{paper_id}.json"
    if not f.exists():
        return {}
    d = json.loads(f.read_text(encoding="utf-8"))
    return {str(b.get("id")): str(b.get("text") or "") for b in d.get("blocks", [])}


def main() -> int:
    ap = argparse.ArgumentParser(description="修复一轮金标静态自检")
    ap.add_argument("--dev-db", default=r"D:\传智杯\scholar-agent\data\scholar.db")
    ap.add_argument("--real-db", default=r"D:\传智杯\scholar-agent\data-real\scholar.db")
    args = ap.parse_args()

    print("[conflicts]")
    g = _gold("goldset_conflicts.json")
    items = g.get("items") or []
    n_arch = sum(1 for i in items if i.get("source") == "archive")
    n_con = sum(1 for i in items if i.get("source") == "constructed")
    check(len(items) >= 40, f"对数 {len(items)} ≥ 40")
    check(n_arch >= 25, f"归档真实对 {n_arch} ≥ 25")
    check(n_con >= 15, f"构造对 {n_con} ≥ 15")
    check(all(isinstance(i.get("is_conflict"), bool) for i in items), "is_conflict 全为布尔")
    bad = sorted({i.get("kind") for i in items} - KINDS)
    check(not bad, f"kind 取值合法（非法：{bad}）")
    kinds = {i.get("kind") for i in items}
    check(len(kinds) >= 8, f"覆盖类别 {len(kinds)}：{sorted(kinds)}")
    n_pos = sum(1 for i in items if i["is_conflict"])
    check(n_pos >= 15, f"真冲突 {n_pos} ≥ 15")
    agr = g.get("annotator_agreement") or {}
    check(agr.get("kappa") is not None and agr.get("n_compared") == len(items),
          f"A/B 一致性已登记（κ {agr.get('kappa')}，比较 {agr.get('n_compared')} 对）")

    print("[memory_conflict]")
    g = _gold("goldset_memory_conflict.json")
    items = g.get("items") or []
    cases = {i.get("case_id") for i in items}
    check(len(cases) >= 20, f"案例 {len(cases)} ≥ 20（全部合成）")
    check(all(isinstance(i.get("is_conflict"), bool) for i in items), "is_conflict 全为布尔")
    check(all(i.get("text_a") and i.get("text_b") for i in items), "记忆与论断都非空")
    n_pos = sum(1 for i in items if i["is_conflict"])
    check(n_pos >= 10, f"冲突对 {n_pos} ≥ 10（含冲突案例 {len({i['case_id'] for i in items if i['is_conflict']})}）")

    print("[cell_anchor]")
    g = _gold("goldset_cell_anchor.json")
    items = g.get("items") or []
    from app.parsing.tables import parse_md_table, strip_table_prefix
    con = sqlite3.connect(f"file:{Path(args.real_db).as_posix()}?mode=ro", uri=True)
    try:
        n_exist = n_cell_ok = 0
        for i in items:
            r = con.execute("SELECT text FROM chunks WHERE id = ?", (i.get("chunk_id"),)).fetchone()
            if not r:
                continue
            n_exist += 1
            _, rows = parse_md_table(strip_table_prefix(r[0] or ""))
            ri, ci = i.get("row"), i.get("col")
            if isinstance(ri, int) and isinstance(ci, int) and 0 <= ri < len(rows) and 0 <= ci < len(rows[ri]) \
                    and rows[ri][ci].strip() == str(i.get("cell_text")).strip():
                n_cell_ok += 1
        check(len(items) >= 30, f"条数 {len(items)} ≥ 30")
        check(n_exist == len(items), f"表格块都存在 {n_exist}/{len(items)}")
        check(n_cell_ok == len(items), f"期望格逐字复算一致 {n_cell_ok}/{len(items)}")
        check(all(str(i.get("dimension") or "").strip() for i in items), "维度非空")
    finally:
        con.close()

    print("[translation_block]")
    g = _gold("goldset_translation_block.json")
    items = g.get("items") or []
    pert = g.get("perturbed") or []
    con = sqlite3.connect(f"file:{Path(args.dev_db).as_posix()}?mode=ro", uri=True)
    try:
        hashes = {(r[0], r[1]): r[2] for r in con.execute(
            "SELECT paper_id, block_id, src_hash FROM translations WHERE lang='zh|academic'")}
    finally:
        con.close()
    cache: dict[str, dict[str, str]] = {}
    n_src_ok = n_hash_ok = 0
    for i in items:
        bl = cache.setdefault(i["paper_id"], _docir(Path(args.dev_db), i["paper_id"]))
        if bl.get(i["block_id"]) == i["src"]:
            n_src_ok += 1
            if hashlib.sha256(i["src"].encode("utf-8")).hexdigest()[:16] == hashes.get((i["paper_id"], i["block_id"])):
                n_hash_ok += 1
    check(len(items) >= 50, f"块数 {len(items)} ≥ 50")
    check(n_src_ok == len(items), f"src 与 dev 库 docir 块原文一致 {n_src_ok}/{len(items)}")
    check(n_hash_ok == len(items), f"src_hash 命中（译文确实对应当前块）{n_hash_ok}/{len(items)}")
    check(all(isinstance(i.get(f), bool) for i in items for f in FACTS), "三个事实全为布尔")
    check(len(pert) >= 100, f"扰动条数 {len(pert)} ≥ 100")
    base = {i["id"]: i for i in items}
    check(all(p["dst"] != base[p["base_id"]]["dst"] for p in pert if p["base_id"] in base),
          "每条扰动的译文确实不同于原译文")
    check(all(isinstance(p.get("expected"), bool) for p in pert), "扰动标签全为布尔")
    n_viol = sum(1 for p in pert if p["expected"] is False)
    n_equiv = len(pert) - n_viol
    check(n_viol >= 40 and n_equiv >= 20, f"破坏型 {n_viol} ≥ 40，等价写法型 {n_equiv} ≥ 20")

    print("[translation_align]")
    g = _gold("goldset_translation_align.json")
    items = g.get("items") or []
    n_pairs = sum(len(v or []) for i in items for v in i["mapping"].values())
    n_ok = 0
    for i in items:
        bl = cache.setdefault(i["paper_id"], _docir(Path(args.dev_db), i["paper_id"]))
        keys = sorted(int(k) for k in i["mapping"])
        if bl.get(i["block_id"]) == i["src"] and keys == list(range(1, i["n_src"] + 1)) \
                and all(1 <= d <= i["n_dst"] for v in i["mapping"].values() for d in (v or [])):
            n_ok += 1
    check(len(items) >= 25, f"块数 {len(items)} ≥ 25")
    check(n_pairs >= 100, f"参考句对 {n_pairs} ≥ 100")
    check(n_ok == len(items), f"src 与 docir 一致、映射覆盖全部英文句且中文句号在范围 {n_ok}/{len(items)}")

    print(f"\n{'全部通过' if not fails else f'未通过 {len(fails)} 项：'}")
    for f in fails:
        print("  -", f)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
