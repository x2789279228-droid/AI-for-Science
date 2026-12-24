"""性能优化方针（12-23）落地断言测试：P1 结构化关思考 / P2 四态思考 / P3 校验重排 / P8 重排闸门。

只测代码层行为（请求体、档位解析、调用顺序/次数、跳过条件），不联网、不测时延——
时延收益由 bench/eval 侧留证，属方针「验收」段的人工步骤。
"""
from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path

os.environ.setdefault("SCHOLAR_DATA_DIR",
                      str(Path(__file__).parent / f"_perf_{uuid.uuid4().hex[:8]}"))
os.environ["LLM_PROVIDER"] = ""
os.environ["LLM_API_KEY"] = ""
os.environ["LLM_BASE_URL"] = ""
os.environ["EMBEDDING_BACKEND"] = "off"
os.environ["MINERU_ENABLED"] = "off"
os.environ["EMBEDDING_API_KEY"] = ""

from app import answer_cache as ac
from app import cache as proc_cache
from app.agents import thinking as thinking_mod
from app.config import settings
from app.llm import client as llm_client
from app.services.chat import ChatBody


# 捕获型假响应：记录请求体 json payload，回固定内容
class _CapResp:
    def __init__(self, status=200, text="pong"):
        self.status_code = status
        self._text = text

    def raise_for_status(self):
        if self.status_code >= 400:   # pragma: no cover - 未在捕获测试中使用
            raise llm_client.httpx.HTTPStatusError("err", request=None, response=None)

    def json(self):
        return {"choices": [{"message": {"content": self._text}}], "usage": {}}


# ---------- P1：结构化调用强制关思考 ----------

def test_p1_json_mode_forces_thinking_disabled(monkeypatch):
    """默认配置（全局未关思考）下，json_mode=True 且未显式指定 thinking → payload 必带 disabled。"""
    captured: dict = {}

    def fake_post(url, **kw):
        captured["payload"] = kw.get("json") or {}
        return _CapResp()

    monkeypatch.setattr(settings, "llm_thinking_disabled", False)
    monkeypatch.setattr(llm_client, "_endpoint", lambda: ("stub", "k", "stub"))
    monkeypatch.setattr(llm_client.db, "log_qa", lambda **kw: None)
    monkeypatch.setattr(llm_client.httpx, "post", fake_post)

    llm_client.chat([{"role": "user", "content": "x"}], json_mode=True, module="t")
    assert captured["payload"].get("thinking") == {"type": "disabled"}, \
        "json_mode 必须强制关思考（新部署/评测机默认配置下不再按供应商默认思考跑）"

    # 非 json_mode、全局未关 → 不写 thinking（跟随全局，行为不变）
    captured.clear()
    llm_client.chat([{"role": "user", "content": "x"}], json_mode=False, module="t")
    assert "thinking" not in captured["payload"]


def test_p1_explicit_enabled_overrides_structured(monkeypatch):
    """显式 thinking='enabled' 即便 json_mode 也保留 enabled（给需推理的结构化任务留口子）。"""
    captured: dict = {}

    def fake_post(url, **kw):
        captured["payload"] = kw.get("json") or {}
        return _CapResp()

    monkeypatch.setattr(settings, "llm_thinking_disabled", False)
    monkeypatch.setattr(llm_client, "_endpoint", lambda: ("stub", "k", "stub"))
    monkeypatch.setattr(llm_client.db, "log_qa", lambda **kw: None)
    monkeypatch.setattr(llm_client.httpx, "post", fake_post)

    llm_client.chat([{"role": "user", "content": "x"}], json_mode=True,
                    thinking="enabled", module="t")
    assert captured["payload"].get("thinking") == {"type": "enabled"}


def test_p1_structured_audit_tag(monkeypatch):
    """结构化关思考的调用在 qa_logs guardrail 记 thinking=off_structured（验收可聚合确认收益）。"""
    audit: list[dict] = []
    monkeypatch.setattr(settings, "llm_thinking_disabled", False)
    monkeypatch.setattr(llm_client, "_endpoint", lambda: ("stub", "k", "stub"))
    monkeypatch.setattr(llm_client.db, "log_qa", lambda **kw: audit.append(kw))
    monkeypatch.setattr(llm_client.httpx, "post", lambda url, **kw: _CapResp())

    llm_client.chat([{"role": "user", "content": "x"}], json_mode=True, module="t")
    assert any("thinking=off_structured" in (r.get("guardrail") or "") for r in audit)


# ---------- P2：stream_chat 显式关思考（隐蔽 bug 修复）+ 档位参数 ----------

class _CapStreamCM:
    def __init__(self, payload_holder):
        self._holder = payload_holder

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def raise_for_status(self):
        pass

    def iter_lines(self):
        yield 'data: {"choices":[{"delta":{"content":"hi"}}]}'
        yield "data: [DONE]"


def _capture_stream(monkeypatch):
    holder: dict = {}

    def fake_stream(method, url, **kw):
        holder["payload"] = kw.get("json") or {}
        return _CapStreamCM(holder)

    monkeypatch.setattr(llm_client, "_endpoint", lambda: ("stub", "k", "stub"))
    monkeypatch.setattr(llm_client.db, "log_qa", lambda **kw: None)
    monkeypatch.setattr(llm_client.httpx, "stream", fake_stream)
    return holder


def test_p2_stream_thinking_false_writes_disabled(monkeypatch):
    """用户关掉深度思考必须真关掉：thinking=False → 显式 thinking:disabled，
    不受 llm_thinking_disabled 全局开关左右（旧实现不写字段→模型仍按默认思考）。"""
    holder = _capture_stream(monkeypatch)
    monkeypatch.setattr(settings, "llm_thinking_disabled", False)
    list(llm_client.stream_chat([{"role": "user", "content": "q"}], thinking=False, module="m"))
    assert holder["payload"].get("thinking") == {"type": "disabled"}


def test_p2_stream_reasoning_effort_passed(monkeypatch):
    """low 档：thinking=True + reasoning_effort 随 enabled 下发；deep 档不带 reasoning_effort。"""
    holder = _capture_stream(monkeypatch)
    list(llm_client.stream_chat([{"role": "user", "content": "q"}],
                                thinking=True, reasoning_effort="low", module="m"))
    assert holder["payload"].get("thinking") == {"type": "enabled"}
    assert holder["payload"].get("reasoning_effort") == "low"

    holder2 = _capture_stream(monkeypatch)
    list(llm_client.stream_chat([{"role": "user", "content": "q"}], thinking=True, module="m"))
    assert holder2["payload"].get("thinking") == {"type": "enabled"}
    assert "reasoning_effort" not in holder2["payload"]


def test_p2_resolve_effort_four_states(monkeypatch):
    monkeypatch.setattr(settings, "llm_qa_thinking", True)
    # 显式四态原样返回
    assert thinking_mod.resolve_effort({"thinking_effort": "off"}) == "off"
    assert thinking_mod.resolve_effort({"thinking_effort": "low"}) == "low"
    assert thinking_mod.resolve_effort({"thinking_effort": "deep"}) == "deep"
    # 旧 bool 迁移：true→deep、false→off
    assert thinking_mod.resolve_effort({"thinking": True}) == "deep"
    assert thinking_mod.resolve_effort({"thinking": False}) == "off"
    # auto：单篇单面非恢复 → off
    simple = {"thinking_effort": "auto", "intent": {"type": "qa_single"},
              "agent": "reader", "paper_ids": ["p1"]}
    assert thinking_mod.resolve_effort(simple) == "off"
    # auto：对比/多篇/恢复 → low
    complex_q = {"thinking_effort": "auto", "intent": {"type": "qa_compare"},
                 "agent": "compare", "paper_ids": ["p1", "p2"]}
    assert thinking_mod.resolve_effort(complex_q) == "low"
    recover = {"thinking_effort": "auto", "intent": {"type": "qa_single"},
               "agent": "reader", "paper_ids": ["p1"], "retry_prompt": "重来"}
    assert thinking_mod.resolve_effort(recover) == "low"
    # 全局熔断：一切非显式选择都落 off
    monkeypatch.setattr(settings, "llm_qa_thinking", False)
    assert thinking_mod.resolve_effort({"thinking": True}) == "off"
    assert thinking_mod.resolve_effort({"thinking_effort": "auto",
                                        "agent": "compare", "paper_ids": ["p1", "p2"]}) == "off"


def test_p2_chatbody_bool_migration():
    assert ChatBody(question="q").resolved_thinking_effort() == "deep"        # 默认 thinking=True
    assert ChatBody(question="q", thinking=False).resolved_thinking_effort() == "off"
    assert ChatBody(question="q", thinking_effort="auto").resolved_thinking_effort() == "auto"
    # 非法 effort 回退到 bool 迁移，不炸
    assert ChatBody(question="q", thinking_effort="banana",
                    thinking=True).resolved_thinking_effort() == "deep"


# ---------- P3：校验重排——本地对齐优先，残余才 LLM ----------

def test_p3_local_align_avoids_reextract(monkeypatch):
    """能在本地 trim 修好的转述型失配不应触发 LLM 重抽（旧顺序先重抽→触发率 89%）。"""
    from app.rag import verify as V

    ev_text = "The model achieves 92.5 percent accuracy on the benchmark suite."
    eid_map = {1: {"text": ev_text, "page": 0, "paper_id": "p1"}}
    # quote 是证据的一个连续子串（略作空白差异），本地对齐可直接命中
    claims = [{"text": "accuracy", "status": "supported",
               "support": [{"eid": "E1", "quote": "achieves 92.5 percent accuracy"}]}]

    reextract_calls: list = []

    def _boom(*a, **k):
        reextract_calls.append(1)
        return {}

    monkeypatch.setattr(V.llm, "available", lambda force=False: True)
    monkeypatch.setattr(V, "_re_extract_quotes", _boom)

    V._local_align_pass(claims, eid_map)
    assert claims[0]["quote_status"] == "verified", \
        "连续原文子串应被本地对齐判 verified"
    assert reextract_calls == [], "本地能修的不进重抽"


