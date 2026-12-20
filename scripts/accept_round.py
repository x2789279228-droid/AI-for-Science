#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Round2 一键验收脚本（P0 修复验收 + 全量门禁）。

用法（在任意目录）：
    python accept_round.py                # quick：ruff + pytest + 官方用例(引擎关) + 静态红线 + P0 回归测试
    python accept_round.py --full         # 追加：web tsc/lint/build + docker build + smoke(自动起 API)
    python accept_round.py --full --strict-git   # 追加：强制要求工作区干净且已推送
    python accept_round.py --suite serial-all    # S5 新增：全门禁严格串行（内存护栏）

常用参数：
    --repo PATH       仓库根目录（默认自动向上查找 scholar-agent/api/pyproject.toml）
    --min-tests N     pytest 通过数下限（默认取 web/lib/evidence.ts 最近用例总数，动态）
    --min-p0-tests N  P0 回归测试条数下限（默认 7）
    --suite NAME      quick（默认）| serial-all：ruff→pytest+cov→tsc→lint→vitest→build→
                      contrast→e2e(E2E_STRICT)→官方用例(真素材真引擎)→eval-fast 严格串行；
                      每个重步骤前有内存护栏（可用内存<总量25%时等待），杜绝 S5 式并发打爆
    --skip-cases      跳过官方用例（节省 ~3~8 分钟）
    --skip-smoke      跳过 smoke
    --skip-docker     跳过 docker build
    --skip-web        跳过前端门禁
    --keep-data       保留临时 SCHOLAR_DATA_DIR（默认放 runs/<ts>/tmp_data）

输出：
    runs/<时间戳>/summary.md、summary.json 及全部步骤日志
退出码：0 全部 PASS（SKIP 不算失败）；1 存在 FAIL
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

RUNS_DIR = Path(__file__).resolve().parent / "runs"


@dataclass
class Result:
    name: str
    status: str  # PASS / FAIL / SKIP / WARN
    detail: str = ""
    log: str = ""
    seconds: float = 0.0


