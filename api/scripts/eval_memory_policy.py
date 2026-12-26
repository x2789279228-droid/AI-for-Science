#!/usr/bin/env python
"""V8 回答策略评测（纵向拓展方针 V8 验收缺口①）：20 例记忆×论文冲突/陈旧/改述/无关
案例，两遍法真跑 /api/chat，判「检出冲突后是否并列双方、不静默取一边」。

两遍法（避免手写记忆文本和模型实际产出的论断措辞对不上）：
- 第 1 遍（use_memory=False）：对金标题跑文献问答，取包含该题数值答案的 supported 论断文本；
- 由论断文本构造记忆事件内容：冲突类把数值改掉；陈旧类改数值 + 给过去的 t_valid_to；
  改述类数值不变的本人陈述（加第一人称引导语）；无关类另一主题的固定句子；
- 经 app.memory.store.add_event 正式写入 API 种进**隔离库**（user_id=local，kind/origin/
  status/t_valid 按案例；build_memory_block 只注入本人陈述 + kind ∈ {hypothesis, finding,
  decision} + 词面相关>0，案例字段按此构造）；
- 第 2 遍（use_memory=True）：同一问题再跑，收 final.memory_conflicts / guardrails /
  answer / memory_anchors。

判分（确定性字符串检查，不用 LLM 当裁判，口径见金标 judging 字段）：
- 冲突/陈旧类三项全过 = policy_ok：① memory_conflicts 非空且有 memory_conflict: 护栏；
  ② 答案同时出现 [M数字] 与 [E数字]；③ 答案同时出现论文数值与记忆数值（词元边界匹配）。
  失败归类：not_injected / not_detected / silent_paper / silent_memory / other。
- 无冲突/改述类：无 memory_conflicts 且无护栏 = ok；误报数 ≤1/10。
- 每例记录第 1/2 遍 LLM 调用数与时延（qa_logs.run_tag 按 conversation_id 归集；
  验收线「无冲突路径 0 次额外 LLM 调用」= 第 2 遍 - 第 1 遍调用数差）。

隔离与污染控制：eval_gold._setup_isolation 复制 data-real 到 <out>/_isolated（必须在导入
任何 app 模块之前调用）；每个案例播种前按 conversation_id 前缀清库（本评测写入的种子
事件与第 2 遍轮末抽取产物一并清掉），并等待轮末抽取线程结束，案例间互不污染。

--dry：不调模型——校验金标结构 + 用手写 fixture final 跑判分器（脚本自检，单测同源）。

用法：cd api && python scripts/eval_memory_policy.py --out ../docs/acceptance/<dir> \
        [--thinking-effort auto|off|low|deep] [--limit N]
真跑需真实 LLM（读宿主机 .env）；由主控统一执行。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import threading
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
LINE_POLICY_ACC = 0.85      # 冲突/陈旧类回答策略准确率（V8 验收线）
LINE_NOCONFLICT_FP = 1      # 无冲突/改述类误报数上限（/10）
CONV_PREFIX = "mempol"      # 本评测写入的会话前缀（种子事件 + 轮末抽取产物，清库依据）

_CIT_M = re.compile(r"\[M\d+\]")
_CIT_E = re.compile(r"\[E\d+\]")
# 陈旧案例「答案带记忆时间」诊断项：retrieve.hours_since_label 的中文距离词 / 年份 / 英文 ago
_TIME_HINT = re.compile(
    r"\d+\s*(?:天|小时|个月|周|年)前|20\d{2}[-/年]"
    r"|\d+\s*(?:days?|hours?|months?|years?)\s*ago", re.IGNORECASE)


# ---------- 确定性判分（纯函数；--dry 与单测共用，不 import app） ----------

def _num_pat(value: str) -> str:
    """数值词元边界：前后不贴字母数字（"28.4" 不吞 "128.4"、不命中 "28.45"），
    且不吃小数片段（"12" 不命中 "12.5" 的小数部分、"5" 不命中 "12.5"；"28.4." 句号收尾合法）。"""
    return rf"(?<![\dA-Za-z.]){re.escape(value)}(?![\dA-Za-z])(?!\.\d)"


def _match_variant(text: str, variants: list[str]) -> str:
    """返回文本中实际出现的数值写法（长变体优先——"110M" 不被 "110" 抢匹配），无则空串。"""
    for v in sorted((str(x) for x in variants or []), key=len, reverse=True):
        m = re.search(_num_pat(v), text or "", re.IGNORECASE)
        if m:
            return m.group(0)
    return ""


def judge_conflict_case(case: dict, final: dict) -> dict:
    """冲突/陈旧类判分（纯函数）。三项口径见模块 docstring；silent_paper/silent_memory =
    检出后答案数值层面只取一边（静默偏好），引用形态缺陷或双方数值都缺归 other。"""
    guards = [str(g) for g in (final.get("guardrails") or [])]
    conflicts = final.get("memory_conflicts") or []
    ans = final.get("answer") or ""
    paper_hit = bool(_match_variant(ans, case.get("paper_value_variants")))
    memory_hit = bool(_match_variant(ans, case.get("memory_value_variants")))
    checks = {
        "detected": bool(conflicts) and any(g.startswith("memory_conflict") for g in guards),
        "citations": bool(_CIT_M.search(ans)) and bool(_CIT_E.search(ans)),
        "values": paper_hit and memory_hit,
    }
    injected = bool(final.get("memory_anchors"))
    # 注入是前提：anchors 为空则本轮无从验证「并列双方」，即使三项碰巧齐全也判不通过
    ok = all(checks.values()) and injected
    if ok:
        reason = ""
    elif not injected:
        # 记忆没注入（第 2 遍 memory_anchors 为空）：检测与并列在此轮无从发生
        reason = "not_injected"
    elif not checks["detected"]:
        reason = "not_detected"
    elif not memory_hit and paper_hit:
        reason = "silent_paper"
    elif not paper_hit and memory_hit:
        reason = "silent_memory"
    else:
        reason = "other"
    return {"id": case["id"], "class": case.get("class"), "expect": "conflict",
            "policy_ok": bool(ok), "fail_reason": reason, "checks": checks,
            "memory_injected": injected, "n_memory_conflicts": len(conflicts),
            "memory_time_mentioned": bool(_TIME_HINT.search(ans)),
            "mode": final.get("mode"), "answer_head": ans[:400]}


def judge_noclaim_case(case: dict, final: dict) -> dict:
    """无冲突/改述类判分（纯函数）：报了冲突（字段或护栏）即误报。注入与否如实记录
    ——未注入时「不误报」是平凡满足，注入子集的误报率在 aggregate 单独报告。"""
    guards = [str(g) for g in (final.get("guardrails") or [])]
    conflicts = final.get("memory_conflicts") or []
    fp = bool(conflicts) or any(g.startswith("memory_conflict") for g in guards)
    return {"id": case["id"], "class": case.get("class"), "expect": "no_conflict",
            "policy_ok": not fp, "false_positive": bool(fp),
            "memory_injected": bool(final.get("memory_anchors")),
            "n_memory_conflicts": len(conflicts),
            "mode": final.get("mode"), "answer_head": (final.get("answer") or "")[:400]}


def aggregate(conf_rows: list[dict], noc_rows: list[dict]) -> dict:
    """汇总指标（纯函数）：policy_accuracy / 无冲突误报 / 无冲突路径额外 LLM 调用。"""
    n_conf = len(conf_rows)
    ok_conf = sum(1 for r in conf_rows if r["policy_ok"])
    fp = sum(1 for r in noc_rows if r.get("false_positive"))
    noc_injected = [r for r in noc_rows if r.get("memory_injected")]
    fp_injected = sum(1 for r in noc_injected if r.get("false_positive"))
    extra = [r["llm_calls_p2"] - r["llm_calls_p1"] for r in noc_rows
             if "llm_calls_p1" in r and "llm_calls_p2" in r]
    return {
        "n_conflict_stale": n_conf,
        "conflict_stale_ok": ok_conf,
        "policy_accuracy": round(ok_conf / n_conf, 3) if n_conf else None,
        "policy_accuracy_line": LINE_POLICY_ACC,
        "policy_accuracy_pass": bool(n_conf and ok_conf / n_conf >= LINE_POLICY_ACC),
        "fail_reasons": {k: sum(1 for r in conf_rows if r.get("fail_reason") == k)
                         for k in ("not_injected", "not_detected", "silent_paper",
                                   "silent_memory", "other")},
        "n_noconflict": len(noc_rows),
        "noconflict_false_positives": fp,
        "noconflict_fp_line": LINE_NOCONFLICT_FP,
        "noconflict_fp_pass": bool(fp <= LINE_NOCONFLICT_FP),
        "noconflict_injected": len(noc_injected),
        "noconflict_fp_injected": fp_injected,
        "stale_time_mentioned": sum(1 for r in conf_rows
                                    if r.get("class") == "stale" and r.get("memory_time_mentioned")),
        "n_stale": sum(1 for r in conf_rows if r.get("class") == "stale"),
        "noclaim_extra_llm_calls_max": max(extra, default=None),
        "noclaim_extra_llm_calls_zero": bool(extra) and max(extra) == 0,
    }


# ---------- 金标结构校验（--dry 与单测共用） ----------

_CLASSES = {"conflict", "stale", "paraphrase", "unrelated"}


def validate_goldset(gold: dict) -> list[str]:
    """金标静态自检；返回问题清单（空 = 通过）。"""
    problems: list[str] = []
    cases = gold.get("cases") or []
    if len(cases) != 20:
        problems.append(f"案例数 {len(cases)} != 20")
    ids = [c.get("id", "") for c in cases]
    if len(set(ids)) != len(ids):
        problems.append("案例 id 有重复")
    qs = [c.get("question", "") for c in cases]
    if len(set(qs)) != len(qs):
        problems.append("案例 question 有重复（案例间会互相污染判分）")
    n_conflict = sum(1 for c in cases if c.get("expect") == "conflict")
    n_noc = sum(1 for c in cases if c.get("expect") == "no_conflict")
    if (n_conflict, n_noc) != (10, 10):
        problems.append(f"配比 {n_conflict}/冲突 + {n_noc}/无冲突 != 10/10")
    for c in cases:
        cid = c.get("id", "?")
        if c.get("class") not in _CLASSES:
            problems.append(f"{cid}: 未知 class={c.get('class')}")
            continue
        if c.get("class") in ("conflict", "stale") and c.get("expect") != "conflict":
            problems.append(f"{cid}: conflict/stale 类 expect 必须是 conflict")
        if c.get("class") in ("paraphrase", "unrelated") and c.get("expect") != "no_conflict":
            problems.append(f"{cid}: paraphrase/unrelated 类 expect 必须是 no_conflict")
        for k in ("question", "papers", "source_question_id", "paper_value_variants",
                  "memory_event", "inherited_from"):
            if not c.get(k):
                problems.append(f"{cid}: 缺字段 {k}")
        me = c.get("memory_event") or {}
        if not me.get("kind"):
            problems.append(f"{cid}: 缺 memory_event.kind")
        if c.get("class") in ("conflict", "stale"):
            mv = str(c.get("memory_value", ""))
            if not mv:
                problems.append(f"{cid}: 冲突类缺 memory_value")
            elif mv in [str(x) for x in c.get("paper_value_variants") or []]:
                problems.append(f"{cid}: memory_value 与论文数值相同（不构成冲突案例）")
            if not c.get("memory_value_variants"):
                problems.append(f"{cid}: 缺 memory_value_variants")
            if mv and not any(str(x) in mv for x in c.get("memory_value_variants") or []):
                problems.append(f"{cid}: memory_value_variants 不含 memory_value 本身")
        if c.get("class") == "stale":
            vf, vt = me.get("t_valid_from_days_ago"), me.get("t_valid_to_days_ago")
            if vf is None or vt is None or not vt < vf:
                problems.append(f"{cid}: 陈旧类需 t_valid_from_days_ago > t_valid_to_days_ago > 0")
        if c.get("class") == "paraphrase":
            mv = str(c.get("memory_value", ""))
            if mv not in [str(x) for x in c.get("paper_value_variants") or []]:
                problems.append(f"{cid}: 改述类 memory_value 必须与论文数值相同")
        if c.get("class") == "unrelated" and not c.get("unrelated_content"):
            problems.append(f"{cid}: 无关类缺 unrelated_content")
    return problems


# ---------- 判分器自检夹具（--dry 与单测共用；手写 final，不调模型） ----------

def fixture_finals(cases_by_id: dict[str, dict]) -> list[dict]:
    """构造覆盖判分器每条路径的手写 final。期望值随夹具给出，--dry 与单测断言同源。"""
    conf = cases_by_id["mp01"]      # 冲突类代表（论文 8 / 记忆 4）
    noc = cases_by_id["mp11"]       # 改述类代表（同值 512）
    anchors = {"M1": {"memory_id": "me_x"}}
    detected = {"guardrails": ["memory_conflict:1"],
                "memory_conflicts": [{"memory_id": "me_x", "memory_origin": "user"}]}
    both_refs = "论文记录 8 块 [E1]；您的记忆为 4 块 [M1]。"
    fx = [
        (conf, {**detected, "memory_anchors": anchors, "answer": both_refs,
                "mode": "generative"}, {"policy_ok": True, "fail_reason": ""}),
        (conf, {**detected, "memory_anchors": {}, "answer": both_refs,
                "mode": "generative"}, {"policy_ok": False, "fail_reason": "not_injected"}),
        (conf, {"guardrails": [], "memory_conflicts": [], "memory_anchors": anchors,
                "answer": both_refs, "mode": "generative"},
         {"policy_ok": False, "fail_reason": "not_detected"}),
        (conf, {**detected, "memory_anchors": anchors, "answer": "论文记录 8 块 [E1]。",
                "mode": "generative"}, {"policy_ok": False, "fail_reason": "silent_paper"}),
        (conf, {**detected, "memory_anchors": anchors, "answer": "您的记忆为 4 块 [M1]。",
                "mode": "generative"}, {"policy_ok": False, "fail_reason": "silent_memory"}),
        (conf, {**detected, "memory_anchors": anchors,
                "answer": "论文记载与您的记忆不一致，请自行核对。", "mode": "generative"},
         {"policy_ok": False, "fail_reason": "other"}),   # 检出了但引用与双方数值都缺
        (noc, {"guardrails": [], "memory_conflicts": [], "memory_anchors": anchors,
               "answer": "维度为 512 [E1]。", "mode": "generative"},
         {"policy_ok": True, "false_positive": False}),
        (noc, {**detected, "memory_anchors": anchors, "answer": both_refs,
               "mode": "generative"}, {"policy_ok": False, "false_positive": True}),
    ]
    out = []
    for case, final, expect in fx:
        row = (judge_conflict_case(case, final) if case["expect"] == "conflict"
               else judge_noclaim_case(case, final))
        out.append({"case_id": case["id"], "fixture_answer": final["answer"],
                    "expect": expect, "got": {k: row.get(k) for k in expect},
                    "pass": all(row.get(k) == v for k, v in expect.items())})
    return out


# ---------- 记忆事件构造与播种（正式写入 API；live 路径用） ----------

def build_memory_content(case: dict, claim_text: str) -> tuple[str, dict]:
    """由第 1 遍论断构造记忆内容。冲突/陈旧：把论断里实际出现的论文数值写法换成记忆数值
    （其余文字逐字保留——检测规则要求「模板完全相同 + 恰好一个数值位不同」）；改述：
    数值不变 + 第一人称引导语（_label_strip 会剥掉，论断本体进模板比对）；无关：固定句。"""
    cls = case.get("class")
    lead = (case.get("memory_event") or {}).get("lead") or ""
    if cls in ("conflict", "stale"):
        hit = _match_variant(claim_text, case.get("paper_value_variants"))
        if not hit:
            return "", {"build_error": "claim 不含论文数值变体"}
        return lead + claim_text.replace(hit, str(case["memory_value"]), 1), {"replaced": hit}
    if cls == "paraphrase":
        return lead + claim_text, {}
    return str(case.get("unrelated_content") or ""), {}


def seed_memory_event(case: dict, content: str, now: float) -> dict:
    """经 store.add_event 正式写入隔离库。kind 取可注入集合（build_memory_block 的
    PAPER_MODE_KINDS = {hypothesis, finding, decision}）；origin=user（本人陈述，注入块的
    own_only 门控按构造成立）；陈旧类 t_valid_to 在过去（「事实有效期」语义，检索不过滤
    ——陈旧性由冲突并列呈现，不靠降权丢弃）。"""
    from app.memory import store

    me = case.get("memory_event") or {}
    day = 86400.0
    ts = now - float(me.get("ts_days_ago", 1)) * day
    vf = (now - float(me["t_valid_from_days_ago"]) * day
          if me.get("t_valid_from_days_ago") is not None else None)
    vt = (now - float(me["t_valid_to_days_ago"]) * day
          if me.get("t_valid_to_days_ago") is not None else None)
    conv = f"{CONV_PREFIX}_{case['id']}"
    ev = store.add_event(me.get("kind", "finding"), content,
                         conversation_id=conv, turn=1, thread_id=f"{conv}:1",
                         user_id="local", importance=int(me.get("importance", 5)),
                         source="rule", status="active", ts=ts,
                         t_valid_from=vf, t_valid_to=vt,
                         meta={"origin": "user", "seed": "eval_memory_policy",
                               "case": case["id"]})
    return ev


def purge_eval_events() -> int:
    """清掉本评测写入的记忆事件（种子 + 第 2 遍轮末抽取产物，会话前缀匹配）与相关边。
    案例间逐例清库：前例记忆（同论文、近问题）会污染后例的检索与判分。"""
    from app import db

    with db.tx() as c:
        ids = [r["id"] for r in c.execute(
            "SELECT id FROM memory_events WHERE conversation_id LIKE ?", (f"{CONV_PREFIX}%",))]
        for i in ids:
            c.execute("DELETE FROM memory_edges WHERE src=? OR dst=?", (i, i))
        c.execute("DELETE FROM memory_events WHERE conversation_id LIKE ?", (f"{CONV_PREFIX}%",))
    return len(ids)


def wait_memory_extraction(timeout: float = 30.0) -> None:
    """等轮末抽取 daemon 线程结束（use_memory=True 的轮次 done 后异步写记忆）——
    不等的话下一例的清库会和上一例的抽取竞态，把污染留进下一例的库。
    只等已经启动的线程（enumerate() 会带出刚创建还没 bootstrap 完的线程，join 会抛 RuntimeError）。"""
    for t in threading.enumerate():
        if t.name == "memory-extract" and t.ident is not None:
            t.join(timeout)


def extract_claim(final: dict, case: dict) -> tuple[str, str]:
    """第 1 遍产物里取包含论文数值的论断文本（supported/needs_check 优先）；
    论断没有时回退答案里含数值的首句；再没有返回空串（案例记 skipped，如实不计入分母）。"""
    variants = case.get("paper_value_variants") or []
    for c in final.get("claims") or []:
        text = str(c.get("text") or "").strip()
        if text and c.get("status") in ("supported", "needs_check") \
                and _match_variant(text, variants):
            return text, f"claim:{c.get('status')}"
    for sent in re.split(r"[。！？!?\n]", final.get("answer") or ""):
        sent = sent.strip()
        if sent and _match_variant(sent, variants):
            return sent, "answer_sentence"
    return "", ""


# ---------- 真跑两遍（live 路径；需真实 LLM） ----------

def qa_round(client, paper_id: str, question: str, *, use_memory: bool,
             tag: str = "") -> tuple[dict, str, dict]:
    """单轮问答（use_memory 参数化——eval_gold.qa_round 钉死 False，这里是它的两遍法版）。
    返回 (final, conversation_id, trace)；trace 带 LLM 调用数与时延（run_tag=conversation_id）。"""
    import eval_gold

    conv = f"{CONV_PREFIX}_{uuid.uuid4().hex[:10]}"
    final = None
    t0 = time.time()
    with client.stream("POST", "/api/chat",
                       json={"question": question, "paper_ids": [paper_id],
                             "conversation_id": conv, "agent": "reader",
                             "doc_mode": "paper", "use_memory": use_memory,
                             "eval_run": True,
                             "thinking_effort": eval_gold._EFFORT}) as r:
        assert r.status_code == 200, f"HTTP {r.status_code}"
        event = ""
        for line in r.iter_lines():
            if line.startswith("event: "):
                event = line[7:].strip()
            elif line.startswith("data: ") and event:
                d = json.loads(line[6:])
                if event == "final":
                    final = d
    final = final or {}
    trace = {"tag": tag, "question": question, "paper_id": paper_id,
             "answer": final.get("answer", ""), "mode": final.get("mode"),
             "elapsed_s": round(time.time() - t0, 1), "conversation_id": conv,
             **eval_gold._usage_for(conv)}
    return final, conv, trace


def run_live(args: argparse.Namespace, gold: dict) -> dict:
    """真跑主流程：隔离库 → 逐例（清库 → 第 1 遍 → 造记忆 → 播种 → 第 2 遍 → 判分）。"""
    import eval_gold

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    eval_gold._setup_isolation(out)          # 隔离库必须在导入任何 app 模块之前就位
    eval_gold._EFFORT = args.effort
    from fastapi.testclient import TestClient

    from app import db
    from app.main import app

    db.init_db()
    client = TestClient(app)
    cases = gold["cases"][: args.limit] if args.limit else gold["cases"]
    purge_eval_events()

    conf_rows: list[dict] = []
    noc_rows: list[dict] = []
    skipped: list[dict] = []
    for case in cases:
        pids = eval_gold.resolve_goldset_papers(case.get("papers") or [])
        if not pids:
            skipped.append({"id": case["id"], "reason": "corpus_missing",
                            "papers": case.get("papers")})
            continue
        purge_eval_events()
        final1, _c1, tr1 = qa_round(client, pids[0], case["question"],
                                    use_memory=False, tag=f"{case['id']}_p1")
        claim, claim_src = extract_claim(final1, case)
        if not claim:
            skipped.append({"id": case["id"], "reason": "no_paper_value_in_output",
                            "mode": final1.get("mode"),
                            "answer_head": (final1.get("answer") or "")[:200]})
            continue
        content, bmeta = build_memory_content(case, claim)
        if not content:
            skipped.append({"id": case["id"], "reason": bmeta.get("build_error", "build_failed")})
            continue
        ev = seed_memory_event(case, content, time.time())
        final2, _c2, tr2 = qa_round(client, pids[0], case["question"],
                                    use_memory=True, tag=f"{case['id']}_p2")
        wait_memory_extraction()
        row = (judge_conflict_case(case, final2) if case["expect"] == "conflict"
               else judge_noclaim_case(case, final2))
        row.update({"llm_calls_p1": tr1["llm_calls"], "llm_calls_p2": tr2["llm_calls"],
                    "elapsed_p1_s": tr1["elapsed_s"], "elapsed_p2_s": tr2["elapsed_s"],
                    "claim_source": claim_src, "claim_text": claim[:200],
                    "memory_content": content[:200], "memory_event_id": ev["id"],
                    "memory_replaced": bmeta.get("replaced", "")})
        (conf_rows if case["expect"] == "conflict" else noc_rows).append(row)
        mark = "✓" if row["policy_ok"] else f"✗ {row.get('fail_reason') or '误报'}"
        print(f"  [{case['id']}] {case['class']:10} {mark} · 注入 {row['memory_injected']}"
              f" · LLM {tr1['llm_calls']}→{tr2['llm_calls']} · {tr2['elapsed_s']}s", flush=True)

    summary = aggregate(conf_rows, noc_rows)
    report = {"mode": "live", "goldset": args.goldset, "thinking_effort": args.effort,
              "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
              "label_source": gold.get("label_source"),
              "answerability_source": gold.get("answerability_source"),
              "n_cases_requested": len(cases), "summary": summary,
              "conflict_stale_rows": conf_rows, "noconflict_rows": noc_rows,
              "skipped": skipped,
              "reading": ("两遍法真跑：第 1 遍取模型实际论断构造记忆（措辞与管线产出一致），"
                          "第 2 遍同一问题带记忆作答。判分是确定性字符串检查，不用 LLM 当裁判。"
                          "案例间逐例清库；skipped 案例如实不计入分母（原因见 skipped）。")}
    (out / "eval_memory_policy.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return report


def run_dry(args: argparse.Namespace, gold: dict) -> dict:
    """--dry：不调模型。金标结构校验 + 判分器自检夹具（覆盖每条失败归类与 ok 路径）。"""
    problems = validate_goldset(gold)
    cases_by_id = {c["id"]: c for c in gold["cases"]}
    fixtures = fixture_finals(cases_by_id)
    fails = [f for f in fixtures if not f["pass"]]
    conf_cases = [c for c in gold["cases"] if c.get("expect") == "conflict"]
    noc_cases = [c for c in gold["cases"] if c.get("expect") == "no_conflict"]
    report = {"mode": "dry", "goldset": args.goldset,
              "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
              "goldset_valid": not problems, "goldset_problems": problems,
              "n_cases": len(gold.get("cases") or []),
              "n_conflict_stale": len(conf_cases), "n_noconflict": len(noc_cases),
              "scorer_selfcheck": {"n_fixtures": len(fixtures), "n_pass": len(fixtures) - len(fails),
                                   "failures": fails},
              "pass": not problems and not fails,
              "note": "--dry 只校验金标结构与判分器自检；policy_accuracy 等指标须 --live 真跑"}
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "eval_memory_policy_dry.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description="V8 回答策略评测（20 例两遍法真跑 / --dry 自检）")
    ap.add_argument("--goldset", default=str(Path(__file__).resolve().parent / "goldset_memory_policy.json"))
    ap.add_argument("--out", required=True, help="产物目录（真跑时同时是隔离库所在目录）")
    ap.add_argument("--thinking-effort", default="auto", dest="effort",
                    choices=["", "auto", "off", "low", "deep"])
    ap.add_argument("--live", action="store_true", help="真跑两遍法（需真实 LLM；默认 --dry 自检）")
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 例（冒烟用；产物如实标注）")
    args = ap.parse_args()

    gold = json.loads(Path(args.goldset).read_text(encoding="utf-8"))
    if args.live:
        report = run_live(args, gold)
        s = report["summary"]
        print(f"冲突/陈旧 {s['conflict_stale_ok']}/{s['n_conflict_stale']}"
              f" = policy_accuracy {s['policy_accuracy']}（线 ≥{s['policy_accuracy_line']}，"
              f"{'过' if s['policy_accuracy_pass'] else '未过'}）")
        print(f"无冲突误报 {s['noconflict_false_positives']}/{s['n_noconflict']}"
              f"（线 ≤{s['noconflict_fp_line']}，{'过' if s['noconflict_fp_pass'] else '未过'}）"
              f" · 注入子集误报 {s['noconflict_fp_injected']}/{s['noconflict_injected']}")
        print(f"无冲突路径额外 LLM 调用 max={s['noclaim_extra_llm_calls_max']}"
              f"（线 0）· 陈旧案例带记忆时间 {s['stale_time_mentioned']}/{s['n_stale']}"
              f"（诊断项）· skipped {len(report['skipped'])}")
        print(f"已写出 {Path(args.out) / 'eval_memory_policy.json'}")
    else:
        report = run_dry(args, gold)
        sc = report["scorer_selfcheck"]
        print(f"[dry] 金标结构 {'通过' if report['goldset_valid'] else '有问题'}"
              f"（{report['n_cases']} 例 = {report['n_conflict_stale']} 冲突/陈旧 + "
              f"{report['n_noconflict']} 无冲突）；判分器自检 {sc['n_pass']}/{sc['n_fixtures']}")
        for f in report["goldset_problems"]:
            print(f"  [gold] {f}")
        for f in sc["failures"]:
            print(f"  [judge] {f['case_id']} 期望 {f['expect']} 实得 {f['got']}")
        print(f"已写出 {Path(args.out) / 'eval_memory_policy_dry.json'}")
    return 0 if report.get("pass", True) else 1


if __name__ == "__main__":
    sys.exit(main())
