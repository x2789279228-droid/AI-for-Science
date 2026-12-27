"""LLM 客户端补测（A1-b）：stream_chat 流式解析 / 刷新单飞 / parse_json / 预算与传输层。

HTTP 一律在 `llm_client.httpx.stream` / `.post` 边界打桩（不发真实请求）；
settings 字段与模块级状态（_daily / _ping_cache / _probe_stats / _refresh_active /
_bg_daily）逐用例复位；审计落库用 tmp_path 独立 SQLite 并复位线程本地连接与懒初始化标志。
"""
from __future__ import annotations

import json
import threading
import time
import types

import httpx
import pytest
from pydantic import BaseModel

from app import db, threads_store, trace_store
from app.config import settings
from app.llm import client as llm_client

# ---------- 夹具 ----------

@pytest.fixture(autouse=True)
def _llm_env(monkeypatch):
    """钉住客户端用到的 settings 与模块级可变状态（每个用例后自动恢复）。"""
    monkeypatch.setattr(settings, "llm_temperature", 0.1)
    monkeypatch.setattr(settings, "llm_provider", "")
    monkeypatch.setattr(settings, "llm_thinking_supported", "auto")
    monkeypatch.setattr(settings, "llm_thinking_disabled", False)
    monkeypatch.setattr(settings, "daily_llm_limit", 0)
    monkeypatch.setattr(settings, "bg_llm_budget", "")
    monkeypatch.setattr(settings, "llm_base_url", "")
    monkeypatch.setattr(settings, "llm_api_key", "")
    monkeypatch.setattr(settings, "deepseek_api_key", "")
    monkeypatch.setattr(settings, "minimax_api_key", "")
    monkeypatch.setattr(llm_client, "_daily", {"day": "", "count": 0})
    monkeypatch.setattr(llm_client, "_bg_daily", {"day": "", "counts": {}, "warned": set()})
    monkeypatch.setattr(llm_client, "_ping_cache", {"ts": 0.0, "ok": False})
    monkeypatch.setattr(llm_client, "_probe_stats",
                        {"calls": 0, "fails": 0, "last_ok": None, "last_ts": 0.0})
    monkeypatch.setattr(llm_client, "_refresh_active", False)


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    """tmp_path 独立 SQLite：替换 DB_PATH + 线程本地连接 + 懒初始化标志。"""
    import app.db._runtime as _rt

    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "llm_client.db"))
    monkeypatch.setattr(_rt, "_local", threading.local())
    monkeypatch.setattr(threads_store, "_inited", False)
    monkeypatch.setattr(trace_store, "_inited", False)
    db.init_db()
    yield tmp_path / "llm_client.db"
    conn = getattr(_rt._local, "conn", None)
    if conn is not None:
        conn.close()


class _StreamResp:
    """模拟 httpx 流式响应：iter_lines 逐个产出字符串，遇到异常项则抛出。"""

    def __init__(self, lines, status_exc=None):
        self._lines = list(lines)
        self._status_exc = status_exc

    def raise_for_status(self):
        if self._status_exc is not None:
            raise self._status_exc

    def iter_lines(self):
        for item in self._lines:
            if isinstance(item, BaseException):
                raise item
            yield item


class _StreamCM:
    def __init__(self, resp=None, enter_exc=None):
        self._resp = resp
        self._enter_exc = enter_exc

    def __enter__(self):
        if self._enter_exc is not None:
            raise self._enter_exc
        return self._resp

    def __exit__(self, *args):
        return False


def _wire_stream(monkeypatch, lines, *, enter_exc=None, status_exc=None, holder=None):
    """在 httpx.stream 边界打桩；holder 收集请求参数（method/url/headers/json）。"""
    resp = _StreamResp(lines, status_exc=status_exc)

    def fake_stream(method, url, **kw):
        if holder is not None:
            holder.update(method=method, url=url, **kw)
        return _StreamCM(resp=resp, enter_exc=enter_exc)

    monkeypatch.setattr(llm_client, "_endpoint", lambda: ("https://llm.example/v1", "k-test", "stub-model"))
    monkeypatch.setattr(llm_client.httpx, "stream", fake_stream)
    return resp


def _content(piece: str) -> str:
    return "data: " + json.dumps({"choices": [{"delta": {"content": piece}}]}, ensure_ascii=False)


def _reasoning(piece: str) -> str:
    return "data: " + json.dumps(
        {"choices": [{"delta": {"reasoning_content": piece}}]}, ensure_ascii=False)


# ---------- stream_chat：正文 / 思维链 / 收尾 ----------