def test_p3_residual_goes_to_reextract_and_judge(monkeypatch):
    """残余（本地修不好的）才进重抽；重抽与 judge 并行后 guardrail 定序 quote→number→judge。"""
    from app.rag import verify as V

    eid_map = {1: {"text": "Alpha beta gamma delta.", "page": 0, "paper_id": "p1"}}
    # quote 与证据几乎无关 → 本地对齐修不好 → 残余
    claims = [{"text": "Fabricated claim 7.7", "status": "supported",
               "support": [{"eid": "E1", "quote": "totally unrelated words zzz"}]}]

    calls: list[str] = []
    monkeypatch.setattr(V.llm, "available", lambda force=False: True)

    def fake_reextract(failed, em):
        calls.append("reextract")
        return {}

    def fake_judge(cl, em):
        calls.append("judge")
        return cl, ["semantic_judge_skipped"]

    monkeypatch.setattr(V, "_re_extract_quotes", fake_reextract)
    monkeypatch.setattr(V, "judge_claims", fake_judge)

    timings: dict = {}
    _claims, guards = V.verify_claims(claims, eid_map, timings=timings)
    assert set(calls) == {"reextract", "judge"}, "残余重抽与 L4 judge 都要跑到"
    assert guards and guards[0].startswith("quote_unverified")   # quote 计数在首位
    assert "semantic_judge_skipped" in guards                     # judge guardrail 在最后
    # 分阶段计时事件齐全
    assert {"l2_local", "l2_llm", "l3", "l4"} <= set(timings)


def test_p3_no_residual_skips_reextract_but_judges(monkeypatch):
    """无残余（quote 本就逐字命中）时不调重抽，但 judge 照常跑（L4 独立于 L2）。"""
    from app.rag import verify as V

    ev = "Exact substring citation here."
    eid_map = {1: {"text": ev, "page": 0, "paper_id": "p1"}}
    claims = [{"text": "x", "status": "supported",
               "support": [{"eid": "E1", "quote": "Exact substring citation"}]}]

    monkeypatch.setattr(V.llm, "available", lambda force=False: True)

    def _no_reextract(failed, em):   # pragma: no cover
        raise AssertionError("逐字命中的引文不应触发重抽")

    judged: list[str] = []

    def fake_judge(cl, em):
        judged.append("j")
        return cl, []

    monkeypatch.setattr(V, "_re_extract_quotes", _no_reextract)
    monkeypatch.setattr(V, "judge_claims", fake_judge)
    _claims, guards = V.verify_claims(claims, eid_map, timings={})
    assert judged == ["j"]
    assert "quote_unverified:1" not in guards


# ---------- P8：重排条件化闸门 ----------

def _fuse_state(n_hits: int, mode: str, paper_ids=("p1",)):
    plan = {"mode": mode, "steps": []}
    raw = [{"aspect": "a", "paper_id": paper_ids[0], "chunk_id": f"c{i}",
            "rrf": 1.0 / (i + 1), "score": 1.0 / (i + 1), "text": f"t{i}", "page": i}
           for i in range(n_hits)]
    return {"question": "q", "paper_ids": list(paper_ids), "plan": plan,
            "intent": {"type": "qa_compare" if mode == "compare" else "qa_single"},
            "agent": "compare" if mode == "compare" else "reader",
            "raw_hits": raw, "branch_stats": [], "thinking_effort": "off"}


def test_p8_auto_skips_when_candidates_le_topk(monkeypatch):
    from app.agents.nodes import fuse as F

    monkeypatch.setattr(settings, "rerank_mode", "auto")
    called: list = []

    class _Idx:
        @staticmethod
        def rrf_fuse(*a, **k):
            return []

        @staticmethod
        def rerank_available():
            return True

        @staticmethod
        def rerank_hits(q, hits, top_k=8, thinking=False):
            called.append(len(hits))
            return hits[:top_k]

        @staticmethod
        def rank_papers_with_prior(*a, **k):
            return []   # pragma: no cover

    monkeypatch.setattr(F, "indexing", _Idx)
    # 融合后候选数 = 5 ≤ top_k(8) → auto 跳过重排
    F.fuse_node(_fuse_state(5, "single"), config=None)
    assert called == [], "候选 ≤ top_k 时 auto 必须跳过重排（重排只改顺序不改召回）"


def test_p8_on_always_reranks_and_off_never(monkeypatch):
    from app.agents.nodes import fuse as F

    called: list = []

    class _Idx:
        @staticmethod
        def rrf_fuse(*a, **k):
            return []

        @staticmethod
        def rerank_available():
            return True

        @staticmethod
        def rerank_hits(q, hits, top_k=8, thinking=False):
            called.append(thinking)
            return hits[:top_k]

        @staticmethod
        def rank_papers_with_prior(*a, **k):
            return []   # pragma: no cover

    monkeypatch.setattr(F, "indexing", _Idx)
    state = _fuse_state(20, "single")   # 候选 20 > 8

    monkeypatch.setattr(settings, "rerank_mode", "on")
    called.clear()
    F.fuse_node(state, config=None)
    assert called == [False], "mode=on 恒重排"

    monkeypatch.setattr(settings, "rerank_mode", "off")
    called.clear()
    F.fuse_node(state, config=None)
    assert called == [], "mode=off 一律不重排"


def _p8_stub_indexing(called: list):
    """fuse 依赖的 indexing 桩：只记录 rerank_hits 是否被调、走哪个通道。"""
    class _Idx:
        @staticmethod
        def rrf_fuse(*a, **k):
            return []

        @staticmethod
        def rerank_available():
            return True

        @staticmethod
        def rerank_hits(q, hits, top_k=8, thinking=False):
            called.append(thinking)
            return hits[:top_k]

        @staticmethod
        def rank_papers_with_prior(*a, **k):
            return []   # pragma: no cover

    return _Idx


def test_p8_gate_decision_table():
    """闸门纯函数的决策表：默认 deep 档只在「深度思考 + 配了深度通道」时重排。"""
    from app.agents.nodes.fuse import _rerank_skip

    assert _rerank_skip("off", "deep", 20, True) == "开关关闭"
    assert _rerank_skip("deep", "off", 20, True) == "非深度思考（effort=off）"
    assert _rerank_skip("deep", "low", 20, True) == "非深度思考（effort=low）"
    assert _rerank_skip("deep", "deep", 20, False), "只配了 bge（无深度通道）→ 不重排"
    assert _rerank_skip("deep", "deep", 20, True) == ""
    assert _rerank_skip("deep", "off", 3, True), "deep 档不看候选数"
    # 首版 auto 语义原样保留（opt-in）：候选 ≤ top_k 跳过，> top_k 照常重排
    assert _rerank_skip("auto", "off", 8, True) == "候选 8≤top_k"
    assert _rerank_skip("auto", "off", 9, True) == ""
    assert _rerank_skip("on", "off", 5, False) == ""


def test_p8_default_deep_skips_bge_for_non_deep_thinking(monkeypatch):
    """默认档下非深度思考不再调 bge（对不重排两次独立配对为负）；深度思考仍走思考通道
    （2026-12-23 重排 A/B 后的用户决定不变）；只配了 bge 的部署 deep 档也不重排。"""
    from app.agents.nodes import fuse as F

    called: list = []
    monkeypatch.setattr(F, "indexing", _p8_stub_indexing(called))
    monkeypatch.setattr(settings, "rerank_thinking_model", "Qwen/Qwen3-Reranker-8B")
    # 验证的是代码里的声明默认值，不受运行环境 RERANK_MODE 覆盖的影响
    default_mode = type(settings).model_fields["rerank_mode"].default
    assert default_mode == "deep"
    monkeypatch.setattr(settings, "rerank_mode", default_mode)

    state = _fuse_state(20, "single")          # thinking_effort=off，候选 20 > 8
    F.fuse_node(state, config=None)
    assert called == [], "非深度思考不重排"

    called.clear()
    F.fuse_node({**state, "thinking_effort": "deep"}, config=None)
    assert called == [True], "深度思考走思考通道（thinking=True）"

    called.clear()
    monkeypatch.setattr(settings, "rerank_thinking_model", "")
    F.fuse_node({**state, "thinking_effort": "deep"}, config=None)
    assert called == [], "只配了 bge（无深度通道）→ deep 档也不重排"


# ---------- P6：答案级缓存 ----------

def _purge(*keys: str) -> None:
    from app import db
    if keys:
        qm = ",".join("?" * len(keys))
        with db.tx() as c:
            c.execute(f"DELETE FROM answer_cache WHERE key IN ({qm})", keys)


def test_p6_key_normalization_and_sensitivity():
    """键对空白/大小写不敏感，但对选文集合/模式/思考档/模型/记忆敏感。"""
    base = ac.make_key("How does X work?", ["p2", "p1"], "paper", "auto", "m", False)
    same = ac.make_key("  how does   X work? ", ["p1", "p2"], "paper", "auto", "m", False)
    assert base == same, "归一化问题 + sorted(paper_ids) 应等价"
    # 任一维变化 → 键变（否则会脏读到不同上下文的答案）
    assert ac.make_key("How does X work?", ["p1"], "paper", "auto", "m", False) != base
    assert ac.make_key("How does X work?", ["p1", "p2"], "general", "auto", "m", False) != base
    assert ac.make_key("How does X work?", ["p1", "p2"], "paper", "deep", "m", False) != base
    assert ac.make_key("How does X work?", ["p1", "p2"], "paper", "auto", "other-model", False) != base
    assert ac.make_key("How does X work?", ["p1", "p2"], "paper", "auto", "m", True) != base


