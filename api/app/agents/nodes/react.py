"""ReAct 编排核心（Function Calling 版 planner 的共享件）。

模型经 OpenAI `tools` 协议自主选工具、定参数（plan_round）；工具结果以 role=tool 消息
回喂，模型据此决定「继续调用」还是「证据已足」（reflect_round）——Reason↔Act 循环。
消息协议与 Provider 细节（tool_calls 解析、能力探测、参数校验、观察摘要）收敛在此：
planner.py 调 plan_round，executor.py 调 reflect_round。图拓扑不变——循环在 executor
包装节点内完成（主图/子图拓扑是 golden 契约）。

开关（进程环境变量，沿用 SCHOLAR_DISABLE_TIME_WINDOW 的 A/B 惯例，不进 Settings——
Settings 字段被 config 契约钉住；.env 不导出到进程环境，这些开关要在启动命令里给）：
- SCHOLAR_TOOL_CALLING=auto|on|off      auto（默认）：端点对带 tools 的请求明确回 4xx 即判
                                        定不支持，进程内缓存 10 分钟并回退 legacy JSON 改写
- SCHOLAR_REACT_REFINE=auto|always|off  auto（默认）：仅在弱情形时复盘（证据充足不额外调 LLM）
- SCHOLAR_REACT_EXTERNAL=1|0            是否向模型开放外部 API 工具（arxiv_search / github_repro）；
                                        默认 1 开放，置 0 关闭
- SCHOLAR_REACT_BUDGET_S=20            复盘循环的时间预算（秒）；外部工具慢时防止首 token 被拖垮
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from typing import Any

from ...config import settings
from ...llm import client as llm
from ..events import _emit_event
from ..tools import (
    EXTERNAL_TOOLS,
    ToolDenied,
    assert_allowed,
    openai_tools,
    validate_tool_args,
)

MAX_REACT_ROUNDS = 3                        # 1 次规划 + ≤2 次复盘（与 recover 的重检索预算同量级）
THOUGHT_CAP = 120                           # trace 里模型规划理由的截断长度
_OBS_CAP = 1200                             # 单条 tool 观察消息的字符上限（复盘提示词体积）
_TIME_BUDGET_S = 20.0                       # 复盘循环默认时间预算（秒）
# 问答路径里外部工具的单次超时（秒）：工具默认超时是 30s（离线任务口径），交互式问答等不起；
# 也不自动重试——重试与否交给模型在复盘轮判断
EXTERNAL_TIMEOUT_S: dict[str, float] = {"arxiv_search": 10.0, "github_repro": 8.0}
_UNSUPPORTED_STATUS = (400, 404, 422)       # 端点不认 tools 参数时的典型状态码
_CAP_TTL_S = 600.0


# ---- 开关与能力缓存 ----

def _flag(name: str, default: str) -> str:
    return (os.environ.get(name) or default).strip().lower()


def tool_calling_mode() -> str:
    mode = _flag("SCHOLAR_TOOL_CALLING", "auto")
    return mode if mode in ("auto", "on", "off") else "auto"


def refine_mode() -> str:
    mode = _flag("SCHOLAR_REACT_REFINE", "auto")
    return mode if mode in ("auto", "always", "off") else "auto"


def external_enabled() -> bool:
    return _flag("SCHOLAR_REACT_EXTERNAL", "1") in ("1", "true", "on")


_cap: dict[str, float] = {"until": 0.0}


def unsupported_cached() -> bool:
    return _cap["until"] > time.monotonic()


def mark_unsupported() -> None:
    _cap["until"] = time.monotonic() + _CAP_TTL_S


def reset_capability() -> None:
    _cap["until"] = 0.0


def tool_calling_enabled() -> bool:
    """on：无条件走 Function Calling；off：走 legacy JSON 改写；auto：未被判定不支持即走。"""
    mode = tool_calling_mode()
    if mode == "on":
        return True
    if mode == "off":
        return False
    return not unsupported_cached()


def offered_tools(agent: str) -> list[dict]:
    """当前 Agent 在本开关组合下拿得到的 tools 协议数组（白名单 ∩ 双模式 ∩ 可自主调用集合）。"""
    return openai_tools(agent, external=external_enabled())


# ---- tool_calls 解析 ----

def parse_tool_calls(raw: Any) -> list[dict]:
    """Provider 返回的 tool_calls → [{id, name, arguments(dict), parse_error, raw}]。

    arguments 是 JSON **字符串**——解析失败不丢弃：arguments 置空并记 parse_error，由调用方
    以错误观察回喂模型自纠。raw 原样保留：下一轮回喂必须逐字段回显 assistant 的 tool_calls
    （严格端点否则 400）。"""
    out: list[dict] = []
    for i, tc in enumerate(raw or [], 1):
        if not isinstance(tc, dict):
            continue
        fn = tc.get("function") or {}
        name = str(fn.get("name") or tc.get("name") or "").strip()
        if not name:
            continue
        args_raw = fn.get("arguments", tc.get("arguments"))
        parse_error = ""
        if isinstance(args_raw, dict):
            args = args_raw
        else:
            try:
                args = json.loads(args_raw or "{}")
                if not isinstance(args, dict):
                    raise TypeError("arguments 不是 JSON 对象")
            except Exception as e:  # noqa: BLE001 —— 解析失败是可回喂的观察，不是异常
                args, parse_error = {}, f"arguments 解析失败：{type(e).__name__}"
        out.append({"id": str(tc.get("id") or f"call_{i}"), "name": name, "arguments": args,
                    "parse_error": parse_error, "raw": tc})
    return out


# ---- 模型决策 ----

@dataclass
class Decision:
    """一轮模型决策：有 tool_calls 即「继续行动」，否则视为「证据已足」。"""
    tool_calls: list[dict]
    thought: str
    messages: list[dict]           # 含本轮 assistant(tool_calls) 的完整对话，下一轮回喂用
    unsupported: bool = False      # 本轮调用判定端点不支持 tools
    error: str = ""                # LLM 调用失败（既无 tool_calls 也无文本）


def _decide(messages: list[dict], tools: list[dict], *, temperature: float,
            audit_prompt: str, prompt_version: str, max_tokens: int) -> Decision:
    # 修复一轮#2（性能优化修复一轮.txt）：P1 只覆盖了 json_mode，tools 路径此前既无
    # json_mode 也不带 thinking——默认配置（本机 .env 掩盖）下 doubao planner 每次决策都
    # 按供应商默认思考跑。REACT_THINKING=enabled 可回退（若 plan 质量测试证明推理有收益）。
    res = llm.chat(messages, tools=tools, temperature=temperature, max_tokens=max_tokens,
                   module="planner", audit_prompt=audit_prompt, prompt_version=prompt_version,
                   thinking=(settings.react_thinking or "disabled"))
    calls = parse_tool_calls(res.get("tool_calls"))
    content = (res.get("text") or "").strip()
    # 只在「明确 4xx 且没有任何 tool_calls」时判不支持——测试桩/业务失败不会被误缓存
    unsupported = not calls and res.get("status_code") in _UNSUPPORTED_STATUS
    if unsupported:
        mark_unsupported()
    out_messages = list(messages)
    if calls:
        out_messages.append({"role": "assistant", "content": content,
                             "tool_calls": [c["raw"] for c in calls]})
    return Decision(tool_calls=calls, thought=content[:THOUGHT_CAP], messages=out_messages,
                    unsupported=unsupported,
                    error="" if (calls or content) else str(res.get("error") or "llm_error"))


_LANG_RULE_ZH = ("文档是中文：query 保留中文关键词，并补 2~3 个正文中更可能出现的同义说法或术语"
                 "（如 冰块 → 冰镇/冷泡/隔冰），不要译成英文。")
_LANG_RULE_EN = ("文档是英文学术 PDF：query 译成英文子查询并补全术语"
                 "（如 GPU/训练 → training hardware GPUs）。")
_EXTERNAL_RULE = ("仅当问题明确涉及库外文献（如「最新进展」「相关领域还有哪些论文」）或开源实现时，"
                  "才调用 arxiv_search / github_repro；库内文献能回答的问题不要调用它们。")
# 复盘的默认答案是「收手」：没有这层约束，模型倾向「再加一路总没坏处」，每轮都追加到预算用尽
# （实测：单检索面的题连追两轮，首 token 从 6.8s 涨到 13.3s）。
_REFINE_PROMPT = ("以上是本轮工具返回的结果摘要。默认证据已经够用：只有当问题的某个部分在片段里"
                  "完全找不到对应内容，或有调用明确失败、且你有把握换了参数就能成功时，才追加调用；"
                  "否则不要再调用任何工具，直接用一句话说明证据为何足够。"
                  "判断依据是片段内容而不是命中数量（hits 只是召回块数，不代表相关）。"
                  "不要重复调用已经超时或被限流的工具。确实需要追加时一次给全，总数不超过 {max_calls}。")


def _system_prompt(tools: list[dict], *, zh_mode: bool, is_compare: bool, max_calls: int) -> str:
    names = {t["function"]["name"] for t in tools}
    lines = ["你是科研助手的检索规划器。你通过调用工具为问题制定检索计划——不要直接回答问题。",
             "规则：",
             "1. paper_id 必须逐字取自「可用论文」列表，只能检索这些论文。"]
    if "kb_search" in names:
        lines.append("2. 用 kb_search 检索论文全文证据；每个子问题（检索面）都要有检索，"
                     "对比类问题每篇论文都要覆盖。")
        lines.append(f"3. query 是适合全文检索的关键词查询。{_LANG_RULE_ZH if zh_mode else _LANG_RULE_EN}")
        lines.append("4. aspect 填这次检索服务的子问题：沿用「建议检索面」时逐字照抄其文字，"
                     "新拆出的面可自拟。")
    hints = []
    if "get_meta" in names:
        hints.append("需要论文标题、年份、版本等元信息时调用 get_meta。")
    if "citation_graph" in names:
        hints.append("需要论文之间的引用关系时调用 citation_graph。")
    if "graph_dynamics" in names:
        hints.append("问及领域演进脉络、研究谱系、社区变化或近年热点主题时调用 graph_dynamics。")
    if names & EXTERNAL_TOOLS:
        hints.append(_EXTERNAL_RULE)
    if is_compare:
        hints.append("这是对比题：把问题拆成逐维度的可比较检索面（如 预训练目标、上下文表示方式、"
                     "训练数据规模——每个维度一面），不要只保留泛泛的整体问题面。")
    lines.append("规划要一次到位：问题涉及几个方面就给几个检索（通常 2~4 个），不要只给一个宽泛的检索。"
                 f"一次给出全部调用，总数不超过 {max_calls}；top_k 默认即可，只在需要更多候选时调大。"
                 + "".join(hints))
    lines.append("可以在 content 里用一句话说明你的规划理由。")
    return "\n".join(lines)


def plan_round(*, question: str, paper_labels: list[tuple[str, str]], aspects: list[str],
               tools: list[dict], zh_mode: bool, is_compare: bool, max_calls: int,
               temperature: float = 0.0) -> Decision:
    """第 1 轮：模型看问题 + 可用论文 + 建议检索面，经 tool_calls 给出全部工具调用。"""
    papers = "\n".join(f"- {pid}：{title or '（标题未知）'}" for pid, title in paper_labels)
    facets = "\n".join(f"- {a}" for a in aspects) or f"- {question}"
    messages = [
        {"role": "system", "content": _system_prompt(tools, zh_mode=zh_mode, is_compare=is_compare,
                                                     max_calls=max_calls)},
        {"role": "user", "content": f"问题：{question}\n\n可用论文：\n{papers}\n\n建议检索面：\n{facets}"},
    ]
    return _decide(messages, tools, temperature=temperature, audit_prompt=question[:200],
                   prompt_version="react-plan", max_tokens=1600)


def reflect_round(messages: list[dict], observations: list[dict], *, tools: list[dict],
                  max_calls: int, audit_prompt: str, temperature: float = 0.3,
                  note: str = "") -> Decision:
    """复盘轮：把工具观察接在对话后面，模型决定继续调用还是收手。

    note：规则补底步骤的结果没有 tool_call_id 可挂（严格端点要求 tool 消息必须对上
    assistant.tool_calls 里的 id），只能并成一句备注带进去。"""
    prompt = _REFINE_PROMPT.format(max_calls=max_calls) + (f"\n{note}" if note else "")
    msgs = [*messages, *observations, {"role": "user", "content": prompt}]
    return _decide(msgs, tools, temperature=temperature, audit_prompt=audit_prompt,
                   prompt_version="react-reflect", max_tokens=900)


# ---- 观察与结果投影 ----

def observation(call_id: str, summary: dict) -> dict:
    return {"role": "tool", "tool_call_id": call_id,
            "content": json.dumps(summary, ensure_ascii=False)[:_OBS_CAP]}


def kb_observation(call_id: str, stat: dict, hits: list[dict]) -> dict:
    """一路 kb_search 的观察：命中数 + 前 3 条片段——模型据此判断「提及关键词 ≠ 能回答」。"""
    top = [{"page": h.get("page"), "section": h.get("section_path", ""),
            "text": (h.get("text") or "")[:120]} for h in hits[:3]]
    return observation(call_id, {"tool": "kb_search", "query": stat.get("query", ""),
                                 "paper_id": stat.get("paper_id", ""),
                                 "hits": stat.get("hits", 0), "top": top})


def kb_observations(steps: list[dict], stats: list[dict], hits: list[dict]) -> tuple[list[dict], str]:
    """一路子图执行结果 → (带 call_id 步骤的 tool 观察, 规则补底步骤的汇总备注)。

    分支结果按 (paper_id, query, aspect) 归组对回步骤——raw_hits 不带 step_id（不往证据
    里塞规划元数据），这两个标签由 retrieve_task 打上，足以区分各路分支。"""
    call_ids = {s.get("step_id"): s.get("call_id") for s in steps}
    groups: dict[tuple, list[dict]] = {}
    for h in hits:
        groups.setdefault((h.get("paper_id"), h.get("query"), h.get("aspect")), []).append(h)
    obs: list[dict] = []
    extra_n = extra_hits = 0
    for st in stats:
        grp = groups.get((st.get("paper_id"), st.get("query"), st.get("aspect")), [])
        cid = call_ids.get(st.get("step_id"))
        if cid:
            obs.append(kb_observation(cid, st, grp))
        else:
            extra_n += 1
            extra_hits += int(st.get("hits") or 0)
    note = (f"（另有 {extra_n} 路按给定检索面补做的检索，合计 {extra_hits} 块命中，未逐条列出。）"
            if extra_n else "")
    return obs, note


def ensure_tool_replies(messages: list[dict], observations: list[dict]) -> list[dict]:
    """补齐 tool 消息：assistant.tool_calls 里的每个 id 都必须有对应的 tool 回复，否则
    严格端点直接 400。被扇出上限截掉、没执行的调用如实告知模型「未执行」。"""
    last = messages[-1] if messages else {}
    tool_calls = (last.get("tool_calls") or []) if isinstance(last, dict) else []
    replied = {o.get("tool_call_id") for o in observations}
    out = list(observations)
    for tc in tool_calls:
        cid = str(tc.get("id") or "")
        if cid and cid not in replied:
            name = str((tc.get("function") or {}).get("name") or "")
            out.append(observation(cid, {"tool": name, "ok": False,
                                         "error": "该调用超出扇出上限，未执行"}))
    return out


def compact_result(name: str, data: Any) -> Any:
    """工具返回值的紧凑投影：够模型复盘、够 responder 引用，又不撑大 checkpoint 与提示词。"""
    if not isinstance(data, dict):
        return str(data)[:300]
    if name == "get_meta":
        return {k: data.get(k) for k in ("id", "title", "arxiv_id", "page_count", "version")
                if k in data}
    if name == "citation_graph":
        return {"nodes": len(data.get("nodes") or []), "edges": len(data.get("edges") or []),
                "external_count": data.get("external_count"),
                "titles": [n.get("title") for n in (data.get("nodes") or [])[:8]]}
    if name == "graph_dynamics":
        # 引用图动态分析：只回喂主线 / 最近的结构性事件 / 爆发词，逐年映射与序列不进复盘上下文
        lin, evo, bur = data.get("lineage") or {}, data.get("evolution") or {}, data.get("bursts") or {}
        return {"status": data.get("status"),
                "paths": [" → ".join(p.get("labels") or []) for p in (lin.get("paths") or [])[:2]],
                "events": [f"{e.get('year')} {e.get('type')} 社区 {e.get('thread')}"
                          for e in (evo.get("events") or [])[-6:]],
                "bursts": [f"{it.get('term')} {it.get('start')}-{it.get('end')}"
                           for it in (bur.get("items") or [])[:6]],
                "caveats": data.get("caveats")}
    if name == "arxiv_search":
        return {"ok": data.get("ok"), "source": data.get("source"),
                "entries": [{k: e.get(k) for k in ("arxiv_id", "title", "published", "abstract")}
                            for e in (data.get("entries") or [])[:5]]}
    if name == "github_repro":
        return {"ok": data.get("ok"), "source": data.get("source"),
                "repos": [{k: r.get(k) for k in ("repo", "stars", "license", "pushed_at",
                                                 "repro_score", "url")}
                          for r in (data.get("repos") or [])[:3]]}
    return {k: (v if isinstance(v, (str, int, float, bool)) or v is None else str(v)[:200])
            for k, v in list(data.items())[:8]}


def tool_notes_block(tool_results: list[dict]) -> str:
    """外部工具结果 → responder 的 <tool_notes> 文本块（非库内证据，不可标 [E#]）。

    无成功的外部工具结果返回空串——responder 据此判定「本次无需注入」，消息与旧版一致。"""
    lines: list[str] = []
    for r in tool_results:
        if r.get("tool") not in EXTERNAL_TOOLS or not r.get("ok"):
            continue
        data = r.get("data") or {}
        if r["tool"] == "arxiv_search":
            q = (r.get("args") or {}).get("query", "")
            for e in (data.get("entries") or [])[:5]:
                lines.append(f"- [arXiv 检索「{q}」] {e.get('title', '')}（{e.get('published', '')}）"
                             f"arXiv:{e.get('arxiv_id', '')} — {(e.get('abstract') or '')[:200]}")
        elif r["tool"] == "github_repro":
            for x in (data.get("repos") or [])[:3]:
                lines.append(f"- [GitHub 仓库检索] {x.get('repo', '')} · ★{x.get('stars', 0)}"
                             f" · {x.get('license') or '未知许可证'} · 复现性 {x.get('repro_score', '')}"
                             f" · {x.get('url', '')}")
    return "\n".join(lines)[:2000]


# ---- tool_calls → 计划 ----

def calls_to_steps(calls: list[dict], *, agent: str, paper_ids: list[str],
                   default_aspect: str) -> tuple[list[dict], list[dict], list[dict]]:
    """模型 tool_calls → (kb_search 计划步骤, 其他工具调用, 被拒绝的调用)。

    kb_search 是计划步骤（进子图并行扇出）；aspect 是规划元数据，从参数里摘到步骤上，
    不进 handler。非法调用不静默丢弃：进 rejected 列表，由调用方发失败事件并把错误回喂
    模型自纠。模型只能调用「本轮向它开放过」的工具——白名单内但未开放的工具（如写记忆）
    幻觉出来同样拒绝。"""
    offered = {t["function"]["name"] for t in offered_tools(agent)}
    steps: list[dict] = []
    extras: list[dict] = []
    rejected: list[dict] = []
    for c in calls:
        name, call_id = c["name"], c["id"]
        if c["parse_error"]:
            rejected.append({**c, "error": c["parse_error"]})
            continue
        try:
            assert_allowed(agent, name)
        except ToolDenied as e:
            rejected.append({**c, "error": str(e)})
            continue
        if name not in offered:
            rejected.append({**c, "error": f"工具 {name} 未向当前 Agent 开放"})
            continue
        args, err = validate_tool_args(name, c["arguments"])
        if not err and name == "kb_search" and args["paper_id"] not in paper_ids:
            err = f"paper_id 不在可用论文列表中：{args['paper_id']}"
        if err:
            rejected.append({**c, "error": err})
            continue
        if name == "kb_search":
            # top_k 模型没指定就留 None：executor 按 retries 推导（重检索轮自动放宽）
            steps.append({"paper_id": args["paper_id"], "query": args["query"],
                          "aspect": args.get("aspect") or default_aspect,
                          "top_k": args.get("top_k"),
                          "tool": "kb_search", "call_id": call_id, "decision": "model"})
        else:
            extras.append({"call_id": call_id, "name": name, "args": args})
    return steps, extras, rejected


# ---- 协议事件（ReAct 路径自带的富事件；形状与 ToolCallEvent/ToolResultEvent 一致） ----

def emit_tool_call(config, *, step_id: str, tool: str, agent: str, args: dict,
                   decision: str = "model", call_id: str = "") -> None:
    evt: dict[str, Any] = {"step_id": step_id, "tool": tool, "agent": agent, "args": args,
                           "decision": decision}
    if call_id:
        evt["call_id"] = call_id
    _emit_event(config, "tool_call", evt)


def emit_tool_result(config, *, step_id: str, tool: str, agent: str, ok: bool, summary: str,
                     elapsed_ms: int, refs: list | None = None, error: str = "",
                     payload: dict | None = None, degraded: str = "") -> None:
    evt: dict[str, Any] = {"step_id": step_id, "tool": tool, "agent": agent, "ok": ok,
                           "summary": summary, "refs": refs or [], "elapsed_ms": elapsed_ms}
    if degraded:
        evt["degraded"] = degraded
    if error:
        evt["error"] = error
    if payload:
        evt["payload"] = payload
    _emit_event(config, "tool_result", evt)


def emit_rejected(config, rejected: list[dict], *, agent: str, round_no: int) -> list[dict]:
    """被拒绝的模型调用如实进 trace（独立工具行：模型给了什么、为何被拒），并生成错误观察。"""
    obs: list[dict] = []
    for i, r in enumerate(rejected, 1):
        step_id = f"r{round_no}-rej-{i}"
        emit_tool_call(config, step_id=step_id, tool=r["name"], agent=agent,
                       args=r["arguments"], call_id=r["id"])
        emit_tool_result(config, step_id=step_id, tool=r["name"], agent=agent, ok=False,
                         summary=f"模型调用被拒绝 · {r['error']}", elapsed_ms=0, error=r["error"])
        obs.append(observation(r["id"], {"tool": r["name"], "ok": False, "error": r["error"]}))
    return obs


def should_refine(branch_stats: list[dict], evidence_count: int,
                  tool_failed: bool = False) -> bool:
    """复盘触发：always 每问必复盘；off 不复盘；auto（默认）只在「弱情形」时复盘——
    有步骤零命中、没有任何检索分支、融合后证据不足 3 块，或有模型选的工具调用失败
    （失败是最有价值的复盘时机：模型读到错误观察后可换参数重试或改用别的工具）。
    证据充足时多一次 LLM 调用只会拖慢首 token（实测每次复盘约 3s），auto 是 TTFT 与效果
    之间的折中。注意 dense 通道总会返回满额命中，零命中信号在有稠密检索时很少出现。"""
    mode = refine_mode()
    if mode == "off":
        return False
    if mode == "always":
        return True
    return (tool_failed or not branch_stats
            or any((b.get("hits") or 0) == 0 for b in branch_stats)
            or evidence_count < 3)


def time_budget_s() -> float:
    """复盘循环的时间预算（秒）：外部工具可能很慢，预算用尽即不再复盘。"""
    try:
        return float(_flag("SCHOLAR_REACT_BUDGET_S", str(_TIME_BUDGET_S)))
    except ValueError:
        return _TIME_BUDGET_S


# ---- 能力探测 ----

def probe() -> dict:
    """对当前端点发一次最小 Function Calling 请求，如实报告 tool_calls 是否回来。

    部署/换模型后的第一道检查：supported=False 时 SCHOLAR_TOOL_CALLING=auto 会自动回退
    legacy JSON 改写路径，问答不中断，但「模型自主选工具」不会发生。"""
    reset_capability()
    tools = [{"type": "function", "function": {
        "name": "ping", "description": "连通性探测：请调用它",
        "parameters": {"type": "object", "properties": {}, "required": []}}}]
    res = llm.chat([{"role": "user", "content": "请调用 ping 工具。"}], tools=tools,
                   max_tokens=64, module="health_ping", audit=False, timeout=30)
    calls = parse_tool_calls(res.get("tool_calls"))
    return {"supported": bool(calls), "tool_calls": [c["name"] for c in calls],
            "finish_reason": res.get("finish_reason", ""), "status_code": res.get("status_code"),
            "error": res.get("error", ""), "text": (res.get("text") or "")[:120],
            "unsupported_cached": unsupported_cached()}


if __name__ == "__main__":  # pragma: no cover —— 手动探测：uv run python -m app.agents.nodes.react
    print(json.dumps(probe(), ensure_ascii=False, indent=1))