def test_stream_chat_yields_content_in_order_and_reasoning_to_callback(monkeypatch):
    """正文 delta 按序产出且拼接完整；思维链走 on_reasoning、不进正文流；[DONE] 收尾一次。"""
    holder: dict = {}
    lines = [
        ": keep-alive",
        _content("Hel"),
        _reasoning("先想"),
        _content("lo"),
        "data: {broken json",
        "data: " + json.dumps({"choices": [{"delta": {}}]}),   # 空 delta 不产出
        _content("!"),
        "data: [DONE]",
    ]
    _wire_stream(monkeypatch, lines, holder=holder)
    reasoning: list[str] = []
    closes: list[dict] = []
    pieces = list(llm_client.stream_chat(
        [{"role": "user", "content": "q"}], module="",
        on_reasoning=reasoning.append, on_close=closes.append))
    assert pieces == ["Hel", "lo", "!"] and "".join(pieces) == "Hello!"
    assert reasoning == ["先想"], "思维链只走 on_reasoning，不进正文流"
    assert closes == [{"done": True, "reason": "done"}], "on_close 恰好一次"
    # 请求体：stream 协议 + 默认值来自 settings（temperature 已钉 0.1）与 endpoint 默认模型
    assert holder["method"] == "POST"
    assert holder["url"] == "https://llm.example/v1/chat/completions"
    assert holder["headers"] == {"Authorization": "Bearer k-test"}
    payload = holder["json"]
    assert payload["stream"] is True
    assert payload["stream_options"] == {"include_usage": True}
    assert payload["model"] == "stub-model"
    assert payload["temperature"] == 0.1
    assert payload["max_tokens"] == 2048
    assert payload["messages"] == [{"role": "user", "content": "q"}]
    assert payload["thinking"] == {"type": "disabled"}


def test_stream_chat_eof_without_done_reports_eof_once(monkeypatch):
    """服务端行耗尽但未见 [DONE]：done=False/reason=eof（截断如实上报）。"""
    _wire_stream(monkeypatch, [_content("part")])
    closes: list[dict] = []
    pieces = list(llm_client.stream_chat([{"role": "user", "content": "q"}],
                                         on_close=closes.append))
    assert pieces == ["part"]
    assert closes == [{"done": False, "reason": "eof"}]


def test_stream_chat_should_stop_in_content_stage_keeps_partial_and_reports_user_stop(monkeypatch):
    """should_stop 在正文阶段命中：提前断流、已产出部分保留、reason=user_stop。"""
    lines = [_content("first"), _content("second"), _content("third"), "data: [DONE]"]
    _wire_stream(monkeypatch, lines)
    calls = {"n": 0}

    def should_stop() -> bool:
        calls["n"] += 1
        return calls["n"] > 1            # 第 1 行放行，第 2 行前命中停止

    closes: list[dict] = []
    pieces = list(llm_client.stream_chat([{"role": "user", "content": "q"}],
                                         should_stop=should_stop,
                                         on_close=closes.append))
    assert pieces == ["first"], "命中停止前已产出的 delta 必须保留"
    assert closes == [{"done": False, "reason": "user_stop"}]


def test_stream_chat_should_stop_in_reasoning_stage(monkeypatch):
    """思维链阶段命中 should_stop 同样立即断流（reason=user_stop、无正文产出）。"""
    lines = [_reasoning("想A"), _reasoning("想B"), _content("不应到达"), "data: [DONE]"]
    _wire_stream(monkeypatch, lines)
    calls = {"n": 0}

    def should_stop() -> bool:
        calls["n"] += 1
        return calls["n"] > 1

    reasoning: list[str] = []
    closes: list[dict] = []
    pieces = list(llm_client.stream_chat(
        [{"role": "user", "content": "q"}], thinking=True,
        on_reasoning=reasoning.append, should_stop=should_stop, on_close=closes.append))
    assert pieces == []
    assert reasoning == ["想A"], "思维链阶段提前停止时已交付的思维链保留"
    assert closes == [{"done": False, "reason": "user_stop"}]


def test_stream_chat_midstream_exception_reports_error_and_keeps_partial(monkeypatch):
    """流中途异常被吞掉（生成器正常结束）：已产出部分保留，on_close 报 error。"""
    _wire_stream(monkeypatch, [_content("part"), ConnectionError("stream reset")])
    closes: list[dict] = []
    pieces = list(llm_client.stream_chat([{"role": "user", "content": "q"}],
                                         on_close=closes.append))
    assert pieces == ["part"]
    assert closes == [{"done": False, "reason": "error"}]


def test_stream_chat_connect_or_http_error_reports_error_without_output(monkeypatch):
    """建流失败（__enter__ 异常）或 raise_for_status 失败：无产出、reason=error、不抛。"""
    _wire_stream(monkeypatch, [], enter_exc=httpx.ConnectError("refused"))
    closes: list[dict] = []
    assert list(llm_client.stream_chat([{"role": "user", "content": "q"}],
                                       on_close=closes.append)) == []
    assert closes == [{"done": False, "reason": "error"}]

    _wire_stream(monkeypatch, [], status_exc=RuntimeError("HTTP 500"))
    closes2: list[dict] = []
    assert list(llm_client.stream_chat([{"role": "user", "content": "q"}],
                                       on_close=closes2.append)) == []
    assert closes2 == [{"done": False, "reason": "error"}]


