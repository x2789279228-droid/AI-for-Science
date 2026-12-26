#!/usr/bin/env python
"""V7（修复四轮 D2 决策）：LLM 选格层在 96 条留出上的「规则 vs 规则+LLM」对照评测。

留出集（划法，写明）：docs/acceptance/vfix-round1-20261225/g2_cell_anchor/holdout{1,2,3}
三批共 96 条（本仓库验收目录 vfix-round4-20261225/v7_multimodal/holdout96/ 有冻结副本）。
构造口径见各文件 selection 字段：数值密集且此前未用过的表，按 sha1(paper_id:table_id)
排序逐篇轮转取 32 张，批次之间**表 id 不重叠**，且各在规则层对应提交冻结之后构造；
标注为模型标注（deepseek-v4.1-flash，非人工），期望格经 parse_md_table 在表格正文上
逐字校验（本脚本跑前会再自检一遍，不符的剔除并如实计数）。

诚实性注记（如实，不粉饰）：
- holdout1/2 在第三轮规则调参中被当开发集看过（HANDOFF-round3 §3 如实登记），对**规则层**
  是开发集数字；holdout3 在规则层定稿（31284077）之后构造，对规则层仍是干净留出；
- **LLM 选格层**本轮未在任何条目上做过提示词 / 参数调参——96 条对 LLM 层均为首次使用；
  但规则层在全部三批上都被看过，「规则+LLM − 规则」的增量归因以此为准。
- --dry 用桩（--stub none|first|oracle）验证脚本机制，数字是**合成桩**的数字，不是
  LLM 的数字；--live 才是真跑（需 .env 配好 LLM endpoint；本脚本不读 .env）。

用法（cd api 后）：
  python scripts/eval_cell_pick.py --stub oracle --out ../docs/acceptance/vfix-round4-20261225/v7_multimodal/eval_cell_pick_dry_oracle.json
  python scripts/eval_cell_pick.py --live    --out ../docs/acceptance/vfix-round4-20261225/v7_multimodal/eval_cell_pick_live.json
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

API_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(API_DIR))

ROOT = Path(__file__).resolve().parents[2]
ACCEPT = ROOT / "docs" / "acceptance"
# 96 条留出的冻结副本（划法与出处见 SUMMARY.md；原批在 vfix-round1-20261225/g2_cell_anchor/）
DEFAULT_GOLDSETS = [
    ACCEPT / "vfix-round4-20261225" / "v7_multimodal" / "holdout96"
           / f"goldset_cell_anchor_holdout{i}.json" for i in (1, 2, 3)
]


def _install_stub(mode: str, gold_holder: dict) -> None:
    """--dry 桩：替换 cell_pick 的 LLM 出口（绝不发真实请求）。oracle 桩是作弊桩——
    只用来量「LLM 层的机制上限（候选里含金标格就能选对）」，数字如实标合成。"""
    import re

    from app.rag import cell_pick

    cell_pick._llm_available = lambda: True      # monkeypatch：探测恒可用

    def fake_call(messages):
        content = str(messages[-1].get("content", ""))
        cands = [(int(m.group(1)), int(m.group(2)))
                 for m in re.finditer(r"row=(\d+) col=(\d+) cell=", content)]
        if mode == "none":
            return {"row": -1, "col": -1}                 # 都不像 → 回退规则结果
        if mode == "first":
            return {"row": cands[0][0], "col": cands[0][1]}   # 恒取第一个候选
        gold = gold_holder.get("gold")
        if gold and gold in cands:
            return {"row": gold[0], "col": gold[1]}       # 作弊桩：候选含金标就选金标
        return {"row": -1, "col": -1}

    cell_pick._call_llm = fake_call


def main() -> int:
    ap = argparse.ArgumentParser(description="V7：LLM 选格层 96 条留出对照评测")
    ap.add_argument("--goldsets", nargs="*", default=[str(p) for p in DEFAULT_GOLDSETS])
    ap.add_argument("--stub", choices=("none", "first", "oracle"), default="oracle",
                    help="--dry 桩模式（默认 oracle=机制上限；数字是合成桩的，不是 LLM 的）")
    ap.add_argument("--live", action="store_true", help="真跑 LLM（主控执行；需 LLM endpoint）")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    if not args.live:
        print(f"[dry] 桩模式 --stub {args.stub}：0 次真实 LLM 调用，数字为合成桩数字")

    from app.rag import cell_pick

    gold_holder: dict = {"gold": None}
    if not args.live:
        _install_stub(args.stub, gold_holder)   # 桩只替换 cell_pick._call_llm；live 不装桩

    items: list[dict] = []
    batches: list[dict] = []
    n_label_bad = 0
    for gi, gp in enumerate(args.goldsets, 1):
        data = json.loads(Path(gp).read_text(encoding="utf-8"))
        its = data.get("items") or []
        batches.append({"batch": f"holdout{gi}", "path": str(gp), "n": len(its),
                        "label_source": data.get("label_source"),
                        "selection": (data.get("selection") or "")[:200]})
        for it in its:
            rows = it["c_rows"]
            r, c = int(it["row"]), int(it["col"])
            cell_ok = (0 <= r < len(rows) and 0 <= c < len(rows[r])
                       and str(rows[r][c]).strip() == str(it["cell_text"]).strip())
            n_label_bad += int(not cell_ok)
            items.append({**it, "batch": f"holdout{gi}", "label_ok": cell_ok})
    usable = [it for it in items if it["label_ok"]]

    rows_out: list[dict] = []
    n_rule_exact = n_final_exact = n_located = 0
    trig = 0
    reasons: dict[str, int] = {}
    gold_in_cands = 0
    rule_ok_at_trig = 0
    llm_calls = cache_hits = llm_applied = 0
    fb = {"none_picked": 0, "out_of_range": 0, "llm_unavailable": 0, "llm_failed": 0}
    latencies: list[int] = []
    flips = {"lifted": 0, "hurt": 0, "kept_ok": 0, "kept_wrong": 0}

    for it in usable:
        gold_holder["gold"] = (int(it["row"]), int(it["col"]))   # oracle 桩用；live 忽略
        # use_llm=True：评测显式走 LLM 层（dry 由桩承接、live 走真实 chat）；产品开关不挡评测
        out = cell_pick.pick_from_table(it["c_head"], it["c_rows"], it["dimension"],
                                        use_llm=True)
        rule = out["rule"]
        fin = out["final"]
        rule_ok = bool(rule) and rule[0] == it["row"] and rule[1] == it["col"]
        fin_ok = fin["row"] == it["row"] and fin["col"] == it["col"]
        n_rule_exact += int(rule_ok)
        n_final_exact += int(fin_ok)
        n_located += int(fin["row"] is not None)
        has_gold = any(c["row"] == it["row"] and c["col"] == it["col"] for c in out["candidates"])
        rec = {"id": it["id"], "batch": it["batch"], "paper_id": it["paper_id"],
               "dimension": it["dimension"], "gold": [it["row"], it["col"]],
               "rule": ([rule[0], rule[1], rule[2]] if rule else None),
               "final": {"row": fin["row"], "col": fin["col"], "source": fin["source"]},
               "uncertain": out["uncertain"], "reasons": out["reasons"],
               "gold_in_candidates": has_gold, "rule_ok": rule_ok, "final_ok": fin_ok}
        if out["uncertain"]:
            trig += 1
            for rsn in out["reasons"]:
                reasons[rsn] = reasons.get(rsn, 0) + 1
            gold_in_cands += int(has_gold)
            rule_ok_at_trig += int(rule_ok)
            if fin["row"] is not None:
                if fin_ok and not rule_ok:
                    flips["lifted"] += 1        # LLM 改对（规则原本错）
                elif rule_ok and not fin_ok:
                    flips["hurt"] += 1          # LLM 改错（规则原本对）
                elif rule_ok and fin_ok:
                    flips["kept_ok"] += 1       # 双方都对（LLM 确认了规则答案）
                else:
                    flips["kept_wrong"] += 1    # 双方都错（候选缺金标或 LLM 答 none）
            info = out.get("llm")
            if info:
                if info.get("cached"):
                    cache_hits += 1
                elif info.get("ok"):
                    llm_calls += 1
                    latencies.append(int(info.get("latency_ms") or 0))
                fbk = info.get("fallback") or ""
                if fbk in fb:
                    fb[fbk] += 1
                if fin["source"] == "llm":
                    llm_applied += 1
        rows_out.append(rec)

    n = len(usable)
    rate = lambda k: round(k / n, 4) if n else None
    p50 = p95 = mean = None
    if latencies:
        srt = sorted(latencies)
        p50 = srt[len(srt) // 2]
        p95 = srt[min(len(srt) - 1, max(0, round(0.95 * len(srt)) - 1))]   # round() 返回 int
        mean = round(statistics.fmean(latencies), 1)
    report = {
        "mode": "live" if args.live else "dry",
        "stub": None if args.live else args.stub,
        "metric_note": ("dry=合成桩数字（机制验证，不是 LLM 效果）；live=真实 LLM。"
                        "cell_exact = 行列全对（0 基，不含表头）且与金标格一致。"),
        "goldsets": batches,
        "n_total": len(items), "n_label_selfcheck_bad": n_label_bad, "n": n,
        "rule": {"located": n_located, "exact": n_rule_exact, "cell_exact_acc": rate(n_rule_exact)},
        "rule_plus_llm": {"exact": n_final_exact, "cell_exact_acc": rate(n_final_exact)},
        "trigger": {"n": trig, "rate": rate(trig), "reasons": reasons},
        "trigger_detail": {"gold_in_candidates": gold_in_cands,
                           "oracle_ceiling_at_trigger": round(gold_in_cands / trig, 4) if trig else None,
                           "rule_ok_at_trigger": rule_ok_at_trig,
                           "flips": flips},
        "llm": {"real_calls": llm_calls, "cache_hits": cache_hits, "applied": llm_applied,
                "fallback": fb,
                "latency_ms": {"n": len(latencies), "p50": p50, "p95": p95, "mean": mean}},
        "reading": ("触发率 = 规则层自报不确定（col_tie / row_tie / row_fallback / no_match）的占比；"
                    "oracle_ceiling_at_trigger 只在 dry --stub oracle 下是「候选含金标即选对」的机制上限"
                    "（作弊桩，非 LLM 效果）；live 下请读 rule_plus_llm.cell_exact_acc 与 flips。"
                    "确定路径（96−触发数 条）零 LLM 调用——方针「不在无不确定性的路径上加调用」。"),
        "items": rows_out,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"n {n}（标签自检不过剔除 {n_label_bad}）· 规则 exact {n_rule_exact}（{rate(n_rule_exact)}）"
          f" · 规则+LLM exact {n_final_exact}（{rate(n_final_exact)}）"
          f" · 触发 {trig}（{rate(trig)}）· 候选含金标 {gold_in_cands}"
          f" · LLM 实调 {llm_calls}（缓存 {cache_hits}，生效 {llm_applied}）"
          + (f" · 触发时延 p50 {p50}ms / p95 {p95}ms" if latencies else ""))
    for r in rows_out:
        if not r["final_ok"]:
            print(f"  [x] {r['id']} {r['dimension']} → 金标 {r['gold']} | 规则 {r['rule'] and r['rule'][:2]}"
                  f" | 终 {r['final']['row'], r['final']['col']} ({r['final']['source']})"
                  f"{' | 候选缺金标' if not r['gold_in_candidates'] else ''}")
    print(f"已写出 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
