#!/usr/bin/env python
"""V4 金标自检：goldset_trace.json 的静态合法性（不联网、不跑 LLM）。

校验（方案 V4 步骤 2）：
- 每条任务的 expected_tools ∪ forbidden_tools 必须在 TOOLS 注册表内；
- agent ∈ FORCED_AGENT_VALUES；paper_ids 非空；max_calls ≥ len(expected_tools)；
- expected_args 结构合法（paper_id 在任务 paper_ids 内或为空）；
- recovery_expected ∈ {"", re_retrieve, degrade, regen, abstain, fallback}；
- id 唯一；数量在 25–30 区间（方案验收线）。

用法：cd api && python scripts/verify_trace_goldset.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parents[2]
GOLDSET = Path(__file__).resolve().parent / "goldset_trace.json"
RECOVERY_VALUES = {"", "re_retrieve", "degrade", "regen", "abstain", "fallback"}


def main() -> int:
    from app.agents.state import FORCED_AGENT_VALUES
    from app.agents.tools.registry import TOOLS

    data = json.loads(GOLDSET.read_text(encoding="utf-8"))
    tasks = data.get("tasks") or []
    errors: list[str] = []
    if not 25 <= len(tasks) <= 30:
        errors.append(f"任务数 {len(tasks)} 不在 25–30 区间（方案 V4 验收线）")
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
