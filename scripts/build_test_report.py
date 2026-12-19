#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""测试文档三件套的报告与追溯工具（testing 三件套的数字与锚点事实源）。

职责（与 docs/testing/README.md 的公约一致：数字不手写）：
1. 从门禁日志渲染报告数字段（复用 api/scripts/write_evidence.py 的解析器，不重复实现）；
2. 解析 docs/testing/02-测试用例/ 的分册表格，产出执行统计与追溯矩阵；
3. --check：报告的三项硬校验——
   a) 报告引用的数字块与日志解析结果一致；
   b) 每条 P0/P1 用例有自动化锚点或手工执行记录；
   c) 锚点指向的测试文件真实存在（pytest 名再核对用例函数存在）。

用法（仓库根下）：
    python scripts/build_test_report.py --stats                       # 用例统计 + 缺口清单
    python scripts/build_test_report.py --matrix                      # 追溯矩阵（评分点→分册→锚点）
    python scripts/build_test_report.py --render \
        --pytest-log docs/acceptance/tiered-index-s0/pytest_s5.log \
        --vitest-log docs/acceptance/tiered-index-s0/vitest_s5b.log \
        --e2e-log  docs/acceptance/tiered-index-s0/playwright_s5.log \
        --eval-json docs/acceptance/tiered-index-s0/eval-full-after/eval_gold.json
    python scripts/build_test_report.py --report docs/testing/03-测试报告/<报告>.md --check

