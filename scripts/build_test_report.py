#!/usr/bin/env python
"""测试文档三件套的报告与追溯工具（testing 三件套的数字与锚点事实源）。

职责（与 docs/testing/README.md 的公约一致：数字不手写）：
1. 从门禁日志渲染报告数字段（复用 api/scripts/write_evidence.py 的解析器，不重复实现）；
2. 解析 docs/testing/02-测试用例/ 的分册表格，产出执行统计与追溯矩阵；
3. --backfill：按日志证据回填每条用例的「最近结果」列（证据层见 scripts/test_evidence.py）；
4. --check：报告的三项硬校验——
   a) 报告数字块与日志一致。数字块自带出处声明（紧随标题的 `<!-- evidence: ... -->`），
      校验按声明取日志；报告含数字块却没有声明、或声明的日志缺失，一律 FAIL，不静默跳过；
   b) 每条 P0/P1 用例有自动化锚点或执行记录（手工用例以「通过/失败 YYYY-MM-DD」为准）；
   c) 锚点指向的测试文件真实存在（pytest 名再核对用例函数存在）。

用法（仓库根下；路径均为仓库相对路径）：
    python scripts/build_test_report.py --stats                       # 用例统计 + 缺口清单
    python scripts/build_test_report.py --matrix                      # 追溯矩阵（评分点→分册→锚点）
    python scripts/build_test_report.py --cov-modules --pytest-serial-log <带覆盖率表的 pytest 日志>
    python scripts/build_test_report.py --render \
        --pytest-log docs/acceptance/tiered-index-s0/pytest_final.log \
        --vitest-log docs/acceptance/tiered-index-s0/vitest_s5b.log \
        --e2e-log  docs/acceptance/tiered-index-s0/playwright_final3.log \
        --eval-json docs/acceptance/tiered-index-s0/eval-full-after/eval_gold.json
    python scripts/build_test_report.py --report docs/testing/03-测试报告/<报告>.md --check
    python scripts/build_test_report.py --backfill [--dry-run] --pytest-log ... --e2e-log ... \
        --official-log ... --eval-json ...（证据参数见 add_argument；缺的证据对应锚点保持原格）

退出码：--check / --stats / --backfill 存在缺口时为 1，否则 0。
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "api" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_evidence as te
import write_evidence as we

CASES_DIR = ROOT / "docs" / "testing" / "02-测试用例"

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

# 锚点写的是泛指脚本、但用例预期只对应其中一项的，按用例号指定证据口径
TC_OVERRIDES = {
    "TC-SYS-P001": ("official", "3.2b"),   # 541 页解析耗时与峰值内存
    "TC-SYS-P009": ("pytest_seconds",),    # pytest 全量 ≤10 分钟
    "TC-SYS-P007": ("build_shared_kb",),   # 首屏共享 JS 体积
    "TC-SYS-P008": ("eval_fast_seconds",),  # eval-fast 耗时
    # docker 形态：compose 起栈全流程 / smoke_web 打容器端口（与 dev 形态的 D004 分开）
    "TC-SYS-C011": ("smoke_docker",),
    "TC-SYS-D003": ("docker_compose",),
    # 专项档：时序金标三项合判 / 长文档题库引文逐字（--eval-temporal-json / --eval-longdoc-json）
    "TC-CHT-E006": ("eval_temporal_all",),
    "TC-CHT-E007": ("eval_longdoc",),
    "TC-EVAL-E013": ("eval_longdoc",),
    # 密钥扫描 / git 钩子：锚点是配置文件路径，证据是专项日志（--gitleaks-* / --hooks-log）
    "TC-SYS-S012": ("gitleaks",),
    "TC-SYS-D006": ("git_hooks",),
}

NUMBERS_TITLE = "## 门禁数字（脚本渲染自日志，勿手写）"
EVIDENCE_KEYS = (("pytest", "pytest_log"), ("vitest", "vitest_log"),
                 ("e2e", "e2e_log"), ("eval", "eval_json"))
EVIDENCE_DECL = re.compile(r"<!--\s*evidence:\s*(.*?)\s*-->", re.DOTALL)
ROW_RE = re.compile(r"^\|\s*(TC-[A-Z]+-[A-Z]\d{3})\s*\|")
COV_ROW = re.compile(r"^(app[\\/][^\s]+?\.py)\s+(\d+)\s+(\d+)\s+(\d+)%")


def _iter_case_files() -> list[Path]:
    if not CASES_DIR.is_dir():
        return []
    return sorted(CASES_DIR.glob("TC-*.md"))


def parse_cases() -> list[dict]:
    """解析全部分册的用例行 → [{tc, name, prio, pre, steps, expect, anchor, raw}]。"""
    cases: list[dict] = []
    for f in _iter_case_files():
        for line in f.read_text(encoding="utf-8").splitlines():
            m = ROW_RE.match(line)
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


def _is_manual(anchor: str) -> bool:
    return not anchor.strip() or anchor.strip().lower().startswith("manual")


def _has_exec_record(result: str) -> bool:
    """手工执行记录：以「通过/失败 YYYY-MM-DD」开头的结果格。"""
    return bool(re.match(r"^(通过|失败)\s+20\d\d-\d\d-\d\d", result.strip()))


def anchor_stats(cases: list[dict]) -> dict:
    """无锚点 = 手工/空锚点且没有执行记录；P0/P1 的无锚点用例即补测任务单。"""
    no_anchor = [c for c in cases if _is_manual(c["anchor"]) and not _has_exec_record(c["result"])]
    p01_no_anchor = [c for c in no_anchor if c["prio"].upper() in ("P0", "P1")]
    dup: Counter = Counter(c["tc"] for c in cases)
    return {"total": len(cases),
            "manual_or_blank": sum(1 for c in cases if _is_manual(c["anchor"])),
            "no_anchor": len(no_anchor),
            "p01_no_anchor": p01_no_anchor,
            "dup_ids": {k: v for k, v in dup.items() if v > 1}}


def _anchor_file_exists(anchor: str) -> bool:
    """锚点目标是否存在。单元格允许用 `；`/`;` 连接多个锚点，逐段校验；
    每段文件名截断于 `#`、`：`/`:` 或中文括注 `（` 之前。"""
    parts = [a.strip() for a in re.split(r"[；;]", anchor.strip()) if a.strip()]
    if not parts:
        return True
    return all(_single_anchor_exists(a) for a in parts)


def _single_anchor_exists(anchor: str) -> bool:
    m = re.match(r"^(pytest|contract|vitest|e2e):([^#（:\s]+)", anchor.strip())
    if not m:
        return True  # eval:/script:/manual 不在本校验范围
    kind, rel = m.group(1), m.group(2).strip()
    if kind in ("pytest", "contract"):
        p = ROOT / "api" / rel
    elif kind == "vitest":
        p = ROOT / "web" / rel
    else:
        # e2e 锚点相对 web/e2e/（也容忍已带 e2e/ 前缀的写法）
        p = ROOT / "web" / (rel if rel.startswith("e2e/") else f"e2e/{rel}")
    if not p.is_file():
        return False
    if kind in ("pytest", "contract"):
        tm = re.search(r"::([^:]+)$", anchor.strip())
        if tm:
            return f"def {tm.group(1)}" in p.read_text(encoding="utf-8", errors="replace")
    return True


def orphan_test_files(cases: list[dict]) -> list[str]:
    """仓库里有、但没有任何用例锚点引用的测试文件（孤儿测试）。

    锚点引用在分册全文范围内扫描（含表格行与文末「覆盖文件补充」清单）。
    """
    cited: set[str] = set()
    pat = re.compile(r"(?:pytest|contract|vitest|e2e):([^#（):；;\s`|]+)")
    for f in _iter_case_files():
        for m in pat.finditer(f.read_text(encoding="utf-8")):
            cited.add(m.group(1).replace("\\", "/").split("/")[-1])
    orphans: list[str] = []
    for p in (ROOT / "api" / "tests").glob("test_*.py"):
        if p.name not in cited:
            orphans.append("api/tests/" + p.name)
    for p in (ROOT / "api" / "tests" / "contract").glob("test_*.py"):
        if p.name not in cited:
            orphans.append("api/tests/contract/" + p.name)
    for p in (ROOT / "web").rglob("*.test.ts"):
        if "node_modules" not in p.parts and p.name not in cited:
            orphans.append(str(p.relative_to(ROOT / "web")).replace("\\", "/"))
    for p in (ROOT / "web" / "e2e").glob("*.spec.ts"):
        if p.name not in cited:
            orphans.append("web/e2e/" + p.name)
    return sorted(orphans)


def _bad_anchors(cases: list[dict]) -> list[str]:
    return [c["tc"] + " → " + c["anchor"] for c in cases
            if not _is_manual(c["anchor"]) and not _anchor_file_exists(c["anchor"])]


def cmd_stats() -> int:
    cases = parse_cases()
    st = anchor_stats(cases)
    by = Counter(te.PASS if c["result"].startswith(te.PASS) else
                 te.FAIL if c["result"].startswith(te.FAIL) else
                 te.SKIP if c["result"].startswith(te.SKIP) else c["result"].split("（")[0][:8] or "空"
                 for c in cases)
    print(f"用例总数：{st['total']}（分册文件 {len(_iter_case_files())} 个）")
    print("结果分布：" + "、".join(f"{k} {v}" for k, v in by.most_common()))
    # 结果 × 优先级表（报告里的统计表由本段生成后粘贴，不手数）
    def _cat(c: dict) -> str:
        r = c["result"].strip()
        return r.split("（")[0].split(" ")[0][:8] or "未执行"

    prios = ["P0", "P1", "P2", "P3"]
    order = ["通过", "失败", "未执行", "阻塞", "列示"] + sorted(
        k for k in by if k.split("（")[0] not in ("通过", "失败", "未执行", "阻塞", "列示"))
    print("\n用例执行统计（结果 × 优先级）：")
    print("| 结果 | 合计 | " + " | ".join(prios) + " |")
    print("|---|---|" + "---|" * len(prios))
    for k in order:
        row = [sum(1 for c in cases if _cat(c) == k and c["prio"].upper() == p) for p in prios]
        if not any(row):
            continue
        print(f"| {k}{'（未激活）' if k == '列示' else ''} | {sum(row)} | " + " | ".join(map(str, row)) + " |")
    auto = re.compile(r"^(pytest|vitest|e2e|contract|eval|script)[:：]")
    failed = [c for c in cases if _cat(c) == "失败"]
    unexec = [c for c in cases if _cat(c) == "未执行"]
    print(f"\n失败 {len(failed)} 条：")
    for c in failed:
        print(f"  {c['tc']} {c['name']} —— {c['result'][:90]}")
    print(f"\n未执行 {len(unexec)} 条 = 手工/无锚点 {sum(1 for c in unexec if _is_manual(c['anchor']))} 条 + "
          f"有自动化锚点但无证据 {sum(1 for c in unexec if auto.match(c['anchor'].strip()))} 条；"
          f"其中 P0/P1 {sum(1 for c in unexec if c['prio'].upper() in ('P0', 'P1'))} 条：")
    for c in unexec:
        if c["prio"].upper() in ("P0", "P1"):
            print(f"  {c['tc']} [{c['prio']}] {c['name']}")
    print(f"手工/无锚点：{st['manual_or_blank']}；其中有执行记录：{st['manual_or_blank'] - st['no_anchor']}；"
          f"P0/P1 无锚点且无执行记录：{len(st['p01_no_anchor'])}")
    if st["dup_ids"]:
        print("重复编号：" + ", ".join(f"{k}x{v}" for k, v in st["dup_ids"].items()))
    bad_anchor = _bad_anchors(cases)
    if bad_anchor:
        print("锚点失效：")
        for b in bad_anchor:
            print("  " + b)
    if st["p01_no_anchor"]:
        print("P0/P1 无锚点且无执行记录（= 补测/手工执行任务单）：")
        for c in st["p01_no_anchor"]:
            print(f"  {c['tc']} {c['name']}（{c['file']}）")
    orphans = orphan_test_files(cases)
    print(f"孤儿测试文件（无锚点引用）：{len(orphans)}")
    for o in orphans[:20]:
        print("  " + o)
    problems = len(bad_anchor) + len(st["p01_no_anchor"]) + len(st["dup_ids"]) + len(orphans)
    print("结论：" + ("有缺口，见上" if problems else "锚点覆盖完整"))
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


# ---------------------------------------------------------------- 数字块
def _vitest_files(text: str) -> str:
    m = re.search(r"^\s*Test Files\s+(?:(\d+) failed \| )?(\d+) passed", text, re.MULTILINE)
    return m.group(2) if m else "?"


def render_numbers(paths: dict[str, str]) -> str:
    """从日志渲染报告的数字段（复用 write_evidence 解析器；缺失日志按 '?' 占位）。

    首行是出处声明（HTML 注注），--check 按声明取日志校验，数字块因此自带溯源。
    """
    def _read(rel: str) -> str:
        # 走证据层的读取器：accept_round 落盘的日志带终端颜色转义，不剥掉 vitest 汇总行解析不到
        return te._read(ROOT / rel if rel else None)

    py = we.parse_pytest(_read(paths["pytest_log"]))
    vt_text = _read(paths["vitest_log"])
    vt = we.parse_vitest(vt_text)
    pw = we.parse_playwright(_read(paths["e2e_log"]))
    ev = we.parse_eval((ROOT / paths["eval_json"]) if paths.get("eval_json") else None)
    missing = [name for name, key in EVIDENCE_KEYS if not _read(paths.get(key, ""))]
    note = f"\n\n> ⚠ 缺失日志：{'、'.join(missing)}（对应格以 ? 占位）\n" if missing else ""
    decl = "<!-- evidence: " + "; ".join(f"{name}={paths.get(key, '')}" for name, key in EVIDENCE_KEYS) + " -->"
    row_py = (f"| pytest | {py.get('passed', '?')} passed / {py.get('failed', '?')} failed"
              f"（total {py.get('total', '?')}） |")
    row_vt = (f"| vitest | {vt.get('passed', '?')} passed / {vt.get('failed', '?')} failed"
              f"（files {_vitest_files(vt_text)}） |")
    row_pw = f"| Playwright e2e | {pw.get('passed', '?')} passed / {pw.get('failed', '?')} failed |"
    row_ev = (f"| 金标评测 | {ev.get('gatesPassed', '?')}/{ev.get('gatesTotal', '?')} gates"
              f"（round {ev.get('round') or 'n/a'}） |")
    table = f"| 门禁 | 结果 |\n|---|---|\n{row_py}\n{row_vt}\n{row_pw}\n{row_ev}"
    return f"{NUMBERS_TITLE}\n\n{decl}\n\n{table}\n{note}"


def _report_paths(args: argparse.Namespace, text: str) -> tuple[dict[str, str], list[str]]:
    """数字块的日志来源：命令行参数优先，其次报告内的出处声明。返回 (paths, 问题列表)。"""
    paths = {key: getattr(args, key, "") or "" for _n, key in EVIDENCE_KEYS}
    problems: list[str] = []
    if any(paths.values()):
        return paths, problems
    m = EVIDENCE_DECL.search(text)
    if not m:
        return paths, ["报告含数字块但缺少出处声明（<!-- evidence: ... -->），无法校验；用 --render 重新生成"]
    for part in m.group(1).split(";"):
        name, _sep, rel = part.strip().partition("=")
        key = dict(EVIDENCE_KEYS).get(name.strip())
        if key:
            paths[key] = rel.strip()
    for name, key in EVIDENCE_KEYS:
        if not (ROOT / paths[key]).is_file():
            problems.append(f"数字块声明的{name}日志不存在：{paths[key] or '（空）'}")
    return paths, problems


def cmd_render(args: argparse.Namespace) -> int:
    paths = {key: getattr(args, key, "") or "" for _n, key in EVIDENCE_KEYS}
    print(render_numbers(paths))
    return 0


def _check_numbers(args: argparse.Namespace, text: str) -> list[str]:
    if NUMBERS_TITLE not in text:
        return []
    paths, problems = _report_paths(args, text)
    if problems:
        return problems
    block = render_numbers(paths).split("-->", 1)[1].strip()
    table = "\n".join(ln for ln in block.splitlines() if ln.startswith("|"))
    if table not in text:
        return ["报告内嵌数字块与日志解析结果不一致（重跑 --render 同步）"]
    return []


def cmd_check(args: argparse.Namespace) -> int:
    if not args.report:
        print("--check 需要 --report <报告.md>；仅校验用例库请用 --stats")
        return 2
    report = Path(args.report)
    problems: list[str] = []
    text = report.read_text(encoding="utf-8")
    problems += _check_numbers(args, text)
    cases = parse_cases()
    st = anchor_stats(cases)
    if st["p01_no_anchor"]:
        problems.append(f"P0/P1 无锚点且无执行记录 {len(st['p01_no_anchor'])} 条："
                        + ", ".join(c["tc"] for c in st["p01_no_anchor"][:10]))
    if st["dup_ids"]:
        problems.append("用例编号重复：" + ", ".join(st["dup_ids"]))
    bad = _bad_anchors(cases)
    if bad:
        problems.append("锚点失效：" + "；".join(bad[:10]))
    if problems:
        print("CHECK FAIL：")
        for p in problems:
            print("  - " + p)
        return 1
    print(f"CHECK PASS：报告 {report.name}；数字块与声明日志一致；用例 {st['total']} 条，锚点与执行记录覆盖完整")
    return 0


# ---------------------------------------------------------------- 结果回填
def cmd_backfill(args: argparse.Namespace) -> int:
    ev = te.Evidence(**{k: getattr(args, k, "") or "" for k in te.EVIDENCE_KEYS})
    changed: list[tuple[str, str, str, str]] = []
    same, no_ev = 0, []
    for f in _iter_case_files():
        with open(f, encoding="utf-8", newline="") as fh:  # 保留原有换行符（分册为 CRLF）
            lines = fh.read().split("\n")
        dirty = False
        for i, raw in enumerate(lines):
            cr = raw.endswith("\r")
            line = raw.rstrip("\r")
            if not ROW_RE.match(line):
                continue
            cols = [c.strip() for c in line.split("|")[1:-1]]
            if len(cols) < 8:
                continue
            tc, anchor, old = cols[0], cols[6], cols[7]
            verdict = ev.evaluate_cell(anchor, TC_OVERRIDES.get(tc))
            if verdict is None:
                if not _is_manual(anchor):
                    no_ev.append((tc, anchor, old))
                continue
            if verdict.text == old:
                same += 1
                continue
            end = line.rstrip().rfind("|")
            start = line.rstrip()[:end].rstrip().rfind("|")
            lines[i] = line[:start + 1].rstrip() + " " + verdict.text + " " + line[end:].lstrip() + ("\r" if cr else "")
            changed.append((f.name[:5], tc, old, verdict.text))
            dirty = True
        if dirty and not args.dry_run:
            f.write_text("\n".join(lines), encoding="utf-8", newline="")
    for booklet, tc, old, new in changed:
        print(f"{booklet} {tc}: {old or '（空）'}\n      → {new}")
    print(f"\n回填 {'（dry-run，未写盘）' if args.dry_run else ''}：改写 {len(changed)} 条，已一致 {same} 条，"
          f"有自动化锚点但无证据 {len(no_ev)} 条")
    for tc, anchor, old in no_ev:
        print(f"  无证据 {tc} ← {anchor[:60]}｜现格：{old[:30]}")
    return 1 if no_ev else 0


def cmd_cov(args: argparse.Namespace) -> int:
    """模块级覆盖率清单：低于 85% 的模块（计划准出标准要求逐个列明例外）。"""
    p = ROOT / args.pytest_serial_log if args.pytest_serial_log else None
    if not p or not p.is_file():
        print("--cov-modules 需要 --pytest-serial-log <带覆盖率表的 pytest 日志>")
        return 2
    rows = []
    for ln in p.read_text(encoding="utf-8", errors="replace").splitlines():
        m = COV_ROW.match(ln.strip())
        if m:
            rows.append((m.group(1).replace("\\", "/"), int(m.group(2)), int(m.group(3)), int(m.group(4))))
    stmts, miss = sum(r[1] for r in rows), sum(r[2] for r in rows)
    low = sorted((r for r in rows if r[3] < 85), key=lambda r: r[3])
    print(f"模块 {len(rows)} 个；总体 {(stmts - miss) / stmts * 100:.2f}%（{stmts} 语句 / 未覆盖 {miss}）")
    print(f"低于 85% 的模块：{len(low)} 个")
    for name, s, m, pct in low:
        print(f"  {pct:>3d}%  {name}（{s} 语句 / 未覆盖 {m}）")
    return 0


def _add_evidence_args(ap: argparse.ArgumentParser) -> None:
    for key, help_ in (
            ("pytest-log", "pytest 全量日志（-q 汇总；带 -rA 则逐条判定）"),
            ("vitest-log", "vitest 日志"), ("e2e-log", "Playwright 日志（list reporter）"),
            ("eval-json", "金标 full 评测 eval_gold.json"),
            ("pytest-serial-log", "serial-all 的 pytest 日志（含覆盖率表）"),
            ("eval-fast-json", "eval-fast 的 eval_gold.json"), ("eval-fast-log", "eval-fast 运行日志"),
            ("official-log", "官方 3 用例日志"), ("ab-json", "记忆 A/B 的 ab_eval.json"),
            ("build-log", "next build 日志"), ("serial-summary", "accept_round 的 summary.json"),
            ("p57-json", "解析矩阵 parse_report.json"), ("drill-log", "备份恢复演练日志"),
            ("smoke-log", "HTTP 冒烟日志"), ("eval-temporal-json", "时序金标档 eval_gold.json"),
            ("eval-longdoc-json", "长文档题库档 eval_gold.json"), ("eval-memory-json", "记忆消融 eval_memory.json"),
            ("copilot-log", "copilot_live 运行日志"), ("qa-latency-json", "qa 时延基线 JSON"),
            ("bench-retrieval-json", "检索微基准 JSON"), ("embed-throughput-json", "嵌入吞吐 JSON"),
            ("hooks-log", "git 钩子验证日志"), ("manifest-json", "评测证据清单 evidence_manifest.json"),
            ("gitleaks-log", "gitleaks 全历史扫描日志"), ("gitleaks-json", "gitleaks 报告（findings）"),
            ("gitleaks-control-log", "gitleaks 阳性对照日志"),
            ("smoke-docker-log", "docker 形态 smoke_web 日志"), ("docker-log", "compose 起栈全流程日志")):
        ap.add_argument("--" + key, default="", help=help_ + "（仓库相对路径）")


def main() -> int:
    ap = argparse.ArgumentParser(description="测试三件套报告与追溯工具")
    ap.add_argument("--stats", action="store_true", help="用例统计 + 缺口清单")
    ap.add_argument("--matrix", action="store_true", help="生成追溯矩阵")
    ap.add_argument("--cov-modules", action="store_true", help="列出低于 85% 的模块（需 --pytest-serial-log）")
    ap.add_argument("--render", action="store_true", help="从日志渲染数字段（带出处声明）")
    ap.add_argument("--backfill", action="store_true", help="按日志证据回填用例「最近结果」列")
    ap.add_argument("--dry-run", action="store_true", help="--backfill 只打印不写盘")
    ap.add_argument("--report", default="", help="--check 的目标报告")
    ap.add_argument("--check", action="store_true", help="校验报告/用例库")
    _add_evidence_args(ap)
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if args.stats:
        return cmd_stats()
    if args.matrix:
        return cmd_matrix()
    if args.cov_modules:
        return cmd_cov(args)
    if args.render:
        return cmd_render(args)
    if args.backfill:
        return cmd_backfill(args)
    if args.check:
        return cmd_check(args)
    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
