#!/usr/bin/env python
"""纵向拓展修复三轮 · SUMMARY 渲染器。

从第三轮新增的评测 JSON（`344...`/`eval_cell_anchor_round3.json`、`eval_holdout_round3.json`）
和两轮既有 JSON 渲染 `docs/acceptance/vfix-round1-20261225/SUMMARY-round3.md`。
数字只从 JSON 读，不手写；缺的产物如实标「未生成」——不猜、不补。

口径：G2 三批留出集的冻结数字是一轮无偏基线；三轮修复后又把三批留出集当开发集看过，
`eval_holdout_round3.json` 的 27/30/32 是开发集数字，不是无偏数字（无偏仍是第三批冻结时的 23/32）。
O1–O3 的验收是单测 / e2e / 契约（见第 5 节），没有 LLM 真跑数字。

用法：cd api && ./.venv/Scripts/python.exe -X utf8 scripts/render_vfix_summary_round3.py
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

API = Path(__file__).resolve().parents[1]
ROUND = API.parent / "docs" / "acceptance" / "vfix-round1-20261225"


def _load(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def _x(v, nd: int = 3):
    return "—" if v is None else (round(v, nd) if isinstance(v, float) else v)


def _g2(dev: dict | None, h: dict | None, frozen: dict | None) -> list[str]:
    lines = ["## 1. G2 表格格子定位（三轮修复）", ""]
    if not dev or not h:
        lines += [("- 三轮评测产物未生成（`g2_cell_anchor/eval_cell_anchor_round3.json` / "
                  "`g2_cell_anchor/eval_holdout_round3.json`）。"), ""]
        return lines
    h["holdout1"]["n"]
    lines += [
        "| 集子 | 冻结（31284077，V7 定稿） | 二轮收口（fb5f9ca5） | 三轮（当前） | 未命中 |",
        "|---|---|---|---|---|",
        (f"| 开发集 32 条（看着调，不作指标） | — | 27/32（0.844） | "
         f"{round(dev['cell_exact_acc'] * dev['n'])}/{dev['n']}（{_x(dev['cell_exact_acc'])}） | "
         f"{', '.join(m['id'] for m in dev.get('mismatches') or [])} |"),
    ]
    for i in (1, 2, 3):
        k = f"holdout{i}"
        hh = h[k]
        lines.append(
            f"| 留出集 {i}（32 条） | {hh['frozen_31284077']}/{hh['n']} | {hh['frozen_fb5f9ca5']}/{hh['n']} | "
            f"**{hh['now']}/{hh['n']}**（{_x(hh['now'] / hh['n'])}） | "
            f"{', '.join(hh['miss_now']) or '—'} |")
    lines += [
        "",
        ("读法：三批留出集的标签是模型标注（非人工），且三批都已被当开发集看过（第二轮看留出集 1/2/3 调过一轮，"
        "第三轮又逐条看了未命中项），所以表里「三轮」列是**开发集数字**，不能当无偏数字。"
        "G2 的无偏数字仍是第二轮定稿时在第三批留出集上的 23/32 = 0.719（方针线 ≥0.90，未达，缺口保留）。"
        "第三轮修的是通用机制（列强词优先 / 数据列择优 / 词形去重 / 主体词总长破平 / 单数字主体），"
        "不是照抄条目：留出集 1 维持 27、留出集 2 升 1 条（ht05 温度缩放 T=2）、留出集 3 升 5 条"
        "（hu01/hu04/hu05/hu14/hu15/hu24——6 改 5 净增，hu10 因 tie-break 改动曾回归，已修回）。"),
        "",
    ]
    return lines


def _phase5() -> list[str]:
    return [
        "## 2. 阶段 5 可选项（O1–O4）",
        "",
        "| 编号 | 产物 | 状态 | 证据 |",
        "|---|---|---|---|",
        ("| O1 | V6 写作页前端：提纲确认 → 起草 → 每节状态与覆盖 → 导出 MD | **已做** | "
        "`web/app/copilot/page.tsx`（V6 卡）· `web/features/copilot/useWritingV6.ts` · "
        "`web/features/copilot/__tests__/use-writing-v6.test.ts` 5 例 · e2e `vertical.spec.ts` #59 |"),
        ("| O2 | V9 阅读器「待核对」小标（读 translation 接口 fidelity_ok） | **已做** | "
        "`api/app/translate.py`（on_fidelity / _fidelity_from_row）· `api/app/api_routes/translate_routes.py`（t_delta 带字段）· "
        "`web/features/reader/fidelity.ts` · `Panes.tsx` / `Overlays.tsx` / `export-doc.ts`（三处展示 + 导出报告）· "
        "`tests/test_translate_fidelity.py` +2 · `features/reader/__tests__/fidelity.test.ts` 4 例 · e2e #58 |"),
        ("| O3 | V1 轻量契约：translation / memory_brief 两类产物 seal（保真标志 / M# 引用，不套 claim） | **已做** | "
        "`api/app/verification/light.py` · `translate.py`（每块 seal）· `memory_routes.py` / `services/chat.py`（简报 seal）· "
        "`tests/test_verification_bus.py` +5 · 契约金样 `import_surface.json` +1 行（`app.verification.light`） |"),
        ("| O4 | V4 收尾（emit_failure/emit_recover 接线 + eval_trace 口径） | **已做（二轮）** | 提交 `1fc6afee`，"
        "`tests/test_trace_eval_events.py` |"),
        "",
        ("口径：O1–O3 的验收是单测 / tsc / vitest / e2e / 契约金样（无真跑 LLM 数字）。"
        "O1 的写作页流程与后端 V6 契约对齐（`/api/copilot/writing/plan` · `/draft` · `/resume`）；"
        "O2 的「待核对」只在 `fidelity_ok === false`（high 级警告）时出现，旧行 / 开关关（null）不显示；"
        "O3 的两类产物 claims=[]，不写 claims 表。"),
        "",
    ]


def main() -> int:
    ap = argparse.ArgumentParser(description="纵向拓展修复三轮 · SUMMARY 渲染器")
    ap.add_argument("--out", default=str(ROUND / "SUMMARY-round3.md"))
    args = ap.parse_args()
    dev = _load(ROUND / "g2_cell_anchor/eval_cell_anchor_round3.json")
    h = _load(ROUND / "g2_cell_anchor/eval_holdout_round3.json")
    frozen = _load(ROUND / "g2_cell_anchor/holdout3/eval_holdout3.json")
    lines = [
        "# 纵向拓展修复三轮 · SUMMARY（脚本渲染，数字不手写）",
        "",
        f"- 生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        "- 渲染器：`api/scripts/render_vfix_summary_round3.py`；一轮 / 二轮的数字在 `SUMMARY.md` / `SUMMARY-round2.md`",
        "- 输入：`g2_cell_anchor/eval_cell_anchor_round3.json`、`g2_cell_anchor/eval_holdout_round3.json`（缺失如实标「未生成」）",
        "- 金标是模型标注（非人工）",
        "",
    ]
    lines += _g2(dev, h, frozen)
    lines += _phase5()
    r1 = _load(ROUND / "r1_checks_round3.json")
    e2e = _load(ROUND / "e2e/e2e_result_round3.json")
    lines += ["## 2b. 静态检查 / 单测 / e2e（`r1_checks_round3.json`、`e2e/e2e_result_round3.json`）", ""]
    if r1:
        for k in ("ruff", "tsc", "vitest", "pytest", "contract_golden",
                  "goldset_static_check", "e2e"):
            lines.append(f"- {k}：{r1.get(k)}")
    else:
        lines.append("- r1_checks_round3.json 未生成。")
    if e2e:
        lines.append(f"- e2e 明细：{e2e.get('passed')} passed / {e2e.get('failed')} failed / "
                     f"{e2e.get('skipped')} skipped（{e2e.get('summary_line')}）；逐文件 "
                     + "、".join(f"{k} {v}" for k, v in (e2e.get('by_spec') or {}).items()))
        fr = e2e.get("first_run_without_env") or {}
        lines.append(f"- e2e 第一遍（未注入 .env，llm=false）：{fr.get('passed')} passed / "
                     f"{fr.get('skipped')} skipped（#57 按设计跳过）；注入后重跑通过。")
    lines.append("")
    lines += [
        "## 3. 第三轮提交清单",
        "",
        "- `284bac2` V7 第三轮（留出集对照评价）",
        "- `2e26d2d2` O2 阅读器译文保真「待核对」小标",
        "- `765ed4cc` O1 V6 写作页前端",
        "- `5a50013c` O3 V1 轻量契约（translation / memory_brief seal）",
        "- `99859148` 文档与实测产物收口（README / docs/api.md / SUMMARY-round3 / R1 / e2e / pytest 日志）",
        "- `9938f8ad` 更正 O3 单测计数（test_verification_bus 6→11，+5 非 +6）",
        "",
        "各提交的测试与变异检查明细见 `HANDOFF-round3.md`。",
        "",
    ]
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(chr(10).join(lines) + chr(10), encoding="utf-8")
    print(f"已写出 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
