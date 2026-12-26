#!/usr/bin/env python
"""V4 金标自检：goldset_trace.json 的静态合法性（不联网、不跑 LLM）。

校验（方案 V4 步骤 2；v2 增补按代码推导校验）：
- 每条任务的 expected_tools ∪ forbidden_tools 必须在 TOOLS 注册表内；
- agent ∈ FORCED_AGENT_VALUES；paper_ids 非空；max_calls ≥ len(expected_tools)；
- expected_args 结构合法（paper_id 在任务 paper_ids 内或为空）；
- recovery_expected ∈ {"", re_retrieve, degrade, regen, abstain, fallback}；
- expected_tools_basis ∈ {"", 按代码推导, 人工标注}；graph 家族任务必须是「按代码推导」
  且带 expected_tools_evidence，expected_tools 与**AST 扫描分发代码**推导出的集合一致
  （推导规则见 derive_code_scheduled_tools：分发拓扑 add_edge("graph_entry","planner")
  → kb_search 共享检索管线；specialists 里 call_tool("<agent>","<tool>") 字面调用点
  → 代码调度工具。分发代码变了金标校验跟着变，不靠人工记忆维护）；
- id 唯一；数量在 25–30 区间（方案验收线）。

用法：cd api && python scripts/verify_trace_goldset.py
"""
from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parents[2]
GOLDSET = Path(__file__).resolve().parent / "goldset_trace.json"
RECOVERY_VALUES = {"", "re_retrieve", "degrade", "regen", "abstain", "fallback"}
BASIS_VALUES = {"", "按代码推导", "人工标注"}
CODE_DERIVED_AGENTS = {"graph"}   # 适用按代码推导校验的 Agent（拓扑由 build_graph 单点决定）


# ---------------- 按代码推导（v2 补全的机械依据） ----------------

