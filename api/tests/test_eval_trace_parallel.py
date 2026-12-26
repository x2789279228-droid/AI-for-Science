"""V4 eval_trace 并发收口单测（0 次 LLM / 不联网 / 不跑真实管线）：

- --workers 线程池：rows 按金标顺序回填（不依赖完成序）、并发真发生（Barrier 证明）、
  与串行逐任务结果一致；
- 串行 vs 并发对比口径（--diff）：事件顺序 / 时序字段 / uuid / 卡片内嵌「· 123ms」
  不影响判定，内容差异必须被抓到；
- 金标结构校验：verify_trace_goldset.main() 对真实 goldset_trace.json 全过（v2 按代码
  推导口径含在内）；
- expected_tools 推导规则：AST 扫 specialists 字面 call_tool 调用点 + 主图拓扑边，
  graph 家族推导集合与金标一致；非字面调用点不冒充机械推导。

真实管线的串行/并发一致性由验收产物覆盖（docs/acceptance/vfix-round4-20261225/
v4_trace/serial_parallel_diff.json）：离线全量 28 任务各跑一遍——pytest 不依赖
data-real 大语料，也不在单测里跑全图（见 tests/conftest.py 密闭口径）。
"""
from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import eval_trace as et
import verify_trace_goldset as vg


def _task(tid: str, expected: list[str] | None = None) -> dict:
    return {"id": tid, "agent": "reader", "expected_tools": expected or [],
            "forbidden_tools": [], "max_calls": 4,
            "expected_args": {"paper_id": "", "query_keywords": []},
            "recovery_expected": ""}


def _run_for(task: dict) -> dict:
    """合成事件流：每任务一次 kb_search（args 带任务 id，便于逐任务区分内容）。"""
    return {"task": task["id"],
            "events": [{"kind": "tool_call", "tool": "kb_search",
                        "step_id": "s1-1", "args": {"paper_id": task["id"]}},
                       {"kind": "tool_result", "tool": "kb_search", "ok": True,
                        "step_id": "s1-1", "summary": f"{task['id']} → 3 块"}],
            "final": {"mode": "extractive", "answer": f"ans-{task['id']}"},
            "elapsed_s": 0.1}


# ---------------------------------------------------------------- 并发 harness

def test_parallel_rows_follow_goldset_order(tmp_path, monkeypatch):
    """rows 必须按金标顺序回填——报告与串行同构，不依赖线程完成序。"""
    tasks = [_task(f"t{i:02d}") for i in range(1, 9)]
    seen_start = threading.Event()

    def fake_run(task, timeout_s=240):
        if task["id"] == "t08":
            seen_start.set()      # 完成序错开：t08 先结束
        return _run_for(task)

    monkeypatch.setattr(et, "run_task_live", fake_run)
    rows, fails = et._execute_tasks(tasks, tmp_path, workers=4, timeout_s=5)
    assert fails == 0
    assert [r["id"] for r in rows] == [t["id"] for t in tasks]
    assert seen_start.is_set()


def test_parallel_equals_serial_rows(tmp_path, monkeypatch):
    """同一金标：并发与串行的每任务评测行完全一致（并发不污染结果）。"""
    tasks = [_task(f"t{i:02d}", ["kb_search"]) for i in range(1, 7)]
    monkeypatch.setattr(et, "run_task_live", lambda t, timeout_s=240: _run_for(t))
    rows_p, fails_p = et._execute_tasks(tasks, tmp_path, workers=3, timeout_s=5)
    rows_s, fails_s = et._execute_tasks(tasks, tmp_path, workers=1, timeout_s=5)
    assert (fails_p, fails_s) == (0, 0)
    assert rows_p == rows_s


def test_parallel_actually_concurrent(tmp_path, monkeypatch):
    """Barrier 证明并发真发生：4 任务各在入口等齐，≤4 worker 时串行执行必然超时
    （Barrier 破裂 → _run_one 兜底计采集失败 → fails>0，断言失败）。"""
    tasks = [_task(f"t{i:02d}") for i in range(1, 5)]
    barrier = threading.Barrier(4, timeout=10)

    def fake_run(task, timeout_s=240):
        barrier.wait()            # 4 路都到齐才放行——串行永远等不到
        return _run_for(task)

    monkeypatch.setattr(et, "run_task_live", fake_run)
    rows, fails = et._execute_tasks(tasks, tmp_path, workers=4, timeout_s=15)
    assert fails == 0             # 全部通过 Barrier = 4 个任务同时在跑
    assert all(r["n_calls"] == 1 for r in rows)


def test_serial_task_failure_does_not_break_batch(tmp_path, monkeypatch):
    """单任务采集失败不拖垮整轮：失败任务落空 dump、行由空 run 推导、计数如实。"""
    traces = tmp_path / "traces"
    traces.mkdir()

    def fake_run(task, timeout_s=240):
        if task["id"] == "t02":
            raise TimeoutError("queue.Empty")
        return _run_for(task)

    monkeypatch.setattr(et, "run_task_live", fake_run)
    tasks = [_task("t01"), _task("t02"), _task("t03")]
    rows, fails = et._execute_tasks(tasks, traces, workers=2, timeout_s=5)
    assert fails == 1 and len(rows) == 3
    assert rows[1]["n_calls"] == 0
    assert (traces / "t02.json").exists()   # 失败任务也落 dump（可复现）


# ---------------------------------------------------------------- 对比口径（--diff）

