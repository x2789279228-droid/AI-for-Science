"""审查批回归（运行时）：日志桥接的花括号、维护开关走 Settings、引用意图 LLM 挪后台、
checkpoint 修剪的 VACUUM 判据。

数据目录是 conftest 的会话隔离目录；全程离线（LLM 一律打桩）。
"""
from __future__ import annotations

import io
import logging

from app import cache, db

# ---------- 日志：消息里的花括号是字面内容，不是模板 ----------

def test_log_messages_with_braces_do_not_break_callers():
    from app.log import InterceptHandler, logger

    sink = io.StringIO()
    logger.remove()
    logger.add(sink, format="{message}")
    try:
        # loguru 原生：带 module= 时消息会被 str.format——此前字典字面直接 KeyError
        logger.info("汇总 {'strengths': {'updated': 59}}", module="t")
        logger.info("占位符写法仍然可用 x={x}", x=7, module="t")
        logger.warning("异常文本 KeyError: {'a': [1, 2]}", module="t")
        # 标准库 logging 经 InterceptHandler 转发（巩固 worker 的汇总日志走的就是这条路）
        std = logging.getLogger("meridian.test.bridge")
        std.setLevel(logging.DEBUG)
        std.propagate = False
        std.handlers = [InterceptHandler()]
        std.info("dict=%s", {"k": {"nested": 1}})
        std.info("单 dict 参数 %s", {"strengths": {"updated": 59}})
        text = sink.getvalue()
    finally:
        logger.remove()
    assert "汇总 {'strengths': {'updated': 59}}" in text
    assert "x=7" in text
    assert "KeyError: {'a': [1, 2]}" in text
    assert "dict={'k': {'nested': 1}}" in text
    assert "单 dict 参数 {'strengths': {'updated': 59}}" in text


# ---------- 维护开关：走 Settings（.env 可配），不再裸读 os.environ ----------

def test_maintenance_switches_come_from_settings(monkeypatch):
    from app.config import settings
    from app.memory import worker

    calls: list = []
    monkeypatch.setattr(db, "prune_qa_logs", lambda days: calls.append(("qa", days)) or 0)
    monkeypatch.setattr(db, "prune_orphan_feedback", lambda: calls.append(("fb",)) or 0)
    # 其他用例进出过应用生命周期会登记 checkpoint 修剪钩子——这里只验开关，摘掉钩子
    monkeypatch.setattr(worker, "_maintenance_hooks", [])

    monkeypatch.setattr(settings, "qa_log_retention_days", 0)
    monkeypatch.setattr(settings, "prune_orphan_feedback", False)
    assert worker._maintenance() == {}, "默认关闭：零写入"

    monkeypatch.setattr(settings, "qa_log_retention_days", 30)
    monkeypatch.setattr(settings, "prune_orphan_feedback", True)
    out = worker._maintenance()
    assert calls == [("qa", 30), ("fb",)]
    assert out == {"qa_logs_pruned": 0, "orphan_feedback_pruned": 0}


def test_maintenance_hook_failure_is_recorded_not_raised(monkeypatch):
    from app.memory import worker

    def boom():
        raise RuntimeError("库暂时不可用")

    monkeypatch.setattr(worker, "_maintenance_hooks", [boom])
    out = worker._maintenance()
    assert out == {"boom_error": "RuntimeError: 库暂时不可用"}, "钩子失败只记录，不中断 worker 循环"


# ---------- 引用意图：请求路径不等 LLM，后台线程补判 ----------

def _cite_fixture(monkeypatch):
    from app.agents.insights import citations as cit

    refs = [{"idx": 1, "title": "Some Prior Work", "arxiv_id": "", "raw": "[1] Someone. 2020.",
             "authors": "Someone", "year": 2020}]
    papers = [{"id": "pRvCite", "title": "Request Path Paper", "arxiv_id": "", "doc_type": "paper"}]

    def fake_query(sql, params=()):
        if "FROM papers" in sql:
            return papers
        if 'FROM "references"' in sql:
            return refs
        if "FROM citation_intents" in sql:
            return []
        raise AssertionError(f"unexpected SQL: {sql[:80]}")

    doc = {"blocks": [{"type": "paragraph", "section_path": "1 Introduction",
                       "text": "Prior work [1] established the baseline."}]}
    monkeypatch.setattr(cit.db, "query", fake_query)
    monkeypatch.setattr(cit.common, "_load_docir", lambda pid: doc)
    monkeypatch.setattr(cit.llm, "available", lambda force=False: True)
    llm_calls: list = []

    def fake_chat(msgs, schema, **kw):
        llm_calls.append(kw)
        return {"intents": [{"idx": 0, "intent": "uses"}]}

    monkeypatch.setattr(cit.llm, "chat_json_validated", fake_chat)
    return cit, llm_calls


