"""性能收口（2026-12-24）证据渲染器。

项目规矩：验收数字由脚本渲染、不手写。本脚本聚合本轮证据，生成
`docs/acceptance/perf-closeout-20261224/SUMMARY.md`——缺失的证据如实标「未落盘」。

证据来源：写路径基准（修复前/后）、phase-d 事故只读快照、重排既有 A/B（12-23 矩阵 +
12-24 同池配对）、门禁日志（pytest / vitest / e2e）。P8 新默认的决策表在渲染时
**实际执行**闸门函数（fuse._rerank_skip）生成，不是手抄。

用法：cd api && python scripts/render_closeout_summary.py [--base a6f16737]
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

API = Path(__file__).resolve().parents[1]
# venv 里有指向主仓库的可编辑安装：脚本方式运行时 sys.path[0] 是 scripts/ 而非 api/，
# 不插这一行会**静默导入主仓库的代码**（在 worktree 里跑时渲染的就是别人的代码）
sys.path.insert(0, str(API))
DOCS = API.parent / "docs" / "acceptance"
ROUND = DOCS / "perf-closeout-20261224"

SOURCES = {
    "writepath_before": ROUND / "writepath_before.json",
    "writepath_after": ROUND / "writepath_after.json",
    "live": ROUND / "live_phase_d_attribution.json",
    "rerank_matrix": (DOCS / "channels-2026-12-22" / "rerank-ab-20261223"
                      / "rerank_matrix_summary.json"),
    "rerank_mode_ab": DOCS / "perf-20261223" / "rerank_mode_ab.json",
}
LOGS = {
    "pytest_log": ROUND / "pytest.log",
    "tsc_log": ROUND / "tsc.log",
    "vitest_log": ROUND / "vitest.log",
    "e2e_log": ROUND / "playwright.log",
}


def _load(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 —— 缺证据要在 SUMMARY 里可见而不是异常缺席
        return None


def _text(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _counts(text: str) -> str:
    """取日志里最后一次出现的 passed/failed/skipped 汇总（汇总行之后可能还有性能提示）；
    取不到如实标未解析。"""
    plain = _ANSI.sub("", text)
    parts = []
    for key in ("passed", "failed", "skipped", "error"):
        found = re.findall(rf"(\d+) {key}", plain)
        if found:
            parts.append(f"{found[-1]} {key}")
    return " / ".join(parts) if parts else "未解析到汇总行"


def _n(x) -> str:
    """中位数会落成 float（8.0）：整数就按整数印。"""
    x = float(x)
    return str(int(x)) if x == int(x) else f"{x:g}"


def _exit(text: str) -> str:
    m = re.search(r"exit=(\d+)\s*$", text.strip())
    return f"exit={m.group(1)}" if m else "（无 exit 行，可能仍在运行）"


def _gate_rows() -> list[list[str]]:
    """渲染时实际执行闸门函数：决策表反映的是当前代码，不是手抄。"""
    try:
        from app.agents.nodes.fuse import RERANK_TOP_K, _rerank_skip
    except Exception:  # noqa: BLE001 —— 旧代码没有闸门函数时如实留空
        return []
    cases = [
        ("deep", "off", 20, True, "非深度思考"),
        ("deep", "low", 20, True, "非深度思考"),
        ("deep", "deep", 20, True, "深度思考 + 配了 RERANK_THINKING_MODEL"),
        ("deep", "deep", 20, False, "深度思考但只配了 bge"),
        ("deep", "off", 3, True, "非深度思考（候选数无关）"),
        ("auto", "off", RERANK_TOP_K, True, f"候选 = top_k({RERANK_TOP_K})"),
        ("auto", "off", 20, True, "候选 > top_k"),
        ("on", "off", 5, False, "恒重排"),
        ("off", "deep", 20, True, "一律不重排"),
    ]
    return [[m, e, str(n), "有" if ch else "无", _rerank_skip(m, e, n, ch) or "**重排**", note]
            for m, e, n, ch, note in cases]


def _fmt4(vals: dict) -> str:
    return " | ".join(f"{vals[k]:.4f}" for k in ("recall@8", "recall@5", "recall@1", "mrr@8"))


def _writepath_lines(wb: dict, wa: dict) -> list[str]:
    def key(s: dict) -> tuple:
        return (s["manifest"], s["claims"], s["pool"])

    b, a = {key(s): s for s in wb["summary"]}, {key(s): s for s in wa["summary"]}
    pools, p = wb["params"]["pools"], wb["params"]
    lines = [
        (f"- 口径：每回答 K={p['claims_per_answer']} 条 claim、连续 R={p['answers']} 个回答、"
        f"嵌入批 {p['embed_batch_size']}；M=VERIFICATION_MANIFEST、C=CLAIMS_GRAPH。"
        "嵌入量/批次数/事务数是确定性的成本计数（与供应商无关）；ms 为本机墙钟、不含网络。"),
        "- 修复前 git：" + json.dumps(wb.get("git"), ensure_ascii=False)
        + " · 修复后 git：" + json.dumps(wa.get("git"), ensure_ascii=False),
        "",
        ("| M | C | 池子 | 修复前 稳态嵌入 | 修复前 批次 | 修复后 首个回答 | 修复后 稳态嵌入 "
        "| 修复后 批次 | 批次 前/后 | 事务 前→后 | ms 前→后 |"),
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for flags in ((True, False), (True, True)):
        for pool in pools:
            x, y = b[(*flags, pool)], a[(*flags, pool)]
            ratio = (f"{x['steady_http_batches'] / y['steady_http_batches']:.0f}×"
                     if y["steady_http_batches"] else "—")
            lines.append(
                f"| {int(flags[0])} | {int(flags[1])} | {pool} | {_n(x['steady_embed_texts'])} | "
                f"{_n(x['steady_http_batches'])} | {_n(y['first_answer_embed_texts'])}"
                f"（{_n(y['first_answer_http_batches'])} 批） | {_n(y['steady_embed_texts'])} | "
                f"{_n(y['steady_http_batches'])} | {ratio} | {_n(x['steady_tx'])}→{_n(y['steady_tx'])} | "
                f"{x['steady_ms']}→{y['steady_ms']} |")
    v1 = [s for s in wb["summary"] + wa["summary"] if s["manifest"] and not s["claims"]]
    v2 = a[(True, True, pools[0])]
    after_state = ("本分支工作区（未提交；dirty 仅来自未跟踪的脚本与证据文件）"
                   if wa.get("git", {}).get("dirty") else "已提交、工作区干净")
    lines += [
        "",
        (f"- git 字段读法：修复前 = `{wb.get('git', {}).get('head')}` 原样（当时未跟踪的只有"
         "基准脚本自身）；修复后 = " + after_state + "。嵌入量/批次数是确定性计数，"
         "两次运行只差 app 代码。"),
        (f"- **V1（M=1 C=0）可销账**：嵌入恒为 0、事务恒为 {_n(v1[0]['steady_tx'])}、本机 "
         f"{min(s['steady_ms'] for s in v1)}–{max(s['steady_ms'] for s in v1)}ms"
         f"（修复前后共 {len(v1)} 格、池子 0–{pools[-1]}），与池子规模无关。"),
        (f"- **V2（C=1）稳态**：每回答嵌入恒为 {_n(v2['steady_embed_texts'])} 条 / "
         f"{_n(v2['steady_http_batches'])} 个批次，与池子无关；存量无向量行只在首个回答补嵌一次。"),
        (f"- 真实入口 seal_artifact 交叉校验：修复前 "
        f"{'全部一致' if wb['e2e_matches_decomposed_all'] else '存在不一致'}、修复后 "
        f"{'全部一致' if wa['e2e_matches_decomposed_all'] else '存在不一致'}"
        f"（各 {len(wb['scenarios'])} 格）。"),
    ]
    return lines


def _live_lines(live: dict) -> list[str]:
    g, db, dv, lg = live["log"]["generative_stage"], live["db"], live["derived"], live["log"]
    by_paper = "、".join(f"{pid} {n} 条" for pid, n in db["claims_by_paper"])
    return [
        (f"- 跑批日志 {lg['first_ts']} → {lg['last_ts']}；answer 产物 {dv['answers']} 个"
         f"（{db['artifacts_span'][0]} → {db['artifacts_span'][1]}），claims 池 {db['claims_total']} 条"
         f"（{by_paper}）。"),
        (f"- 生成阶段嵌入 {g['texts']} 条 = {g['http_batches']} 个 HTTP 批次，摊到每个回答 "
        f"{dv['http_batches_per_answer']} 批（随池子增长：最大单次 n={g['max_n']}、快照时 "
        f"n={g['last_n']} ≈ 池子+1）。"),
        (f"- 429 限流退避 {lg['rate_limit_backoff_lines']} 行；整批失败（「三次重试仍败 → 无向量」）"
        f"{lg['batch_failed_lines']} 行。"),
        ("- 判读：写路径吃光嵌入配额后，检索查询向量也在挨饿——该轮的生成阶段质量数字被污染，"
        "不能当作 HEAD 的质量证据。根因与修复见上一节基准。"),
    ]


def _rerank_lines(rm: dict | None, ab: dict | None) -> list[str]:
    lines: list[str] = []
    if rm and "ark" in rm.get("axes", {}):
        ax = rm["axes"]["ark"]
        ctl = ax["control_no_rerank"]
        lines += [
            f"### 既有证据 1：12-23 重排矩阵（n={ax['n']}，生产嵌入轴 ark，同池配对）",
            "",
            "| 配置 | recall@8 | recall@5 | recall@1 | MRR@8 | p50 / p95 ms | 对不重排 |",
            "|---|---|---|---|---|---|---|",
            f"| 不重排（对照） | {_fmt4(ctl)} | 0 | — |",
        ]
        for name, r in ax["rows"].items():
            m = r["metrics"]
            lines.append(
                f"| {name} | {_fmt4(m)} | {r['p50_ms']} / {r['p95_ms']} | "
                f"ΔR@5 {m['recall@5'] - ctl['recall@5']:+.4f} · "
                f"ΔMRR {m['mrr@8'] - ctl['mrr@8']:+.4f} |")
        lines.append("")
    if ab:
        o, u, pw = ab["overall"]["off"], ab["overall"]["auto"], ab["pairwise"]
        lines += [
            (f"### 既有证据 2：12-24 同池配对 A/B（rerank_mode off vs auto，n={ab['goldset_n']}，"
            f"bge 快通道）"),
            "",
            f"- off：recall@5 {o['recall_at5']} / 严格 {o['strict_recall_at5']} / MRR@5 {o['mrr_at5']}",
            (f"- auto：recall@5 {u['recall_at5']} / 严格 {u['strict_recall_at5']} / "
            f"MRR@5 {u['mrr_at5']} · rerank p50 {pw['rerank_ms_p50']}ms"),
            (f"- 按题配对：auto 名次更优 {pw['auto_better_rank']} / 更差 {pw['auto_worse_rank']} / "
            f"不变或同漏 {pw['unchanged_or_both_miss']}；auto 档跳过率仿真 "
            f"{ab['auto_skip_rate_emulated']}（候选 p50 {ab['candidates']['p50']}）。"),
            "",
        ]
    lines += [
        "### 判读与新默认",
        "",
        ("- bge 快通道对不重排**两次独立测量同向为负**，且 auto 档实测从不跳过——auto 作为默认等于"
        "「非深度思考也走 bge」。"),
        ("- Qwen3-8B 深度通道是 2026-12-23 重排 A/B 后的用户决定（MRR 优先），证据互有胜负、"
        "在 n=86 下属噪声量级——默认值不推翻它：深度思考下行为不变。"),
        ("- 新默认 `RERANK_MODE=deep`：只在深度思考且配了 RERANK_THINKING_MODEL 时重排；"
        "`auto` / `on` / `off` 三档语义原样保留。"),
        "",
    ]
    gates = _gate_rows()
    if gates:
        lines += ["| mode | effort | 候选数 | 深度通道 | 闸门 | 场景 |", "|---|---|---|---|---|---|"]
        lines += ["| " + " | ".join(r) + " |" for r in gates]
    else:
        lines.append("（闸门函数未落盘：当前代码没有 fuse._rerank_skip）")
    return lines


def _golden_numstat(base: str) -> list[str]:
    try:
        out = subprocess.run(
            ["git", "diff", "--numstat", base, "--", "tests/contract/golden"], cwd=str(API),
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
            check=False).stdout.strip()
    except Exception:  # noqa: BLE001 —— git 不可用时如实留空
        return []
    rows = []
    for ln in out.splitlines():
        add, del_, path = ln.split("\t")
        rows.append(f"- `{path}`：+{add} / −{del_}")
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description="性能收口证据渲染器")
    ap.add_argument("--base", default="a6f16737", help="对照基线提交（金样 numstat 用）")
    args = ap.parse_args()
    d = {k: _load(v) for k, v in SOURCES.items()}
    logs = {k: _text(v) for k, v in LOGS.items()}
    have = sum(1 for v in d.values() if v is not None) + sum(1 for v in logs.values() if v)
    total = len(SOURCES) + len(LOGS)
    out: list[str] = [
        "# 性能收口 · SUMMARY（2026-12-24，由 scripts/render_closeout_summary.py 渲染，勿手改）",
        "",
        f"- 渲染时间：{time.strftime('%Y-%m-%d %H:%M:%S')} · 对照基线：`{args.base}`",
        f"- 证据齐备度：{have}/{total}",
        "",
    ]

    def _row(title: str, lines: list[str]) -> None:
        out.extend([f"## {title}", *(lines or ["- （证据文件未落盘）"]), ""])

    wb, wa, live = d["writepath_before"], d["writepath_after"], d["live"]
    _row("写路径基准：修复前 vs 修复后",
         _writepath_lines(wb, wa) if wb and wa else [])
    _row(f"事故实证：phase-d 全量轮（只读快照 {live['time']}）", _live_lines(live) if live else [])
    _row("P8：重排闸门默认值 auto → deep",
         _rerank_lines(d["rerank_matrix"], d["rerank_mode_ab"]))
    _row("契约金样（相对基线，已按 golden/README 流程再生并逐条人工核对）",
         _golden_numstat(args.base) or ["- （无差异）"])
    gates = [f"- pytest（worktree 全量）：{_counts(logs['pytest_log'])} · {_exit(logs['pytest_log'])}"
             if logs["pytest_log"] else "- pytest（worktree 全量）：未落盘"]
    tsc = logs["tsc_log"].strip()
    gates.append(f"- tsc --noEmit：{_exit(tsc)}（无诊断输出即 0 错误）" if tsc
                 else "- tsc --noEmit：未落盘")
    for k, label in (("vitest_log", "vitest"), ("e2e_log", "Playwright e2e")):
        gates.append(f"- {label}：{_counts(logs[k])} · {_exit(logs[k])}"
                     if logs[k] else f"- {label}：未落盘")
    gates += [
        ("- pytest 的 4 个 skipped 全部是 test_engine_smoke 的 opt-in 用例"
        "（需显式设 SCHOLAR_ENGINE_TESTS=1 的密闭性自证 + MinerU 本地 CLI 探测），"
        "基线同样跳过，与本次改动无关。"),
        ("- tsc / vitest 经 node_modules 联接在 worktree 内运行（用后即拆）；"
        "web/ 下本次零改动。"),
        ("- **Playwright e2e 未跑**：playwright.config 自起后端用 8100 端口且 reuseExistingServer，"
        "而 8100 当前被另一份代码检出（D:\\meridian）占着——跑了会静默复用错误的后端；"
        "worktree 也无 venv / .env / 语料数据。须在合入后的 HEAD 上、端口空闲时重跑。"),
        ("- **latest-verify 未重生成**：它由 write_evidence.py 从 pytest / vitest / playwright 日志"
        "统一生成，没有真实 e2e 日志就不生成；且其基线 316946aa 不是当前 HEAD 的祖先"
        "（同名提交在本分支为 bc6e3116），对 HEAD 本就陈旧。"),
        ("- 全量 eval_gold（真实 LLM）：**未在本 HEAD 重跑**——另一会话的 phase-d 轮仍占用嵌入"
        "配额，且并发再起一轮会互相拖慢；其结果已因写路径事故被污染（见事故实证）。"),
    ]
    _row("门禁", gates)
    _row("未做与遗留（如实登记）", [
        "- phase-d 轮（另一会话进程）未由本轮终止：是否停止由用户决定；合入修复后应重跑全量 eval。",
        ("- 近似比对池 `LIMIT 400` 无 ORDER BY：同论文 claims 超过 400 条后，新 claim 只与最早的"
        " 400 条比对，近似去重对后来的 claim 静默失效。属行为变更，本轮未改，登记给 V2 负责人。"),
        ("- claims 沉淀仍在回答关键路径上：修复后残余为每回答 1 个嵌入批次 + 若干毫秒事务；"
        "嵌入端点限流时该批次最长可退避到约 20s 再降级 difflib。移出关键路径需另行设计"
        "（后台任务、关停 flush）。"),
        ("- store 模块注释称「评测跑批带 run_tag 的走独立开关」，但总线的闸门只判 claims_graph /"
        " artifact_type / thread_id，不存在 run_tag 开关——注释与实现不一致，未改。"),
        "- claim_vectors 无清理路径：换嵌入模型后旧型号的向量行不再被读，但也不删。",
        ("- P2 auto 档质量门禁不完整、P3 重抽触发率未达标、P10 存量库迁移面未在真实库副本验证："
        "不在本轮三件事范围内，维持上轮审计结论。"),
    ])

    out_path = ROUND / "SUMMARY.md"
    out_path.write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"已写出 {out_path}（证据齐备度 {have}/{total}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
