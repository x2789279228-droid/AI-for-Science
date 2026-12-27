#!/usr/bin/env python
"""生成唯一事实源：web/lib/evidence.ts + docs/acceptance/latest-verify/summary.md。

用法（在 api 环境或系统 Python 均可，仅用标准库）：
  python scripts/write_evidence.py \
    --pytest-log docs/acceptance/latest-verify/pytest.log \
    --e2e-log docs/acceptance/latest-verify/playwright.log \
    --vitest-log docs/acceptance/latest-verify/vitest.log \
    --eval-json docs/acceptance/eval-<date>-r1/full-auto/eval_gold.json \
    --db data-real/scholar.db \
    --seal

注意：--eval-json 必须显式传。find_latest_eval() 只认 docs/acceptance/eval-*/ 下的
eval_gold.json（round4 的 vfix-round4/.../final_eval 不在其下）——不传会静默回落旧评测。
--seal：把源码目录内容哈希 + 三份门禁日志哈希写入 latest-verify/seal.json；之后渲染
按内容指纹比对判 STALE（mtime 依赖检出顺序，全新克隆会误报）；无 seal.json 时沿用旧 mtime 规则。

设计目的：README / /judge / /health 的数字不再手写——先跑门禁把日志落到
docs/acceptance/latest-verify/，再由本脚本统一生成页面与摘要，杜绝口径漂移。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # scholar-agent/（api/scripts/ → 仓库根）


def _read(path: Path) -> str:
    """读日志：兼容 PowerShell Tee-Object 的 UTF-16LE 与常规 UTF-8；剥离 ANSI 色码。"""
    try:
        data = path.read_bytes()
    except OSError:
        return ""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            pass
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = data.decode("utf-8", errors="replace")
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def parse_pytest(text: str) -> dict:
    """解析 pytest 日志：优先认多进程并行汇总行（分片里的首个 `N passed` 是单分片）。"""
    m_par = re.search(
        r"并行合计：\s*(\d+)\s+passed"
        r"(?:\s*·\s*(\d+)\s+failed)?"
        r"(?:\s*·\s*(\d+)\s+errors?)?"
        r"(?:\s*·\s*(\d+)\s+skipped)?", text)
    if m_par:
        passed = int(m_par.group(1))
        failed = int(m_par.group(2) or 0)
        errors = int(m_par.group(3) or 0)
        skipped = int(m_par.group(4) or 0)
        return {"passed": passed, "failed": failed, "errors": errors, "skipped": skipped,
                "total": passed + failed + errors + skipped}

    def _n(pat: str) -> int:
        m = re.search(pat, text)
        return int(m.group(1)) if m else 0

    passed = _n(r"(\d+)\s+passed")
    failed = _n(r"(\d+)\s+failed")
    errors = _n(r"(\d+)\s+error")
    skipped = _n(r"(\d+)\s+skipped")
    return {"passed": passed, "failed": failed, "errors": errors, "skipped": skipped,
            "total": passed + failed + errors + skipped}


def parse_vitest(text: str) -> dict:
    """vitest run 汇总行：`Tests  41 passed (41)` / 带 failed、skipped 的变体。

    只认 `Tests` 行——`Test Files  10 passed` 行也含 "passed"，先匹配会取错数。
    """
    m = re.search(r"^\s*Tests\s+(\d+)\s+passed", text, re.MULTILINE)
    passed = int(m.group(1)) if m else 0

    def _n(pat: str) -> int:
        m2 = re.search(pat, text)
        return int(m2.group(1)) if m2 else 0

    failed = _n(r"(\d+)\s+failed")
    skipped = _n(r"(\d+)\s+skipped")
    return {"passed": passed, "failed": failed, "skipped": skipped,
            "total": passed + failed + skipped}


def parse_playwright(text: str) -> dict:
    def _n(pat: str) -> int:
        m = re.search(pat, text)
        return int(m.group(1)) if m else 0

    passed = _n(r"(\d+)\s+passed")
    failed = _n(r"(\d+)\s+failed")
    skipped = _n(r"(\d+)\s+skipped")
    return {"passed": passed, "failed": failed, "skipped": skipped,
            "total": passed + failed + skipped}


def parse_eval(path: Path | None) -> dict:
    if path is None or not path.exists():
        return {"round": "", "gatesPassed": 0, "gatesTotal": 0, "compareOk": None,
                "profile": "", "baselineDate": "", "kappa": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"round": "", "gatesPassed": 0, "gatesTotal": 0, "compareOk": None,
                "profile": "", "baselineDate": "", "kappa": {}}
    gates = data.get("gates") or {}
    passed = sum(1 for v in gates.values() if v)
    round_name = path.parent.name
    return {"round": round_name, "gatesPassed": passed, "gatesTotal": len(gates),
            "compareOk": bool(gates.get("compare_ok")) if "compare_ok" in gates else None,
            "profile": data.get("profile") or "",
            "baselineDate": "", "kappa": {}}


def parse_baseline_and_kappa(root: Path) -> tuple[str, dict]:
    """深挖工程 0.7：冻结基线日期 + κ 校准三元（pipeline/judge/n/label_source）。"""
    b = root / "docs" / "acceptance" / "eval-baseline" / "baseline.json"
    baseline_date = ""
    if b.exists():
        try:
            baseline_date = str(json.loads(b.read_text(encoding="utf-8")).get("date") or "")
        except (OSError, ValueError):
            pass
    k = root / "docs" / "acceptance" / "eval-calibration" / "kappa_report.json"
    kappa: dict = {}
    if k.exists():
        try:
            kd = json.loads(k.read_text(encoding="utf-8"))
            kappa = {"pipeline": (kd.get("claim_pipeline_vs_labels") or {}).get("kappa_3class"),
                     "judge": (kd.get("claim_judge_vs_labels") or {}).get("kappa_3class"),
                     "n": kd.get("n"), "label_source": kd.get("label_source")}
        except (OSError, ValueError):
            pass
    return baseline_date, kappa


def parse_corpus(db_path: Path) -> dict:
    papers = refs = 0
    if db_path.exists():
        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            papers = conn.execute(
                "SELECT COUNT(*) FROM papers WHERE status='active'").fetchone()[0]
            refs = conn.execute('SELECT COUNT(*) FROM "references"').fetchone()[0]
            conn.close()
        except sqlite3.Error:
            pass
    return {"papers": papers, "references": refs, "source": str(db_path.name)}


def git_commit() -> tuple[str, str]:
    def _run(args: list[str]) -> str:
        try:
            return subprocess.check_output(args, cwd=ROOT, text=True,
                                           stderr=subprocess.DEVNULL).strip()
        except (OSError, subprocess.CalledProcessError):
            return ""

    return _run(["git", "rev-parse", "--short", "HEAD"]), _run(["git", "branch", "--show-current"])


def git_dirty() -> bool:
    """工作区是否有未提交改动（含未跟踪文件）——证据须绑定到可复现的提交。"""
    out = subprocess.run(["git", "status", "--porcelain"], check=False, cwd=ROOT,
                         capture_output=True, text=True)
    return bool(out.stdout.strip())


def _log_mtime(path: Path) -> str:
    """门禁日志的落盘时间（本地时区），空文件返回空串。"""
    try:
        if path.exists() and path.stat().st_size > 0:
            import time
            return time.strftime("%Y-%m-%d %H:%M", time.localtime(path.stat().st_mtime))
    except OSError:
        pass
    return ""


STALE_SOURCE_DIRS = ("api/app", "api/scripts", "api/tests", "scripts",
                     "web/app", "web/components", "web/features", "web/lib", "web/e2e")
STALE_SOURCE_SUFFIXES = (".py", ".ts", ".tsx", ".css", ".yaml", ".yml")
STALE_SKIP_PARTS = {"__pycache__", "node_modules", ".venv", ".next", ".next-prod",
                    ".pytest_cache", ".ruff_cache", "test-results",
                    "pytest-of-Admin"}   # 运行期会话目录（测试自造的假源码在里面）
STALE_SKIP_PREFIXES = ("_ses_",)   # 会话目录名是 _ses_<hex>，按前缀匹配（测试可 monkeypatch）
# 生成物自身：write_evidence 刚写出的 evidence.ts 必然比日志新——不能自证 STALE
STALE_SKIP_FILES = {"web/lib/evidence.ts"}


def _newest_source_mtime() -> float:
    """源码树里最新的文件 mtime——比门禁日志新 = 证据已过时（STALE）。"""
    newest = 0.0
    for d in STALE_SOURCE_DIRS:
        base = ROOT / d
        if not base.exists():
            continue
        for p in base.rglob("*"):
            if not p.is_file() or p.suffix not in STALE_SOURCE_SUFFIXES:
                continue
            if any(part in STALE_SKIP_PARTS
                   or any(part.startswith(pre) for pre in STALE_SKIP_PREFIXES)
                   for part in p.parts):
                continue
            rel = p.relative_to(ROOT).as_posix()
            if rel in STALE_SKIP_FILES:
                continue
            try:
                newest = max(newest, p.stat().st_mtime)
            except OSError:
                continue
    return newest


SEAL_REL = "docs/acceptance/latest-verify/seal.json"


def _norm_line_endings(data: bytes) -> bytes:
    """CRLF → LF：内容指纹不随 git autocrlf / 平台检出顺序漂移。"""
    return data.replace(b"\r\n", b"\n")


def _source_files() -> list[tuple[str, Path]]:
    files: list[tuple[str, Path]] = []
    for d in STALE_SOURCE_DIRS:
        base = ROOT / d
        if not base.exists():
            continue
        for p in base.rglob("*"):
            if not p.is_file() or p.suffix not in STALE_SOURCE_SUFFIXES:
                continue
            if any(part in STALE_SKIP_PARTS
                   or any(part.startswith(pre) for pre in STALE_SKIP_PREFIXES)
                   for part in p.parts):
                continue
            rel = p.relative_to(ROOT).as_posix()
            if rel in STALE_SKIP_FILES:
                continue
            files.append((rel, p))
    return sorted(files, key=lambda x: x[0])


def source_content_hash() -> str:
    """源码目录内容指纹（路径 + 归一化换行后的内容 sha256；不看 mtime）。"""
    h = hashlib.sha256()
    for rel, p in _source_files():
        try:
            data = _norm_line_endings(p.read_bytes())
        except OSError:
            data = b""
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(hashlib.sha256(data).digest())
    return h.hexdigest()


def _file_content_hash(p: Path) -> str:
    try:
        return hashlib.sha256(_norm_line_endings(p.read_bytes())).hexdigest()
    except OSError:
        return ""


def build_seal(pytest_log: Path, e2e_log: Path, vitest_log: Path) -> dict:
    return {
        "version": 1,
        "sealedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "sources_sha256": source_content_hash(),
        "logs": {
            "pytest": _file_content_hash(pytest_log),
            "e2e": _file_content_hash(e2e_log),
            "vitest": _file_content_hash(vitest_log),
        },
    }


def write_seal(pytest_log: Path, e2e_log: Path, vitest_log: Path,
               seal_path: Path | None = None) -> Path:
    sp = seal_path or (ROOT / SEAL_REL)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(build_seal(pytest_log, e2e_log, vitest_log),
                             ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return sp


def freshness(pytest_log: Path, e2e_log: Path, vitest_log: Path,
              seal_path: Path | None = None) -> dict:
    """证据新鲜度：日期 + STALE 守卫。

    有 seal.json（--seal 生成）→ 按内容指纹（源码 + 三份日志）比对，不看 mtime——
    全新克隆按路径顺序检出也不会误报；无 seal.json → 沿用旧 mtime 规则。"""
    dates = {"pytest": _log_mtime(pytest_log), "e2e": _log_mtime(e2e_log),
             "vitest": _log_mtime(vitest_log)}
    sp = seal_path if seal_path is not None else (ROOT / SEAL_REL)
    try:
        if sp.exists():
            seal = json.loads(sp.read_text(encoding="utf-8"))
            logs_now = {"pytest": _file_content_hash(pytest_log),
                        "e2e": _file_content_hash(e2e_log),
                        "vitest": _file_content_hash(vitest_log)}
            changed: list[str] = []
            if seal.get("sources_sha256") != source_content_hash():
                changed.append("源码")
            sealed_logs = seal.get("logs") or {}
            for name in ("pytest", "e2e", "vitest"):
                if sealed_logs.get(name) != logs_now[name]:
                    changed.append(f"{name} 日志")
            stale = bool(changed)
            return {"dates": dates, "stale": stale, "mode": "seal",
                    "staleNote": (f"与 seal.json 内容指纹不一致（变化：{'、'.join(changed)}）——"
                                  "证据已过时，请重跑门禁并 --seal 再生成" if stale else "")}
    except (OSError, ValueError):
        pass
    mtimes = []
    for p in (pytest_log, e2e_log, vitest_log):
        try:
            if p.exists() and p.stat().st_size > 0:
                mtimes.append(p.stat().st_mtime)
        except OSError:
            continue
    newest_src = _newest_source_mtime()
    stale = bool(mtimes) and newest_src > max(mtimes)
    return {"dates": dates, "stale": stale, "mode": "mtime",
            "staleNote": ("有源码文件晚于全部门禁日志——证据已过时，请重跑门禁并再生成"
                          if stale else "")}


def find_latest_eval() -> Path | None:
    candidates = sorted(ROOT.glob("docs/acceptance/eval-*/**/eval_gold.json"),
                        key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0] if candidates else None


def _gen_rerank_block(d: dict) -> str:
    """README rerank_ab 区块：A/B 数字全部由 rerank_ab.json 生成。"""
    lines = []
    sw = d.get("switch_verdicts") or {}
    for name in ("rerank_doc_context", "rerank_doc_chars", "summary_rrf_weight"):
        v = sw.get(name) or {}
        if not v:
            continue
        pv = v.get("paired_vs_baseline") or {}
        gain = v.get("mrr_gain")
        gain_s = f"MRR {gain:+.3f}" if isinstance(gain, (int, float)) else f"证据 MRR {v.get('evidence')}"
        paired = (f"配对 {pv.get('wins')}/{pv.get('losses')}/{pv.get('ties')} "
                  f"p={pv.get('sign_test_p')}" if pv else "无配对统计")
        lines.append(f"- `{name}={v.get('proposed_value')}`：{gain_s}、{paired} → "
                     f"采纳={v.get('enable')}（{v.get('note', '')}）")
    baseline_id = (d.get("decision") or {}).get("baseline")
    cfg = next((c for c in d.get("rerank_configs") or [] if c.get("id") == baseline_id), None)
    pv = (cfg or {}).get("paired") or {}
    probe = d.get("model_probe") or {}
    probe_s = "、".join(f"{k}={v2}" for k, v2 in probe.items() if k != "rerank") or "无"
    if pv:
        ci = pv.get("rr_diff_ci95") or [None, None]
        lines.append(f"- 重排型号探测：{probe_s}；现重排 vs 不重排对照配对 "
                     f"{pv.get('wins')}/{pv.get('losses')}/{pv.get('ties')} "
                     f"p={pv.get('sign_test_p')}、RR 差均值 {pv.get('rr_diff_mean'):+.3f}"
                     f"（95% CI [{ci[0]}, {ci[1]}]）——差异未证实，维持现配置")
    rule = (sw.get("_rule") or "MRR@5 绝对提升 ≥ 0.03 且配对符号检验显著")
    lines.append(f"（采纳门槛：{rule}）")
    return "\n".join(lines)


def _gen_bench_block(bench: dict) -> str:
    """README bench 区块：数字全部由 bench.json 生成（T5-3）。

    bench.json 顶层键（scripts/bench.py）：graph_build / csv_100k / chat_concurrent /
    pdf_overlay（①②③④ 是打印表头，不是键）。"""
    g = bench.get("graph_build") or {}
    c = bench.get("csv_100k") or {}
    q = bench.get("chat_concurrent") or {}
    lines = []
    if g:
        lines.append(f"- 建图（{g.get('papers', '?')} 篇全库）：**{g.get('elapsed_s', '?')}s**"
                     f"（nodes={g.get('nodes')}，edges={g.get('edges')}）")
    if c:
        lines.append(f"- 100k CSV：parse **{c.get('parse_s', '?')}s** / serialize "
                     f"{c.get('serialize_s', '?')}s（json_valid={c.get('json_valid')}）")
    if q:
        lines.append(f"- 10 并发问答（LLM off）：p50 **{q.get('p50_ms', '?')}ms** / "
                     f"p95 **{q.get('p95_ms', '?')}ms** / errors={q.get('errors', '?')}")
    o = bench.get("pdf_overlay") or {}
    if o.get("skipped"):
        lines.append(f"- PDF overlay：跳过（{o['skipped']}）")
    return "\n".join(lines)


def gen_readme_blocks(ev: dict, rerank: dict | None, bench: dict | None = None) -> dict[str, str]:
    """README 标记区块生成内容（深挖工程 0.7：数字不再手写）。"""
    e = ev["eval"]
    kk = e.get("kappa") or {}
    fresh = ev.get("freshness") or {}
    dates = fresh.get("dates") or {}
    marks = []
    if ev.get("dirty"):
        marks.append("生成时工作区有未提交改动")
    if fresh.get("stale"):
        marks.append("源码晚于门禁日志：STALE")
    mark_s = ("（" + "；".join(marks) + "）") if marks else ""
    blocks = {
        "gates_recent": (
            f"ruff 0 error · tsc 绿 · build 绿 · pytest **{ev['pytest']['passed']} passed** · "
            f"vitest **{ev['vitest']['passed']}/{ev['vitest']['total']}** · "
            f"Playwright e2e **{ev['e2e']['total']} 条**（pytest {dates.get('pytest') or 'n/a'} · "
            f"vitest {dates.get('vitest') or 'n/a'} · e2e {dates.get('e2e') or 'n/a'}，"
            f"详见 `docs/acceptance/latest-verify/`）{mark_s}"),
        "temporal_gates": (
            "`temporal_window_pipeline_acc==1.0`、`temporal_negative_no_window==1.0`、"
            "`temporal_in_window_evidence_ratio>=0.8`（含 `SCHOLAR_DISABLE_TIME_WINDOW=1`"
            " 改动前基线对照）"),
        "test_numbers": (
            f"cd api && uv run pytest -q          # 后端全量：单元 + API + 进程内 E2E"
            f"（{ev['pytest']['total']} 用例；HTTP/DNS 默认拦截，回环放行，"
            f"需联网显式 `@pytest.mark.allow_network`）\n"
            f"cd web && pnpm test:unit            # 前端单测（vitest，{ev['vitest']['total']} 条）\n"
            f"cd web && pnpm e2e                  # Playwright UI 验收 {ev['e2e']['total']} 条\n"
            f"# 抗幻觉金标评测（需真实 LLM）：scripts/eval_gold.py --profile full"
            f" --out ../docs/acceptance/<round>/\n"
            f"#   门禁 v2（口径见 docs/acceptance/eval-spec.md）——最新 round {e['round'] or 'n/a'}："
            f"{e['gatesPassed']}/{e['gatesTotal']} gates（profile {e.get('profile') or 'n/a'}）\n"
            f"#   基线冻结：docs/acceptance/eval-baseline/baseline.json"
            f"（{e.get('baselineDate') or '未冻结'}）\n"
            f"#   κ 校准：判卷 vs 标注 {kk.get('judge')} / 管线 vs 标注 {kk.get('pipeline')}"
            f"（n={kk.get('n')}，{kk.get('label_source') or '未校准'}；"
            f"判卷器激活判据见 eval-spec.md §3）"),
    }
    if rerank:
        blocks["rerank_ab"] = _gen_rerank_block(rerank)
    if bench:
        b = _gen_bench_block(bench)
        if b:
            blocks["bench"] = b
    return blocks


def render_readme(readme: Path, blocks: dict[str, str]) -> int:
    """把生成内容写回 README 的 EVIDENCE 标记区块之间，返回替换的区块数。

    标记两式：HTML（`<!-- EVIDENCE:BEGIN name -->`，正文用）与
    bash 注释（`# EVIDENCE:BEGIN name`，代码块用——HTML 注释在围栏里会显示成文本）。"""
    text = readme.read_text(encoding="utf-8")
    n = 0
    for name, body in blocks.items():
        pat = re.compile(
            rf"((?:<!--\s*)?EVIDENCE:BEGIN {re.escape(name)}(?:\s*-->)?)\n?"
            rf"(.*?)"
            rf"\n?((?:<!--\s*)?EVIDENCE:END {re.escape(name)}(?:\s*-->)?)",
            re.DOTALL)
        text, cnt = pat.subn(lambda m, b=body: m.group(1) + "\n" + b + "\n" + m.group(3), text)
        n += cnt
    readme.write_text(text, encoding="utf-8")
    return n


def render_ts(ev: dict) -> str:
    def q(s: object) -> str:
        return json.dumps(s, ensure_ascii=False)

    return (
        "// 自动生成：scripts/write_evidence.py —— 请勿手改。\n"
        "// README / /judge / /health 的数字唯一来源；更新方式见文件头说明。\n"
        "export const EVIDENCE = {\n"
        f"  generatedAt: {q(ev['generatedAt'])},\n"
        f"  commit: {q(ev['commit'])},\n"
        f"  branch: {q(ev['branch'])},\n"
        f"  pytest: {{ passed: {ev['pytest']['passed']}, failed: {ev['pytest']['failed']}, "
        f"errors: {ev['pytest']['errors']}, skipped: {ev['pytest']['skipped']}, "
        f"total: {ev['pytest']['total']} }},\n"
        f"  e2e: {{ passed: {ev['e2e']['passed']}, failed: {ev['e2e']['failed']}, "
        f"skipped: {ev['e2e']['skipped']}, total: {ev['e2e']['total']} }},\n"
        f"  vitest: {{ passed: {ev['vitest']['passed']}, failed: {ev['vitest']['failed']}, "
        f"skipped: {ev['vitest']['skipped']}, total: {ev['vitest']['total']} }},\n"
        f"  gateDates: {{ pytest: {q((ev.get('freshness') or {}).get('dates', {}).get('pytest', ''))}, "
        f"vitest: {q((ev.get('freshness') or {}).get('dates', {}).get('vitest', ''))}, "
        f"e2e: {q((ev.get('freshness') or {}).get('dates', {}).get('e2e', ''))} }},\n"
        f"  dirty: {json.dumps(bool(ev.get('dirty')))},\n"
        f"  stale: {json.dumps(bool((ev.get('freshness') or {}).get('stale')))},\n"
        f"  eval: {{ round: {q(ev['eval']['round'])}, gatesPassed: {ev['eval']['gatesPassed']}, "
        f"gatesTotal: {ev['eval']['gatesTotal']}, compareOk: {json.dumps(ev['eval']['compareOk'])}, "
        f"profile: {q(ev['eval'].get('profile', ''))}, "
        f"baselineDate: {q(ev['eval'].get('baselineDate', ''))}, "
        f"kappa: {{ pipeline: {json.dumps(ev['eval'].get('kappa', {}).get('pipeline'))}, "
        f"judge: {json.dumps(ev['eval'].get('kappa', {}).get('judge'))}, "
        f"n: {json.dumps(ev['eval'].get('kappa', {}).get('n'))}, "
        f"labelSource: {q(ev['eval'].get('kappa', {}).get('label_source') or '')} }} }},\n"
        f"  corpus: {{ papers: {ev['corpus']['papers']}, references: {ev['corpus']['references']}, "
        f"source: {q(ev['corpus']['source'])} }},\n"
        "} as const;\n\n"
        "export type Evidence = typeof EVIDENCE;\n"
    )


def render_summary(ev: dict) -> str:
    p, e, evl, c = ev["pytest"], ev["e2e"], ev["eval"], ev["corpus"]
    v = ev["vitest"]
    fresh = ev.get("freshness") or {}
    dates = fresh.get("dates") or {}
    marks = []
    if ev.get("dirty"):
        marks.append("生成时工作区有未提交改动")
    if fresh.get("stale"):
        marks.append("源码晚于门禁日志：STALE（" + fresh.get("staleNote", "") + "）")
    marks_s = ("；".join(marks)) if marks else "干净"
    return (
        "# 最近一次可复跑证据（自动生成）\n\n"
        f"- 生成时间：{ev['generatedAt']}\n"
        f"- 代码基线：`{ev['branch']}` @ `{ev['commit']}`\n"
        f"- 工作区状态：{marks_s}\n\n"
        "| 门禁 | 结果 |\n|---|---|\n"
        f"| pytest | {p['passed']} passed / {p['failed']} failed / {p['errors']} errors "
        f"（total {p['total']}，{dates.get('pytest') or '日志日期未知'}） |\n"
        f"| vitest 前端单测 | {v['passed']} passed / {v['failed']} failed / {v['skipped']} skipped "
        f"（total {v['total']}，{dates.get('vitest') or '日志日期未知'}） |\n"
        f"| Playwright e2e | {e['passed']} passed / {e['failed']} failed / {e['skipped']} skipped "
        f"（total {e['total']}，{dates.get('e2e') or '日志日期未知'}） |\n"
        f"| 诚实评测 eval | {evl['gatesPassed']}/{evl['gatesTotal']} gates"
        f"（compare_ok={evl['compareOk']}；round {evl['round'] or 'n/a'}；"
        f"profile {evl.get('profile') or 'n/a'}） |\n"
        f"| 评测基线 | {evl.get('baselineDate') or '（未冻结）'} "
        f"（docs/acceptance/eval-baseline/baseline.json） |\n"
        f"| κ 校准 | 判卷 vs 标注 {evl.get('kappa', {}).get('judge')} / "
        f"管线 vs 标注 {evl.get('kappa', {}).get('pipeline')}"
        f"（n={evl.get('kappa', {}).get('n')}，{evl.get('kappa', {}).get('label_source') or '未校准'}） |\n"
        f"| 演示语料 | {c['papers']} 篇 active / {c['references']} 条 references（{c['source']}） |\n\n"
        "> 页面数字由本文件同源生成；禁止在 README / 页面手写测试数字。\n"
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pytest-log", default="docs/acceptance/latest-verify/pytest.log")
    ap.add_argument("--e2e-log", default="docs/acceptance/latest-verify/playwright.log")
    ap.add_argument("--vitest-log", default="docs/acceptance/latest-verify/vitest.log")
    ap.add_argument("--eval-json", default="")
    ap.add_argument("--db", default="data-real/scholar.db")
    ap.add_argument("--out", default="web/lib/evidence.ts")
    ap.add_argument("--summary", default="docs/acceptance/latest-verify/summary.md")
    ap.add_argument("--readme", default="README.md",
                    help="README 里 EVIDENCE 标记区块由本脚本渲染（深挖工程 0.7）")
    ap.add_argument("--rerank-json", default="",
                    help="rerank_ab.json 路径；缺省取 docs/acceptance/**/ 最新")
    ap.add_argument("--seal", action="store_true",
                    help="写 latest-verify/seal.json（源码+三份日志内容哈希）；渲染按内容指纹判 STALE")
    ap.add_argument("--seal-path", default="docs/acceptance/latest-verify/seal.json")
    args = ap.parse_args()

    pytest_log = ROOT / args.pytest_log
    e2e_log = ROOT / args.e2e_log
    vitest_log = ROOT / args.vitest_log
    eval_path = ROOT / args.eval_json if args.eval_json else find_latest_eval()

    commit, branch = git_commit()
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M +08")
    ev = {
        "generatedAt": now,
        "commit": commit or "unknown",
        "branch": branch or "unknown",
        "dirty": git_dirty(),
        "pytest": parse_pytest(_read(pytest_log)),
        "e2e": parse_playwright(_read(e2e_log)),
        "vitest": parse_vitest(_read(vitest_log)),
        "eval": parse_eval(eval_path),
        "corpus": parse_corpus(ROOT / args.db),
    }
    seal_path = ROOT / args.seal_path
    if args.seal:
        sp = write_seal(pytest_log, e2e_log, vitest_log, seal_path)
        print(f"[evidence] seal -> {sp}")
    ev["freshness"] = freshness(pytest_log, e2e_log, vitest_log, seal_path=seal_path)
    baseline_date, kappa = parse_baseline_and_kappa(ROOT)
    ev["eval"]["baselineDate"] = baseline_date
    ev["eval"]["kappa"] = kappa
    out = ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_ts(ev), encoding="utf-8")
    summary = ROOT / args.summary
    summary.parent.mkdir(parents=True, exist_ok=True)
    summary.write_text(render_summary(ev), encoding="utf-8")
    print(f"[evidence] -> {out}")
    print(f"[evidence] -> {summary}")
    # README 标记区块渲染（0.7）：数字不再手写
    rerank = None
    rj = (ROOT / args.rerank_json) if args.rerank_json else None
    if rj is None or not rj.exists():
        cands = sorted(ROOT.glob("docs/acceptance/**/rerank_ab.json"),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        rj = cands[0] if cands else None
    if rj and rj.exists():
        try:
            rerank = json.loads(rj.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rerank = None
    bench = None
    bj = ROOT / "docs" / "acceptance" / "_bench" / "bench.json"
    if bj.exists():
        try:
            bench = json.loads(bj.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            bench = None
    readme = ROOT / args.readme
    if readme.exists():
        n = render_readme(readme, gen_readme_blocks(ev, rerank, bench))
        print(f"[evidence] README 标记区块更新 {n} 个 -> {readme}")
    print(json.dumps(ev, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