def test_p6_store_lookup_roundtrip_and_skip():
    """store→lookup 命中并带 cached 标记；执行失败/空答案/mode=none/用户停止轮不缓存。"""
    from app import db
    db.init_db()
    k = ac.make_key("P6 roundtrip q", ["pp1"], "paper", "auto", "mm", False)
    _purge(k, "bad")
    final = {"answer": "P6 roundtrip answer body here", "mode": "generative",
             "claims": [{"text": "c", "status": "supported"}],
             "guardrails": [], "anchors": {"E1": {"page": 0}}, "trace": []}
    ac.store(k, final, question="P6 roundtrip q", paper_ids=["pp1"], doc_mode="paper",
             thinking_effort="auto", model="mm", use_memory=False)
    hit = ac.lookup(k)
    assert hit and hit["cached"] is True
    assert hit["answer"].startswith("P6 roundtrip")
    assert hit["anchors"]["E1"]["page"] == 0
    # 执行失败轮：store 跳过
    ac.store("bad", {"answer": "[执行失败：boom]", "mode": "none"}, question="x",
             paper_ids=[], doc_mode="paper", thinking_effort="auto", model="mm", use_memory=False)
    assert ac.lookup("bad") is None
    # 用户停止轮：store 跳过
    k_stop = ac.make_key("stopped q", [], "paper", "auto", "mm", False)
    _purge(k_stop)
    ac.store(k_stop, {"answer": "半截内容一二三", "mode": "generative",
                      "guardrails": ["user_stopped"], "anchors": {}},
             question="stopped q", paper_ids=[], doc_mode="paper",
             thinking_effort="auto", model="mm", use_memory=False)
    assert ac.lookup(k_stop) is None
    _purge(k, "bad", k_stop)


def test_p6_data_revision_bump_invalidates():
    """bump_revision 后新键不同、旧键查不到——数据变更必失效（方针 P6 验收）。"""
    from app import db
    db.init_db()
    k0 = ac.make_key("P6 rev q", ["pr1"], "paper", "auto", "m", False)
    _purge(k0)
    ac.store(k0, {"answer": "v1 answer text", "mode": "generative", "claims": [],
                  "guardrails": [], "anchors": {}}, question="P6 rev q",
             paper_ids=["pr1"], doc_mode="paper", thinking_effort="auto", model="m",
             use_memory=False)
    assert ac.lookup(k0) is not None
    proc_cache.bump_revision()
    k1 = ac.make_key("P6 rev q", ["pr1"], "paper", "auto", "m", False)
    assert k1 != k0, "data_revision 变化必须换键"
    assert ac.lookup(k1) is None
    _purge(k0, k1)


def test_p6_persisted_revision_survives_reload():
    """P6 核心修复：data_revision 持久化到 meta 表，进程内值重启可从库里装载（防脏读）。"""
    from app import db
    db.init_db()
    before = proc_cache.bump_revision()
    row = db.query("SELECT value FROM meta WHERE key='data_revision'")
    assert row and int(row[0]["value"]) == before, "bump 必须落 meta 行"
    # 模拟进程重启：清装载标记 → get_revision 从 meta 读回，不归零
    proc_cache._revision = 0
    proc_cache._rev_loaded = False
    assert proc_cache.get_revision() == before, "重启后应从持久 meta 装载，而非从 0 起算"


def test_p6_stats_hit_rate_shape():
    st = ac.stats()
    assert {"enabled", "entries", "hits", "misses", "hit_rate",
            "ttl_s", "max_rows"} <= set(st)
    assert st["enabled"] == bool(settings.answer_cache_enabled)


def test_p6_prepare_chat_hit_short_circuit(monkeypatch):
    """命中时 prepare_chat 直接回填 meta/cache_hit/final/done 并把 hit 交回路由（不 spawn）。"""
    from app.services import chat as svc

    payload = {"answer": "CACHED", "claims": [], "guardrails": [], "mode": "generative",
               "anchors": {}, "trace": [], "cached": True, "cache_age_s": 5,
               "data_revision": 42}
    monkeypatch.setattr(ac, "lookup", lambda key: payload)
    body = ChatBody(question="anything", paper_ids=["p1"], use_memory=False)
    q, _tid, _conv, _qq, _pids, _turn, cache_key, hit = svc.prepare_chat(body)
    assert hit is payload and cache_key
    kinds = [name for name, _ in q.queue]
    assert kinds[:1] == ["meta"] and "cache_hit" in kinds and "final" in kinds \
        and kinds[-1] == "done", f"命中事件序列异常: {kinds}"
    final_evt = dict(q.queue[kinds.index("final")][1])
    assert final_evt["answer"] == "CACHED" and final_evt["cached"] is True
    # 修复一轮#1 回归：命中轮必须落 trace 账本（eval_gold replay 门禁实测：不落则
    # /api/qa/{thread_id} 对缓存轮 404）
    from app import trace_store
    tr = trace_store.get_trace(_tid)
    assert tr is not None and [e["kind"] for e in tr["events"]] == \
        ["meta", "cache_hit", "final", "done"]


# ---------- P4：查询向量批量预热 + 范围外短路（flag 默认关） ----------

def test_p4_prefetch_batches_then_query_vector_hits(monkeypatch):
    """一次批量 embedding 预热全部 step 查询；随后 _query_vector 命中缓存不再外呼。"""
    from app.rag import indexing as pkg
    from app.rag.indexing import dense

    calls: list = []

    def fake_embed(texts):
        calls.append(list(texts))
        return [[1.0, 2.0] for _ in texts]

    monkeypatch.setattr(pkg, "_embed_texts", fake_embed)
    # dense_enabled 是 property：用底层字段驱动（api + 有 key → True）
    monkeypatch.setattr(settings, "embedding_backend", "api")
    monkeypatch.setattr(settings, "embedding_api_key", "k")
    saved = dict(dense._query_vec_cache)
    dense._query_vec_cache.clear()
    try:
        n = dense.prefetch_query_vectors(["q1", " q1 ", "q2", "", None])
        assert n == 2, "去重后应预热 q1/q2 两条"
        assert len(calls) == 1 and sorted(calls[0]) == ["q1", "q2"], "仅一次批量调用"
        calls.clear()
        assert dense._query_vector("q1") == [1.0, 2.0]
        assert calls == [], "预热过的查询 _query_vector 直接命中，不再调 embedding"
    finally:
        dense._query_vec_cache.clear()
        dense._query_vec_cache.update(saved)


def test_p4_prefetch_noops_when_dense_off_or_embed_fails(monkeypatch):
    from app.rag import indexing as pkg
    from app.rag.indexing import dense

    monkeypatch.setattr(settings, "embedding_backend", "off")
    assert dense.prefetch_query_vectors(["a", "b"]) == 0

    def boom(texts):
        raise RuntimeError("embed endpoint down")
    monkeypatch.setattr(pkg, "_embed_texts", boom)
    monkeypatch.setattr(settings, "embedding_backend", "api")
    monkeypatch.setattr(settings, "embedding_api_key", "k")
    assert dense.prefetch_query_vectors(["a", "b"]) == 0, "嵌入失败静默降级（各路照旧）"


def test_p4_oos_rules_conservative():
    from app.agents.nodes import router as R

    assert R._is_out_of_scope("你好")
    assert R._is_out_of_scope("1+1")
    assert R._is_out_of_scope("3*8=?")
    assert R._is_out_of_scope("写首诗")
    assert R._is_out_of_scope("讲个笑话")
    assert not R._is_out_of_scope("这篇论文的 d_model 是多少？")
    assert not R._is_out_of_scope("论文里 3+5 这个公式怎么推导")   # 夹带真问题不误杀
    assert not R._is_out_of_scope("总结一下")                       # 是 summarize 非范围外


def test_p4_oos_flag_off_keeps_llm_router(monkeypatch):
    """默认关：范围外输入照旧走 Router LLM——行为与基线逐字一致（flag 未开零影响）。"""
    from app.agents.nodes import router as R

    monkeypatch.setattr(settings, "oos_shortcircuit_enabled", False)
    monkeypatch.setattr(R.llm, "available", lambda force=False: True)
    seen: list = []

    def fake_chat(*a, **k):
        seen.append(1)
        return {"text": '{"type":"chitchat","aspects":[]}'}

    monkeypatch.setattr(R.llm, "chat", fake_chat)
    out = R.router_node({"question": "你好", "paper_ids": ["p1"]}, config=None)
    assert seen, "flag 关闭时 '你好' 仍应进 Router LLM（旧行为）"
    assert out["intent"]["type"] == "chitchat"


def test_p4_oos_flag_on_shortcircuits_llm(monkeypatch):
    """开启后：明确范围外输入直接 chitchat（不检索、不进 LLM）；真问题不误杀。"""
    from app.agents.nodes import router as R

    monkeypatch.setattr(settings, "oos_shortcircuit_enabled", True)
    monkeypatch.setattr(R.llm, "available", lambda force=False: True)

    def boom(*a, **k):
        raise AssertionError("flag 开启时范围外短路不应调用 Router LLM")

    monkeypatch.setattr(R.llm, "chat", boom)
    out = R.router_node({"question": "写首诗", "paper_ids": ["p1"]}, config=None)
    assert out["intent"]["type"] == "chitchat"
    assert out["intent"]["source"] == "rule-oos"
    assert out["agent"] == "none", "范围外 → 无 Agent 承接（responder 直接拒答，不检索）"

    # 不误杀：非范围外问题 flag 开启时也不该命中 rule-oos 分支（LLM 被 boom 拦截证明走了后续）
    monkeypatch.setattr(R.llm, "chat", lambda *a, **k: {"text": '{"type":"qa_single","aspects":["d_model"]}'})
    out2 = R.router_node({"question": "这篇论文的 d_model 是多少？", "paper_ids": ["p1"]},
                         config=None)
    assert out2["intent"]["type"] == "qa_single"


# ---------- P7：/health 读缓存 + 后台刷新（不挡请求） ----------

def _snapshot_ping():
    return dict(llm_client._ping_cache), llm_client._refresh_active


def _restore_ping(state):
    cache, active = state
    llm_client._ping_cache.update(cache)
    llm_client._refresh_active = active