def _literal_call_tools(src: Path, agent_name: str) -> set[str]:
    """AST 扫描一个分发/专家模块里 call_tool("<agent_name>", "<tool>", ...) 的字面调用点。

    这些是**节点按代码无条件调度**的工具（不是模型自主选择）——expected_tools「按代码
    推导」的机械依据：分发代码变了（新增/删掉一处 call_tool 字面调用），推导集合随之
    变化，金标校验自动报差，避免人工记忆维护漂移。非字面参数（变量/表达式）不识别——
    那类调用点应写进 expected_tools_evidence 由人复核，而不是冒充机械推导。
    """
    try:
        tree = ast.parse(src.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return set()
    out: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        fn = node.func
        is_call_tool = (isinstance(fn, ast.Name) and fn.id == "call_tool") or \
                       (isinstance(fn, ast.Attribute) and fn.attr == "call_tool")
        if not is_call_tool or len(node.args) < 2:
            continue
        a0, a1 = node.args[0], node.args[1]
        if isinstance(a0, ast.Constant) and a0.value == agent_name and \
                isinstance(a1, ast.Constant) and isinstance(a1.value, str):
            out.add(a1.value)
    return out


def _topology_has_edge(src: Path, frm: str, to: str) -> bool:
    """AST 扫描主图文件里 g.add_edge("<frm>", "<to>") 的字面边——
    graph_entry→planner 存在即证明 graph Agent 走共享检索管线（kb_search 必然发生）。"""
    try:
        tree = ast.parse(src.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return False
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or len(node.args) < 2:
            continue
        fn = node.func
        if not (isinstance(fn, ast.Attribute) and fn.attr == "add_edge"):
            continue
        a0, a1 = node.args[0], node.args[1]
        if isinstance(a0, ast.Constant) and a0.value == frm and \
                isinstance(a1, ast.Constant) and a1.value == to:
            return True
    return False


def derive_code_scheduled_tools(app_dir: Path | None = None) -> dict[str, set[str]]:
    """按分发代码推导各 Agent 的「代码必然调用」工具集合（v2 金标补全的推导规则）。

    - kb_search：主图拓扑里 <agent>_entry → planner 的字面边存在（build_graph 共享检索
      管线）+ planner 规则计划必产生检索步骤（nodes/planner.py _rule_steps）——两者都
      是分发代码的确定性行为；
    - 其它：specialists/<agent>.py 里 call_tool("<agent>", "<tool>") 字面调用点。
    返回 {agent: tools}；当前只对 graph 家族声明了推导规则（CODE_DERIVED_AGENTS），
    其它 Agent 走人工标注（金标 expected_tools_basis 字段如实区分）。
    """
    app_dir = app_dir or Path(__file__).resolve().parents[1] / "app" / "agents"
    derived: dict[str, set[str]] = {}
    main_graph = app_dir / "graph.py"
    for agent in CODE_DERIVED_AGENTS:
        tools: set[str] = set()
        if _topology_has_edge(main_graph, f"{agent}_entry", "planner"):
            tools.add("kb_search")   # 共享检索管线的统一入口工具（retrieve_task 派发）
        spec = app_dir / "specialists" / f"{agent}.py"
        tools |= _literal_call_tools(spec, agent)
        derived[agent] = tools
    return derived


def main() -> int:
    from app.agents.state import FORCED_AGENT_VALUES
    from app.agents.tools.registry import TOOLS

    data = json.loads(GOLDSET.read_text(encoding="utf-8"))
    tasks = data.get("tasks") or []
    errors: list[str] = []
    if not 25 <= len(tasks) <= 30:
        errors.append(f"任务数 {len(tasks)} 不在 25–30 区间（方案 V4 验收线）")
    derived = derive_code_scheduled_tools()
    ids: set[str] = set()
    for t in tasks:
        tid = t.get("id") or "?"
        if tid in ids:
            errors.append(f"{tid}: id 重复")
        ids.add(tid)
        agent = t.get("agent") or ""
        if agent not in FORCED_AGENT_VALUES:
            errors.append(f"{tid}: agent '{agent}' 不在 {sorted(FORCED_AGENT_VALUES)}")
        for tool in (t.get("expected_tools") or []) + (t.get("forbidden_tools") or []):
            if tool not in TOOLS:
                errors.append(f"{tid}: 工具 '{tool}' 不在注册表")
        # 白名单一致性：期望/禁用工具必须真的对该 Agent 开放（防止金标与注册表漂移）
        for tool in (t.get("expected_tools") or []):
            if tool in TOOLS and agent not in TOOLS[tool].allowed_agents:
                errors.append(f"{tid}: 工具 '{tool}' 不对 agent '{agent}' 开放"
                              f"（allowed: {sorted(TOOLS[tool].allowed_agents)}）")
        pids = t.get("paper_ids") or []
        if not pids:
            errors.append(f"{tid}: paper_ids 为空")
        expected = t.get("expected_tools") or []
        if t.get("max_calls", 0) < len(expected):
            errors.append(f"{tid}: max_calls({t.get('max_calls')}) < len(expected_tools)("
                          f"{len(expected)})")
        ea = t.get("expected_args") or {}
        if not isinstance(ea, dict) or ("paper_id" not in ea and "query_keywords" not in ea):
            errors.append(f"{tid}: expected_args 需含 paper_id 或 query_keywords")
        elif ea.get("paper_id") and pids and ea["paper_id"] not in pids:
            errors.append(f"{tid}: expected_args.paper_id 不在任务 paper_ids 内")
        if (t.get("recovery_expected") or "") not in RECOVERY_VALUES:
            errors.append(f"{tid}: recovery_expected 非法（{RECOVERY_VALUES}）")
        if not (t.get("question") or "").strip():
            errors.append(f"{tid}: question 为空")
        # v2：标注来源字段与按代码推导校验
        basis = t.get("expected_tools_basis") or ""
        if basis not in BASIS_VALUES:
            errors.append(f"{tid}: expected_tools_basis '{basis}' 不在 {sorted(BASIS_VALUES)}")
        if basis == "按代码推导":
            evidence = t.get("expected_tools_evidence") or []
            if not any(str(x).strip() for x in evidence):
                errors.append(f"{tid}: 按代码推导必须带非空 expected_tools_evidence")
            if agent in derived:
                got = set(expected)
                if got != derived[agent]:
                    errors.append(f"{tid}: expected_tools {sorted(got)} ≠ 代码推导 "
                                  f"{sorted(derived[agent])}（specialists/主图 AST 扫描）")
            elif agent in CODE_DERIVED_AGENTS:
                errors.append(f"{tid}: agent '{agent}' 声明了推导规则但推导集合为空")
        elif agent in CODE_DERIVED_AGENTS:
            errors.append(f"{tid}: {agent} 家族任务必须 expected_tools_basis=按代码推导"
                          f"（v2 金标补全口径）")
    # 覆盖面 sanity：四类 agent 至少各 1
    agents = {t.get("agent") for t in tasks}
    for need in ("reader", "compare", "graph"):
        if need not in agents:
            errors.append(f"金标缺 {need} 类任务（覆盖面不足）")
    if errors:
        print(f"金标自检失败（{len(errors)} 项）：")
        for e in errors:
            print(f"  - {e}")
        return 1
    print(f"金标自检通过：{len(tasks)} 条任务 · agent 覆盖 {sorted(agents)} · "
          f"期望工具 {sorted({x for t in tasks for x in t.get('expected_tools', [])})}")
    print("按代码推导（AST 扫描）："
          + "; ".join(f"{a} → {sorted(v)}" for a, v in sorted(derived.items())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
