#!/usr/bin/env python
"""性能优化方针 P1 / P2 / P4 时延 A/B 留证 + V3 开销实测（默认配置 LLM_THINKING_DISABLED=0）。

方针收尾要求「真实端点时延 A-B 留证」且必须在**默认配置**下单独跑（本机 .env 的全局
思考开关会掩盖 P1/P2 的收益）。本脚本在同一隔离库（data-real 副本，与 eval_gold 同法）
上，同一组探针题**逐题配对**、每对只翻一个变量，顺序执行（不并发，时延才可信）：

- P1 结构化调用关思考：同一个 JSON 请求（Router 提示词 + 问题）thinking=enabled 对
  disabled，交替各重复 N 次 → 单次时延 p50 与每次节省；
- P2 四态思考：同一题 thinking_effort=deep（旧默认）/ low / off / auto → 首 token（首个
  delta 事件）与整轮时延、LLM 调用数、token 数；英文单跳、中文单跳各若干题；
- P4 中文快路径 ZH_FASTPATH_ENABLED 0/1（固定 thinking_effort=off，只量 Router+Planner
  两次 LLM 的节省）；范围外短路 OOS_SHORTCIRCUIT_ENABLED 0/1 → 整轮时延 + LLM 调用数；
- V3 开销：sufficiency / 冲突检测是纯规则——(a) 在真实 claims 上计时（每答毫秒）；
  (b) ANSWER_CONFLICT_DETECT 0/1 配对，LLM 调用数必须相等（验收线：每答 +≤1、p50 +≤10%）。

质量面不在这里判（P4 快路径的答案质量配对见 eval_zh_fastpath_ab.py）。

用法：cd api && python scripts/eval_latency_ab.py --out ../docs/acceptance/<dir> \
        [--n-en 5 --n-zh 5 --n-zh-fast 8 --p1-repeats 5]
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
import uuid
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parents[2]
os.environ.setdefault("MINERU_ENABLED", "off")
os.environ.setdefault("ANSWER_CACHE_ENABLED", "0")   # 配对两臂必须各自真跑，缓存会短路第二臂
os.environ["LLM_THINKING_DISABLED"] = "0"            # 默认配置（env 钉死，防 .env 漂移掩盖 P1/P2）

OOS_INPUTS = ("写一首诗", "1+1=?", "你好", "讲个笑话", "今天星期几")
P1_SYSTEM = ("你是意图路由器。把用户问题分类为以下之一：qa_single(单篇细节问答)、qa_compare(多论文对比)、"
             "summarize(总结/综述)、graph_query(引用关系/研究脉络)、writing(写作请求)、"
             "viz(把论文中的数据画成图表)、chitchat(寒暄/无关)。"
             '输出 JSON：{"type":"...","aspects":["面向检索的子问题1","子问题2"]}。'
             "aspects 为 2~4 个可独立检索的子问题（chitchat 时为空数组），使用与问题相同的语言。")
P2_ARMS = ("deep", "low", "off", "auto")


def _pct(vals: list[float], q: float) -> float | None:
    xs = sorted(v for v in vals if v is not None)
    if not xs:
        return None
    k = max(0, min(len(xs) - 1, round(q * (len(xs) - 1))))
    return round(xs[k], 2)


def _med(vals: list[float]) -> float | None:
    xs = [v for v in vals if v is not None]
    return round(statistics.median(xs), 2) if xs else None


def _stream(client, question: str, paper_id: str, *, effort: str, agent: str = "reader") -> dict:
    """一轮 /api/chat：首 token（首个 delta）、整轮、模型调用数（剔除 qa 审计行与 health_ping）。"""
    from app import db

    conv = f"lat_{uuid.uuid4().hex[:8]}"
    t0 = time.perf_counter()
    t_first: float | None = None
    final: dict = {}
    events: Counter = Counter()
    with client.stream("POST", "/api/chat",
                       json={"question": question, "paper_ids": [paper_id],
                             "conversation_id": conv, "agent": agent, "doc_mode": "paper",
                             "use_memory": False, "eval_run": True,
                             "thinking_effort": effort}) as r:
        assert r.status_code == 200, f"HTTP {r.status_code}"
        event = ""
        for line in r.iter_lines():
            if line.startswith("event: "):
                event = line[7:].strip()
            elif line.startswith("data: ") and event:
                events[event] += 1
                if event == "delta" and t_first is None:
                    t_first = time.perf_counter() - t0
                elif event == "final":
                    final = json.loads(line[6:])
    total = time.perf_counter() - t0
    rows = db.query("SELECT module, model, prompt_tokens, completion_tokens FROM qa_logs "
                    "WHERE run_tag=?", (conv,))
    model_rows = [r for r in rows if (r["module"] or "") not in ("health_ping", "qa") or r["model"]]
    return {"ttft_s": round(t_first, 2) if t_first is not None else None,
            "total_s": round(total, 2), "mode": final.get("mode"),
            "llm_calls": len(model_rows),
            "prompt_tokens": sum(int(r["prompt_tokens"] or 0) for r in model_rows),
            "completion_tokens": sum(int(r["completion_tokens"] or 0) for r in model_rows),
            "answer_len": len(final.get("answer") or ""), "events": dict(events), "final": final}


def _paired(rows: list[dict], arms: tuple[str, ...], key: str = "arm") -> dict:
    """按臂汇总 p50/p95/max（ttft / total / llm_calls），并给出同题配对差值的中位数。"""
    out: dict = {}
    for a in arms:
        sub = [r for r in rows if r[key] == a]
        out[a] = {"n": len(sub), "ttft_p50_s": _med([r["ttft_s"] for r in sub]),
                  "ttft_p95_s": _pct([r["ttft_s"] for r in sub], 0.95),
                  "total_p50_s": _med([r["total_s"] for r in sub]),
                  "total_p95_s": _pct([r["total_s"] for r in sub], 0.95),
                  "llm_calls_p50": _med([float(r["llm_calls"]) for r in sub]),
                  "tokens_p50": _med([float(r["prompt_tokens"] + r["completion_tokens"]) for r in sub])}
    if len(arms) == 2:
        by_q: dict[str, dict] = {}
        for r in rows:
            by_q.setdefault(r["qid"], {})[r[key]] = r
        diffs_t = [d[arms[0]]["total_s"] - d[arms[1]]["total_s"] for d in by_q.values()
                   if arms[0] in d and arms[1] in d]
        diffs_f = [d[arms[0]]["ttft_s"] - d[arms[1]]["ttft_s"] for d in by_q.values()
                   if arms[0] in d and arms[1] in d and d[arms[0]]["ttft_s"] is not None
                   and d[arms[1]]["ttft_s"] is not None]
        out["paired_diff"] = {"first_minus_second_total_p50_s": _med(diffs_t),
                              "first_minus_second_ttft_p50_s": _med(diffs_f),
                              "n_pairs": len(diffs_t)}
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="P1/P2/P4 时延 A/B 留证 + V3 开销实测")
    ap.add_argument("--out", required=True)
    ap.add_argument("--n-en", type=int, default=5, help="英文单跳探针题数")
    ap.add_argument("--n-zh", type=int, default=5, help="中文单跳探针题数（P2）")
    ap.add_argument("--n-zh-fast", type=int, default=8, help="中文快路径探针题数（P4）")
    ap.add_argument("--n-v3", type=int, default=4, help="V3 配对题数")
    ap.add_argument("--p1-repeats", type=int, default=5, help="P1 每臂重复次数")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    import eval_gold as EG

    EG._setup_isolation(out)                    # 隔离库必须在导入 app 之前就位
    from fastapi.testclient import TestClient

    from app import db
    from app.config import settings
    from app.llm import client as llm
    from app.main import app

    db.init_db()
    client = TestClient(app)
    gold = json.loads((Path(__file__).resolve().parent / "goldset_core.json").read_text(encoding="utf-8"))
    single = [q for q in gold["questions"] if q.get("category") == "single_hop" and len(q["papers"]) == 1
              and q["expect"].get("kind") == "answer"]

    def _ascii(q: str) -> float:
        return sum(1 for c in q if ord(c) < 128) / max(1, len(q))

    en = [q for q in single if _ascii(q["question"]) > 0.8][:args.n_en]
    zh = [q for q in single if _ascii(q["question"]) <= 0.6][:args.n_zh]
    report: dict = {"time": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "config": {"LLM_THINKING_DISABLED": os.environ["LLM_THINKING_DISABLED"],
                               "llm_thinking_disabled(settings)": bool(settings.llm_thinking_disabled),
                               "thinking_field_supported": bool(llm._thinking_field_supported()),
                               "llm_model": settings.llm_model, "answer_cache": os.environ["ANSWER_CACHE_ENABLED"],
                               "concurrency": "顺序执行，逐题配对，臂序按题号轮转"},
                    "probes": {"en": [{"id": q["id"], "question": q["question"]} for q in en],
                               "zh": [{"id": q["id"], "question": q["question"]} for q in zh]}}

    # ---------- P1：结构化调用 thinking=enabled vs disabled ----------
    msgs = [{"role": "system", "content": P1_SYSTEM},
            {"role": "user", "content": f"库内论文数：{len(en[0]['papers'])}\n问题：{en[0]['question']}"}]
    p1: list[dict] = []
    for i in range(args.p1_repeats):
        order = (("enabled", "disabled") if i % 2 == 0 else ("disabled", "enabled"))
        for arm in order:
            t0 = time.perf_counter()
            try:
                res = llm.chat(msgs, json_mode=True, temperature=0.0, module="router",
                               thinking=arm, audit_prompt="latency-ab-p1")
                ok = bool((res or {}).get("text"))
            except Exception as e:  # noqa: BLE001 —— 失败也如实记一行
                res, ok = {"text": ""}, False
                p1.append({"arm": arm, "i": i, "dt_s": None, "ok": False, "error": f"{type(e).__name__}"})
                continue
            p1.append({"arm": arm, "i": i, "dt_s": round(time.perf_counter() - t0, 2), "ok": ok})
            print(f"  P1 {arm:8} #{i} {p1[-1]['dt_s']}s ok={ok}", flush=True)
    p1_summary = {a: {"n": sum(1 for r in p1 if r["arm"] == a),
                      "p50_s": _med([r["dt_s"] for r in p1 if r["arm"] == a]),
                      "p95_s": _pct([r["dt_s"] for r in p1 if r["arm"] == a], 0.95),
                      "n_fail": sum(1 for r in p1 if r["arm"] == a and not r["ok"])}
                  for a in ("enabled", "disabled")}
    e, d = p1_summary["enabled"]["p50_s"], p1_summary["disabled"]["p50_s"]
    p1_summary["saving_per_call_p50_s"] = (round(e - d, 2) if e is not None and d is not None else None)
    report["P1_structured_thinking"] = {"rows": p1, "summary": p1_summary,
                                        "reading": "同一 JSON 请求单次时延；每轮 3–5 次结构化调用的节省 ≈ 单次节省 × 次数"}

    # ---------- P2：四态思考 ----------
    p2: list[dict] = []
    for lang, qs in (("en", en), ("zh", zh)):
        for qi, q in enumerate(qs):
            arms = P2_ARMS[qi % len(P2_ARMS):] + P2_ARMS[:qi % len(P2_ARMS)]   # 臂序轮转，防漂移偏置
            for arm in arms:
                r = _stream(client, q["question"], q["papers"][0], effort=arm)
                r.update({"qid": q["id"], "lang": lang, "arm": arm})
                p2.append(r)
                print(f"  P2 {lang} {q['id'][:22]:22} {arm:5} ttft={r['ttft_s']}s total={r['total_s']}s "
                      f"calls={r['llm_calls']} tokens={r['prompt_tokens'] + r['completion_tokens']}", flush=True)
    report["P2_thinking_effort"] = {
        "rows": [{k: v for k, v in r.items() if k != "final"} for r in p2],
        "by_lang": {lang: _paired([r for r in p2 if r["lang"] == lang], P2_ARMS) for lang in ("en", "zh")},
    }

    # ---------- P4：中文快路径 0/1（固定 off 档，只量 Router+Planner 的节省） ----------
    from app.agents.nodes.router import _is_fast_question_zh

    zh_fast = [q for q in single if _ascii(q["question"]) <= 0.6 and len(q["question"]) < 30
               and _is_fast_question_zh(q["question"])][:args.n_zh_fast]
    p4: list[dict] = []
    for qi, q in enumerate(zh_fast):
        arms = (("off", "on") if qi % 2 == 0 else ("on", "off"))
        for arm in arms:
            settings.zh_fastpath_enabled = arm == "on"
            r = _stream(client, q["question"], q["papers"][0], effort="off")
            r.update({"qid": q["id"], "question": q["question"], "arm": arm})
            p4.append(r)
            print(f"  P4 fastpath {arm:3} {q['question'][:16]:16} ttft={r['ttft_s']}s total={r['total_s']}s "
                  f"calls={r['llm_calls']}", flush=True)
    settings.zh_fastpath_enabled = True
    report["P4_zh_fastpath"] = {"probes": [q["id"] for q in zh_fast],
                                "rows": [{k: v for k, v in r.items() if k != "final"} for r in p4],
                                "summary": _paired(p4, ("off", "on"))}

    # ---------- P4：范围外短路 0/1 ----------
    oos: list[dict] = []
    for qi, text in enumerate(OOS_INPUTS):
        arms = (("off", "on") if qi % 2 == 0 else ("on", "off"))
        for arm in arms:
            settings.oos_shortcircuit_enabled = arm == "on"
            r = _stream(client, text, "", effort="off")
            r.update({"qid": f"oos{qi + 1}", "question": text, "arm": arm})
            oos.append(r)
            print(f"  P4 oos {arm:3} {text:8} mode={r['mode']} total={r['total_s']}s calls={r['llm_calls']}", flush=True)
    settings.oos_shortcircuit_enabled = True
    on_rows = [r for r in oos if r["arm"] == "on"]
    report["P4_oos_shortcircuit"] = {
        "rows": [{k: v for k, v in r.items() if k != "final"} for r in oos],
        "summary": _paired(oos, ("off", "on")),
        "line": "开：全部 refusal、0 次 LLM、≤2s",
        "pass": bool(on_rows) and all(r["mode"] == "refusal" and r["llm_calls"] == 0
                                      and r["total_s"] <= 2.0 for r in on_rows)}

    # ---------- V3 开销：纯规则计时 + 开关配对的调用数 ----------
    from app.rag.sufficiency import assess_sufficiency, detect_conflicts

    v3_time: list[dict] = []
    for r in p2:
        if r["arm"] != "off":
            continue
        final = r["final"]
        claims = final.get("claims") or []
        qtext = next((x["question"] for x in en + zh if x["id"] == r["qid"]), "")
        reps = 50
        t0 = time.perf_counter()
        for _ in range(reps):
            assess_sufficiency(qtext, [qtext], [], claims, answer=final.get("answer") or "")
            detect_conflicts(claims)
        v3_time.append({"qid": r["qid"], "n_claims": len(claims),
                        "ms_per_answer": round((time.perf_counter() - t0) / reps * 1000, 2)})
    v3: list[dict] = []
    for qi, q in enumerate(zh[:args.n_v3]):
        arms = (("off", "on") if qi % 2 == 0 else ("on", "off"))
        for arm in arms:
            settings.answer_conflict_detect = arm == "on"
            r = _stream(client, q["question"], q["papers"][0], effort="off")
            r.update({"qid": q["id"], "arm": arm})
            v3.append(r)
            print(f"  V3 conflict_detect {arm:3} {q['id'][:22]:22} total={r['total_s']}s calls={r['llm_calls']}", flush=True)
    settings.answer_conflict_detect = True
    by_q: dict[str, dict] = {}
    for r in v3:
        by_q.setdefault(r["qid"], {})[r["arm"]] = r
    equal_calls = all(d["on"]["llm_calls"] == d["off"]["llm_calls"] for d in by_q.values() if len(d) == 2)
    report["V3_overhead"] = {
        "rule_time_per_answer": {"rows": v3_time, "p50_ms": _med([r["ms_per_answer"] for r in v3_time]),
                                 "p95_ms": _pct([r["ms_per_answer"] for r in v3_time], 0.95)},
        "conflict_detect_paired": {"rows": [{k: v for k, v in r.items() if k != "final"} for r in v3],
                                   "summary": _paired(v3, ("off", "on")),
                                   "llm_calls_equal": equal_calls, "n_pairs": sum(1 for d in by_q.values() if len(d) == 2)},
        "line": "每答 LLM 调用 +≤1（仅冲突路径）；p50 延迟 +≤10%",
        "reading": ("sufficiency 与回答内冲突检测是纯规则（LLM 语义档未启用），不产生模型调用；"
                    "llm_calls_equal 为开关两臂逐题调用数是否相等")}
    dest = out / "latency_ab.json"
    dest.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")

    print("\n==== 汇总 ====")
    s = report["P1_structured_thinking"]["summary"]
    print(f"P1 结构化调用单次时延 p50：enabled {s['enabled']['p50_s']}s → disabled {s['disabled']['p50_s']}s"
          f"（每次省 {s['saving_per_call_p50_s']}s）")
    for lang in ("en", "zh"):
        for arm in P2_ARMS:
            a = report["P2_thinking_effort"]["by_lang"][lang][arm]
            print(f"P2 {lang} {arm:5} n={a['n']} 首字 p50 {a['ttft_p50_s']}s（p95 {a['ttft_p95_s']}）"
                  f" · 整轮 p50 {a['total_p50_s']}s · 调用 {a['llm_calls_p50']} · token {a['tokens_p50']}")
    f = report["P4_zh_fastpath"]["summary"]
    print(f"P4 中文快路径 首 token p50：关 {f['off']['ttft_p50_s']}s → 开 {f['on']['ttft_p50_s']}s"
          f"（配对差 {f['paired_diff']['first_minus_second_ttft_p50_s']}s）"
          f" · 整轮 p50 {f['off']['total_p50_s']}s → {f['on']['total_p50_s']}s")
    o = report["P4_oos_shortcircuit"]["summary"]
    print(f"P4 范围外短路 整轮 p50：关 {o['off']['total_p50_s']}s → 开 {o['on']['total_p50_s']}s"
          f"（开臂调用 {o['on']['llm_calls_p50']}）· 验收 {report['P4_oos_shortcircuit']['pass']}")
    v = report["V3_overhead"]
    print(f"V3 规则耗时 每答 p50 {v['rule_time_per_answer']['p50_ms']}ms · 冲突检测开关配对调用数相等 "
          f"{v['conflict_detect_paired']['llm_calls_equal']}（{v['conflict_detect_paired']['n_pairs']} 对）")
    print(f"已写出 {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