@dataclass
class Ctx:
    repo: Path
    api: Path
    web: Path
    py: str
    node: str | None
    outdir: Path
    results: list[Result] = field(default_factory=list)
    args: argparse.Namespace | None = None

    def add(self, r: Result) -> Result:
        self.results.append(r)
        icon = {"PASS": "PASS", "FAIL": "FAIL", "SKIP": "SKIP", "WARN": "WARN"}[r.status]
        print(f"[{icon}] {r.name}" + (f" · {r.detail}" if r.detail else ""))
        return r

    def log_path(self, name: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", name)
        return self.outdir / f"{safe}.log"


def run(ctx: Ctx, name: str, cmd: list[str], *, cwd: Path | None = None,
        env: dict | None = None, timeout: int = 1800,
        pass_codes: tuple[int, ...] = (0,)) -> tuple[int, str]:
    """执行命令并落日志；返回 (returncode, 合并输出)。"""
    full_env = os.environ.copy()
    full_env.setdefault("PYTHONUTF8", "1")
    full_env.setdefault("PYTHONIOENCODING", "utf-8")
    strip_proxies(full_env)  # 验收子进程一律不走宿主代理（避免 NO_PROXY [::1] 假阴性）
    # PYTHONHOME/PYTHONPATH 必须剥离：driver 若是 LibreOffice 等自带 python 的程序
    # （其 python.exe 会向自身进程注入这两个变量），子进程的 venv 会加载错误版本的
    # stdlib（SRE module mismatch / _thread 缺属性）——serial-all 20261219-194736 实证。
    for _k in ("PYTHONHOME", "PYTHONPATH"):
        full_env.pop(_k, None)
    if env:
        full_env.update({k: str(v) for k, v in env.items()})
    t0 = time.time()
    try:
        p = subprocess.run(cmd, cwd=str(cwd or ctx.repo), env=full_env,
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
        out = (p.stdout or "") + ("\n[stderr]\n" + p.stderr if p.stderr else "")
        code = p.returncode
    except subprocess.TimeoutExpired as e:
        out = f"[TIMEOUT after {timeout}s]\n{e.stdout or ''}\n{e.stderr or ''}"
        code = -9
    except FileNotFoundError as e:
        out = f"[COMMAND NOT FOUND] {e}"
        code = -2
    elapsed = time.time() - t0
    ctx.log_path(name).write_text(f"$ {' '.join(cmd)}\n(cwd={cwd or ctx.repo})\n\n{out}",
                                  encoding="utf-8")
    tail = "\n".join([ln for ln in out.strip().splitlines() if ln.strip()][-8:])
    print(f"    └ {elapsed:.1f}s rc={code}")
    if tail:
        for ln in tail.splitlines()[-5:]:
            print(f"      | {ln[:160]}")
    return code, out


# ---------------------------------------------------------------- 环境探测

def find_repo(start: Path) -> Path:
    for base in (start, *start.parents, Path.cwd(), *Path.cwd().parents):
        cand = base / "scholar-agent" if (base / "scholar-agent").is_dir() else base
        if (cand / "api" / "pyproject.toml").is_file() and (cand / "web").is_dir():
            return cand
    raise SystemExit("找不到仓库：请用 --repo 指定 scholar-agent 根目录")


def find_python(api: Path) -> str:
    if os.name == "nt":
        cand = api / ".venv" / "Scripts" / "python.exe"
    else:
        cand = api / ".venv" / "bin" / "python"
    return str(cand) if cand.is_file() else sys.executable


def find_node() -> str | None:
    for name in ("node", "node.exe"):
        p = shutil.which(name)
        if p:
            return p
    for cand in (r"C:\Program Files\nodejs\node.exe", "/usr/bin/node", "/usr/local/bin/node"):
        if Path(cand).is_file():
            return cand
    return None


def free_port(default: int = 18100) -> int:
    for port in range(default, default + 30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    return default


_PROXY_KEYS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
               "http_proxy", "https_proxy", "all_proxy", "no_proxy")


def strip_proxies(env: dict) -> dict:
    """清理代理变量：httpx 解析 NO_PROXY 中的 [::1] 会抛 InvalidURL，导致 smoke 假阴性。"""
    for k in _PROXY_KEYS:
        env.pop(k, None)
    return env


# ---------------------------------------------------------------- 各步骤

def _mem_avail_mb() -> tuple[int, int] | None:
    """（总内存, 可用内存）MB；非 Windows 或探测失败返回 None（护栏退化为跳过）。"""
    if os.name != "nt":
        return None
    try:
        import ctypes

        class _MEM(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong),
                        ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        st = _MEM()
        st.dwLength = ctypes.sizeof(_MEM)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return None
        return int(st.ullTotalPhys // (1024 * 1024)), int(st.ullAvailPhys // (1024 * 1024))
    except Exception:
        return None


def guard_memory(ctx: Ctx, name: str, min_pct: int = 25, max_wait_s: int = 900) -> None:
    """重步骤前内存护栏：可用内存 < 总量 min_pct% 时等待（最多 max_wait_s）。

    背景：S5 复跑（2026-12-19 00:22）多个重任务并发导致 vitest worker spawn 失败、
    e2e 的 next dev JS heap OOM——本护栏是根治手段。等待成功记 PASS、超时记 WARN
    （内存不足是环境问题，不直接判代码 FAIL，由后续步骤的真实结果决定成败）。
    """
    m = _mem_avail_mb()
    if m is None:
        return
    total, avail = m
    floor = total * min_pct // 100
    if avail >= floor:
        return
    t0 = time.time()
    while time.time() - t0 < max_wait_s:
        time.sleep(10)
        m2 = _mem_avail_mb()
        if m2 and m2[1] >= floor:
            break
    m3 = _mem_avail_mb() or (0, 0)
    ok = m3[1] >= floor
    ctx.add(Result(f"内存护栏·{name}",
                   "PASS" if ok else "WARN",
                   f"等待 {time.time() - t0:.0f}s 后可用 {m3[1]}MB / 总 {total}MB"
                   f"（阈值 {floor}MB）" + ("" if ok else "，仍低于阈值，继续执行")))


def step_git(ctx: Ctx, strict: bool) -> None:
    code, out = run(ctx, "git_status", ["git", "status", "--porcelain"])
    dirty = [ln for ln in out.splitlines() if ln.strip() and not ln.startswith("$")]
    if not dirty:
        ctx.add(Result("git 工作区", "PASS", "干净"))
    else:
        ctx.add(Result("git 工作区", "FAIL" if strict else "WARN",
                       f"{len(dirty)} 项未提交（--strict-git 时为 FAIL）"))
    code, out = run(ctx, "git_sync", ["git", "rev-list", "--left-right", "--count",
                                      "origin/main...HEAD"])
    m = re.search(r"(\d+)\s+(\d+)", out)
    if m and m.group(1) == "0" and m.group(2) == "0":
        ctx.add(Result("git 已推送", "PASS", "与 origin/main 同步"))
    else:
        ctx.add(Result("git 已推送", "FAIL" if strict else "WARN", out.strip()[:100]))
    code, out = run(ctx, "git_tags", ["git", "tag", "--points-at", "HEAD"])
    tags = [t for t in out.split() if re.match(r"^v?\d", t)]
    ctx.add(Result("HEAD 有验收 tag", "PASS" if tags else "SKIP",
                   ",".join(tags) if tags else "未打 tag（建议验收后 git tag v0.5.0）"))


def step_ruff(ctx: Ctx) -> None:
    code, out = run(ctx, "ruff", [ctx.py, "-m", "ruff", "check", "app", "tests"], cwd=ctx.api)
    ctx.add(Result("ruff 静态检查", "PASS" if code == 0 else "FAIL",
                   "All checks passed" if code == 0 else "见 ruff.log"))


def step_pytest(ctx: Ctx, min_tests: int, cov: bool = False) -> None:
    # -rA：日志带逐条 PASSED/SKIPPED 汇总行，build_test_report.py --backfill 据此按条回填用例结果
    cmd = [ctx.py, "-m", "pytest", "-q", "-rA", "-p", "no:cacheprovider"]
    if cov:
        cmd += ["--cov=app", "--cov-report=term-missing", "--cov-fail-under=85"]
    code, out = run(ctx, "pytest", cmd, cwd=ctx.api, timeout=2400)
    m = re.search(r"(\d+) passed", out)
    f = re.search(r"(\d+) failed", out)
    passed = int(m.group(1)) if m else 0
    failed = int(f.group(1)) if f else (0 if code == 0 else 1)
    detail = f"{passed} passed / {failed} failed（下限 {min_tests}）"
    cov_pct = None
    if cov:
        cm = re.search(r"TOTAL\s+\d+\s+\d+\s+(\d+)%", out)
        cov_pct = int(cm.group(1)) if cm else None
        detail += f" · 覆盖率 TOTAL {cov_pct}%（门禁 85%）" if cov_pct is not None \
            else " · 覆盖率未解析（pytest-cov 缺失？）"
    ok = failed == 0 and passed >= min_tests and (cov_pct is None or cov_pct >= 85)
    ctx.add(Result("pytest 全量" + ("+覆盖率" if cov else ""),
                   "PASS" if ok else "FAIL", detail))


def step_p0_regressions(ctx: Ctx, min_p0: int) -> None:
    """P0 回归测试存在性：统计 api/tests 下 def test_p0_* / def test_p1_* 数量。"""
    count = 0
    files = []
    for p in (ctx.api / "tests").glob("test_*.py"):
        text = p.read_text(encoding="utf-8", errors="replace")
        n = len(re.findall(r"^\s*def (test_p0_|test_p1_)", text, re.M))
        if n:
            files.append(f"{p.name}:{n}")
            count += n
    ok = count >= min_p0
    ctx.add(Result("P0 回归测试", "PASS" if ok else "FAIL",
                   f"{count} 条（下限 {min_p0}）· {' '.join(files[:6])}"))


def step_official_cases(ctx: Ctx, skip: bool, sealed: bool = True) -> None:
    if skip:
        ctx.add(Result("官方 3 用例", "SKIP", "--skip-cases"))
        return
    tmp = ctx.outdir / "tmp_cases"
    env: dict | None
    if sealed:
        env = {
            "SCHOLAR_DATA_DIR": str(tmp),
            "MINERU_ENABLED": "off", "VLM_ENABLED": "0",
            "LLM_PROVIDER": "", "LLM_API_KEY": "", "LLM_BASE_URL": "",
            "DEEPSEEK_API_KEY": "", "MINIMAX_API_KEY": "", "DASHSCOPE_API_KEY": "",
            "EMBEDDING_BACKEND": "off", "EMBEDDING_API_KEY": "", "SEMANTIC_JUDGE": "0",
        }
        label = "官方 3 用例（容器等价：引擎关）"
    else:
        # serial-all 口径：继承真实 .env（真素材 + 真引擎），SCHOLAR_DATA_DIR 仍隔离
        env = {"SCHOLAR_DATA_DIR": str(tmp)}
        label = "官方 3 用例（真素材 + 真引擎）"
    code, out = run(ctx, "official_cases",
                    [ctx.py, "scripts/run_official_cases.py"], cwd=ctx.api,
                    env=env, timeout=5400)
    m = re.search(r"汇总：\s*(\d+)/(\d+)\s*PASS", out)
    ok = bool(m and m.group(1) == m.group(2) == "3")
    fallback = "引擎不可用环境）" in out or "诚实兜底" in out
    detail = (m.group(0) if m else "未解析到汇总行，见日志")
    if ok and fallback:
        detail += " · ⚠ 3.2a 为兜底口径，真 OCR 未验证"
    ctx.add(Result(label, "PASS" if ok else "FAIL", detail))


def step_e2e_strict(ctx: Ctx) -> None:
    """Playwright e2e（E2E_STRICT=1：语料体检不过即 FAIL）。"""
    if not ctx.node or not (ctx.web / "node_modules").is_dir():
        ctx.add(Result("Playwright e2e（E2E_STRICT）", "SKIP", "web 依赖未安装"))
        return
    pw = _node_bin(ctx, "node_modules/@playwright/test/cli.js")
    if not pw:
        ctx.add(Result("Playwright e2e（E2E_STRICT）", "SKIP", "未找到 @playwright/test"))
        return
    # 本机系统临时目录对子进程不可写/会挂起（DEF-S5-4；conftest 对 pytest 的临时根目录同样处理）。
    # 2026-12-20 23:40 serial-all 实证：Chromium 启动时 mkdtemp 系统临时目录 EPERM，
    # 46 条用例在 browserType.launch 处全灭（几分钟后单独复跑同一用例却正常）——属环境瞬态。
    # 把 TEMP/TMP 指到本轮运行目录，Playwright 的浏览器配置目录不再依赖系统临时目录。
    tmp = ctx.outdir / "tmp_e2e"
    tmp.mkdir(parents=True, exist_ok=True)
    # list reporter：每条用例一行 ok/x/-，日志可直接按 spec 回填用例结果
    code, out = run(ctx, "e2e_strict", [*pw, "test", "--reporter=list"], cwd=ctx.web,
                    env={"E2E_STRICT": "1", "TEMP": tmp, "TMP": tmp, "TMPDIR": tmp},
                    timeout=2400)
    m = re.search(r"(\d+) passed", out)
    s = re.search(r"(\d+) skipped", out)
    detail = f"{m.group(1) if m else '?'} passed"
    if s and int(s.group(1)):
        detail += f" / {s.group(1)} skipped"
    ctx.add(Result("Playwright e2e（E2E_STRICT=1）", "PASS" if code == 0 else "FAIL", detail))


def step_eval_fast(ctx: Ctx) -> None:
    """检索档金标评测（不调 LLM，约 1 分钟；退出码即门禁）。"""
    outdir = ctx.outdir / "eval-fast"
    code, out = run(ctx, "eval_fast",
                    [ctx.py, "scripts/eval_gold.py", "--profile", "fast",
                     "--out", str(outdir)], cwd=ctx.api, timeout=1800)
    gates = re.findall(r"\[(PASS|FAIL)\]", out)
    p, f = gates.count("PASS"), gates.count("FAIL")
    detail = f"{p}/{p + f} gates PASS（eval-fast 档）" if gates else "未解析到门禁行，见日志"
    ctx.add(Result("金标评测 fast（检索档）", "PASS" if code == 0 else "FAIL", detail))


def step_static_redlines(ctx: Ctx) -> None:
    dockerfile = (ctx.api / "Dockerfile").read_text(encoding="utf-8", errors="replace")
    has_uvlock = "uv.lock" in dockerfile
    ctx.add(Result("Dockerfile 含 uv.lock", "PASS" if has_uvlock else "FAIL",
                   "P0-4" if not has_uvlock else "ok"))

    gi = (ctx.repo / ".gitignore").read_text(encoding="utf-8", errors="replace")
    ignore_ok = "_prs_" in gi
    ctx.add(Result(".gitignore 覆盖测试临时目录", "PASS" if ignore_ok else "FAIL",
                   "_prs_*" if ignore_ok else "缺 _prs_*"))

    code, out = run(ctx, "git_tracked_env", ["git", "ls-files"])
    tracked_env = [ln for ln in out.splitlines() if ln.strip() in (".env", "api/.env")]
    ctx.add(Result(".env 未被跟踪", "PASS" if not tracked_env else "FAIL",
                   "ok" if not tracked_env else f"泄露：{tracked_env}"))


def _node_bin(ctx: Ctx, rel: str) -> list[str] | None:
    if not ctx.node:
        return None
    p = ctx.web / rel
    return [ctx.node, str(p)] if p.is_file() else None


def step_web(ctx: Ctx, skip: bool) -> None:
    if skip:
        for n in ("tsc", "next lint", "vitest", "next build", "contrast"):
            ctx.add(Result(f"web {n}", "SKIP", "--skip-web"))
        return
    if not (ctx.web / "node_modules").is_dir():
        for n in ("tsc", "next lint", "vitest", "next build", "contrast"):
            ctx.add(Result(f"web {n}", "SKIP", "web/node_modules 不存在，先 pnpm install"))
        return
    tsc = _node_bin(ctx, "node_modules/typescript/bin/tsc")
    if tsc:
        code, _ = run(ctx, "web_tsc", [*tsc, "--noEmit"], cwd=ctx.web, timeout=600)
        ctx.add(Result("web tsc --noEmit", "PASS" if code == 0 else "FAIL"))
    else:
        ctx.add(Result("web tsc --noEmit", "SKIP", "未找到 typescript"))
    nxt = _node_bin(ctx, "node_modules/next/dist/bin/next")
    if nxt:
        code, _ = run(ctx, "web_lint", [*nxt, "lint"], cwd=ctx.web, timeout=600)
        ctx.add(Result("web next lint", "PASS" if code == 0 else "FAIL"))
    else:
        ctx.add(Result("web lint", "SKIP", "未找到 next"))
    vit = _node_bin(ctx, "node_modules/vitest/vitest.mjs")
    if vit:
        code, _ = run(ctx, "web_vitest", [*vit, "run"], cwd=ctx.web, timeout=600)
        ctx.add(Result("web vitest 单测", "PASS" if code == 0 else "FAIL"))
    else:
        ctx.add(Result("web vitest 单测", "SKIP", "未找到 vitest"))
    if nxt:
        code, _ = run(ctx, "web_build", [*nxt, "build"], cwd=ctx.web, timeout=1800)
        ctx.add(Result("web next build", "PASS" if code == 0 else "FAIL"))
    else:
        ctx.add(Result("web build", "SKIP", "未找到 next"))
    code, _ = run(ctx, "web_contrast", [ctx.py, "scripts/audit_theme_contrast.py",
                                        "--out", "-"], cwd=ctx.repo, timeout=300)
    ctx.add(Result("web 对比度门禁（双主题）", "PASS" if code == 0 else "FAIL"))


def step_docker(ctx: Ctx, skip: bool) -> None:
    if skip:
        ctx.add(Result("docker build", "SKIP", "--skip-docker"))
        return
    if not shutil.which("docker"):
        ctx.add(Result("docker build api", "SKIP", "本机无 docker"))
        ctx.add(Result("docker build web", "SKIP", "本机无 docker"))
        return
    code, out = run(ctx, "docker_info", ["docker", "info", "--format", "{{.ServerVersion}}"],
                    timeout=60)
    if code != 0:
        ctx.add(Result("docker build api", "SKIP", "docker daemon 不可用"))
        ctx.add(Result("docker build web", "SKIP", "docker daemon 不可用"))
        return
    code, _ = run(ctx, "docker_build_api", ["docker", "build", "-t", "scholar-api:accept", "api"],
                  cwd=ctx.repo, timeout=2400)
    ctx.add(Result("docker build api", "PASS" if code == 0 else "FAIL"))
    code, _ = run(ctx, "docker_build_web",
                  ["docker", "build", "-t", "scholar-web:accept", "web"], cwd=ctx.repo,
                  timeout=2400)
    ctx.add(Result("docker build web", "PASS" if code == 0 else "FAIL"))


def step_smoke(ctx: Ctx, skip: bool) -> None:
    if skip:
        ctx.add(Result("真 HTTP smoke", "SKIP", "--skip-smoke"))
        return
    port = free_port()
    tmp = ctx.outdir / "tmp_smoke"
    env = strip_proxies(os.environ.copy())
    env.update({
        "SCHOLAR_DATA_DIR": str(tmp), "MINERU_ENABLED": "off", "VLM_ENABLED": "0",
        "EMBEDDING_BACKEND": "off", "EMBEDDING_API_KEY": "",
        "LLM_PROVIDER": "", "LLM_API_KEY": "", "LLM_BASE_URL": "",
        "DEEPSEEK_API_KEY": "", "MINIMAX_API_KEY": "", "DASHSCOPE_API_KEY": "",
    })
    log = ctx.log_path("uvicorn")
    f = log.open("w", encoding="utf-8")
    proc = subprocess.Popen([ctx.py, "-m", "uvicorn", "app.main:app", "--port", str(port)],
                            cwd=str(ctx.api), env=env, stdout=f, stderr=subprocess.STDOUT)
    try:
        import urllib.request
        url = f"http://127.0.0.1:{port}/api/health"
        up = False
        for _ in range(90):
            try:
                urllib.request.urlopen(url, timeout=2)
                up = True
                break
            except Exception:
                time.sleep(1)
        if not up:
            ctx.add(Result("真 HTTP smoke", "FAIL", "API 60~90s 内未就绪，见 uvicorn.log"))
            return
        code, out = run(ctx, "smoke",
                        [ctx.py, "scripts/smoke_web.py"],
                        cwd=ctx.api,
                        env={"API_BASE": f"http://127.0.0.1:{port}"},
                        timeout=600)
        m = re.search(r"冒烟：\s*(\d+)/(\d+)\s*PASS", out)
        ok = bool(m and m.group(1) == m.group(2) == "9")
        extra = ""
        if not ok and m:
            extra = f"（{m.group(1)}/{m.group(2)}）"
        ctx.add(Result("真 HTTP smoke（9 项）", "PASS" if ok else "FAIL",
                       (m.group(0) if m else "未解析到汇总行") + extra))
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
        f.close()


# ---------------------------------------------------------------- 汇总

# ---------------------------------------------------------------- Round4 证据链

def _evidence(ctx: Ctx, name: str, script: str, outdir: Path, *extra: str,
              timeout: int = 3600) -> bool:
    """宿主证据脚本统一跑法：--out 指向 docs/acceptance/<round>/，退出码即门禁；
    控制台输出同步落 <round>/<script>.log（证据目录自包含）。"""
    code, out = run(ctx, f"ev_{name}", [ctx.py, f"scripts/{script}", "--out", str(outdir), *extra],
                    cwd=ctx.api, timeout=timeout)
    (outdir / f"{script.replace('.py', '')}.log").write_text(out, encoding="utf-8")
    return code == 0


def step_round_evidence(ctx: Ctx, round_name: str) -> None:
    """Round4 证据链（宿主机 + 真实 .env；CI 不跑）。

    顺序依赖：graph20 --with-survey 先产出 survey_reports → audit_sampling 才有得抽。
    """
    outdir = ctx.repo / "docs" / "acceptance" / round_name
    outdir.mkdir(parents=True, exist_ok=True)
    ok = _evidence(ctx, "eval_gold", "eval_gold.py", outdir, timeout=3600)
    ctx.add(Result("证据：eval_gold（真实 LLM，口径 v2：23 门禁）", "PASS" if ok else "FAIL",
                   "详见 eval_gold.json/log"))
    # e2e（Playwright 自起 api+web）
    if ctx.node and (ctx.web / "node_modules").is_dir():
        pw = _node_bin(ctx, "node_modules/@playwright/test/cli.js")
        if pw:
            code, out = run(ctx, "ev_e2e", [*pw, "test", "--reporter=line"], cwd=ctx.web,
                            timeout=1800)
            (outdir / "playwright.log").write_text(out, encoding="utf-8")
            ctx.add(Result("证据：Playwright e2e", "PASS" if code == 0 else "FAIL",
                           "log=playwright.log"))
        else:
            ctx.add(Result("证据：Playwright e2e", "SKIP", "未找到 @playwright/test"))
    else:
        ctx.add(Result("证据：Playwright e2e", "SKIP", "web 依赖未安装"))
    for name, script, extra in (
        ("bench", "bench.py", ()),
        ("live_probe", "live_probe.py", ()),
        ("graph20", "graph20.py", ("--with-survey",)),
        ("audit_sampling", "audit_sampling.py", ()),
        ("copilot_live", "copilot_live.py", ()),
        ("pdf_export_check", "pdf_export_check.py", ()),
    ):
        ok = _evidence(ctx, name, script, outdir, *extra)
        ctx.add(Result(f"证据：{name}", "PASS" if ok else "FAIL",
                       f"产物在 docs/acceptance/{round_name}/"))
    # OCR 真实扫描件（官方 3.2a/3.2b 材料；MinerU/VLM 宿主通道）
    code, out = run(ctx, "ev_ocr", [ctx.py, "scripts/accept_real_materials.py"],
                    cwd=ctx.api, timeout=3600)
    (outdir / "ocr_real.log").write_text(out, encoding="utf-8")
    ctx.add(Result("证据：OCR 真实扫描件（3.2a/3.2b）", "PASS" if code == 0 else "FAIL",
                   "详见 ocr_real.log"))


def write_summary(ctx: Ctx) -> int:
    fail = [r for r in ctx.results if r.status == "FAIL"]
    skip = [r for r in ctx.results if r.status == "SKIP"]
    warn = [r for r in ctx.results if r.status == "WARN"]
    # WARN 单列：此前总计把它并进了 PASS，会多报（12-21 实测 14 PASS 被写成 16）
    tally = (f"{len(ctx.results) - len(fail) - len(skip) - len(warn)} PASS / {len(fail)} FAIL / "
             f"{len(warn)} WARN / {len(skip)} SKIP")
    lines = ["# Round2 验收报告", "",
             f"- 时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
             f"- 仓库：`{ctx.repo}`",
             f"- 命令：`{' '.join(sys.argv)}`", "",
             "## 结果", "", "| 步骤 | 结果 | 说明 |", "|---|---|---|"]
    for r in ctx.results:
        lines.append(f"| {r.name} | **{r.status}** | {r.detail} |")
    lines += ["", f"**总计：{tally}**", ""]
    (ctx.outdir / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    (ctx.outdir / "summary.json").write_text(
        json.dumps([r.__dict__ for r in ctx.results], ensure_ascii=False, indent=2),
        encoding="utf-8")
    print("\n" + "=" * 72)
    print(f"汇总：{tally}")
    if fail:
        print("FAIL 项：" + "、".join(r.name for r in fail))
    print(f"报告：{ctx.outdir / 'summary.md'}")
    print("=" * 72)
    return 1 if fail else 0


def _default_min_tests(repo: Path) -> int:
    """pytest 通过数下限：从 web/lib/evidence.ts 读最近快照的 passed（T1-3 动态化）。

    旧口径写死 109，早就远低于实际规模（982+）——下限永远不设防。现在下限=最近
    一次证据的 passed：新增测试后没再生成证据，验收会亮红灯提示补跑。
    注意取 passed 而不是 total——total 含 skipped，拿它比 passed 在有跳过项时永远不过
    （2026-12-20 实测：快照 total=1126 / passed=1122 / skipped=4，默认下限会假失败）。
    evidence.ts 缺席（新克隆/极端情况）时退回 0（不设下限），避免把一键验收卡死在环境问题上。
    """
    ev = repo / "web" / "lib" / "evidence.ts"
    try:
        m = re.search(r"pytest:\s*\{[^}]*passed:\s*(\d+)", ev.read_text(encoding="utf-8"))
        return int(m.group(1)) if m else 0
    except OSError:
        return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Round 一键验收（quick / --full / --round）")
    ap.add_argument("--repo", default=None)
    ap.add_argument("--full", action="store_true", help="追加 web/docker/smoke")
    ap.add_argument("--suite", default="quick", choices=["quick", "serial-all"],
                    help="serial-all：全门禁严格串行 + 内存护栏（S5 事故根治模式）")
    ap.add_argument("--round", default="", metavar="NAME",
                    help="Round4 证据链：eval_gold/e2e/bench/live_probe/graph20+survey/"
                         "audit/copilot_live/pdf_export/OCR → docs/acceptance/<NAME>/（宿主机）")
    ap.add_argument("--strict-git", action="store_true")
    ap.add_argument("--min-tests", type=int, default=None,
                    help="pytest 通过数下限（默认取 web/lib/evidence.ts 的最近用例总数）")
    ap.add_argument("--min-p0-tests", type=int, default=7)
    ap.add_argument("--skip-cases", action="store_true")
    ap.add_argument("--skip-smoke", action="store_true")
    ap.add_argument("--skip-docker", action="store_true")
    ap.add_argument("--skip-web", action="store_true")
    args = ap.parse_args()

    repo = Path(args.repo).resolve() if args.repo else find_repo(Path(__file__).resolve().parent)
    api, web = repo / "api", repo / "web"
    ts = time.strftime("%Y%m%d-%H%M%S")
    outdir = RUNS_DIR / ts
    outdir.mkdir(parents=True, exist_ok=True)
    ctx = Ctx(repo=repo, api=api, web=web, py=find_python(api), node=find_node(),
              outdir=outdir, args=args)
    print(f"仓库：{repo}\nPython：{ctx.py}\nNode：{ctx.node}\n输出：{outdir}\n" + "-" * 72)

    if args.suite == "serial-all":
        # S5 收尾新增：全门禁严格串行。任何两个重步骤都不并发；重步骤前有内存护栏。
        min_tests = args.min_tests if args.min_tests is not None else _default_min_tests(repo)
        step_git(ctx, strict=False)
        step_static_redlines(ctx)
        guard_memory(ctx, "pytest")
        step_ruff(ctx)
        step_pytest(ctx, min_tests, cov=True)
        step_p0_regressions(ctx, args.min_p0_tests)
        step_web(ctx, skip=False)
        guard_memory(ctx, "e2e")
        step_e2e_strict(ctx)
        guard_memory(ctx, "官方用例（真引擎）")
        step_official_cases(ctx, skip=args.skip_cases, sealed=False)
        step_eval_fast(ctx)
        return write_summary(ctx)

    step_git(ctx, args.strict_git)
    step_static_redlines(ctx)
    step_ruff(ctx)
    step_pytest(ctx, args.min_tests if args.min_tests is not None
                else _default_min_tests(repo))
    step_p0_regressions(ctx, args.min_p0_tests)
    step_official_cases(ctx, args.skip_cases)
    if args.full:
        step_web(ctx, args.skip_web)
        step_docker(ctx, args.skip_docker)
        step_smoke(ctx, args.skip_smoke)
    if args.round:
        step_round_evidence(ctx, args.round)
    return write_summary(ctx)


if __name__ == "__main__":
    sys.exit(main())
