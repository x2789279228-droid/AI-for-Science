#!/usr/bin/env python
"""MinerU 行内公式 DocIR 回填：把已落盘 middle.json 重新映射出的块 text 回填到现有 DocIR。

背景：旧版 `_block_text` 只认 `inline_equation.latex`，而 MinerU 2.x 常把 TeX 放在 `content`，
导致已落盘 DocIR 的 `text` 拼出裸 TeX（无 `$` 定界符）并与前后英文单词粘连。
本脚本：
- 纯离线重映射（middle_to_docir 只读 PDF 做坐标标定与目录层级，不重跑 MinerU 模型、不调 LLM）；
- 按 (page, type, bbox) 把新块与现有块配对，**只改现有块 text 字段**，保留 id/bbox/latex/顺序/outline；
- 文本块匹配率 < --threshold（默认 0.98）或 middle.json 不完整时跳过该篇不写（--paper 同样受保护）；
- --apply 首次写入前备份 `<docir>.bak-inline-math`（已存在不覆盖），临时文件 + os.replace 原子替换；
- 不删 translations（过期译文由 /translation 的 src_hash 过滤拦截），不改 chunks 索引表。
- 退出码：0 = dry-run 或全部论文处理成功；2 = 数据库不存在，或 --apply 时有论文被跳过/低匹配/保护拦截
  （stderr 写明原因）。

用法（api/ 下）：
    python scripts/backfill_mineru_inline_math.py                      # 全量 dry-run
    python scripts/backfill_mineru_inline_math.py --paper p_125e75386f44
    python scripts/backfill_mineru_inline_math.py --paper p_125e75386f44 --apply
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from app.config import DATA_DIR
from app.parsing.mineru_engine import middle_to_docir

_TEXT_TYPES = ("paragraph", "heading")
_BBOX_TOL = 0.01


def _bbox_close(a: list[float] | None, b: list[float] | None, tol: float = _BBOX_TOL) -> bool:
    if not a or not b or len(a) != 4 or len(b) != 4:
        return False
    return all(abs(float(x) - float(y)) <= tol for x, y in zip(a, b))


def pair_blocks(old_blocks: list[dict], new_blocks: list[dict], tol: float = _BBOX_TOL) -> dict[str, dict]:
    """按 (page, type) 桶内唯一最近 bbox 配对，返回 {old_id: new_block}（每对只用一次）。"""
    buckets: dict[tuple[Any, Any], list[dict]] = {}
    for nb in new_blocks:
        if nb.get("type") in _TEXT_TYPES and nb.get("text"):
            buckets.setdefault((nb.get("page"), nb.get("type")), []).append(nb)
    used: set[int] = set()
    pairs: dict[str, dict] = {}
    for ob in old_blocks:
        if ob.get("type") not in _TEXT_TYPES or not ob.get("id"):
            continue
        cands = [(sum(abs(float(x) - float(y)) for x, y in zip(ob.get("bbox") or [0] * 4,
                                                             nb.get("bbox") or [0] * 4)), nb)
                 for nb in buckets.get((ob.get("page"), ob.get("type")), [])
                 if id(nb) not in used and _bbox_close(ob.get("bbox"), nb.get("bbox"), tol)]
        if not cands:
            continue
        cands.sort(key=lambda t: t[0])
        # 存在并列等距候选时不猜，宁可漏配
        if len(cands) > 1 and cands[1][0] - cands[0][0] < 1e-9:
            continue
        best = cands[0][1]
        used.add(id(best))
        pairs[ob["id"]] = best
    return pairs


def _pair_by_bbox_only(old_items: list[dict], new_items: list[dict], tol: float = _BBOX_TOL) -> dict[Any, dict]:
    """figures/tables 等无统一 type 字段的列表：按 (page, bbox) 桶内唯一最近 bbox 配对。"""
    buckets: dict[Any, list[dict]] = {}
    for ni in new_items:
        buckets.setdefault(ni.get("page"), []).append(ni)
    used: set[int] = set()
    out: dict[Any, dict] = {}
    for oi in old_items:
        cands = []
        for ni in buckets.get(oi.get("page"), []):
            if id(ni) in used or not _bbox_close(oi.get("bbox"), ni.get("bbox"), tol):
                continue
            d = sum(abs(float(x) - float(y)) for x, y in zip(oi.get("bbox") or [0] * 4,
                                                            ni.get("bbox") or [0] * 4))
            cands.append((d, ni))
        if not cands:
            continue
        cands.sort(key=lambda t: t[0])
        if len(cands) > 1 and cands[1][0] - cands[0][0] < 1e-9:
            continue
        best = cands[0][1]
        used.add(id(best))
        if oi.get("id"):
            out[oi["id"]] = best
    return out


def build_backfill_plan(docir: dict, fresh_docir: dict, threshold: float = 0.98) -> dict[str, Any]:
    """生成回填计划：{ok, reason, docir(仅ok时为新dict), matched, total, changed, cap_changed, examples}。"""
    old_blocks = docir.get("blocks") or []
    total = sum(1 for b in old_blocks if b.get("type") in _TEXT_TYPES)
    if total == 0:
        return {"ok": False, "reason": "无段落/标题文本块"}
    pairs = pair_blocks(old_blocks, fresh_docir.get("blocks") or [])
    matched = sum(1 for b in old_blocks if b.get("type") in _TEXT_TYPES and b.get("id") in pairs)
    ratio = matched / total
    if ratio < threshold:
        return {"ok": False, "reason": f"文本块匹配率 {ratio:.3f} < {threshold:.3f}",
                "matched": matched, "total": total}
    import copy
    new_docir = copy.deepcopy(docir)
    pair_by_id = {b["id"]: b for b in new_docir.get("blocks") or []}
    changed = 0
    examples: list[tuple[str, str, str]] = []
    for ob in old_blocks:
        if ob.get("type") not in _TEXT_TYPES:
            continue
        nb = pairs.get(ob.get("id"))
        if not nb:
            continue
        nt = nb.get("text") or ""
        if nt and nt != (ob.get("text") or ""):
            old_t = ob.get("text") or ""
            pair_by_id[ob["id"]]["text"] = nt
            changed += 1
            if len(examples) < 3 and ("$" in nt) != ("$" in old_t):
                examples.append((ob["id"], old_t[:140], nt[:140]))

    # 图注 caption / 表题 title 同步（同样含行内公式 $...$；表 markdown 不动）
    cap_changed = 0
    f_pairs = _pair_by_bbox_only(docir.get("figures") or [], fresh_docir.get("figures") or [])
    new_f_by_id = {f["id"]: f for f in new_docir.get("figures") or [] if f.get("id")}
    for fid, nf in f_pairs.items():
        target = new_f_by_id.get(fid)
        ncap = nf.get("caption") or ""
        ocap = (target.get("caption") or "") if target is not None else ""
        if target is not None and ncap and ncap != ocap:
            target["caption"] = ncap
            cap_changed += 1
            if len(examples) < 3 and "$" in ncap:
                examples.append((fid, ocap[:100], ncap[:100]))
    t_pairs = _pair_by_bbox_only(docir.get("tables") or [], fresh_docir.get("tables") or [])
    new_t_by_id = {t["id"]: t for t in new_docir.get("tables") or [] if t.get("id")}
    for tid, nt in t_pairs.items():
        target = new_t_by_id.get(tid)
        ntitle = nt.get("title") or ""
        if target is not None and ntitle and ntitle != (target.get("title") or ""):
            target["title"] = ntitle
            cap_changed += 1

    return {"ok": True, "reason": "", "docir": new_docir, "matched": matched,
            "total": total, "changed": changed, "cap_changed": cap_changed, "examples": examples}


def _find_middle_file(mineru_out: Path) -> Path | None:
    if not mineru_out.is_dir():
        return None
    direct = list(mineru_out.glob("*_middle.json")) or list(mineru_out.glob("*middle.json"))
    return direct[0] if direct else None


def _load_docir_for_row(row: sqlite3.Row, docir_dir: Path) -> tuple[Path, dict] | None:
    cands: list[Path] = []
    if row["docir_path"]:
        cands.append(Path(row["docir_path"]))
    cands.append(docir_dir / f"{row['id']}.json")
    for p in cands:
        if p.is_file():
            try:
                return p, json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None
    return None


def _atomic_write_json(path: Path, data: dict, backup_path: Path) -> None:
    if not backup_path.exists():
        shutil.copy2(path, backup_path)
    fd, tmp_name = tempfile.mkstemp(prefix=path.stem + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.remove(tmp_name)
            except OSError:
                pass


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="MinerU 行内公式 DocIR text 回填")
    ap.add_argument("--apply", action="store_true", help="实际写入（默认只 dry-run）")
    ap.add_argument("--paper", "--paper-id", dest="paper", default="", help="只处理指定 paper id")
    ap.add_argument("--all-statuses", action="store_true", help="包含 archived 等非 active 论文")
    ap.add_argument("--threshold", type=float, default=0.98, help="文本块最低匹配率（默认 0.98）")
    args = ap.parse_args(argv)

    db_path = DATA_DIR / "scholar.db"
    if not db_path.is_file():
        print(f"数据库不存在：{db_path}")
        return 2
    # 只读打开 SQLite：绝不触发 init_db/迁移/写锁
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        sql = "SELECT id, title, file_path, docir_path, status FROM papers"
        cond, params = [], []
        if args.paper:
            cond.append("id=?")
            params.append(args.paper)
        if not args.all_statuses:
            cond.append("status='active'")
        if cond:
            sql += " WHERE " + " AND ".join(cond)
        sql += " ORDER BY id"
        rows = conn.execute(sql, tuple(params)).fetchall()
    finally:
        conn.close()

    docir_dir = DATA_DIR / "docir"
    mode = "APPLY" if args.apply else "DRY-RUN"
    tot = {"scanned": 0, "updated": 0, "would_update": 0, "unchanged": 0, "skipped": 0}
    unprocessed: list[str] = []
    for r in rows:
        tot["scanned"] += 1
        pid = r["id"]
        loaded = _load_docir_for_row(r, docir_dir)
        if not loaded:
            tot["skipped"] += 1
            unprocessed.append(f"{pid}: 无有效 DocIR 文件")
            print(f"[skip] {pid}: 无有效 DocIR 文件")
            continue
        docir_path, docir = loaded
        meta = docir.get("meta") or {}
        mineru_out = Path(meta.get("mineru_output") or "")
        middle_path = _find_middle_file(mineru_out)
        pdf_path = Path(r["file_path"] or "")
        if not middle_path:
            tot["skipped"] += 1
            unprocessed.append(f"{pid}: middle.json 不存在（{mineru_out}）")
            print(f"[skip] {pid}: middle.json 不存在（{mineru_out}）")
            continue
        if not pdf_path.is_file():
            tot["skipped"] += 1
            unprocessed.append(f"{pid}: PDF 不存在（{pdf_path}）")
            print(f"[skip] {pid}: PDF 不存在（{pdf_path}）")
            continue
        middle = json.loads(middle_path.read_text(encoding="utf-8"))
        mpages = middle.get("pdf_info") or []
        expected_pages = int(meta.get("page_count") or len(mpages))
        # 长文档分批解析时单 middle 只覆盖部分页；本脚本只回填完整覆盖原文页数的产物，其余跳过防错配
        if mpages and expected_pages and len(mpages) < expected_pages:
            tot["skipped"] += 1
            unprocessed.append(f"{pid}: middle.json 仅 {len(mpages)}/{expected_pages} 页（疑似分批产物），跳过")
            print(f"[skip] {pid}: middle.json 仅 {len(mpages)}/{expected_pages} 页（疑似分批产物），跳过")
            continue
        fresh = middle_to_docir(middle, pdf_path, page_offset=0, base_dir=middle_path.parent)
        plan = build_backfill_plan(docir, fresh, threshold=args.threshold)
        if not plan["ok"]:
            tot["skipped"] += 1
            unprocessed.append(f"{pid} · {(r['title'] or '')[:24]}: {plan['reason']}")
            print(f"[skip] {pid} · {(r['title'] or '')[:24]}: {plan['reason']}")
            continue
        changed, cap_changed = plan["changed"], plan.get("cap_changed", 0)
        matched, total_n = plan["matched"], plan["total"]
        if changed == 0 and cap_changed == 0:
            tot["unchanged"] += 1
            print(f"[ok-unchanged] {pid} · {(r['title'] or '')[:24]}: 匹配 {matched}/{total_n}，文本/图注无需变更")
            continue
        if args.apply:
            _atomic_write_json(docir_path, plan["docir"], Path(str(docir_path) + ".bak-inline-math"))
            tot["updated"] += 1
            print(f"[applied] {pid} · {(r['title'] or '')[:24]}: 匹配 {matched}/{total_n}，更新 {changed} 块 text、{cap_changed} 条图注/表题 -> {docir_path}")
        else:
            tot["would_update"] += 1
            print(f"[dry-run] {pid} · {(r['title'] or '')[:24]}: 匹配 {matched}/{total_n}，将更新 {changed} 块 text、{cap_changed} 条图注/表题")
        for bid, old_t, new_t in plan["examples"]:
            print(f"    示例 {bid}: {old_t!r}\n             -> {new_t!r}")
    print(f"== {mode} 汇总：扫描 {tot['scanned']}，"
          f"{'已更新 ' + str(tot['updated']) if args.apply else '待更新 ' + str(tot['would_update'])}，"
          f"无需改 {tot['unchanged']}，跳过 {tot['skipped']} ==")
    if not args.apply and tot["would_update"]:
        print("（dry-run 未写文件；确认后加 --apply 执行。回填不自动重译/重建 chunks 索引，"
              "过期译文已由 /translation 的 src_hash 过滤拦截。）")
    if args.apply and tot["skipped"]:
        for reason in unprocessed:
            print(f"[skip] {reason}", file=sys.stderr)
        print(f"[error] {tot['skipped']} 篇论文未处理（原因见上）", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