def test_p7_available_cached_fresh_no_refresh():
    state = _snapshot_ping()
    orig_ep = llm_client._endpoint
    try:
        llm_client._endpoint = lambda: ("stub", "k", "m")
        llm_client._ping_cache.update(ts=time.time(), ok=True)
        llm_client._refresh_active = False
        n = {"c": 0}
        orig = llm_client._refresh_bg
        llm_client._refresh_bg = lambda: n.__setitem__("c", n["c"] + 1)
        try:
            r = llm_client.available_cached()
        finally:
            llm_client._refresh_bg = orig
        assert r["available"] is True and r["stale"] is False and r["probed"] is True
        assert n["c"] == 0, "新鲜缓存不应触发后台刷新"
    finally:
        llm_client._endpoint = orig_ep
        _restore_ping(state)


def test_p7_available_cached_stale_triggers_bg_once():
    state = _snapshot_ping()
    orig_ep = llm_client._endpoint
    try:
        llm_client._endpoint = lambda: ("stub", "k", "m")
        llm_client._ping_cache.update(ts=time.time() - 99999, ok=True)  # 过期旧值
        llm_client._refresh_active = False
        calls = []
        orig = llm_client._refresh_bg
        llm_client._refresh_bg = lambda: calls.append(1)
        try:
            r = llm_client.available_cached()
            r2 = llm_client.available_cached()   # 同轮再读：仍过期，刷新单飞由 _refresh_bg 自身保证
        finally:
            llm_client._refresh_bg = orig
        assert r["available"] is True, "过期时先回旧值（不挡请求）"
        assert r["stale"] is True and r2["stale"] is True
        assert len(calls) == 2, "两次读各踢一次 _refresh_bg（真实单飞在 _refresh_bg 内部用锁去重）"
    finally:
        llm_client._endpoint = orig_ep
        _restore_ping(state)


def test_p7_available_cached_no_endpoint_never_blocks():
    state = _snapshot_ping()
    try:
        orig = llm_client._endpoint
        llm_client._endpoint = lambda: None
        r = llm_client.available_cached()
        assert r == {"available": False, "probed": False, "age_s": None, "stale": False}
    finally:
        llm_client._endpoint = orig
        _restore_ping(state)


def test_p7_health_reads_cached_not_sync_available():
    from app import db
    from app.api_routes import audit_routes as A
    db.init_db()
    state = _snapshot_ping()
    orig_ep = llm_client._endpoint
    try:
        llm_client._endpoint = lambda: ("stub", "k", "m")   # 无端点时 available_cached 短路 False
        llm_client._ping_cache.update(ts=time.time(), ok=True)
        # 把同步 available 打桩成「被调用即失败」：证明 /health 走的是 available_cached
        orig_avail = llm_client.available
        llm_client.available = lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("/health 不应同步调用 llm.available()"))
        try:
            body = A.health()
        finally:
            llm_client.available = orig_avail
        assert body["status"] == "ok"
        assert body["llm"]["available"] is True
        assert body["llm"]["available_stale"] is False
        assert "answer_cache" in body
    finally:
        llm_client._endpoint = orig_ep
        _restore_ping(state)


# ---------- P9 动作2：chat worker 有界并发闸（限流 / 429 / p95 保护） ----------

def test_p9_gate_bounded_and_rejects():
    """limit=2：两条占闸、第三条 wait=0 立即拒绝并计入 rejected；释放后归零。"""
    import threading as _th

    from app import sse as S
    gate = S.ChatGate(limit=2, wait_s=0.0)
    hold = _th.Event()
    assert gate.try_spawn(lambda: hold.wait(3)) is True
    assert gate.try_spawn(lambda: hold.wait(3)) is True
    assert gate.status()["inflight"] == 2
    assert gate.try_spawn(lambda: hold.wait(3)) is False      # 满闸：抢不到名额
    st = gate.status()
    assert st["rejected"] == 1 and st["inflight"] == 2, "拒绝不占名额、inflight 恒 ≤ limit"
    hold.set()
    deadline = time.time() + 3
    while gate.status()["inflight"] > 0 and time.time() < deadline:
        time.sleep(0.02)
    assert gate.status()["inflight"] == 0, "worker 结束释放名额"


def test_p9_gate_queues_then_succeeds():
    """wait_s>0：短任务释放后排队者拿到名额，全部成功、rejected=0。"""
    from app import sse as S
    gate = S.ChatGate(limit=1, wait_s=1.0)
    done: list = []

    def _quick():
        time.sleep(0.05)
        done.append(1)

    ok = [gate.try_spawn(_quick) for _ in range(4)]
    assert all(ok), "每个 quick worker 50ms 释放，后续排队者应在 1s 内拿到名额"
    deadline = time.time() + 3
    while len(done) < 4 and time.time() < deadline:
        time.sleep(0.02)
    assert len(done) == 4 and gate.status()["rejected"] == 0


def test_p9_gate_disabled_passthrough():
    """spawn_chat 在 limit<=0 时退化为无界 spawn（旧行为），恒 True。"""
    from app import sse as S
    saved = settings.chat_worker_limit
    try:
        settings.chat_worker_limit = 0
        S.reset_chat_gate()
        assert S.chat_gate_status()["limit"] == 0
        assert all(S.spawn_chat(lambda: None) for _ in range(20))
        assert S.chat_gate_status()["rejected"] == 0
    finally:
        settings.chat_worker_limit = saved
        S.reset_chat_gate()


def test_p9_chat_route_429_semantics_and_rollback(monkeypatch):
    """满闸时 /api/chat 返回 429 + Retry-After，并回滚停止注册与线程登记（不留 running 僵尸）。"""
    import queue as _q

    from app import threads_store
    from app.api_routes import chat_routes as CR

    monkeypatch.setattr(CR, "prepare_chat",
                        lambda b: (_q.Queue(), "th_sat", "conv1", "hi", ["p1"], 1, "ck", None))
    monkeypatch.setattr(CR.sse_mod, "spawn_chat", lambda *a, **k: False)   # 模拟满闸
    rollback: list = []
    monkeypatch.setattr(CR.cancel_mod, "pop", lambda tid: rollback.append(("pop", tid)))
    monkeypatch.setattr(threads_store, "finish_thread",
                        lambda tid, status, **k: rollback.append(("finish", tid, status)))

    resp = CR.chat(CR.ChatBody(question="hi", paper_ids=["p1"]))
    assert resp.status_code == 429, "满闸必须 429"
    assert resp.headers.get("Retry-After"), "429 必带 Retry-After"
    assert ("pop", "th_sat") in rollback and ("finish", "th_sat", "failed") in rollback, \
        "回滚停止注册 + 线程置 failed"


def test_p9_chat_route_streams_when_slot(monkeypatch):
    """有名额时正常返回 SSE 流（非 429），不回滚。"""
    import queue as _q

    from app.api_routes import chat_routes as CR

    monkeypatch.setattr(CR, "prepare_chat",
                        lambda b: (_q.Queue(), "th_ok", "conv1", "hi", ["p1"], 1, "ck", None))
    monkeypatch.setattr(CR.sse_mod, "spawn_chat", lambda *a, **k: True)
    monkeypatch.setattr(CR.sse_mod, "sse_response", lambda qq, **k: "STREAM")
    assert CR.chat(CR.ChatBody(question="hi", paper_ids=["p1"])) == "STREAM"


# ---------- P9 动作3：prepare_chat 去排队（probe / 隐式清单缓存） ----------

def test_p93_probe_cache_hit_and_revision_invalidate(monkeypatch):
    """同问题同库窗口二次探查只打一次检索；bump_revision（重新解析/增删）后必须重探。"""
    from app.rag import indexing as _idx
    from app.services import chat as svc

    calls: list = []

    def fake_search(ids, q, top_k=24, **k):
        calls.append(q)
        return {"hits": [{"paper_id": p, "chunk_id": f"c{i}"}
                         for p in ids for i in range(2)]}

    monkeypatch.setattr(_idx, "hybrid_search", fake_search)
    monkeypatch.setattr(settings, "probe_cache_ttl_s", 60)
    _svc_cache_clear(svc)
    ids = ["p1", "p2", "p3", "p4"]
    r1 = svc.probe_doc_scope_cached(ids, "Compare the two models")
    r2 = svc.probe_doc_scope_cached(ids, "  compare THE two models ")   # 归一化同键
    assert len(calls) == 1 and r1 == r2, "二次探查应命中短缓存（不再打检索）"
    proc_cache.bump_revision()
    svc.probe_doc_scope_cached(ids, "Compare the two models")
    assert len(calls) == 2, "data_revision 变化后 probe 缓存必须失效"


def test_p93_probe_cache_negative_result_cached(monkeypatch):
    """未收窄（None）同样缓存——负结果复用等价，不再重复付 160ms。"""
    from app.rag import indexing as _idx
    from app.services import chat as svc

    calls: list = []
    monkeypatch.setattr(_idx, "hybrid_search",
                        lambda ids, q, **k: (calls.append(q), {"hits": []})[1])
    monkeypatch.setattr(settings, "probe_cache_ttl_s", 60)
    _svc_cache_clear(svc)
    ids = ["p1", "p2", "p3", "p4"]
    assert svc.probe_doc_scope_cached(ids, "q") is None
    assert svc.probe_doc_scope_cached(ids, "q") is None
    assert len(calls) == 1, "None 结果也应命中缓存"


def test_p93_probe_cache_ttl_zero_disables(monkeypatch):
    from app.rag import indexing as _idx
    from app.services import chat as svc

    calls: list = []
    monkeypatch.setattr(_idx, "hybrid_search",
                        lambda ids, q, **k: (calls.append(q), {"hits": []})[1])
    monkeypatch.setattr(settings, "probe_cache_ttl_s", 0)
    ids = ["p1", "p2", "p3", "p4"]
    svc.probe_doc_scope_cached(ids, "q")
    svc.probe_doc_scope_cached(ids, "q")
    assert len(calls) == 2, "TTL=0 关闭缓存，每请求重探（旧行为）"


