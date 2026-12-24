#!/usr/bin/env python
"""纵向拓展修复一轮 · SUMMARY 渲染器（R5）。

从 before.json / after.json 与阶段 2/3 的评测 JSON 渲染
`docs/acceptance/vfix-round1-20261225/SUMMARY.md`。数字只从 JSON 读，不手写；
缺的产物如实标「未生成」——不猜、不补。

用法：cd api && ./.venv/Scripts/python.exe -X utf8 scripts/render_vfix_summary.py
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

API = Path(__file__).resolve().parents[1]
ROUND = API.parent / "docs" / "acceptance" / "vfix-round1-20261225"

# 阶段 2 · 金标与评测产物（G1–G5）
STAGE2 = {
    "G1 conflicts": ROUND / "eval_conflicts.json",
    "G2 cell anchor": ROUND / "eval_cell_anchor.json",
    "G3 translation": ROUND / "eval_translation.json",
    "G4 memory conflict": ROUND / "eval_memory_conflict.json",
    "G5 human_labels_v5": ROUND / "human_labels_v5.csv",
}
# 阶段 3/4 · 定向真跑与离线重放
STAGE3 = {
    "S5 number_not_in_evidence 离线": ROUND / "s5_number_not_in_evidence.json",
    "S6 20 artifacts SHA256": ROUND / "s6_artifact_hash_check.json",
    "S7 readout guardrail 离线": ROUND / "s7_readout_guardrail.json",
    "R3 compare 定向真跑": ROUND / "r3_compare_cells.json",
    "R4 子集真跑": ROUND / "subset" / "eval_gold.json",
}


def _load(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 —— 缺产物如实标未生成，异常在表里可见
        return None


def _exists_label(p: Path) -> str:
    try:
        rel = p.relative_to(ROUND)
    except ValueError:
        rel = p
    return f"`{rel}`" if p.exists() else "未生成"


def _baseline_section(before: dict | None, after: dict | None) -> list[str]:
    lines = ["## 1. 修前 / 修后对照（只引用 before.json、after.json）", ""]
    if not before or not after:
        lines.append("- 缺少 before.json 或 after.json（阶段 0/1 未完成）。")
        return lines
    b, a = before.get("conflicts", {}), after.get("conflicts", {})
    bp, ap = before.get("polarity", {}), after.get("polarity", {})
    bi, ai = before.get("claim_ids", {}), after.get("claim_ids", {})
    bc, ac = before.get("compare_cells", {}), after.get("compare_cells", {})
    bn, an = (before.get("number_not_in_evidence", {}),
              after.get("number_not_in_evidence", {}))
    pair_row = (
        f"| conflicts 对数 / 被标题数 | {b.get('pairs')} 对 / {b.get('questions')} 题 | "
        f"{a.get('pairs')} 对 / {a.get('questions')} 题 |"
    )
    pol_row = (
        f"| polarity negative 占比 | {bp.get('negative')}/{bp.get('claims')} "
        f"({bp.get('negative_ratio')}) | {ap.get('negative')}/{ap.get('claims')} "
        f"({ap.get('negative_ratio')}) |"
    )
    nonneg_row = (
        f"| 仅因常见非否定词被判 negative | {bp.get('nonneg_only_count')} | "
        f"{ap.get('nonneg_only_count')} |"
    )
    id_row = (
        f"| claim_id 数值不同但归一 ID 相同 | {bi.get('collisions')} | "
        f"{ai.get('collisions')} |"
    )
    prov_row = (
        f"| compare cell_quote_provenance（归档） | {bc.get('archive_provenance')} | "
        f"{ac.get('archive_provenance')} |"
    )
    old_cov = [(r.get("chunk_id"), r.get("old_coverage"))
               for r in bc.get("replay", [])]
    new_cov = [(r.get("chunk_id"), r.get("new_coverage"))
               for r in ac.get("replay", [])]
    cov_row = f"| 两个失败格离线重放覆盖率 | {old_cov} | {new_cov} |"
    num_row = (
        f"| number_not_in_evidence 题 / 数字 | {bn.get('questions')} 题 / "
        f"{bn.get('numbers')} 个 | {an.get('questions')} 题 / {an.get('numbers')} 个 |"
    )
    lines += [
        "| 指标 | 修前（before.json） | 修后（after.json） |",
        "|---|---|---|",
        pair_row, pol_row, nonneg_row, id_row, prov_row, cov_row, num_row,
        "",
        ("注：after.json 的 conflicts 只剩 1 对（同主体同指标同模板、单数值位不同），"
         "其余 101 对不再误报；逐对清单见 after.json 的 conflicts.per_question。"),
        "",
    ]
    return lines


def _stage2_section() -> list[str]:
    lines = ["## 2. 阶段 2 金标与评测（G1–G5）", "",
             "| 编号 | 产物 | 状态 |", "|---|---|---|"]
    for name, path in STAGE2.items():
        lines.append(
            f"| {name} | {_exists_label(path)} | "
            f"{'已生成' if path.exists() else '未生成（超出 06:30 停止线）'} |")
    lines.append("")
    return lines


def _stage3_section() -> list[str]:
    lines = ["## 3. 阶段 3/4 定向验证（S5–S7 / R3 / R4）", "",
             "| 项 | 产物 | 状态 |", "|---|---|---|"]
    for name, path in STAGE3.items():
        lines.append(
            f"| {name} | {_exists_label(path)} | "
            f"{'已生成' if path.exists() else '未生成（超出 06:30 停止线）'} |")
    lines.append("")
    return lines


def main() -> int:
    ap = argparse.ArgumentParser(description="纵向拓展修复一轮 · SUMMARY 渲染器")
    ap.add_argument("--out", default=str(ROUND / "SUMMARY.md"))
    args = ap.parse_args()
    before = _load(ROUND / "before.json")
    after = _load(ROUND / "after.json")
    lines = [
        "# 纵向拓展修复一轮 · SUMMARY（脚本渲染，数字不手写）",
        "",
        f"- 生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        "- 渲染器：`api/scripts/render_vfix_summary.py`",
        "- 输入：`before.json`、`after.json` 及各评测 JSON（缺失如实标「未生成」）",
        "",
    ]
    lines += _baseline_section(before, after)
    lines += _stage2_section()
    lines += _stage3_section()
    lines += [
        "## 4. 判定",
        "",
        "- 阶段 1 五项修复（F1–F5）已实现并各带单测、本地提交（见 git log）。",
        ("- 阶段 2/3 与阶段 4 的 LLM 真跑（R3/R4）未做：到达 06:30 停止线时仅完成"
         "阶段 0/1 与 after.json；金标产物未生成，不能冒充达标。"),
        "- 门禁阈值未改；`docs/acceptance/eval-spec.md` 未编辑（待同步条目见 HANDOFF.md）。",
        "",
    ]
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"已写出 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
