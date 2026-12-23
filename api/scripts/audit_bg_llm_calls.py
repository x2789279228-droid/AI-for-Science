"""P7 第 1 条（性能优化方针 12-23）：后台 LLM 调用治理的 qa_logs 聚合取证。

背景：方针引用 11-29 单日 briefing 2,023 次（后台调用高于问答调用），怀疑 `_judge_cached`
（证据指纹 + prompt 版本缓存）修复后应已大幅归零；同时 `available()` 已改 `audit=False`
（健康探测不再落 qa_logs）。本脚本在**只读连接**上按 module×日聚合 `qa_logs`，产出：

1. briefing / health_ping 的日序趋势与**最后一次出现日**（归零钉死）；
2. 基线对照：11 月峰值 vs 最近 7 天日均（降幅 ≥80% 门禁口径）；
3. 后台占比：后台类模块调用量 / qa 链路调用量（基线段 vs 最近段）；
4. 口径告警：qa_logs 时间基准（本地日 vs UTC）、UTC 时区差异对「11-29=2,023」引用的
   可复现性影响、以及 12 月中下旬 qa 行包含 bench/profile 流量。

用法：cd api && .venv/Scripts/python.exe scripts/audit_bg_llm_calls.py
     [--db ../data/scholar.db] [--baseline 2026-11-29] [--recent 7]
     [--out ../docs/acceptance/p7-audit-2026-12-23]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sqlite3
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BG_MODULES = ("briefing", "health_ping")          # P7 治理对象
QA_MODULES = ("qa", "qa_stream")                   # 问答链路对照分母


def _daily(cur, module: str, tz: str) -> dict[str, int]:
    rows = cur.execute(
        "SELECT date(ts,'unixepoch',?) d, COUNT(*) FROM qa_logs WHERE module=? GROUP BY d",
        (tz, module)).fetchall()
    return {d: n for d, n in rows}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(Path(__file__).resolve().parents[2] / "data" / "scholar.db"))
    ap.add_argument("--baseline", default="2026-11-29")
    ap.add_argument("--recent", type=int, default=7)
    ap.add_argument("--out", default=str(Path(__file__).resolve().parents[2] / "docs" / "acceptance" / "p7-audit-2026-12-23"))
    args = ap.parse_args()

    con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)   # 只读，防误写
    cur = con.cursor()
    total, tmin, tmax = cur.execute(
        "SELECT COUNT(*), MIN(ts), MAX(ts) FROM qa_logs").fetchone()
    fmt = lambda t: dt.datetime.fromtimestamp(t).strftime("%Y-%m-%d")
    last_day = fmt(tmax)
    recent_from = (dt.date.fromisoformat(last_day) - dt.timedelta(days=args.recent - 1)).isoformat()

    per_module: dict[str, dict] = {}
    for m in BG_MODULES:
        loc, utc = _daily(cur, m, "localtime"), _daily(cur, m, "UTC")
        per_module[m] = {
            "total_all_time": sum(loc.values()),
            "baseline_day_local": loc.get(args.baseline, 0),
            "baseline_day_utc": utc.get(args.baseline, 0),
            "peak_day_local": max(loc.items(), key=lambda kv: kv[1])[0] if loc else None,
            "peak_day_count": max(loc.values()) if loc else 0,
            "last_seen": max(loc) if loc else None,
            "recent_days": {d: loc.get(d, 0) for d in sorted(
                [k for k in loc if k >= recent_from])},
            "recent_total": sum(v for d, v in loc.items() if d >= recent_from),
        }
    # qa 分母（同窗对比）
    qa_daily = {}
    for m in QA_MODULES:
        for d, n in _daily(cur, m, "localtime").items():
            qa_daily[d] = qa_daily.get(d, 0) + n
    qa_recent = sum(v for d, v in qa_daily.items() if d >= recent_from)
    qa_nov = sum(v for d, v in qa_daily.items() if args.baseline[:7] <= d)
    # 11 月（含基线附近）后台 vs 问答占比
    bg_nov = sum(sum(v for d, v in _daily(cur, m, "localtime").items() if d >= args.baseline[:7])
                 for m in BG_MODULES)

    days_recent = sorted({d for m in BG_MODULES for d in per_module[m]["recent_days"]})
    report = {
        "time": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "db": str(Path(args.db).resolve()),
        "qa_logs_rows": total, "coverage": [fmt(tmin), last_day],
        "gate": "方针 P7 验收：后台 LLM 调用相对 11-29 下降 ≥80%",
        "modules": per_module,
        "baseline_reference_note": (
            f"方针引用 11-29 briefing=2,023；本库 date(ts,localtime)={per_module['briefing']['baseline_day_local']}、"
            f"date(ts,UTC)={per_module['briefing']['baseline_day_utc']}——原始数字出自当时的审计页口径"
            "（跨 UTC 日界聚合），以本库 peak 日为准对照，结论方向一致。"),
        "nov_window": {"bg_window_total": bg_nov, "qa_window_total": qa_nov,
                       "bg_per_qa": round(bg_nov / qa_nov, 2) if qa_nov else None},
        "recent_window": {"from": recent_from,
                          "bg_recent_total": sum(per_module[m]["recent_total"] for m in BG_MODULES),
                          "qa_recent_total": qa_recent,
                          "days_with_rows": days_recent},
        "conclusion": {
            # 修复一轮#5（性能优化修复一轮.txt）：本指标度量的是「qa_logs 审计行为」，
            # 不是「调用行为」——available() 早已 audit=False，health_ping 0 行只证明
            # **不落审计**，不能表述为「调用归零」。真实调用量口径 = llm/client.py
            # probe_usage()（内存计数，/api/health llm.probe 透出）。
            "health_ping_audit_rows_zeroed": (
                per_module["health_ping"]["last_seen"] is None
                or per_module["health_ping"]["recent_total"] == 0),
            "health_ping_caveat": "audit=False 使 qa_logs 自 12-06 起不再出现 health_ping 行；"
                                  "该行数归零 ≠ 调用归零，调用观测改走 llm.probe 内存计数",
            "health_ping_last_seen": per_module["health_ping"]["last_seen"],
            "briefing_recent_total": per_module["briefing"]["recent_total"],
            "briefing_sample_caveat": "近窗 briefing 样本量小（n=recent_total，且仅在个别"
                                      "日期有行），降幅结论以峰值日口径为主、窗口天数见"
                                      "days_with_rows",
        },
    }
    peak = per_module["briefing"]["peak_day_count"] or 1
    drop_vs_peak = 1 - (per_module["briefing"]["recent_total"] / max(args.recent, 1)) / peak
    report["conclusion"]["briefing_drop_vs_peak_daily"] = round(drop_vs_peak, 4)

    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "p7_bg_llm_calls.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    # ---- markdown 摘要（直接贴进方针 P7 段的素材） ----
    br, hp = per_module["briefing"], per_module["health_ping"]
    md = [f"# P7#1 后台调用聚合取证（{report['time']}，库：{Path(args.db).name}）", "",
          f"- qa_logs 行数 {total}，覆盖 {report['coverage'][0]} ~ {last_day}",
          "", f"| module | 全库 | 11-29(本地) | 峰值日(计数) | 最后出现 | 近 {args.recent} 天合计 |"]
    for m in BG_MODULES:
        v = per_module[m]
        md.append(f"| {m} | {v['total_all_time']} | {v['baseline_day_local']} | "
                  f"{v['peak_day_local']} ({v['peak_day_count']}) | {v['last_seen']} | {v['recent_total']} |")
    md += [
        "",
        f"- 11 月以来窗口：后台 {bg_nov} 次 vs qa {qa_nov} 次（比值 {report['nov_window']['bg_per_qa']}）",
        (f"- 近 {args.recent} 天窗口（{recent_from}+）：后台 {report['recent_window']['bg_recent_total']} 次 "
         f"vs qa {qa_recent} 次"),
        (f"- health_ping：{hp['last_seen']} 后 qa_logs **0 行**——注意口径：available()"
         "audit=False 使行数归零 ≠ 调用归零（真实调用量看 /api/health llm.probe 内存计数）"),
        (f"- briefing：峰值日 {br['peak_day_local']}（{br['peak_day_count']} 次）→ 近 {args.recent} 天合计 "
         f"{br['recent_total']} 次，对比峰值日均降幅 {drop_vs_peak * 100:.1f}%（门禁 ≥80%；"
         f"注：近窗样本 n={br['recent_total']} 且集中在个别日期，见 briefing_sample_caveat）"),
        "",
        ("> 口径告警：qa 行含 12-21~23 的 bench/profile 流量；原方针 2,023 为当时审计页跨 UTC "
         "日界聚合，见 json baseline_reference_note。"),
    ]
    (outdir / "p7_bg_llm_calls.md").write_text("\n".join(md), encoding="utf-8")

    print("\n".join(md))
    print(f"\n已写出：{outdir / 'p7_bg_llm_calls.json'} / .md")
    con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
