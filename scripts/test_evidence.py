#!/usr/bin/env python
"""用例结果的证据层：从门禁日志判定一条自动化锚点是否通过（供 build_test_report.py --backfill）。

原则：
- 只读日志、不改阈值；一条锚点没有对应证据就返回 None（回填时保留原格，并进缺口清单）。
- pytest 日志带 `-rA` 逐条汇总时按条判定；只有 `-q` 汇总行时按文件判定，结果里注明「文件级」。
- 每条结果带证据摘要与日志日期，格式：`<状态> <日期>（<证据>）`。
"""
from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

PASS, FAIL, SKIP = "通过", "失败", "跳过"

# Evidence(...) 接受的证据关键字（与 build_test_report.py 的 --<名> 参数一一对应）
EVIDENCE_KEYS = ("pytest_log", "vitest_log", "e2e_log", "eval_json", "pytest_serial_log",
                 "eval_fast_json", "eval_fast_log", "official_log", "ab_json", "build_log",
                 "serial_summary", "p57_json", "drill_log", "smoke_log")


@dataclass
class Verdict:
    status: str
    detail: str
    date: str

    @property
    def text(self) -> str:
        return f"{self.status} {self.date}（{self.detail}）"


ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _read(path: str | Path | None) -> str:
    p = Path(path) if path else None
    # accept_round 落盘的日志带终端颜色转义，解析前统一剥掉
    return ANSI.sub("", p.read_text(encoding="utf-8", errors="replace")) if p and p.is_file() else ""


def _load_json(path: str | Path | None) -> dict | list | None:
    p = Path(path) if path else None
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p and p.is_file() else None
    except json.JSONDecodeError:
        return None


def _mtime_date(path: str | Path | None) -> str:
    p = Path(path) if path else None
    try:
        return datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d") if p and p.exists() else ""
    except OSError:
        return ""


def _grab(pattern: str, text: str, default: str = "") -> str:
    m = re.search(pattern, text)
    return m.group(1) if m else default


def _fmt_secs(seconds: float | None) -> str:
    if seconds is None:
        return "?"
    return f"{int(seconds // 60)}m{int(seconds % 60):02d}s"


def _hms_to_s(t: tuple) -> float:
    """loguru 时间戳 (HH, MM, SS, ms) → 当日秒数。"""
    return int(t[0]) * 3600 + int(t[1]) * 60 + int(t[2]) + int(t[3]) / 1000


# ---------------------------------------------------------------- 日志解析
PY_LINE = re.compile(r"^(PASSED|FAILED|ERROR|XFAIL|XPASS)\s+(\S+?)(?:\s+-\s.*)?$")
# -rA 的 SKIPPED 行不带函数名：`SKIPPED [1] tests/x.py:18: 原因`——只能按文件计数
PY_SKIP = re.compile(r"^SKIPPED\s+\[\d+\]\s+(\S+?):\d+:")
PY_SUMMARY = re.compile(r"^((?:\d+ \w+,\s*)*\d+ \w+) in ([\d.]+)s", re.MULTILINE)
VT_LINE = re.compile(r"^\s*(✓|❯|×|↓)\s+(\S+?\.test\.tsx?)\s+\((\d+) tests?([^)]*)\)", re.MULTILINE)
VT_TESTS = re.compile(r"^\s*Tests\s+(?:(\d+) failed \| )?(\d+) passed", re.MULTILINE)
VT_FILES = re.compile(r"^\s*Test Files\s+(?:(\d+) failed \| )?(\d+) passed", re.MULTILINE)
PW_LINE = re.compile(r"^\s{2}(ok|x|-)\s+\d+\s+e2e[\\/](\S+?):\d+:\d+\s+›", re.MULTILINE)
PW_LINE_REPORTER = re.compile(r"^\[\d+/\d+\]\s+e2e[\\/](\S+?):\d+:\d+\s+›", re.MULTILINE)
PW_SUM = {k: re.compile(rf"^\s*(\d+) {k}\b", re.MULTILINE) for k in ("passed", "failed", "skipped", "flaky")}
OFF_LINE = re.compile(r"^\[(PASS|FAIL)\]\s+(3\.1|3\.2a|3\.2b)\b(.*)$", re.MULTILINE)
OFF_SUM = re.compile(r"== 汇总：(\d+)/(\d) PASS ==")
BUILD_LINE = re.compile(r"^[├└]?\s*[○ƒ]?\s*(/\S*)\s+[\d.]+\s+k?B\s+([\d.]+)\s+kB", re.MULTILINE)
DRILL_TABLES = r"逐表核对：(\d+) 表一致"
LOGURU_TS = re.compile(r"(\d{2}):(\d{2}):(\d{2})\.(\d{3})")