def test_diff_ignores_order_timing_and_uuid():
    """顺序翻转 / 时序字段 / uuid / 卡片内嵌耗时都不影响一致性判定。"""
    run_a = {"events": [
        {"kind": "tool_call", "tool": "kb_search", "step_id": "s1-1", "args": {}},
        {"kind": "trace", "node": "tool", "summary": "compare 调用成功 · 10ms"},
        {"kind": "tool_result", "tool": "kb_search", "ok": True, "elapsed_ms": 12},
    ], "final": {"mode": "extractive", "answer": "a", "thread_id": "c1#0",
                 "conversation_id": "c1", "elapsed": 1.2, "guardrails": ["g1", "g2"],
                 "claims": [{"text": "c1"}], "trace": [{"node": "r"}]}}
    run_b = {"events": [          # 顺序翻转 + 时序不同 + 内嵌耗时不同
        {"kind": "tool_result", "tool": "kb_search", "ok": True, "elapsed_ms": 99},
        {"kind": "trace", "node": "tool", "summary": "compare 调用成功 · 23ms"},
        {"kind": "tool_call", "tool": "kb_search", "step_id": "s1-1", "args": {}},
    ], "final": {"mode": "extractive", "answer": "a", "thread_id": "other#0",
                 "conversation_id": "other", "elapsed": 9.9,
                 "guardrails": ["g2", "g1"],
                 "claims": [{"text": "c1"}], "trace": [{"node": "r"}]}}
    d = et.diff_run(run_a, run_b)
    assert d["identical"] and d["events_raw_equal"] is False   # 原始层只报告不判负


def test_diff_detects_content_change():
    run_a = {"events": [{"kind": "tool_call", "tool": "kb_search", "args": {}}],
             "final": {"mode": "extractive", "answer": "a", "claims": []}}
    run_b = {"events": [{"kind": "tool_call", "tool": "kb_search", "args": {}}],
             "final": {"mode": "extractive", "answer": "changed", "claims": []}}
    d = et.diff_run(run_a, run_b)
    assert not d["identical"] and not d["final_core_equal"]
    # 工具多集变化同样抓得到
    run_c = {"events": [{"kind": "tool_call", "tool": "get_meta", "args": {}}],
             "final": {"mode": "extractive", "answer": "a", "claims": []}}
    d2 = et.diff_run(run_a, run_c)
    assert not d2["identical"] and not d2["steps_multiset_equal"]


def test_run_diff_missing_trace_reported(tmp_path):
    (tmp_path / "a" / "traces").mkdir(parents=True)
    (tmp_path / "b" / "traces").mkdir(parents=True)
    (tmp_path / "a" / "traces" / "t01.json").write_text(
        json.dumps({"events": [], "final": {}}), encoding="utf-8")
    rep = et.run_diff(tmp_path / "a", tmp_path / "b", [_task("t01"), _task("t02")])
    assert rep["n_diff"] >= 1 and any(r.get("missing") for r in rep["per_task"])


def test_default_workers_and_offline_env():
    assert et._default_workers() == max(1, min(8, os.cpu_count() or 1))
    saved = {k: os.environ.get(k) for k in et._OFFLINE_ENV}
    try:
        os.environ["LLM_API_KEY"] = "leak"
        et._apply_offline_env()          # 直接赋值：已存在的泄漏 key 也必须清掉
        assert os.environ["LLM_API_KEY"] == ""
        assert os.environ["EMBEDDING_BACKEND"] == "off"
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


# ---------------------------------------------------------------- 金标与推导规则

def test_verify_goldset_real_file_passes(capsys):
    """真实 goldset_trace.json（v2：graph 家族按代码推导 + t24 勘误）全过。"""
    assert vg.main() == 0
    out = capsys.readouterr().out
    assert "金标自检通过：28 条任务" in out
    assert "按代码推导（AST 扫描）：graph →" in out


def test_derive_graph_tools_matches_goldset():
    """推导集合 = 金标 graph 家族三任务共同期望（kb_search + graph_build 三工具）。"""
    derived = vg.derive_code_scheduled_tools()
    assert derived["graph"] == {"kb_search", "citation_graph",
                                "graph_metrics", "graph_dynamics"}
    goldset = json.loads(vg.GOLDSET.read_text(encoding="utf-8"))
    for t in goldset["tasks"]:
        if t["agent"] == "graph":
            assert set(t["expected_tools"]) == derived["graph"]
            assert t["expected_tools_basis"] == "按代码推导"


def test_literal_call_tool_scan(tmp_path):
    """AST 扫描只认字面 call_tool("<agent>", "<tool>")：变量/表达式调用点不冒充推导。"""
    src = tmp_path / "spec.py"
    src.write_text(
        "def n(cfg, agent):\n"
        "    call_tool('graph', 'alpha', cfg)\n"
        "    call_tool('graph', 'beta', cfg, x=1)\n"
        "    call_tool(agent, 'gamma', cfg)          # 非字面 agent：不识别\n"
        "    call_tool('graph', agent, cfg)          # 非字面工具：不识别\n"
        "    call_tool('compare', 'alpha', cfg)      # 其它 agent：不识别\n"
        "    registry.call_tool('graph', 'delta', cfg)  # 属性形式：同样识别\n",
        encoding="utf-8")
    assert vg._literal_call_tools(src, "graph") == {"alpha", "beta", "delta"}
    assert vg._literal_call_tools(src, "compare") == {"alpha"}   # 按字面 agent 各自归集


def test_topology_edge_scan(tmp_path):
    src = tmp_path / "g.py"
    src.write_text("def build():\n"
                   "    g.add_edge('graph_entry', 'planner')\n"
                   "    g.add_edge('reader_entry', 'planner')\n", encoding="utf-8")
    assert vg._topology_has_edge(src, "graph_entry", "planner")
    assert not vg._topology_has_edge(src, "graph_entry", "responder")