def test_p93_implicit_ids_cache_and_invalidate(monkeypatch):
    """隐式全库清单缓存：同 revision 内二次取清单不再查库；bump 后重查。"""
    from app.services import chat as svc

    queries: list = []
    orig_query = svc.db.query

    def counting_query(sql, params=()):
        if "FROM papers" in sql:
            queries.append(sql)
        return orig_query(sql, params)

    monkeypatch.setattr(svc.db, "query", counting_query)
    monkeypatch.setattr(settings, "probe_cache_ttl_s", 60)
    _svc_cache_clear(svc)
    a = svc.implicit_active_ids("paper")
    b = svc.implicit_active_ids("paper")
    assert len(queries) == 1 and a == b
    proc_cache.bump_revision()
    svc.implicit_active_ids("paper")
    assert len(queries) == 2, "data_revision 变化后清单必须重查"


def _svc_cache_clear(svc):
    """测试辅助：清空本用例的两个短缓存（隔离跨用例缓存残留）。"""
    svc._probe_cache.clear()
    svc._ids_cache.clear()


# ---------- P7 第 4 条：分模块每日 LLM 调用预算 + 告警 ----------

def test_p74_bg_budget_per_module_enforces_and_alarms(monkeypatch):
    """配置模块达当日预算后拒绝；未配置模块恒放行；超限当日只告警一次。"""
    saved = settings.bg_llm_budget
    try:
        settings.bg_llm_budget = "briefing=2"
        llm_client.reset_bg_budget()
        assert llm_client._bg_budget_take("briefing") is True
        assert llm_client._bg_budget_take("briefing") is True
        assert llm_client._bg_budget_take("briefing") is False   # 第 3 次超限
        assert llm_client._bg_budget_take("planner") is True       # 未配置 → 放行
        u = llm_client.bg_usage()
        assert u["limits"] == {"briefing": 2} and u["used"]["briefing"] == 2
        # 告警当日一次：重复拒绝不再新增 warned 项（用 warned 集合验证）
        assert "briefing" in llm_client._bg_daily["warned"]
        before = len(llm_client._bg_daily["warned"])
        llm_client._bg_budget_take("briefing")
        assert len(llm_client._bg_daily["warned"]) == before
    finally:
        settings.bg_llm_budget = saved
        llm_client.reset_bg_budget()


def test_p74_chat_returns_bg_exceeded_when_module_over(monkeypatch):
    """/api/chat 走 chat() 时，超限模块直接返回 bg_budget_exceeded 错误（不触 httpx）。"""
    saved = settings.bg_llm_budget
    try:
        settings.bg_llm_budget = "briefing=1"
        llm_client.reset_bg_budget()
        monkeypatch.setattr(llm_client, "_endpoint", lambda: ("stub", "k", "m"))
        monkeypatch.setattr(llm_client, "_budget_take", lambda *, count=True: True)  # 全局闸放行
        touched = []
        monkeypatch.setattr(llm_client.httpx, "post",
                            lambda *a, **k: touched.append(1) or _CapResp())
        r1 = llm_client.chat([{"role": "user", "content": "x"}], module="briefing", audit=False)
        r2 = llm_client.chat([{"role": "user", "content": "x"}], module="briefing", audit=False)
        assert r1.get("text") == "pong" or r1.ok
        assert "bg_budget_exceeded" in (r2.get("error") or "")
        assert len(touched) == 1, "第二次超限不应真正发请求"
    finally:
        settings.bg_llm_budget = saved
        llm_client.reset_bg_budget()


def test_p74_bg_budget_empty_disables():
    saved = settings.bg_llm_budget
    try:
        settings.bg_llm_budget = ""
        llm_client.reset_bg_budget()
        assert llm_client.bg_usage()["limits"] == {}
        assert all(llm_client._bg_budget_take("briefing") for _ in range(50))
    finally:
        settings.bg_llm_budget = saved
        llm_client.reset_bg_budget()


# ---------- P4 第 1 条：中文快路径规则（离线金标误判率脚本已校验 0/112） ----------

def test_p41_zh_fastpath_rule_accepts_and_rejects():
    from app.agents.nodes import router as R

    assert R._is_fast_question_zh("BLEU 是多少") is False        # ascii 主导 → 交英文口径
    assert R._is_fast_question_zh("训练用了多少块GPU")            # 含 GPU 但非 ASCII 主导？
    assert R._is_fast_question_zh("模型用了多少块显卡")
    assert R._is_fast_question_zh("对比这两篇方法") is False      # 复杂词
    assert R._is_fast_question_zh("总结一下") is False
    # 多子句（≥2 问号）= 多跳风险，排除
    assert R._is_fast_question_zh("为什么缩放？不缩放会怎样？") is False
    # 过短 / 过长排除
    assert R._is_fast_question_zh("好") is False
    assert R._is_fast_question_zh("这" * 40) is False


def test_p41_zh_fastpath_flag_controls_router():
    """flag 开：短中文单跳题走 rule-fast；flag 关：同题不进快路径（交 LLM/规则兜底）。"""
    from app.agents.nodes import router as R

    q = "模型用了多少块显卡训练"
    orig = settings.zh_fastpath_enabled
    try:
        settings.zh_fastpath_enabled = True
        out = R.router_node({"question": q, "paper_ids": ["p1"]}, config=None)
        assert out["fast_path"] is True and out["intent"]["type"] == "qa_single"
        settings.zh_fastpath_enabled = False
        # 关闭后不再走 zh 快路径（此题非英文快路径；llm 不可用则规则兜底仍 qa_single，
        # 但 fast_path 必须 False——这才是本条断言的对象）
        out2 = R.router_node({"question": q, "paper_ids": ["p1"]}, config=None)
        assert out2["fast_path"] is False
    finally:
        settings.zh_fastpath_enabled = orig


def test_p41_zh_fastpath_multi_question_not_fast():
    """多子句中文题即便 flag 开也不进快路径（金标危险误判的根因，规则已排除）。"""
    from app.agents.nodes import router as R
    assert R._is_fast_question_zh("论文为什么缩放？不缩放会怎样？") is False


# ---------- P7 第 2 条：事件驱动简报预热（flag 默认关 + 兜底扫描） ----------

def _warm_env(monkeypatch, *, enabled=True, debounce=0.05, cooldown=0, fallback=6):
    """统一构造：开/关 flag、极短防抖便于断言；返回 recorder。"""
    from app.memory import briefing as B
    from app.memory import worker as W
    calls: list = []

    def fake_brief(*, conversation_id: str = "", user_id: str = "local", **k):
        calls.append(conversation_id)
        return {"empty": True}

    monkeypatch.setattr(B, "cached_brief", fake_brief)
    monkeypatch.setattr(W.briefing, "cached_brief", fake_brief)
    monkeypatch.setattr(settings, "memory_event_warm_enabled", enabled)
    monkeypatch.setattr(settings, "memory_warm_debounce_s", debounce)
    monkeypatch.setattr(settings, "memory_warm_cooldown_s", cooldown)
    monkeypatch.setattr(settings, "memory_warm_fallback_ticks", fallback)
    W.cancel_pending_warm()
    return W, calls