def test_ref_quality_route_does_not_wait_for_llm(monkeypatch):
    """GET /papers/{id}/ref-quality（发现页「从库内导入参考文献」等它）：冷数据下曾同步等
    6 批 LLM ≈ 31 秒；现在请求路径直接给规则结果，LLM 交后台。"""
    from fastapi.testclient import TestClient

    from app.main import app

    cit, llm_calls = _cite_fixture(monkeypatch)
    scheduled: list = []
    monkeypatch.setattr(cit, "_schedule_drain", lambda ids: scheduled.append(list(ids)))
    monkeypatch.setattr(cit, "_citation_graph",
                        lambda ids: {"nodes": [], "edges": [], "external_count": 0})
    cache.clear_all()
    try:
        r = TestClient(app).get("/api/papers/pRvCite/ref-quality")
        assert r.status_code == 200, r.text
        body = r.json()
        assert llm_calls == [] and scheduled == [["pRvCite"]]
        assert "cite_llm_deferred" in body["guardrails"]
        assert body["mention_count"] == 1 and body["total_refs"] == 1
    finally:
        with db.tx() as c:
            c.execute("DELETE FROM citation_intents WHERE paper_id=?", ("pRvCite",))


def test_cite_llm_is_deferred_on_request_path(monkeypatch):
    cit, llm_calls = _cite_fixture(monkeypatch)
    scheduled: list = []
    monkeypatch.setattr(cit, "_schedule_drain", lambda ids: scheduled.append(list(ids)))
    cache.clear_all()
    graph = {"nodes": [], "edges": [], "external_count": 0}

    token = cit.REQUEST_PATH.set(True)
    try:
        r = cit.classify_citations(["pRvCite"], graph=graph)
    finally:
        cit.REQUEST_PATH.reset(token)
    assert llm_calls == [], "请求路径不得同步调 LLM（冷缓存首访曾因此卡约 45 秒）"
    assert scheduled == [["pRvCite"]], "待判条目应交给后台线程"
    assert "cite_llm_deferred" in r["guardrails"]
    assert sum(r["class_stat"].values()) == r["mention_count"], "规则兜底仍给出完整结果"
    assert cit._last_pending[("pRvCite",)] == 1

    # 直接调用（脚本 / 测试）：仍是同步 LLM 的原行为
    cache.clear_all()
    cit.classify_citations(["pRvCite"], graph=graph)
    assert len(llm_calls) == 1
    assert cit._last_pending[("pRvCite",)] == 0


def test_cite_drain_loop_stops_when_no_progress(monkeypatch):
    cit, _ = _cite_fixture(monkeypatch)
    rounds: list = []

    def fake_classify(paper_ids, graph=None):
        rounds.append(1)
        cit._last_pending[tuple(sorted(paper_ids))] = 5   # 待判数永不下降（LLM 持续失败）
        return {}

    monkeypatch.setattr(cit, "classify_citations", fake_classify)
    monkeypatch.setattr(cit, "_citation_graph", lambda ids: {"nodes": [], "edges": []})
    monkeypatch.setattr(cit.time, "sleep", lambda s: None)
    key = ("pRvDrain",)
    cit._drain_keys.add(key)
    cit._drain_loop(["pRvDrain"], key)
    assert len(rounds) == 2, "一轮无进展即停：不得空转"
    assert key not in cit._drain_keys, "线程退出后释放占位，之后的积压才能再次触发"


def test_cite_drain_loop_drains_until_backlog_empty(monkeypatch):
    cit, _ = _cite_fixture(monkeypatch)
    pending = {"n": 5}
    bumped: list = []

    def fake_classify(paper_ids, graph=None):
        pending["n"] -= 3
        cit._last_pending[tuple(sorted(paper_ids))] = max(0, pending["n"])
        return {}

    monkeypatch.setattr(cit, "classify_citations", fake_classify)
    monkeypatch.setattr(cit, "_citation_graph", lambda ids: {"nodes": [], "edges": []})
    monkeypatch.setattr(cit.time, "sleep", lambda s: None)
    monkeypatch.setattr(cache, "bump_revision", lambda: bumped.append(1))
    key = ("pRvDrain2",)
    cit._drain_keys.add(key)
    cit._drain_loop(["pRvDrain2"], key)
    # 5 → 2 → 0：两轮清空，第三轮读到 0 即停
    assert pending["n"] <= 0 and len(bumped) >= 2
    assert key not in cit._drain_keys


# ---------- checkpoint 修剪：VACUUM 判据用 PRAGMA（freelist_count / page_size 不是 SQL 函数） ----------

def test_checkpoint_prune_vacuum_check_runs():
    from app.agents.checkpointer import prune_checkpoints

    out = prune_checkpoints(vacuum_min_free_mb=10_000_000)   # 门槛极高：不触发 VACUUM
    assert out["vacuumed"] is False and "checkpoints_deleted" in out
    out = prune_checkpoints(vacuum_min_free_mb=1)
    assert out["vacuumed"] in (True, False)