def parse_pytest(text: str) -> dict:
    nodes: dict[str, set[str]] = {}
    skipped_files: Counter = Counter()
    for ln in text.splitlines():
        s = ln.strip()
        ms = PY_SKIP.match(s)
        if ms:
            skipped_files[ms.group(1).replace("\\", "/")] += 1
            continue
        m = PY_LINE.match(s)
        if m:
            nodes.setdefault(m.group(2).replace("\\", "/").split("[", 1)[0], set()).add(m.group(1))
    totals: dict[str, int] = {}
    seconds = None
    sm = PY_SUMMARY.search(text)
    if sm:
        totals = {w: int(n) for n, w in re.findall(r"(\d+) (\w+)", sm.group(1))}
        seconds = float(sm.group(2))
    return {"nodes": nodes, "skipped_files": dict(skipped_files), "totals": totals, "seconds": seconds}


def parse_vitest(text: str) -> dict:
    files: dict[str, str] = {}
    for mark, rel, _n, _rest in VT_LINE.findall(text):
        files[rel.replace("\\", "/")] = {"✓": PASS, "↓": SKIP}.get(mark, FAIL)
    tm, fm = VT_TESTS.search(text), VT_FILES.search(text)
    return {"files": files,
            "passed": int(tm.group(2)) if tm else None,
            "failed": int(tm.group(1) or 0) if tm else None,
            "files_total": int(fm.group(2)) if fm else None}


def parse_playwright(text: str) -> dict:
    per: dict[str, Counter] = {}
    for mark, rel in PW_LINE.findall(text):
        per.setdefault(rel.replace("\\", "/"), Counter())[{"ok": PASS, "x": FAIL, "-": SKIP}[mark]] += 1
    sums = {k: max((int(m.group(1)) for m in rx.finditer(text)), default=None) for k, rx in PW_SUM.items()}
    if not per:
        # line reporter 没有 ok/x 标记：仅当整轮 0 failed / 0 flaky 时才能按 spec 记通过
        clean = not sums["failed"] and not sums["flaky"]
        for rel in (PW_LINE_REPORTER.findall(text) if clean else []):
            per.setdefault(rel.replace("\\", "/"), Counter())[PASS] += 1
    return {"specs": {k: dict(v) for k, v in per.items()}, "summary": sums}


def parse_official(text: str) -> dict:
    cases = {}
    for status, cid, rest in OFF_LINE.findall(text):
        cases[cid] = {
            "status": PASS if status == "PASS" else FAIL,
            "score": _grab(r"score=([\d.]+)", rest), "engine": _grab(r"engine=([\w-]+)", rest),
            "coverage": _grab(r"coverage=([\d.]+)", rest), "secs": _grab(r"· (\d+)s ·", rest),
            "peak_mb": _grab(r"峰值内存=([\d.]+)MB", rest), "max_page": _grab(r"正文块最大页=(\d+)", rest),
            "toc_layer": _grab(r"目录层 (\d+) 条", rest), "toc": _grab(r"toc=(\d+)", rest),
            "diff_cells": _grab(r"数值变化=(\d+)", rest),
        }
    sm = OFF_SUM.search(text)
    return {"cases": cases, "summary": (sm.group(1), sm.group(2)) if sm else None}