退出码：--check / --stats 存在缺口时为 1，否则 0。
"""
from __future__ import annotations

import argparse
import io
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "api" / "scripts"))

import write_evidence as we  # noqa: E402  复用日志解析器（parse_pytest/vitest/playwright/eval）

CASES_DIR = ROOT / "docs" / "testing" / "02-测试用例"
REPORTS_DIR = ROOT / "docs" / "testing" / "03-测试报告"

# 评分点 → 模块码对照（用例编号为 TC-<模块码>-<类型><序号>，与分册一一对应）
SCORE_MAP = [
    ("Agent / 工作流编排（9%）", ["TC-CHT", "TC-SYS-R"]),
    ("抗幻觉 RAG 与溯源（8%）", ["TC-CHT", "TC-EVAL"]),
    ("多模态与细粒度解析（7%）", ["TC-LIB", "TC-EVAL"]),
    ("Function Calling 与工具（6%）", ["（未实现——报告记缺口）"]),
    ("Prompt 与 Guardrails（5%）", ["TC-OBS", "TC-SYS-S"]),
    ("学术算法与图谱挖掘（10%）", ["TC-GRP"]),
    ("技术方案与 RAG 创新（8%）", ["TC-LIB", "TC-EVAL"]),
    ("科研交互模式创新（7%）", ["TC-RDR", "TC-DSC"]),
    ("代码质量与全栈架构（4%）", ["TC-SYS", "契约金标", "CI"]),
    ("可复现与部署（3%）", ["TC-SYS-D"]),
    ("渲染性能与内存（3%）", ["TC-SYS-P"]),
    ("功能闭环与用例通过（5%）", ["TC-EVAL"]),
    ("学术 UI/UX·联动阅读·流式（10%）", ["TC-CHT", "TC-RDR", "TC-SYS-C"]),
    ("痛点契合·AI4S·开源（15%）", ["（文档与答辩覆盖，不属自动化范围）"]),
]

SEP = "|"


def _iter_case_files() -> list[Path]:
    if not CASES_DIR.is_dir():
        return []
    return sorted(CASES_DIR.glob("TC-*.md"))


def parse_cases() -> list[dict]:
    """解析全部分册的用例行 → [{tc, name, prio, anchor, raw}]。"""
    cases: list[dict] = []
    for f in _iter_case_files():
        for line in io.open(f, encoding="utf-8"):
            line = line.rstrip("\n")
            m = re.match(r"^\|\s*(TC-[A-Z]+-[A-Z]\d{3})\s*\|", line)
            if not m:
                continue
            cols = [c.strip() for c in line.split("|")[1:-1]]
            if len(cols) < 8:
                continue
            cases.append({
                "tc": cols[0], "name": cols[1], "prio": cols[2],
                "pre": cols[3], "steps": cols[4], "expect": cols[5],
                "anchor": cols[6], "result": cols[7], "file": f.name,
            })
    return cases


def anchor_stats(cases: list[dict]) -> dict:
    no_anchor = [c for c in cases
                 if c["anchor"].lower().startswith("manual") or not c["anchor"]]
    p01_no_anchor = [c for c in no_anchor if c["prio"].upper() in ("P0", "P1")]
    dup = {}
    for c in cases:
        dup.setdefault(c["tc"], 0)
        dup[c["tc"]] += 1
    dups = {k: v for k, v in dup.items() if v > 1}
    return {"total": len(cases),
            "manual_or_blank": len(no_anchor),
            "p01_no_anchor": p01_no_anchor,
            "dup_ids": dups}


def _anchor_file_exists(anchor: str) -> bool:
    """锚点目标是否存在。单元格允许用 `；`/`;` 连接多个锚点，逐段校验；
    每段文件名截断于 `#`、`：`/`:` 或中文括注 `（` 之前。"""
    parts = [a.strip() for a in re.split(r"[；;]", anchor.strip()) if a.strip()]
    if not parts:
        return True
    return all(_single_anchor_exists(a) for a in parts)


def _single_anchor_exists(anchor: str) -> bool:
    m = re.match(r"^(pytest|vitest|e2e):([^#（:\s]+)", anchor.strip())
    if not m:
        return True  # eval:/script:/contract:/manual 不在本校验范围
    kind, rel = m.group(1), m.group(2).strip()
    if kind == "pytest":
        p = ROOT / "api" / rel
    elif kind == "vitest":
        p = ROOT / "web" / rel
    else:
        # e2e 锚点相对 web/e2e/（也容忍已带 e2e/ 前缀的写法）
        rel_e2e = rel if rel.startswith("e2e/") else f"e2e/{rel}"
        p = ROOT / "web" / rel_e2e
    if not p.is_file():
        return False
    if kind == "pytest":
        tm = re.search(r"::([^:]+)$", anchor.strip())
        if tm:
            text = p.read_text(encoding="utf-8", errors="replace")
            return f"def {tm.group(1)}" in text
    return True


def orphan_test_files(cases: list[dict]) -> list[str]:
    """仓库里有、但没有任何用例锚点引用的测试文件（孤儿测试）。

    锚点引用在分册全文范围内扫描（含表格行与文末「覆盖文件补充」清单）。
    """
    cited: set[str] = set()
    pat = re.compile(r"(?:pytest|vitest|e2e):([^#（):\s`|]+)")
    for f in _iter_case_files():
        text = f.read_text(encoding="utf-8")
        for m in pat.finditer(text):
            cited.add(m.group(1).replace("\\", "/").split("/")[-1])
    for c in cases:
        m = re.match(r"^(pytest|vitest|e2e):([^#（:\s]+)", c["anchor"].strip())
        if m:
            cited.add(m.group(2).replace("\\", "/").split("/")[-1])
    orphans: list[str] = []
    for p in (ROOT / "api" / "tests").glob("test_*.py"):
        if p.name not in cited:
            orphans.append("api/tests/" + p.name)
    for p in (ROOT / "web").rglob("*.test.ts"):
        if "node_modules" in p.parts:
            continue
        if p.name not in cited:
            orphans.append(str(p.relative_to(ROOT / "web")))
    for p in (ROOT / "web" / "e2e").glob("*.spec.ts"):
        if p.name not in cited:
            orphans.append("web/e2e/" + p.name)
    return sorted(orphans)


def cmd_stats() -> int:
    cases = parse_cases()
    st = anchor_stats(cases)
    print(f"用例总数：{st['total']}（分册文件 {_iter_case_files().__len__()} 个）")
    print(f"manual/无锚点：{st['manual_or_blank']}；其中 P0/P1 无锚点：{len(st['p01_no_anchor'])}")
    if st["dup_ids"]:
        print("重复编号：" + ", ".join(f"{k}x{v}" for k, v in st["dup_ids"].items()))
    bad_anchor = [c["tc"] + " → " + c["anchor"] for c in cases
                  if c["anchor"] and not c["anchor"].lower().startswith("manual")
                  and not _anchor_file_exists(c["anchor"])]
    if bad_anchor:
        print("锚点失效：")
        for b in bad_anchor:
            print("  " + b)
    if st["p01_no_anchor"]:
        print("P0/P1 无锚点（= 补测任务单）：")
        for c in st["p01_no_anchor"]:
            print(f"  {c['tc']} {c['name']}（{c['file']}）")
    orphans = orphan_test_files(cases)
    print(f"孤儿测试文件（无锚点引用）：{len(orphans)}")
    for o in orphans[:20]:
        print("  " + o)
    problems = (len(bad_anchor) + len(st["p01_no_anchor"]) + len(st["dup_ids"]))
    print("结论：" + ("有缺口，见上" if problems or orphans else "锚点覆盖完整"))
    return 1 if problems else 0


def cmd_matrix() -> int:
    cases = parse_cases()
    lines = ["# 追溯矩阵（脚本生成，勿手改）", "",
             "| 评分考察点 | 分册（模块码） | 已有用例数 |", "|---|---|---|"]
    for point, booklets in SCORE_MAP:
        n = sum(1 for c in cases
                if any(c["tc"].startswith(b) for b in booklets if b.startswith("TC")))
        lines.append(f"| {point} | {'、'.join(booklets)} | {n} |")
    files = _iter_case_files()
    lines += ["", f"分册已建：{len(files)} / 14 个文件"]
    out = ROOT / "docs" / "testing" / "README-MATRIX.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"→ 已写入 {out}")
    return 0


def render_numbers(pytest_log: str, vitest_log: str, e2e_log: str,
                   eval_json: str) -> str:
    """从日志渲染报告的数字段（复用 write_evidence 解析器；缺失日志按 '?' 占位）。"""
    r = ROOT

    def _read(rel: str) -> str:
        p = r / rel
        return p.read_text(encoding="utf-8", errors="replace") if rel and p.is_file() else ""

    py = we.parse_pytest(_read(pytest_log))
    vt = we.parse_vitest(_read(vitest_log))
    pw = we.parse_playwright(_read(e2e_log))
    ev = we.parse_eval((r / eval_json) if eval_json and (r / eval_json).is_file() else None)
    missing = [name for name, rel in
               (("pytest", pytest_log), ("vitest", vitest_log),
                ("e2e", e2e_log), ("eval", eval_json)) if not _read(rel)]
    note = f"\n\n> ⚠ 缺失日志：{'、'.join(missing)}（对应格以 ? 占位）\n" if missing else ""
    lines = [
        "## 门禁数字（脚本渲染自日志，勿手写）", "",
        "| 门禁 | 结果 |",
        "|---|---|",
        f"| pytest | {py.get('passed', '?')} passed / {py.get('failed', '?')} failed"
        f"（total {py.get('total', '?')}） |",
        f"| vitest | {vt.get('passed', '?')} passed / {vt.get('failed', '?')} failed"
        f"（files {vt.get('files', '?')}） |",
        f"| Playwright e2e | {pw.get('passed', '?')} passed / {pw.get('failed', '?')} failed |",
        f"| 金标评测 | {ev.get('gatesPassed', '?')}/{ev.get('gatesTotal', '?')} gates"
        f"（round {ev.get('round') or 'n/a'}） |",
    ]
    return "\n".join(lines) + "\n" + note


def cmd_render(args: argparse.Namespace) -> int:
    print(render_numbers(args.pytest_log, args.vitest_log, args.e2e_log, args.eval_json))
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    if not args.report:
        print("--check 需要 --report <报告.md>；仅校验用例库请用 --stats")
        return 2
    report = Path(args.report)
    problems: list[str] = []
    text = report.read_text(encoding="utf-8")
    # a) 报告内嵌数字块与日志一致
    if "（脚本渲染自日志，勿手写）" in text and args.pytest_log:
        block = render_numbers(args.pytest_log, args.vitest_log,
                               args.e2e_log, args.eval_json)
        body = block.split("|---|---|", 1)[1].strip()
        if body not in text:
            problems.append("报告内嵌数字块与日志解析结果不一致（重跑 --render 同步）")
    # b) P0/P1 锚点覆盖
    cases = parse_cases()
    st = anchor_stats(cases)
    if st["p01_no_anchor"]:
        problems.append(f"P0/P1 无锚点 {len(st['p01_no_anchor'])} 条："
                        + ", ".join(c["tc"] for c in st["p01_no_anchor"][:10]))
    if st["dup_ids"]:
        problems.append("用例编号重复：" + ", ".join(st["dup_ids"]))
    # c) 锚点存在性
    bad = [c["tc"] for c in cases
           if c["anchor"] and not c["anchor"].lower().startswith("manual")
           and not _anchor_file_exists(c["anchor"])]
    if bad:
        problems.append("锚点失效：" + ", ".join(bad[:10]))
    if problems:
        print("CHECK FAIL：")
        for p in problems:
            print("  - " + p)
        return 1
    print(f"CHECK PASS：报告 {report.name}；用例 {st['total']} 条，锚点覆盖完整")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="测试三件套报告与追溯工具")
    ap.add_argument("--stats", action="store_true", help="用例统计 + 缺口清单")
    ap.add_argument("--matrix", action="store_true", help="生成追溯矩阵")
    ap.add_argument("--render", action="store_true", help="从日志渲染数字段")
    ap.add_argument("--report", default="", help="--check 的目标报告")
    ap.add_argument("--check", action="store_true", help="校验报告/用例库")
    ap.add_argument("--pytest-log", default="")
    ap.add_argument("--vitest-log", default="")
    ap.add_argument("--e2e-log", default="")
    ap.add_argument("--eval-json", default="")
    args = ap.parse_args()
    if args.stats:
        return cmd_stats()
    if args.matrix:
        return cmd_matrix()
    if args.render:
        return cmd_render(args)
    if args.check:
        return cmd_check(args)
    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