def test_stream_chat_no_endpoint_reports_no_endpoint_and_on_close_errors_swallowed(monkeypatch):
    """未配置端点：不产出、reason=no_endpoint；on_close 自身抛异常也不外传。"""
    monkeypatch.setattr(llm_client, "_endpoint", lambda: None)
    monkeypatch.setattr(llm_client.httpx, "stream",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应发请求")))
    closes: list[dict] = []
    assert list(llm_client.stream_chat([{"role": "user", "content": "q"}],
                                       on_close=closes.append)) == []
    assert closes == [{"done": False, "reason": "no_endpoint"}]

    def bad_close(_info):
        raise RuntimeError("callback boom")

    assert list(llm_client.stream_chat([{"role": "user", "content": "q"}],
                                       on_close=bad_close)) == [], "on_close 异常不得外传"


def test_stream_chat_daily_limit_exceeded_reports_reason_without_request(monkeypatch):
    """每日额度用尽：不请求、reason=daily_llm_limit_exceeded（on_close 抛错也被吞）。"""
    monkeypatch.setattr(settings, "daily_llm_limit", 1)
    monkeypatch.setattr(llm_client, "_daily",
                        {"day": time.strftime("%Y-%m-%d"), "count": 1})
    monkeypatch.setattr(llm_client, "_endpoint", lambda: ("https://llm.example/v1", "k", "m"))
    monkeypatch.setattr(llm_client.httpx, "stream",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应发请求")))
    closes: list[dict] = []
    assert list(llm_client.stream_chat([{"role": "user", "content": "q"}],
                                       on_close=closes.append)) == []
    assert closes == [{"done": False, "reason": "daily_llm_limit_exceeded"}]

    def bad_close(_info):
        raise RuntimeError("boom")

    assert list(llm_client.stream_chat([{"role": "user", "content": "q"}],
                                       on_close=bad_close)) == []


def test_stream_chat_on_close_exception_does_not_break_stream(monkeypatch):
    """on_close 自身抛异常：已被消费的 delta 照常产出，生成器正常结束。"""
    _wire_stream(monkeypatch, [_content("A"), _content("B"), "data: [DONE]"])

    def bad_close(_info):
        raise ValueError("on_close boom")

    assert list(llm_client.stream_chat([{"role": "user", "content": "q"}],
                                       on_close=bad_close)) == ["A", "B"]


def test_stream_chat_thinking_payload_matrix(monkeypatch):
    """thinking 开关与供应商能力门：disabled/enabled+effort/不支持供应商整段省略。"""
    holder: dict = {}
    monkeypatch.setattr(settings, "llm_thinking_supported", "on")
    _wire_stream(monkeypatch, ["data: [DONE]"], holder=holder)
    q = [{"role": "user", "content": "q"}]

    list(llm_client.stream_chat(q, thinking=False, module=""))
    assert holder["json"]["thinking"] == {"type": "disabled"}
    assert "reasoning_effort" not in holder["json"]

    list(llm_client.stream_chat(q, thinking=True, reasoning_effort="low", module=""))
    assert holder["json"]["thinking"] == {"type": "enabled"}
    assert holder["json"]["reasoning_effort"] == "low"

    list(llm_client.stream_chat(q, thinking=True, module=""))
    assert holder["json"]["thinking"] == {"type": "enabled"}
    assert "reasoning_effort" not in holder["json"]

    # 不支持的供应商（auto + minimax）：thinking 与 reasoning_effort 整段不下发
    monkeypatch.setattr(settings, "llm_thinking_supported", "auto")
    monkeypatch.setattr(settings, "llm_provider", "minimax")
    list(llm_client.stream_chat(q, thinking=True, reasoning_effort="low", module=""))
    assert "thinking" not in holder["json"]
    assert "reasoning_effort" not in holder["json"]


# ---------- stream_chat：审计落 qa_logs ----------

def test_stream_chat_with_module_writes_stream_audit_row_with_version(fresh_db, monkeypatch):
    """传 module：finally 落一条 qa_logs（guardrail=stream/含 prompt 版本与 usage token）。"""
    lines = [
        'data: ' + json.dumps({"choices": [{"delta": {}}],
                               "usage": {"prompt_tokens": 11, "completion_tokens": 7}}),
        "data: [DONE]",
    ]
    _wire_stream(monkeypatch, lines)
    closes: list[dict] = []
    pieces = list(llm_client.stream_chat(
        [{"role": "user", "content": "q"}], module="qa_stream",
        audit_prompt="审计问题" * 10, prompt_version="v9", on_close=closes.append))
    assert pieces == [] and closes == [{"done": True, "reason": "done"}]

    rows = db.query("SELECT * FROM qa_logs WHERE module=?", ("qa_stream",))
    assert len(rows) == 1
    row = rows[0]
    assert row["guardrail"] == "stream", "无思维链/首字为 0 时 guardrail 就是纯 stream 前缀"
    assert row["prompt"] == "[stream]"
    assert row["answer"] == ""
    assert row["prompt_version"] == "v9"
    assert row["question"] == ("审计问题" * 10)[:200]
    assert row["prompt_tokens"] == 11 and row["completion_tokens"] == 7
    assert row["model"] == "stub-model"


def test_stream_chat_without_module_does_not_write_audit(fresh_db, monkeypatch):
    """不传 module：不落 qa_logs（默认 module=""）。"""
    _wire_stream(monkeypatch, [_content("hi"), "data: [DONE]"])
    list(llm_client.stream_chat([{"role": "user", "content": "q"}]))
    assert db.query("SELECT 1 FROM qa_logs") == []


def test_stream_chat_audit_records_reasoning_ttft_and_note(fresh_db, monkeypatch):
    """有思维链/正文/audit_note 时：guardrail 带 +R 计数、ttft 与 note，answer 为正文。"""
    lines = [_reasoning("思考"), _content("最终回答"), "data: [DONE]"]
    _wire_stream(monkeypatch, lines)
    reasoning: list[str] = []
    list(llm_client.stream_chat(
        [{"role": "user", "content": "q"}], module="qa_stream2",
        audit_prompt="问", prompt_version="v2", audit_note="effort=auto→low",
        on_reasoning=reasoning.append))
    assert reasoning == ["思考"]
    rows = db.query("SELECT * FROM qa_logs WHERE module=?", ("qa_stream2",))
    assert len(rows) == 1
    row = rows[0]
    assert "stream(+R2)" in row["guardrail"], "思维链字符数计入 guardrail"
    assert "effort=auto→low" in row["guardrail"]
    assert row["answer"] == "最终回答"
    assert row["prompt_version"] == "v2"


# ---------- 后台刷新单飞 / available_cached ----------

def test_refresh_bg_single_flight_resets_active_even_on_exception(monkeypatch):
    """_refresh_bg：已有刷新在跑不再新建线程；available 抛异常时 _refresh_active 复位。"""
    created: list = []

    class FakeThread:
        def __init__(self, target=None, daemon=None, name=None):
            self.target = target
            self.daemon = daemon
            self.name = name
            created.append(self)

        def start(self):
            pass   # 不真起线程：由用例手动调用 target()

    monkeypatch.setattr(llm_client, "threading", types.SimpleNamespace(Thread=FakeThread))

    llm_client._refresh_bg()
    assert len(created) == 1
    assert created[0].daemon is True and created[0].name == "llm-avail-refresh"
    assert llm_client._refresh_active is True

    llm_client._refresh_bg()          # 单飞：第二次不新建线程
    assert len(created) == 1, "已有刷新在跑时不得再新建线程"

    monkeypatch.setattr(llm_client, "available",
                        lambda force=False: (_ for _ in ()).throw(RuntimeError("probe boom")))
    created[0].target()               # 执行 _run：available 抛错被吞，finally 复位标志
    assert llm_client._refresh_active is False

    calls: list[bool] = []
    monkeypatch.setattr(llm_client, "available", lambda force=False: calls.append(force) or True)
    llm_client._refresh_bg()
    assert len(created) == 2
    created[1].target()
    assert calls == [True], "后台刷新必须以 force=True 探测"
    assert llm_client._refresh_active is False


def test_available_cached_shapes_no_endpoint_fresh_stale_and_cold(monkeypatch):
    """available_cached 三种返回形状：未配置 / 新鲜 / 过期（+ 冷启动），过期只踢后台刷新。"""
    refresh_calls: list[int] = []
    monkeypatch.setattr(llm_client, "_refresh_bg", lambda: refresh_calls.append(1))
    monkeypatch.setattr(llm_client, "time", types.SimpleNamespace(time=lambda: 1000.0))

    # 未配置端点：短路返回，不刷新
    monkeypatch.setattr(llm_client, "_endpoint", lambda: None)
    assert llm_client.available_cached() == {
        "available": False, "probed": False, "age_s": None, "stale": False}
    assert refresh_calls == []

    monkeypatch.setattr(llm_client, "_endpoint", lambda: ("https://llm.example/v1", "k", "m"))

    # 新鲜缓存：返回缓存值，不刷新
    monkeypatch.setattr(llm_client, "_ping_cache", {"ts": 900.0, "ok": True})
    fresh = llm_client.available_cached()
    assert fresh == {"available": True, "probed": True, "age_s": 100.0, "stale": False}
    assert refresh_calls == []

    # 过期缓存：先回旧值（available 仍 True），stale=True，并踢一次刷新
    monkeypatch.setattr(llm_client, "_ping_cache", {"ts": 100.0, "ok": True})
    stale = llm_client.available_cached()
    assert stale == {"available": True, "probed": True, "age_s": 900.0, "stale": True}
    assert refresh_calls == [1]

    # 冷启动（从未探测）：probed=False、available=False、stale=True，同样踢刷新
    monkeypatch.setattr(llm_client, "_ping_cache", {"ts": 0.0, "ok": False})
    cold = llm_client.available_cached()
    assert cold == {"available": False, "probed": False, "age_s": None, "stale": True}
    assert refresh_calls == [1, 1]


# ---------- parse_json / probe / bg 预算 / 传输层 ----------

@pytest.mark.parametrize("text,expected", [
    ('```json\n{"a": 1}\n```', {"a": 1}),
    ('```\n{"b": 2}\n```', {"b": 2}),
    ('{"c": 3}', {"c": 3}),
    ('前面的说明 {"d": 4} 后面的说明', {"d": 4}),
    ('```json\n[{"x": 1}]\n```', [{"x": 1}]),
    # 现有行为：顶层数组走 json.loads 原样返回 list（尽管标注 dict | None）——见报告
    ("[1, 2, 3]", [1, 2, 3]),
    ('{"bad": }', None),
    ("这不是 JSON", None),
    ("", None),
    (None, None),
    ('{broken} and {"ok": 1}', None),
], ids=['json_a_1_a_1', 'b_2_b_2', 'c_3_c_3', '前面的说明_d_4_后面的说明_d_4', 'json_x_1_x_1', '1_2_3_1_2_3', 'bad_none', '这不是_JSON_none', 'empty_none', 'none_none', 'broken_and_ok_1_none'])
def test_parse_json_fenced_plain_embedded_and_invalid(text, expected):
    """parse_json：围栏块 / 裸 JSON / 前后夹杂文字 / 非法与非 JSON 回落 / 顶层数组现状。"""
    assert llm_client.parse_json(text) == expected


def test_reset_probe_usage_zeroes_stats_and_probe_usage_returns_copy(monkeypatch):
    """reset_probe_usage 归零计数；probe_usage 返回副本（外部修改不污染内部）。"""
    monkeypatch.setattr(llm_client, "_probe_stats",
                        {"calls": 5, "fails": 2, "last_ok": False, "last_ts": 123.0})
    snap = llm_client.probe_usage()
    assert snap == {"calls": 5, "fails": 2, "last_ok": False, "last_ts": 123.0}
    snap["calls"] = 999
    assert llm_client.probe_usage()["calls"] == 5, "返回副本"
    llm_client.reset_probe_usage()
    assert llm_client.probe_usage() == {"calls": 0, "fails": 0, "last_ok": None, "last_ts": 0.0}


def test_bg_budget_limits_parses_valid_and_ignores_bad_entries(monkeypatch):
    """BG_LLM_BUDGET 解析：小写键、忽略无等号/非整数/<=0；空串 → {}。"""
    monkeypatch.setattr(settings, "bg_llm_budget",
                        "Health_Ping=600, briefing=400, junk, nonint=abc, zero=0, neg=-2, spaced = 5 ")
    assert llm_client._bg_budget_limits() == {
        "health_ping": 600, "briefing": 400, "spaced": 5}
    monkeypatch.setattr(settings, "bg_llm_budget", "")
    assert llm_client._bg_budget_limits() == {}


def test_pool_http_post_stream_delegate_to_shared_client(monkeypatch):
    """_PoolHttp.post/stream 委托 httppool.get() 的共享 client；其它属性透传真实 httpx。"""
    fake = types.SimpleNamespace(
        post=lambda url, **kw: ("posted", url, kw),
        stream=lambda method, url, **kw: ("streamed", method, url, kw))
    monkeypatch.setattr(llm_client.httppool, "get", lambda: fake)
    assert llm_client.httpx.post("http://x/chat", json={"a": 1}) == (
        "posted", "http://x/chat", {"json": {"a": 1}})
    assert llm_client.httpx.stream("POST", "http://x/chat", json={"b": 2}) == (
        "streamed", "POST", "http://x/chat", {"json": {"b": 2}})
    assert llm_client.httpx.Timeout is httpx.Timeout, "非 post/stream 属性透传真实 httpx"


def test_effective_provider_explicit_and_host_inference(monkeypatch):
    """_effective_provider：显式 provider 最优先；空则按端点 host 反推（含 volces doubao）。"""
    monkeypatch.setattr(settings, "llm_provider", "custom")
    monkeypatch.setattr(llm_client, "_endpoint", lambda: ("https://api.deepseek.com", "k", "m"))
    assert llm_client._effective_provider() == "custom"

    monkeypatch.setattr(settings, "llm_provider", "")
    cases = [
        ("https://api.deepseek.com/v1", "deepseek"),
        ("https://api.minimax.io/v1", "minimax"),
        ("https://ark.cn-beijing.volces.com/api/v3", "doubao"),
        ("https://gateway.example/ark/v1", "doubao"),
        ("https://custom.example/v1", "custom"),
    ]
    for base, expected in cases:
        monkeypatch.setattr(llm_client, "_endpoint", lambda b=base: (b, "k", "m"))
        assert llm_client._effective_provider() == expected, base
    monkeypatch.setattr(llm_client, "_endpoint", lambda: None)
    assert llm_client._effective_provider() == "custom", "无端点时回落 custom"


def test_chat_bg_budget_exceeded_with_audit_writes_guardrail(fresh_db, monkeypatch):
    """chat：分模块预算超限（audit=True）不请求，返回错误并落 bg_budget_exceeded 审计。"""
    monkeypatch.setattr(settings, "bg_llm_budget", "briefing=1")
    monkeypatch.setattr(llm_client, "_endpoint", lambda: ("https://llm.example/v1", "k", "m"))
    monkeypatch.setattr(llm_client.httpx, "post",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("超限不应发请求")))
    monkeypatch.setattr(llm_client.log, "warning", lambda *a, **k: None)
    assert llm_client._bg_budget_take("briefing") is True   # 先消耗当日唯一额度
    res = llm_client.chat([{"role": "user", "content": "q"}], module="briefing",
                          audit_prompt="问", prompt_version="v1")
    assert res["text"] == "" and res["error"] == "bg_budget_exceeded:briefing"
    rows = db.query("SELECT guardrail, module, prompt_version FROM qa_logs")
    assert len(rows) == 1
    assert rows[0]["guardrail"] == "bg_budget_exceeded:briefing"
    assert rows[0]["module"] == "briefing" and rows[0]["prompt_version"] == "v1"


# ---------- 客户端其它缺行：审计保护 / 预算 / LLMResult / chat / chat_json_validated / available ----------

def test_audit_safe_swallows_db_failure_and_logs_warning(monkeypatch):
    """_audit_safe：db.log_qa 抛异常时只记 warning、不影响调用方。"""
    warnings: list[tuple] = []

    def boom(**kw):
        raise RuntimeError("audit db down")

    monkeypatch.setattr(llm_client.db, "log_qa", boom)
    monkeypatch.setattr(llm_client.log, "warning",
                        lambda *a, **k: warnings.append(a))
    assert llm_client._audit_safe(module="m", question="q") is None
    assert warnings and "audit db down" in str(warnings[0])


def test_budget_take_day_rollover_count_flag_and_limit(monkeypatch):
    """_budget_take：跨天重置；count=False 只查不占；限额用尽返回 False。"""
    monkeypatch.setattr(settings, "daily_llm_limit", 2)
    monkeypatch.setattr(llm_client, "_daily", {"day": "1999-01-01", "count": 99})
    assert llm_client._budget_take(count=False) is True
    assert llm_client._daily["day"] == time.strftime("%Y-%m-%d")
    assert llm_client._daily["count"] == 0, "只查不占"
    assert llm_client._budget_take() is True and llm_client._daily["count"] == 1
    assert llm_client._budget_take() is True and llm_client._daily["count"] == 2
    assert llm_client._budget_take() is False
    assert llm_client._budget_take(count=False) is False, "额度用尽时只查也应为 False"
    assert llm_client.daily_usage() == {"limit": 2, "used": 2}


def test_llm_result_ok_and_has_tool_calls_properties():
    """LLMResult：ok 按 text 判定；has_tool_calls 按 tool_calls 判定（纯工具调用 ok=False）。"""
    assert llm_client.LLMResult(text="hi").ok is True
    assert llm_client.LLMResult(text="").ok is False
    tool_only = llm_client.LLMResult(text="", tool_calls=[{"id": "c1"}])
    assert tool_only.ok is False and tool_only.has_tool_calls is True
    assert llm_client.LLMResult().has_tool_calls is False


def test_chat_no_endpoint_and_daily_limit_paths_with_audit_switch(fresh_db, monkeypatch):
    """chat：无端点 / 全局额度用尽 → 返回错误；audit 开关决定是否落对应 guardrail 审计。"""
    monkeypatch.setattr(llm_client.httpx, "post",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应发请求")))

    monkeypatch.setattr(llm_client, "_endpoint", lambda: None)
    res = llm_client.chat([{"role": "user", "content": "q"}], module="m", audit_prompt="问")
    assert res["text"] == "" and res["error"] == "no_llm_endpoint"
    rows = db.query("SELECT guardrail, module, question FROM qa_logs")
    assert len(rows) == 1 and rows[0]["guardrail"] == "llm_unavailable_fallback"
    assert rows[0]["module"] == "m" and rows[0]["question"] == "问"
    res_quiet = llm_client.chat([{"role": "user", "content": "q"}], module="m", audit=False)
    assert res_quiet["error"] == "no_llm_endpoint"
    assert len(db.query("SELECT 1 FROM qa_logs")) == 1, "audit=False 不落审计行"

    monkeypatch.setattr(settings, "daily_llm_limit", 1)
    monkeypatch.setattr(llm_client, "_daily",
                        {"day": time.strftime("%Y-%m-%d"), "count": 1})
    monkeypatch.setattr(llm_client, "_endpoint", lambda: ("https://llm.example/v1", "k", "m"))
    res2 = llm_client.chat([{"role": "user", "content": "q"}], module="m", audit_prompt="问")
    assert res2["error"] == "daily_llm_limit_exceeded"
    rows = db.query("SELECT guardrail FROM qa_logs ORDER BY id")
    assert [r["guardrail"] for r in rows] == [
        "llm_unavailable_fallback", "daily_llm_limit_exceeded"]
    llm_client.chat([{"role": "user", "content": "q"}], module="m", audit=False)
    assert len(db.query("SELECT 1 FROM qa_logs")) == 2, "探测（audit=False）额度用尽不落审计行"


def _json_chat_resp(content: str = "ok", *, status: int = 200):
    """构造 chat() 所需的假 HTTP 响应（成功 200 / 可配 4xx）。"""
    base = {"choices": [{"message": {"content": content}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 4}}

    class _R:
        status_code = status

        def raise_for_status(self):
            if status >= 400:
                req = httpx.Request("POST", "https://llm.example/v1/chat/completions")
                resp = httpx.Response(status, request=req)
                raise httpx.HTTPStatusError(f"HTTP {status}", request=req, response=resp)

        def json(self):
            return base

    return _R()


def test_chat_tools_tool_choice_transient_retry_and_4xx_status(monkeypatch):
    """chat：tools/tool_choice 进 payload；瞬时异常退避重试；4xx 带 status_code 失败。"""
    holder: dict = {}
    sleeps: list[float] = []
    fake_time = types.SimpleNamespace(sleep=sleeps.append, time=lambda: 1000.0)
    monkeypatch.setattr(llm_client, "time", fake_time)
    monkeypatch.setattr(llm_client, "_endpoint", lambda: ("https://llm.example/v1", "k", "m"))
    q = [{"role": "user", "content": "q"}]
    tools = [{"type": "function", "function": {"name": "kb_search"}}]

    attempts = {"n": 0}

    def flaky_post(url, headers=None, json=None, timeout=None):
        attempts["n"] += 1
        holder.update(url=url, payload=json)
        if attempts["n"] <= 2:
            raise httpx.TimeoutException("slow")
        return _json_chat_resp("ok")

    monkeypatch.setattr(llm_client.httpx, "post", flaky_post)
    res = llm_client.chat(q, tools=tools, tool_choice="auto", module="m", audit=False)
    assert res["text"] == "ok" and attempts["n"] == 3
    assert sleeps == [1.0, 3.0], "两次瞬时异常分别退避 1s / 3s"
    assert holder["payload"]["tools"] == tools
    assert holder["payload"]["tool_choice"] == "auto"
    assert holder["url"] == "https://llm.example/v1/chat/completions"

    # 4xx：不重试，结果附 status_code
    attempts["n"] = 0
    monkeypatch.setattr(llm_client.httpx, "post",
                        lambda *a, **k: _json_chat_resp("bad", status=400))
    failed = llm_client.chat(q, module="m", audit=False)
    assert failed["text"] == "" and failed["status_code"] == 400
    assert "HTTP 400" in failed["error"]


class _NumberOut(BaseModel):
    n: int


def test_chat_json_validated_retries_on_parse_and_validation_errors(monkeypatch):
    """chat_json_validated：坏 JSON / schema 校验失败带错误摘要重试；全败返回 None。"""
    calls: list[list[dict]] = []
    replies = [{"text": "not json"}, {"text": '{"n": "3"}'}]

    def fake_chat(messages, **kw):
        calls.append(list(messages))
        return replies[min(len(calls) - 1, len(replies) - 1)]

    monkeypatch.setattr(llm_client, "chat", fake_chat)
    out = llm_client.chat_json_validated(
        [{"role": "user", "content": "q"}], _NumberOut, retries=1, module="m")
    assert out == {"n": 3}
    assert len(calls) == 2
    follow_up = " ".join(m["content"] for m in calls[1][1:])
    assert "输出不是可解析的 JSON" in follow_up and "请只输出修正后的合法 JSON" in follow_up

    # schema 校验失败（"bad" 不是 int）→ 重试；第二次合法
    calls.clear()
    replies[:] = [{"text": '{"n": "bad"}'}, {"text": '{"n": 5}'}]
    out2 = llm_client.chat_json_validated(
        [{"role": "user", "content": "q"}], _NumberOut, retries=1, module="m")
    assert out2 == {"n": 5} and len(calls) == 2
    follow_up2 = " ".join(m["content"] for m in calls[1][1:])
    assert "JSON 未通过 schema 校验" in follow_up2 and "n: " in follow_up2

    # 重试耗尽仍失败 → None；LLM 调用失败（空 text + error）也走错误分支
    calls.clear()
    replies[:] = [{"text": ""}]
    assert llm_client.chat_json_validated([{"role": "user", "content": "q"}],
                                          _NumberOut, retries=0, module="m") is None
    assert len(calls) == 1
    calls.clear()
    replies[:] = [{"text": '{"n": "bad"}'}]
    assert llm_client.chat_json_validated([{"role": "user", "content": "q"}],
                                          _NumberOut, retries=0, module="m") is None


def test_stream_chat_audit_failure_does_not_break_already_yielded_stream(monkeypatch):
    """审计写入（_audit_safe）本身抛异常也不影响已产出的流与 on_close。"""
    _wire_stream(monkeypatch, [_content("ok"), "data: [DONE]"])

    def bad_audit(**kw):
        raise RuntimeError("audit boom")

    monkeypatch.setattr(llm_client, "_audit_safe", bad_audit)
    closes: list[dict] = []
    pieces = list(llm_client.stream_chat([{"role": "user", "content": "q"}],
                                         module="m", on_close=closes.append))
    assert pieces == ["ok"]
    assert closes == [{"done": True, "reason": "done"}]


def test_available_no_endpoint_cache_short_circuit_probe_success_and_failure(monkeypatch):
    """available()：无端点 False；新鲜缓存短路；探测成功/失败重试并更新缓存与计数。"""
    clock = {"t": 1000.0}
    sleeps: list[float] = []
    monkeypatch.setattr(llm_client, "time", types.SimpleNamespace(
        time=lambda: clock["t"], sleep=sleeps.append, strftime=time.strftime))

    monkeypatch.setattr(llm_client, "_endpoint", lambda: None)
    assert llm_client.available() is False

    monkeypatch.setattr(llm_client, "_endpoint", lambda: ("https://llm.example/v1", "k", "m"))
    # 新鲜缓存：短路返回缓存值，不调 chat
    monkeypatch.setattr(llm_client, "_ping_cache", {"ts": 900.0, "ok": True})
    monkeypatch.setattr(llm_client, "chat",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("新鲜缓存不应探测")))
    assert llm_client.available() is True and llm_client.probe_usage()["calls"] == 0

    # 探测成功：一次调用，缓存 ok=True，探测统计累加；探测参数 audit=False/module=health_ping
    calls: list[dict] = []

    def ok_chat(messages, **kw):
        calls.append(kw)
        return llm_client.LLMResult(text="pong")

    monkeypatch.setattr(llm_client, "chat", ok_chat)
    monkeypatch.setattr(llm_client, "_ping_cache", {"ts": 0.0, "ok": False})
    assert llm_client.available(force=True) is True
    assert len(calls) == 1
    assert calls[0]["module"] == "health_ping" and calls[0]["audit"] is False
    assert calls[0]["max_tokens"] == 1 and calls[0]["timeout"] == llm_client._PING_TIMEOUT
    assert llm_client._ping_cache == {"ts": 1000.0, "ok": True}
    assert llm_client.probe_usage()["calls"] == 1 and llm_client.probe_usage()["last_ok"] is True

    # 探测失败：重试 _PING_RETRIES 次（共 3 次调用），退避 0.5s，缓存 ok=False，fails+1
    sleeps.clear()
    attempts = {"n": 0}

    def fail_chat(messages, **kw):
        attempts["n"] += 1
        return {"text": "", "error": "down"}

    monkeypatch.setattr(llm_client, "chat", fail_chat)
    monkeypatch.setattr(llm_client, "_ping_cache", {"ts": 0.0, "ok": False})
    monkeypatch.setattr(llm_client, "_probe_stats",
                        {"calls": 0, "fails": 0, "last_ok": None, "last_ts": 0.0})
    assert llm_client.available(force=True) is False
    assert attempts["n"] == llm_client._PING_RETRIES + 1 == 3
    assert sleeps == [0.5, 0.5]
    assert llm_client._ping_cache == {"ts": 1000.0, "ok": False}
    assert llm_client.probe_usage()["fails"] == 1 and llm_client.probe_usage()["calls"] == 3