def parse_build(text: str) -> dict:
    sizes = {route: float(kb) for route, kb in BUILD_LINE.findall(text)}
    return {"routes": sizes, "shared_kb": min(sizes.values()) if sizes else None}


_EVAL_VALUES = {
    "recall_at5": lambda d: f"recall@5={d.get('recall_at5')}",
    "strict_recall_at5": lambda d: f"strict@5={d.get('strict_recall_at5')}",
    "core_recall_at5": lambda d: "core_recall 见门禁",
    "core_mrr_at5": lambda d: "core_mrr 见门禁",
    "refusal_out_of_domain": lambda d: f"refusal={d.get('refusal_accuracy')}",
    "abstain_in_corpus": lambda d: (
        f"abstain={(d.get('core_answer') or {}).get('abstain_rule_rates', {}).get('abstain_in_corpus')}"),
    "rubric8": lambda d: (
        f"rubric8={(d.get('rubric') or {}).get('pass_rate')}"
        f"（{(d.get('rubric') or {}).get('pass_count')}/{(d.get('rubric') or {}).get('total')}）"),
    "anchor_precision": lambda d: f"anchor_precision={(d.get('generative') or {}).get('anchor_precision')}",
    "anchor_claims": lambda d: f"anchor_claims={(d.get('generative') or {}).get('anchor_claims')}",
    "invalid_citation_count": lambda d: f"invalid_citation_count={d.get('invalid_citation_count')}",
    "compare_cell_quote": lambda d: f"compare_cell_quote={(d.get('compare') or {}).get('cell_quote_provenance')}",
    "compare_missing_honest": lambda d: f"missing_honest={(d.get('compare') or {}).get('missing_honest')}",
}