def _wait_until(pred, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


def test_p72_flag_off_schedule_noop_and_legacy_run_once(monkeypatch):
    """默认关：schedule_warm 零副作用；run_once 每轮全量预热（既往逐字行为）。"""
    W, calls = _warm_env(monkeypatch, enabled=False)
    try:
        assert W.schedule_warm("conv_x") is False
        assert calls == []
        # flag 关时 run_once 不做 tick 门控——用户级预热必发生（calls 至少 1）
        monkeypatch.setattr(W.drift, "recalculate_strengths", lambda **k: {})
        monkeypatch.setattr(W, "_review_hypotheses", lambda **k: {})
        monkeypatch.setattr(W, "_maintenance", dict)
        out = W.run_once(user_id="u_off")
        assert out["event_warm"] is False and out["briefs_warmed"] >= 1
        assert "" in calls   # 用户级 cached_brief(user_id=..) → conversation_id 默认空串
    finally:
        W.cancel_pending_warm()


def test_p72_event_trigger_debounce_warms_conversation(monkeypatch):
    """flag 开：schedule_warm 防抖后异步预热该会话；触发本身不阻塞。"""
    W, calls = _warm_env(monkeypatch, enabled=True)
    try:
        t0 = time.perf_counter()
        assert W.schedule_warm("conv_a") is True
        assert time.perf_counter() - t0 < 0.2, "调度必须立即返回（不跑预热）"
        assert calls == []                        # 防抖窗内尚未执行
        assert _wait_until(lambda: "conv_a" in calls)
    finally:
        W.cancel_pending_warm()


def test_p72_cooldown_suppresses_repeat(monkeypatch):
    """同 key 冷却窗内的重复触发丢弃（一轮问答连写多条事件只热一次）。"""
    W, calls = _warm_env(monkeypatch, enabled=True, debounce=0.05, cooldown=600)
    try:
        assert W.schedule_warm("conv_c") is True
        assert _wait_until(lambda: calls.count("conv_c") == 1)
        assert W.schedule_warm("conv_c") is False, "冷却窗内应丢弃"
        time.sleep(0.2)
        assert calls.count("conv_c") == 1
    finally:
        W.cancel_pending_warm()


def test_p72_run_once_only_fallback_tick_warms(monkeypatch):
    """事件模式：常规轮跳过全量预热，兜底 tick 仍跑（防事件遗漏致陈旧）。"""
    W, calls = _warm_env(monkeypatch, enabled=True, fallback=3)
    monkeypatch.setattr(W.drift, "recalculate_strengths", lambda **k: {})
    monkeypatch.setattr(W, "_review_hypotheses", lambda **k: {})
    monkeypatch.setattr(W, "_maintenance", dict)
    try:
        W._tick = 0
        o1 = W.run_once(user_id="u1")             # tick=1：非兜底 → 不预热
        assert o1["briefs_warmed"] == 0 and calls == []
        o2 = W.run_once(user_id="u1")             # tick=2
        assert o2["briefs_warmed"] == 0
        o3 = W.run_once(user_id="u1")             # tick=3 → %3==0 兜底扫描
        assert o3["briefs_warmed"] >= 1 and o3["warm_fallback_due"] is True
        assert "" in calls
    finally:
        W._tick = 0


# ---------- P10：trace_store 追加式改造（最自含子项） ----------

def test_p10_append_is_incremental_and_ordered():
    """两批追加按序合并；行表持有未压缩增量（不再读改写整段 JSON）。"""
    from app import db
    from app import trace_store as T
    T.init()
    tid = "p10_order"
    T.delete_trace(tid)
    try:
        T.append_trace(tid, "c1", 1, "q", "running", [("trace", {"n": 1}), ("delta", {"t": "a"})])
        T.append_trace(tid, "c1", 1, "q", "done", [("final", {"answer": "A"})])
        got = T.get_trace(tid)
        assert [e["kind"] for e in got["events"]] == ["trace", "delta", "final"]
        n_rows = db.query("SELECT COUNT(*) n FROM trace_event_rows WHERE thread_id=?",
                          (tid,))[0]["n"]
        assert n_rows == 3, "未达压缩阈值时事件应全部在追加行表"
        base = db.query("SELECT events_json FROM trace_events WHERE thread_id=?", (tid,))[0]
        assert base["events_json"] == "[]", "base 不再被逐批重写"
    finally:
        T.delete_trace(tid)


def test_p10_legacy_base_blob_still_readable():
    """旧库兼容：events_json 已是整段历史时，新追加行按 base+rows 顺序合并。"""
    from app import db
    from app import trace_store as T
    T.init()
    tid = "p10_legacy"
    T.delete_trace(tid)
    try:
        T.append_trace(tid, "c1", 1, "q", "done", [("trace", {"n": 1})])
        # 模拟旧库真实状态：整段历史都在 events_json 里、行表无残留
        with db.tx() as c:
            c.execute("UPDATE trace_events SET events_json=? WHERE thread_id=?",
                      (json.dumps([{"kind": "meta", "data": {"thread_id": "legacy"}}],
                                  ensure_ascii=False), tid))
            c.execute("DELETE FROM trace_event_rows WHERE thread_id=?", (tid,))
        T.append_trace(tid, "c1", 1, "q", "done", [("final", {"answer": "X"})])
        events = T.get_trace(tid)["events"]
        assert [e["kind"] for e in events] == ["meta", "final"]
    finally:
        T.delete_trace(tid)


def test_p10_amortized_compaction(monkeypatch):
    """超过压缩阈值后 base 吸收行并清行；内容顺序与压缩前一致。"""
    from app import db
    from app import trace_store as T
    T.init()
    tid = "p10_compact"
    T.delete_trace(tid)
    monkeypatch.setattr(T, "_COMPACT_ROWS", 2)
    try:
        for i in range(3):   # 每批 2 条：第 3 批后 4>2 触发压缩
            T.append_trace(tid, "c1", 1, "q", "running",
                           [(f"e{i}a", {"i": i}), (f"e{i}b", {"i": i})])
        n_rows = db.query("SELECT COUNT(*) n FROM trace_event_rows WHERE thread_id=?",
                          (tid,))[0]["n"]
        base = json.loads(db.query("SELECT events_json FROM trace_events WHERE thread_id=?",
                                   (tid,))[0]["events_json"])
        assert n_rows <= 2 and len(base) >= 4, "压缩后行被清、base 吸收了历史"
        kinds = [e["kind"] for e in T.get_trace(tid)["events"]]
        assert kinds == ["e0a", "e0b", "e1a", "e1b", "e2a", "e2b"], kinds
    finally:
        T.delete_trace(tid)


def test_p10_delete_and_prune_clear_rows():
    """delete_trace 级联清行；prune_traces 删除超龄账本后孤儿行同步清掉。"""
    from app import db
    from app import trace_store as T
    T.init()
    tid = "p10_del"
    T.delete_trace(tid)
    T.append_trace(tid, "c1", 1, "q", "done", [("final", {})])
    T.delete_trace(tid)
    assert db.query("SELECT COUNT(*) n FROM trace_event_rows WHERE thread_id=?",
                    (tid,))[0]["n"] == 0
    # prune：造一条超龄账本 + 行，prune_traces(1) 后两者皆空
    T.append_trace(tid, "c1", 1, "q", "done", [("final", {})])
    with db.tx() as c:
        c.execute("UPDATE trace_events SET updated_at=? WHERE thread_id=?",
                  (db.now() - 3 * 86400, tid))
    assert db.prune_traces(1) >= 1
    assert db.query("SELECT COUNT(*) n FROM trace_event_rows WHERE thread_id=?",
                    (tid,))[0]["n"] == 0


# ---------- P10 第 1 条：稳定 chunk key（flag 默认关） ----------

def _fake_chunk(blocks, text="some text"):
    return {"block_ids": blocks, "text": text, "page": 1, "bbox": [0, 0, 1, 1],
            "section_path": "§1", "kind": "text"}


def test_p101_chunk_id_flag_off_is_random_like_before():
    from app.rag.indexing import indexer as IX
    orig = settings.stable_chunk_keys_enabled
    try:
        settings.stable_chunk_keys_enabled = False
        a = IX._chunk_id("p1", _fake_chunk(["b1", "b2"]), "t")
        b = IX._chunk_id("p1", _fake_chunk(["b1", "b2"]), "t")
        assert a != b and a.startswith("c_"), "flag 关=既往随机 uuid（逐字不变）"
    finally:
        settings.stable_chunk_keys_enabled = orig


def test_p101_chunk_id_stable_and_sensitive():
    """flag 开：同输入同键；block 顺序无关；paper/文本变化则键变。"""
    from app.rag.indexing import indexer as IX
    orig = settings.stable_chunk_keys_enabled
    try:
        settings.stable_chunk_keys_enabled = True
        h1 = IX._chunk_id("p1", _fake_chunk(["b1", "b2", "b3"]), "text A")
        h2 = IX._chunk_id("p1", _fake_chunk(["b3", "b1", "b2"]), "text A")
        assert h1 == h2, "sorted(block_ids)：块顺序不影响稳定键"
        assert h1 != IX._chunk_id("p1", _fake_chunk(["b1", "b2"]), "text A")        # 块集不同
        assert h1 != IX._chunk_id("p1", _fake_chunk(["b1", "b2", "b3"]), "text B")  # 文本不同
        assert h1 != IX._chunk_id("p2", _fake_chunk(["b1", "b2", "b3"]), "text A")  # 论文不同
        assert h1.startswith("c_") and len(h1) == 22
    finally:
        settings.stable_chunk_keys_enabled = orig


def test_p101_duplicate_chunks_dedup_deterministic():
    """同批真重复块（同 block 集合同文本）：`#{seq}` 确定性消歧，不撞主键且重跑一致。"""
    from app.rag.indexing import indexer as IX
    orig = settings.stable_chunk_keys_enabled
    try:
        settings.stable_chunk_keys_enabled = True
        dup = _fake_chunk(["b1"], "same")
        t1: set = set()
        r1 = [IX._chunk_id("p1", dup, "same", t1, seq) for seq in range(3)]
        t2: set = set()
        r2 = [IX._chunk_id("p1", dup, "same", t2, seq) for seq in range(3)]
        assert len(set(r1)) == 3, "三次消歧互不相同（不撞主键）"
        assert r1 == r2, "相同输入重跑得到相同键序列（稳定性保留）"
        assert "#" not in r1[0] and "#" in r1[1]
    finally:
        settings.stable_chunk_keys_enabled = orig


# ---------- P10 第 2 条：增量 upsert（flag 开时按稳定键复用向量） ----------

def _mk_chunk(i, text=None):
    return {"text": text or f"chunk text number {i}", "page": i + 1, "bbox": [0, 0, 9, 9],
            "section_path": f"§{i}", "block_ids": [f"b{i}a", f"b{i}b"], "kind": "detail",
            "section_hier": "", "pages": [], "figure_id": "", "has_formula": False}


def _wipe_chunks(pid):
    from app import db as _db
    with _db.tx() as c:
        c.execute("DELETE FROM chunks WHERE paper_id=?", (pid,))
        for t in ("chunks_fts", "chunks_fts_ctx", "chunks_fts_ctx_llm"):
            c.execute(f"DELETE FROM {t} WHERE paper_id=?", (pid,))
        c.execute("DELETE FROM embed_ledger WHERE paper_id=?", (pid,))


def test_p102_incremental_keeps_vectors_and_ids_when_unchanged(monkeypatch):
    """稳定键开：二次索引相同 chunks → 0 次重嵌、id 集与 vec 全保留。"""
    from app import db
    from app.rag import indexing as _pkg
    from app.rag.indexing import indexer as IX
    orig = settings.stable_chunk_keys_enabled
    pid = "p_inc_same"
    try:
        settings.stable_chunk_keys_enabled = True
        _wipe_chunks(pid)
        batches: list = []

        def fake_embed(texts):
            batches.append(len(texts))
            return [[0.5, 1.5] for _ in texts]
        monkeypatch.setattr(_pkg, "_embed_texts", fake_embed)

        chunks = [_mk_chunk(i) for i in range(4)]
        IX.index_chunks(pid, chunks)
        ids1 = {r["id"] for r in db.query("SELECT id, vec FROM chunks WHERE paper_id=?", (pid,))}
        assert batches == [4]
        batches.clear()
        n = IX.index_chunks(pid, chunks)          # 未变重跑
        assert n == 4 and batches == [], "全部命中稳定键：零重嵌（方针②核心收益）"
        ids2 = {r["id"] for r in db.query("SELECT id FROM chunks WHERE paper_id=?", (pid,))}
        assert ids1 == ids2, "重索引 id 不漂（锚点/翻译/批注复用的前提）"
        # FTS 影子行数一致（未动）
        fts = db.query("SELECT COUNT(*) n FROM chunks_fts WHERE paper_id=?", (pid,))[0]["n"]
        assert fts == 4
    finally:
        settings.stable_chunk_keys_enabled = orig
        _wipe_chunks(pid)


def test_p102_incremental_reembeds_only_changed_and_drops_gone(monkeypatch):
    """变更 1 块只重嵌 1 条；缩表时消失 key 被删（其余 id 不动）。"""
    from app import db
    from app.rag import indexing as _pkg
    from app.rag.indexing import indexer as IX
    orig = settings.stable_chunk_keys_enabled
    pid = "p_inc_delta"
    try:
        settings.stable_chunk_keys_enabled = True
        _wipe_chunks(pid)
        batches: list = []

        def fake_embed(texts):
            batches.append(len(texts))
            return [[1.0, 2.0] for _ in texts]
        monkeypatch.setattr(_pkg, "_embed_texts", fake_embed)

        chunks = [_mk_chunk(i) for i in range(5)]
        IX.index_chunks(pid, chunks)
        before = {r["id"]: r["vec"] for r in db.query(
            "SELECT id, vec FROM chunks WHERE paper_id=?", (pid,))}
        assert len(before) == 5 and batches == [5]

        # 改第 2 块文本 → 仅该块重嵌（1 条），其余 4 块行（含 vec BLOB）原样
        batches.clear()
        changed = [dict(c) for c in chunks]
        changed[2] = _mk_chunk(2, text="rewritten block")
        IX.index_chunks(pid, changed)
        assert batches == [1], "增量：只嵌入变更的 1 块"
        after = {r["id"] for r in db.query("SELECT id FROM chunks WHERE paper_id=?", (pid,))}
        untouched = 0
        for cid, v in before.items():          # 未变块的 vec BLOB 必须原样（被删 id 查不到行）
            r = db.query("SELECT vec FROM chunks WHERE id=?", (cid,))
            if r and r[0]["vec"] == v:
                untouched += 1
        assert len(after) == 5
        assert untouched >= 4, "未变块的 vec 未被触碰"

        # 缩表到前 2 块 → 消失 key 删除，剩余仍稳定
        batches.clear()
        IX.index_chunks(pid, changed[:2])
        left = [r["id"] for r in db.query("SELECT id FROM chunks WHERE paper_id=?", (pid,))]
        assert len(left) == 2 and batches == []
        assert set(left) <= before.keys(), "保留块 id 稳定（未漂）"
        fts_left = db.query("SELECT COUNT(*) n FROM chunks_fts WHERE paper_id=?", (pid,))[0]["n"]
        assert fts_left == 2, "FTS 影子行随消失 key 一并清理"
    finally:
        settings.stable_chunk_keys_enabled = orig
        _wipe_chunks(pid)


def test_p102_flag_off_full_delete_insert_unchanged(monkeypatch):
    """flag 关（默认）：既往「全删全插」逐字不变——同输入重跑 id 必换、每轮全量重嵌。"""
    from app import db
    from app.rag import indexing as _pkg
    from app.rag.indexing import indexer as IX
    orig = settings.stable_chunk_keys_enabled
    pid = "p_inc_legacy"
    try:
        settings.stable_chunk_keys_enabled = False
        _wipe_chunks(pid)
        batches: list = []

        def fake_embed(texts):
            batches.append(len(texts))
            return [[0.1, 0.2] for _ in texts]
        monkeypatch.setattr(_pkg, "_embed_texts", fake_embed)
        chunks = [_mk_chunk(i) for i in range(3)]
        IX.index_chunks(pid, chunks)
        ids1 = {r["id"] for r in db.query("SELECT id FROM chunks WHERE paper_id=?", (pid,))}
        batches.clear()
        IX.index_chunks(pid, chunks)
        ids2 = {r["id"] for r in db.query("SELECT id FROM chunks WHERE paper_id=?", (pid,))}
        assert batches == [3], "旧口径：每轮全量重嵌"
        assert ids1.isdisjoint(ids2), "旧口径：随机 uuid 全删全插（行为不变）"
    finally:
        settings.stable_chunk_keys_enabled = orig
        _wipe_chunks(pid)


# ---------- P10 第 3 条：三列嵌入跨列去重 + 批大小配置化 ----------

def test_p103_embed_dedup_one_call_for_identical_columns(monkeypatch):
    """llm 档下三列文本相同（无标题/无上下文句）：去重开 → 一次批量调用、三列向量一致；
    去重关 → 逐列三次（既往口径）。"""
    from app import db
    from app.rag import indexing as _pkg
    from app.rag.indexing import indexer as IX
    pid = "p_dedup"
    calls: list = []

    def fake_embed(texts, *a, **k):
        calls.append(len(texts))
        return [[float(len(t)), 1.0] for t in texts]

    monkeypatch.setattr(_pkg, "_embed_texts", fake_embed)
    monkeypatch.setattr(settings, "chunk_context_mode", "llm")
    chunks = [_mk_chunk(i) for i in range(2)]
    try:
        # 关：三列各自调用
        monkeypatch.setattr(settings, "embed_dedup_enabled", False)
        _wipe_chunks(pid)
        calls.clear()
        IX.index_chunks(pid, chunks)
        assert calls == [2, 2, 2], "去重关=逐列独立调用（既往口径）"

        # 开：相同文本合并成一次（三列中 index==llm 同文、text 列不同 → 唯一集 2+2=4）
        monkeypatch.setattr(settings, "embed_dedup_enabled", True)
        _wipe_chunks(pid)
        calls.clear()
        IX.index_chunks(pid, chunks)
        assert calls == [4], "三列并集去重：4 个唯一文本一次嵌入（对照关口的 3×2）"
        rows = db.query("SELECT vec, vec_ctx, vec_ctx_llm FROM chunks WHERE paper_id=?"
                        " ORDER BY seq", (pid,))
        assert len(rows) == 2
        for r in rows:
            assert r["vec"] and r["vec_ctx"] == r["vec_ctx_llm"], \
                "index/llm 同文共享一次嵌入结果，映射回两列一致"
            assert r["vec"] != r["vec_ctx"], "text 列与 index 列文本不同 → 向量不同（映射正确）"
    finally:
        monkeypatch.setattr(settings, "embed_dedup_enabled", False)
        _wipe_chunks(pid)


def test_p103_embed_batch_size_configurable(monkeypatch):
    """批大小走 EMBED_BATCH_SIZE（默认 8 不变）；设 4 时 10 条 = 4/4/2 三批。"""
    from app.rag.indexing import embeddings as EM

    assert type(settings).model_fields["embed_batch_size"].default == 8, "默认维持既往 8"
    monkeypatch.setattr(settings, "embedding_backend", "api")
    monkeypatch.setattr(settings, "embedding_api_key", "k")
    monkeypatch.setattr(settings, "embedding_base_url", "http://stub")
    monkeypatch.setattr(settings, "embed_batch_size", 4)
    monkeypatch.setattr(EM.time, "sleep", lambda s: None)
    batches: list = []

    class _Resp:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {"data": [{"index": j, "embedding": [0.25]}
                             for j in range(batches[-1])]}

    def fake_post(url, headers=None, json=None, timeout=None):
        batches.append(len(json["input"]))
        return _Resp()

    monkeypatch.setattr(EM.httpx, "post", fake_post)
    out = EM._embed_texts([f"t{i}" for i in range(10)])
    assert batches == [4, 4, 2], "按配置批大小切批"
    assert len(out) == 10


# ---------- P10 第 4 条：论文级并行索引（flag 默认关，篇内不并行） ----------

def test_p104_paper_parallel_flag_off_serial_on_overlap(monkeypatch):
    import threading as _th

    from app.rag.indexing import indexer as IX
    orig_en, orig_w = settings.paper_parallel_index_enabled, settings.paper_parallel_workers
    try:
        # 关 = 串行、结果与顺序与既往一致
        monkeypatch.setattr(settings, "paper_parallel_index_enabled", False)
        seen: list = []
        monkeypatch.setattr(IX, "index_chunks",
                            lambda pid, ch, wc=False: (seen.append(pid), len(ch))[1])
        items = [("a", [1, 2]), ("b", [1]), ("c", [1, 2, 3])]
        assert IX.index_papers_parallel(items) == {"a": 2, "b": 1, "c": 3}
        assert seen == ["a", "b", "c"], "flag 关=串行逐篇（逐字不变）"

        # 开 = 论文级并发（workers=2），全部完成、结果映射正确
        monkeypatch.setattr(settings, "paper_parallel_index_enabled", True)
        monkeypatch.setattr(settings, "paper_parallel_workers", 2)
        lock = _th.Lock()
        act = {"n": 0, "peak": 0}

        def slow(pid, ch, wc=False):
            with lock:
                act["n"] += 1
                act["peak"] = max(act["peak"], act["n"])
            time.sleep(0.08)
            with lock:
                act["n"] -= 1
            return len(ch)

        monkeypatch.setattr(IX, "index_chunks", slow)
        out = IX.index_papers_parallel(items)
        assert out == {"a": 2, "b": 1, "c": 3}
        assert act["peak"] >= 2, "开启后论文级并发重叠（并行度放论文级）"
        assert act["peak"] <= 2, "并发不超过 workers 配置"
    finally:
        settings.paper_parallel_index_enabled = orig_en
        settings.paper_parallel_workers = orig_w


# ---------- 修复一轮（性能优化修复一轮.txt）：#2 ReAct 关思考 / #3 provider 能力门 /
#            #4 单篇护栏 / #7 hits 内存计数与截断标记 / #9 httppool 观测面 ----------

def test_fx2_react_decide_payload_disables_thinking(monkeypatch):
    """修复#2：tools 决策调用显式 thinking:disabled（P1 只覆盖 json_mode 的漏项）。"""
    captured: dict = {}

    def fake_post(url, **kw):
        captured["payload"] = kw.get("json") or {}
        return _CapResp()

    from app.agents.nodes import react as RX
    monkeypatch.setattr(settings, "llm_thinking_disabled", False)
    monkeypatch.setattr(llm_client, "_endpoint", lambda: ("stub", "k", "stub"))
    monkeypatch.setattr(llm_client.db, "log_qa", lambda **kw: None)
    monkeypatch.setattr(llm_client.httpx, "post", fake_post)
    RX._decide([{"role": "user", "content": "plan"}], [{"type": "function"}],
               temperature=0.0, audit_prompt="q", prompt_version="v", max_tokens=512)
    assert captured["payload"].get("thinking") == {"type": "disabled"}
    assert "tools" in captured["payload"]


def test_fx3_thinking_capability_gate_per_provider(monkeypatch):
    """修复#3：deepseek/minimax 已知方言不识别 → auto 跳过；doubao/custom 维持下发；
    on/off 强制覆盖。"""
    def _payload_for(provider: str, override: str = "auto") -> dict:
        captured: dict = {}

        def fake_post(url, **kw):
            captured["payload"] = kw.get("json") or {}
            return _CapResp()

        monkeypatch.setattr(settings, "llm_provider", provider)
        monkeypatch.setattr(settings, "llm_thinking_supported", override)
        monkeypatch.setattr(settings, "llm_thinking_disabled", False)
        monkeypatch.setattr(llm_client, "_endpoint", lambda: ("stub", "k", "stub"))
        monkeypatch.setattr(llm_client.db, "log_qa", lambda **kw: None)
        monkeypatch.setattr(llm_client.httpx, "post", fake_post)
        llm_client.chat([{"role": "user", "content": "x"}], json_mode=True, module="t")
        return captured["payload"]

    assert "thinking" not in _payload_for("deepseek")
    assert "thinking" not in _payload_for("minimax")
    assert _payload_for("doubao").get("thinking") == {"type": "disabled"}
    assert _payload_for("").get("thinking") == {"type": "disabled"}       # custom/auto 默认
    assert _payload_for("deepseek", override="on").get("thinking") == {"type": "disabled"}
    assert "thinking" not in _payload_for("doubao", override="off")


def test_fx2r_provider_inferred_from_endpoint_key(monkeypatch):
    """修复二轮#4：llm_endpoint 的 auto 探测会按 DEEPSEEK_API_KEY 自动选 deepseek 端点；
    能力判定必须跟随「实际生效的端点」——空 provider + 只配 deepseek key 时不得下发
    thinking 方言（旧实现只看 llm_provider 字符串，把这个缺口固化成了预期行为）。"""
    captured: dict = {}

    def fake_post(url, **kw):
        captured["payload"] = kw.get("json") or {}
        return _CapResp()

    # 不 monkeypatch llm_client._endpoint：走真实 settings.llm_endpoint 解析链，
    # 复现「只配 DEEPSEEK_API_KEY、不配 LLM_PROVIDER」的部署形态。
    monkeypatch.setattr(settings, "llm_provider", "")
    monkeypatch.setattr(settings, "deepseek_api_key", "sk-test-only")
    monkeypatch.setattr(settings, "minimax_api_key", "")
    monkeypatch.setattr(settings, "llm_base_url", "")
    monkeypatch.setattr(settings, "llm_api_key", "")
    monkeypatch.setattr(settings, "llm_thinking_supported", "auto")
    monkeypatch.setattr(settings, "llm_thinking_disabled", False)
    monkeypatch.setattr(llm_client.db, "log_qa", lambda **kw: None)
    monkeypatch.setattr(llm_client.httpx, "post", fake_post)
    assert llm_client._effective_provider() == "deepseek"          # host 反推生效
    llm_client.chat([{"role": "user", "content": "x"}], json_mode=True, module="t")
    assert "thinking" not in captured["payload"]
    # custom 端点（base_url 非 deepseek host）维持下发
    monkeypatch.setattr(settings, "deepseek_api_key", "")
    monkeypatch.setattr(settings, "llm_base_url", "https://ark.cn-beijing.volces.com/api/v3")
    monkeypatch.setattr(settings, "llm_api_key", "k")
    assert llm_client._effective_provider() == "doubao"
    llm_client.chat([{"role": "user", "content": "x"}], json_mode=True, module="t")
    assert captured["payload"].get("thinking") == {"type": "disabled"}


def test_fx3_stream_gate_skips_reasoning_effort_for_unsupported(monkeypatch):
    """修复#3：不支持 thinking 方言的供应商同时跳过 reasoning_effort（同族字段）。"""
    holder: dict = {}

    def fake_stream(method, url, **kw):
        holder["payload"] = kw.get("json") or {}
        return _CapStreamCM(holder)

    monkeypatch.setattr(llm_client, "_endpoint", lambda: ("stub", "k", "stub"))
    monkeypatch.setattr(llm_client.db, "log_qa", lambda **kw: None)
    monkeypatch.setattr(llm_client.httpx, "stream", fake_stream)
    monkeypatch.setattr(settings, "llm_provider", "minimax")
    monkeypatch.setattr(settings, "llm_thinking_supported", "auto")
    list(llm_client.stream_chat([{"role": "user", "content": "q"}],
                                thinking=True, reasoning_effort="low", module="m"))
    assert "thinking" not in holder["payload"]
    assert "reasoning_effort" not in holder["payload"]
    monkeypatch.setattr(settings, "llm_provider", "doubao")
    list(llm_client.stream_chat([{"role": "user", "content": "q"}],
                                thinking=True, reasoning_effort="low", module="m"))
    assert holder["payload"].get("thinking") == {"type": "enabled"}


def test_fx4_zh_fastpath_single_paper_guard():
    """修复#4：多篇直接失去快路径（对抗句式文本规则本身会命中，护栏是关键拦截）。"""
    from app.agents.nodes import router as R
    q = "这两篇的方法是什么"
    orig = settings.zh_fastpath_enabled
    try:
        settings.zh_fastpath_enabled = True
        # 纯文本谓词会放行该句式 → 证明拦截来自单篇护栏而非词表
        assert R._is_fast_question_zh(q) is True
        out2 = R.router_node({"question": q, "paper_ids": ["p1", "p2"]}, config=None)
        assert out2["fast_path"] is False, "多篇必须走 Router LLM/规则兜底，不得判单跳快路径"
        out1 = R.router_node({"question": "缩放因子是怎么取的", "paper_ids": ["p1"]},
                             config=None)
        assert out1["fast_path"] is True, "单篇正样本不受护栏误杀"
    finally:
        settings.zh_fastpath_enabled = orig


def test_fx7_lookup_uses_memory_hits_and_flush(monkeypatch):
    """修复#7：命中不再每 hit 开写事务；flush_hits 批量落库；截断写标记。"""
    from app import answer_cache as AC
    from app import db
    db.init_db()
    key = AC.make_key("fx7 q", ["fp1"], "paper", "auto", "m", False)
    with db.tx() as c:
        c.execute("DELETE FROM answer_cache WHERE key=?", (key,))
    try:
        AC.store(key, {"answer": "A" * 30, "mode": "generative", "claims": [],
                       "guardrails": [], "anchors": {}},
                 question="fx7 q", paper_ids=["fp1"], doc_mode="paper",
                 thinking_effort="auto", model="m", use_memory=False)
        tx_calls: list = []
        orig_tx = db.tx

        def counting_tx():
            tx_calls.append(1)
            return orig_tx()
        monkeypatch.setattr(AC.db, "tx", counting_tx)
        assert AC.lookup(key) is not None
        assert AC.lookup(key) is not None
        assert tx_calls == [], "命中路径零写事务（修复前每 hit 一次 UPDATE 抢写锁）"
        assert AC._hits_pending.get(key) == 2
        monkeypatch.undo()
        assert AC.flush_hits() == 1, "按待落键条数返回（1 键累计 2 次）"
        row = db.query("SELECT hits FROM answer_cache WHERE key=?", (key,))[0]
        assert row["hits"] == 2
    finally:
        with db.tx() as c:
            c.execute("DELETE FROM answer_cache WHERE key=?", (key,))
        AC._hits_pending.clear()


def test_fx7_truncation_is_marked_not_silent():
    """修复#7：answer 超 8000 截断时 guardrails 带 answer_cache_truncated:answer 标记。"""
    from app import answer_cache as AC
    from app import db
    db.init_db()
    key = AC.make_key("fx7t q", ["fp2"], "paper", "auto", "m", False)
    with db.tx() as c:
        c.execute("DELETE FROM answer_cache WHERE key=?", (key,))
    try:
        AC.store(key, {"answer": "长" * 9000, "mode": "generative", "claims": [],
                       "guardrails": [], "anchors": {}},
                 question="fx7t q", paper_ids=["fp2"], doc_mode="paper",
                 thinking_effort="auto", model="m", use_memory=False)
        hit = AC.lookup(key)
        assert hit is not None
        assert "answer_cache_truncated:answer" in hit["guardrails"], \
            "截断必须显式标记（回放长答案不完整的诚实呈现）"
    finally:
        AC.reset_stats()


def test_fx9_httppool_reuse_and_close(monkeypatch):
    """修复#9：共享 client 单例复用、close_shared 后重建、limits 配置存在。"""
    from app import httppool
    a = httppool.get()
    b = httppool.get()
    assert a is b, "同一进程内共享一个连接池 client"
    assert a._transport is not None
    httppool.close_shared()
    c = httppool.get()
    assert c is not a, "close_shared 后懒建全新 client（不复活已关闭对象）"
    assert c is httppool.get()


def test_fx9_pool_shim_patch_surface_unchanged(monkeypatch):
    """修复#9：`llm_client.httpx.post/stream` 的 monkeypatch 面保持（既有测试零改动前提）。"""
    assert callable(llm_client.httpx.post)
    assert callable(llm_client.httpx.stream)
    # 异常/工具类属性透传真实 httpx（重试判定依赖）
    import httpx as _real
    assert llm_client.httpx.HTTPStatusError is _real.HTTPStatusError
    assert llm_client.httpx.TimeoutException is _real.TimeoutException
    assert llm_client.httpx.TransportError is _real.TransportError
    assert llm_client.httpx.Timeout is _real.Timeout