class Evidence:
    """各证据文件的解析结果 + 单锚点判定。构造参数均为可选路径（仓库相对或绝对）。"""

    def __init__(self, **paths: str) -> None:
        self.py_src, self.py_serial_src = paths.get("pytest_log"), paths.get("pytest_serial_log")
        self.py = parse_pytest(_read(self.py_src))
        self.py_date = _mtime_date(self.py_src)
        self.py_serial = parse_pytest(_read(self.py_serial_src))
        self.py_serial_date = _mtime_date(self.py_serial_src)
        self.vt = parse_vitest(_read(paths.get("vitest_log")))
        self.vt_date = _mtime_date(paths.get("vitest_log"))
        self.pw = parse_playwright(_read(paths.get("e2e_log")))
        self.pw_date = _mtime_date(paths.get("e2e_log"))
        self.ev = _load_json(paths.get("eval_json")) or {}
        self.ev_date = str(self.ev.get("time", ""))[:10]
        self.fast = _load_json(paths.get("eval_fast_json")) or {}
        self.fast_date = str(self.fast.get("time", ""))[:10]
        fast_text = _read(paths.get("eval_fast_log"))
        ts = LOGURU_TS.findall(fast_text)
        if len(ts) >= 2:
            self.fast_seconds = _hms_to_s(ts[-1]) - _hms_to_s(ts[0])
        else:
            self.fast_seconds = None
        self.off = parse_official(_read(paths.get("official_log")))
        self.off_date = _mtime_date(paths.get("official_log"))
        self.ab = _load_json(paths.get("ab_json")) or {}
        self.ab_date = str((self.ab.get("meta") or {}).get("generated_at", ""))[:10]
        self.build = parse_build(_read(paths.get("build_log")))
        self.build_date = _mtime_date(paths.get("build_log"))
        self.serial = _load_json(paths.get("serial_summary")) or []
        self.serial_date = _mtime_date(paths.get("serial_summary"))
        self.p57 = _load_json(paths.get("p57_json")) or {}
        self.p57_date = str((self.p57.get("meta") or {}).get("finished_at", ""))[:10]
        self.drill_text = _read(paths.get("drill_log"))
        self.drill_date = _mtime_date(paths.get("drill_log"))
        self.smoke_text = _read(paths.get("smoke_log"))
        self.smoke_date = _mtime_date(paths.get("smoke_log"))

    # ---- pytest / contract（contract 金标本身就在 pytest 全量里）
    def pytest(self, rel: str, func: str | None = None) -> Verdict | None:
        base = rel.replace("\\", "/")
        if not self.py["totals"] and not self.py["nodes"]:
            return None
        if self.py["nodes"]:
            # -rA 的 SKIPPED 行只有「文件:行」没有函数名，跳过数只能按文件计
            skipped = self.py["skipped_files"].get(base, 0)
            if func:
                key = f"{base}::{func}"
                sel = [(n, st) for n, st in self.py["nodes"].items()
                       if n == key or n.startswith(key + "[")]
                if not sel and skipped:
                    return Verdict(SKIP, "pytest 逐条 · 该条 skipped", self.py_date)
            else:
                sel = [(n, st) for n, st in self.py["nodes"].items() if n.startswith(base + "::")]
            if not sel:
                if not func and skipped:
                    return Verdict(SKIP, f"pytest 逐条 · 该文件 {skipped} 条全部 skipped", self.py_date)
                if not func and base.endswith("conftest.py") and any((r / base).is_file() for r in (Path("."), Path("api"))):
                    # conftest 没有独立用例；其 autouse 夹具的证据就是全量结果
                    t = self.py["totals"]
                    bad = t.get("failed", 0) + t.get("error", 0) + t.get("errors", 0)
                    return Verdict(FAIL if bad else PASS, f"pytest 全量 {t.get('passed')} passed"
                                   f"（conftest 无独立用例，autouse 夹具随全量加载）", self.py_date)
                return None  # 本轮运行里没有这个文件/用例
            c: Counter = Counter()
            for _n, st in sel:
                c.update(st)
            failed, passed = c["FAILED"] + c["ERROR"], c["PASSED"] + c["XPASS"]
            if failed:
                return Verdict(FAIL, f"pytest 逐条 · {failed} 条失败", self.py_date)
            if not passed:
                return Verdict(SKIP, "pytest 逐条 · 全部 skipped", self.py_date)
            tail = f" / {skipped} skipped" if skipped and not func else ""
            return Verdict(PASS, f"pytest 逐条 · {passed} passed{tail}", self.py_date)
        t = self.py["totals"]
        if t.get("failed") or t.get("error") or t.get("errors"):
            return None  # 全量有失败且无逐条汇总，无法归因到文件
        return Verdict(PASS, f"pytest 文件级 · 全量 {t.get('passed')} passed / "
                             f"{t.get('skipped', 0)} skipped / 0 failed", self.py_date)

    def vitest(self, rel: str) -> Verdict | None:
        st = self.vt["files"].get(rel.replace("\\", "/"))
        if st is None:
            return None
        return Verdict(st, f"vitest 全量 {self.vt['passed']} passed / {self.vt['failed'] or 0} failed",
                       self.vt_date)

    def e2e(self, rel: str) -> Verdict | None:
        c = self.pw["specs"].get(rel.replace("\\", "/").removeprefix("e2e/"))
        if not c:
            return None
        n = sum(c.values())
        if c.get(FAIL):
            return Verdict(FAIL, f"e2e 该 spec {c[FAIL]}/{n} 失败", self.pw_date)
        if not c.get(PASS):
            return Verdict(SKIP, "e2e 该 spec 全部未执行", self.pw_date)
        tail = f" / {c[SKIP]} skipped" if c.get(SKIP) else ""
        return Verdict(PASS, f"e2e 该 spec {c[PASS]}/{n} passed{tail}", self.pw_date)

    # ---- 金标评测
    def eval(self, metric: str) -> Verdict | None:
        gates = {k: v for k, v in (self.ev.get("gates") or {}).items() if k.split(">=")[0].split("==")[0] == metric}
        if not gates:
            return None
        bad = [k for k, v in gates.items() if not v]
        value = _EVAL_VALUES.get(metric, lambda _d: "")(self.ev)
        detail = f"eval-full-after {value or metric}"
        if bad:
            detail += f"；未过门禁 {'、'.join(bad)}"
        return Verdict(FAIL if bad else PASS, detail, self.ev_date)

    # ---- 脚本类
    def official(self, cid: str = "") -> Verdict | None:
        cases = self.off["cases"]
        if not cases:
            return None
        if not cid:
            got, need = self.off["summary"] or ("?", "?")
            ok = got == need and all(c["status"] == PASS for c in cases.values())
            return Verdict(PASS if ok else FAIL, f"官方用例 {got}/{need} PASS", self.off_date)
        c = cases.get(cid)
        if not c:
            return None
        facts = " · ".join(x for x in (
            f"score={c['score']}" if c["score"] else "", f"数值变化={c['diff_cells']}" if c["diff_cells"] else "",
            f"engine={c['engine']}" if c["engine"] else "", f"coverage={c['coverage']}" if c["coverage"] else "",
            f"{c['secs']}s" if c["secs"] else "", f"峰值={c['peak_mb']}MB" if c["peak_mb"] else "",
            f"正文块最大页={c['max_page']}" if c["max_page"] else "",
            f"目录层={c['toc_layer']}" if c["toc_layer"] else "") if x)
        return Verdict(c["status"], f"官方 {cid} {facts}", self.off_date)

    def script(self, name: str, sub: str = "") -> Verdict | None:
        if name.startswith("run_official_cases"):
            return self.official(next((c for c in ("3.1", "3.2a", "3.2b") if c in sub), ""))
        if name.startswith("eval_gold"):
            if "fast" in sub:
                g = (self.fast.get("gates") or {})
                if not g:
                    return None
                bad = [k for k, v in g.items() if not v]
                return Verdict(FAIL if bad else PASS, f"eval-fast {len(g) - len(bad)}/{len(g)} gates"
                                                    + (f"；未过 {'、'.join(bad)}" if bad else ""), self.fast_date)
            if "full" in sub:
                g = self.ev.get("gates") or {}
                if not g:
                    return None
                bad = [k for k, v in g.items() if not v]
                return Verdict(FAIL if bad else PASS, f"eval-full {len(g) - len(bad)}/{len(g)} gates"
                                                    + (f"；未过 {'、'.join(bad)}" if bad else ""), self.ev_date)
            return None
        if name.startswith("eval_ab_longterm"):
            s = self.ab.get("summary") or {}
            mem, base = s.get("mem") or {}, s.get("base") or {}
            if not mem or not base:
                return None
            ok = mem.get("judge_score_avg", 0) > base.get("judge_score_avg", 0) and mem.get("m_citations_total", 0) > 0
            return Verdict(PASS if ok else FAIL,
                           f"A/B judge {mem.get('judge_score_avg')} vs {base.get('judge_score_avg')} · "
                           f"[M#] {mem.get('m_citations_total')} vs {base.get('m_citations_total')} · n={mem.get('n')}",
                           self.ab_date)
        if name.startswith("restore_drill"):
            if not self.drill_text:
                return None
            ok = "✓ 恢复演练通过" in self.drill_text
            return Verdict(PASS if ok else FAIL,
                           f"restore_drill {_grab(DRILL_TABLES, self.drill_text, '?')} 表一致", self.drill_date)
        if name.startswith("smoke_web"):
            if not self.smoke_text:
                return None
            p, f = len(re.findall(r"^\[PASS\]", self.smoke_text, re.MULTILINE)), len(re.findall(r"^\[FAIL\]", self.smoke_text, re.MULTILINE))
            return Verdict(PASS if p and not f else FAIL, f"smoke_web {p} PASS / {f} FAIL", self.smoke_date)
        if name.startswith("parse-matrix-reverify"):
            checks = self.p57.get("checks") or {}
            if not checks:
                return None
            n = sum(1 for v in checks.values() if v)
            return Verdict(PASS if n == len(checks) else FAIL, f"解析矩阵 {n}/{len(checks)} 断言"
                           + (f" · data_dir_fresh={self.p57['meta'].get('data_dir_fresh')}" if self.p57.get("meta") else ""),
                           self.p57_date)
        if name.startswith("accept_round") and "redline" in sub:
            want = {"Dockerfile 含 uv.lock", ".gitignore 覆盖测试临时目录", ".env 未被跟踪"}
            got = {r.get("name"): r.get("status") for r in self.serial if r.get("name") in want}
            if not got:
                return None
            ok = all(v == "PASS" for v in got.values())
            return Verdict(PASS if ok else FAIL, f"serial-all 静态红线 {len(got)} 项 " + "、".join(
                f"{k}={v}" for k, v in got.items()), self.serial_date)
        return None

    # ---- 计划里按用例点名的三项（锚点本身是泛指，由回填侧按用例号指定）
    def special(self, kind: str) -> Verdict | None:
        if kind == "pytest_seconds":
            a, b = self.py_serial["seconds"], self.py["seconds"]
            if a is None and b is None:
                return None
            worst_ok = all(s <= 600 for s in (a, b) if s is not None)
            # 同一份日志既当 serial-all 又当独立复跑传入时只写一次（同路径或同耗时且同日期）
            same = a is not None and b is not None and (
                self.py_serial_src == self.py_src or (a == b and self.py_serial_date == self.py_date))
            if same:
                parts = f"serial-all {_fmt_secs(a)}"
            else:
                parts = " · ".join(x for x in (f"serial-all {_fmt_secs(a)}" if a is not None else "",
                                              f"独立复跑 {_fmt_secs(b)}" if b is not None else "") if x)
            return Verdict(PASS if worst_ok else FAIL, f"pytest 耗时 {parts}（线：≤10 分钟）", self.py_date)
        if kind == "build_shared_kb":
            kb = self.build["shared_kb"]
            if kb is None:
                return None
            return Verdict(PASS, f"next build 共享包首屏 {kb} kB", self.build_date)
        if kind == "eval_fast_seconds":
            if self.fast_seconds is None:
                return None
            return Verdict(PASS if self.fast_seconds <= 90 else FAIL,
                           f"eval-fast 耗时 {_fmt_secs(self.fast_seconds)}（计划：约 1 分钟）", self.fast_date)
        return None

    # ---- 单元格
    def evaluate(self, anchor: str) -> Verdict | None:
        a = anchor.strip()
        m = re.match(r"^(pytest|contract):([^\s#（(：:]+)(?:::([A-Za-z_][\w.]*))?", a)
        if m:
            return self.pytest(m.group(2), m.group(3))
        m = re.match(r"^vitest:([^\s#（(：:]+)", a)
        if m:
            return self.vitest(m.group(1))
        m = re.match(r"^e2e:([^\s#（(：:]+)", a)
        if m:
            return self.e2e(m.group(1))
        m = re.match(r"^eval:([\w.]+)", a)
        if m:
            return self.eval(m.group(1))
        m = re.match(r"^script:([^\s#（(：:]+)(?:[（(]([^）)]*)[）)])?", a)
        if m:
            return self.script(m.group(1), m.group(2) or "")
        return None

    def evaluate_cell(self, anchor: str, override: tuple | None = None) -> Verdict | None:
        """多锚点单元格（；分隔）须全部通过；任一锚点无证据则整体返回 None。"""
        if override:
            kind, *rest = override
            if kind == "official":
                return self.official(rest[0])
            return self.special(kind)
        parts = [a.strip() for a in re.split(r"[；;]", anchor.strip()) if a.strip()]
        if not parts or parts[0].lower().startswith("manual"):
            return None
        verdicts = [self.evaluate(a) for a in parts]
        if any(v is None for v in verdicts):
            return None
        vs = [v for v in verdicts if v]
        status = FAIL if any(v.status == FAIL for v in vs) else (SKIP if all(v.status == SKIP for v in vs) else PASS)
        return Verdict(status, "；".join(v.detail for v in vs), max(v.date for v in vs))
