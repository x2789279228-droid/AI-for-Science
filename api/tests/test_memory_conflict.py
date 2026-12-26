"""V8 记忆冲突治理单测（确定性层，0 次 LLM）。

验收口径（纵向拓展方针 V8）：
- 同主体同指标数值不一致 → 记忆×论断 contradicts（双方文本+M#/E# 定位+origin）；
- 改述/数值相同不误报；无冲突路径零开销；
- 事件 origin（user/literature）随冲突如实入册——「用户决定 vs 论文结论」的
  区分依据，不静默取一边。

修复四轮新增：
- memory_qa 路径的时间线内部矛盾并列（缺口③小步版）：graph 已有的 refutes/supersedes
  边在记忆问答回答里显式点名，guardrail memory_timeline_conflict:n；
- runner._push_success 透传 final.memory_conflicts（此前 SSE 边界漏发，前端徽标永假）。
"""
from __future__ import annotations

import queue
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.memory.conflict import detect_memory_conflicts


def _ev(content: str, *, origin: str = "user", eid: str = "M1") -> dict:
    return {"id": eid, "content": content, "origin": origin,
            "t_valid_from": 1700000000.0, "ts": 1700000000.0}


def _claim(text: str, eid: str = "E1") -> dict:
    return {"text": text, "status": "supported",
            "support": [{"eid": eid, "chunk_id": "c1", "page": 5, "quote": "q"}]}


# ---------- memory_qa 路径的时间线内部矛盾（缺口③小步版） ----------

# 记忆种子挂在默认用户 local 上（responder / retrieve 的口径）——会话前缀 mcq_，
# 用完即清，不往共享测试库留假设
_CONV = "mcq"
_DAY = 86400.0
_T0 = 1_760_000_000.0     # 固定基准（只影响「N 天前」文案，不影响判定）


@pytest.fixture()
def _mem_seeds():
    from app import db

    yield
    with db.tx() as c:
        ids = [r["id"] for r in c.execute(
            "SELECT id FROM memory_events WHERE conversation_id LIKE ?", (f"{_CONV}%",))]
        for i in ids:
            c.execute("DELETE FROM memory_edges WHERE src=? OR dst=?", (i, i))
        c.execute("DELETE FROM memory_events WHERE conversation_id LIKE ?", (f"{_CONV}%",))


def _seed(kind: str, content: str, day: float, conv: str) -> dict:
    from app.memory import store

    return store.add_event(kind, content, user_id="local", conversation_id=f"{_CONV}{conv}",
                           turn=1, thread_id=f"{_CONV}{conv}:1", importance=7,
                           ts=_T0 + day * _DAY, source="rule", meta={"origin": "user"})


def _state(question: str) -> dict:
    from app.agents.nodes import responder_node

    return responder_node({"question": question, "intent": {"type": "qa_single", "language": "zh"},
                           "agent": "reader", "doc_mode": "paper", "use_memory": True,
                           "evidence": [], "retries": 0})


def test_memory_qa_path_surfaces_timeline_conflict(_mem_seeds, monkeypatch):
    """缺口③小步版：时间线两条事件互相反驳时，记忆问答不得都按「当前为真」陈述——
    确定性后缀并列双方（[M#] 可点回放），guardrail memory_timeline_conflict:n。"""
    from app.llm import client as llm

    monkeypatch.setattr(llm, "available", lambda *a, **k: False)
    old = _seed("hypothesis", "我假设方法A能把长文本显存占用降低40%", -10, "a")
    new = _seed("hypothesis", "复现实验推翻了方法A降低40%显存的假设：实测仅12%",
                -5, "b")
    from app.memory.graph import link_event, timeline_conflicts

    link_event(new["id"], user_id="local")     # 反驳标记 → refutes 边（新→旧）
    out = _state("我之前关于方法A降低显存占用的假设现在怎么样了？")
    assert "memory_qa_path" in out["guardrails"]
    assert "memory_timeline_conflict:1" in out["guardrails"]
    ans = out["answer"]
    assert "[M1]" in ans and "[M2]" in ans, "并列双方必须都带可回放的 M# 引用"
    assert "相互矛盾" in ans
    conflicts = [(p["src"], p["dst"]) for p in timeline_conflicts([old["id"], new["id"]])]
    assert (new["id"], old["id"]) in conflicts, "refutes 边方向应为 新→旧"


def test_memory_qa_path_without_conflict_has_no_timeline_guardrail(_mem_seeds, monkeypatch):
    from app.llm import client as llm

    monkeypatch.setattr(llm, "available", lambda *a, **k: False)
    _seed("hypothesis", "我假设方法A能把长文本显存占用降低40%", -10, "c")
    _seed("hypothesis", "我假设课程学习能加速小模型收敛", -5, "d")
    out = _state("我之前提出过哪些假设？")
    assert "memory_qa_path" in out["guardrails"]
    assert not any(str(g).startswith("memory_timeline_conflict") for g in out["guardrails"])


def test_timeline_conflicts_only_counts_pairs_within_ids(_mem_seeds):
    """timeline_conflicts 只统计「给定时间线内」的矛盾边：给定 id 集之外的边不混入。"""
    from app.memory.graph import timeline_conflicts

    a = _seed("hypothesis", "我假设方法A能把显存占用降低40%", -10, "e")
    b = _seed("hypothesis", "复现实验推翻了方法A降低40%显存的假设：实测仅12%", -5, "f")
    c = _seed("hypothesis", "我假设方法B能把延迟降低一半", -3, "g")
    from app.memory.graph import link_event

    link_event(b["id"], user_id="local")
    assert timeline_conflicts([a["id"], b["id"]])
    assert timeline_conflicts([c["id"]]) == [], "矛盾边不在给定时间线内 → 不计入"
    assert timeline_conflicts([]) == []


# ---------- runner SSE 边界透传（F7 同类缺口的 V8 余项） ----------

def test_push_success_forwards_memory_conflicts():
    """修复四轮：_push_success 的 final 事件此前漏发 memory_conflicts——responder 产出、
    AgentState 已声明，但 /api/chat 客户端永远收不到结构化冲突对（前端徽标条件
    final.memory_conflicts?.length > 0 永假）。"""
    from app.agents import runner

    q: queue.Queue = queue.Queue()
    pair = {"memory_id": "me_1", "memory_text": "记忆内容", "memory_origin": "user",
            "claim_text": "论断内容", "relation": "contradicts"}
    runner._push_success(q, {"answer": "并列呈现", "mode": "generative",
                             "guardrails": ["memory_conflict:1"], "trace": [],
                             "memory_conflicts": [pair]},
                         "问题", 0.0, "th_mcq", "conv_mcq")
    events: list[tuple[str, dict]] = []
    while True:
        kind, data = q.get(timeout=10)
        events.append((kind, data))
        if kind == "done":
            break
    final = next(d for k, d in events if k == "final")
    assert final["memory_conflicts"] == [pair]
    assert "memory_conflict:1" in final["guardrails"]

    # 无冲突时不产生空键（与 conflicts/sufficiency 同款「有才发」口径）
    q2: queue.Queue = queue.Queue()
    runner._push_success(q2, {"answer": "a", "mode": "generative", "guardrails": [],
                              "trace": []}, "问题", 0.0, "th_mcq2", "conv_mcq2")
    events2: list[tuple[str, dict]] = []
    while True:
        kind, data = q2.get(timeout=10)
        events2.append((kind, data))
        if kind == "done":
            break
    assert "memory_conflicts" not in next(d for k, d in events2 if k == "final")


def test_conflict_detected_with_origin_and_refs():
    # F1：同主体同指标同模板（模板完全相同 + 单数值位不同）才报冲突；
    # 记忆标签「我的实验记录：」被剥除后模板一致。
    evs = [_ev("我的实验记录：方法 A 在 ImageNet 上准确率为 82%")]
    claims = [_claim("方法 A 在 ImageNet 上准确率为 88.55%")]
    out = detect_memory_conflicts(evs, claims)
    assert len(out) == 1
    c = out[0]
    assert c["relation"] == "contradicts" and c["source"] == "rule"
    assert c["memory_origin"] == "user"
    assert c["claim_index"] == 0
    assert c["evidence"]["eid"] == "E1"
    assert c["memory_time"]


def test_paraphrase_same_number_not_conflict():
    evs = [_ev("方法 A 在 ImageNet 上准确率为 88.55%")]
    claims = [_claim("方法 A 在 ImageNet 上准确率为 88.55%")]
    assert detect_memory_conflicts(evs, claims) == []
    # 改述（模板不同、数值相同）同样不报
    evs2 = [_ev("方法 A 在 ImageNet 上达到 88.55% 准确率")]
    claims2 = [_claim("论文报告方法 A 的 ImageNet 准确率为 88.55%")]
    assert detect_memory_conflicts(evs2, claims2) == []


def test_unrelated_memory_and_claim_no_conflict():
    evs = [_ev("我打算下周做消融实验")]
    claims = [_claim("模型达到 88.55% 准确率")]
    assert detect_memory_conflicts(evs, claims) == []


def test_empty_paths_zero_cost():
    assert detect_memory_conflicts([], [_claim("x")]) == []
    assert detect_memory_conflicts([_ev("x")], []) == []


def test_literature_origin_marked():
    # F1 改写旧样例：RoBERTa batch size 不同属于「同实验不同条件」不是冲突；
    # 改成同主体同指标同模板的数值差异 → 冲突；origin=literature 如实入册
    evs = [_ev("文献笔记：RoBERTa 的预训练步数为 500K", origin="literature", eid="M2")]
    claims = [_claim("RoBERTa 的预训练步数为 2M", eid="E2")]
    out = detect_memory_conflicts(evs, claims)
    assert out and out[0]["memory_origin"] == "literature"


def test_cross_entity_is_not_conflict():
    """同实体不同主体（方法 B vs RoBERTa）的数值差异不是冲突（V8 注意事项）。"""
    evs = [_ev("文献笔记：方法 B 的批大小为 256", origin="literature", eid="M2")]
    claims = [_claim("RoBERTa 的批大小为 8K", eid="E2")]
    assert detect_memory_conflicts(evs, claims) == []


def test_first_person_leadin_is_stripped():
    """F6（修复一轮）：记忆是从用户原话抽的，几乎都是「我记录 / 我假设 / 我测得」口吻。
    引导语不剥掉，保守版规则（模板完全相同）对真实记忆永远命不中——G4 金标 13 个
    真冲突检出 0 就是这个原因。"""
    evs = [_ev("我记录 Transformer 在 WMT14 英德上的 BLEU 为 28.4。")]
    claims = [_claim("Transformer 在 WMT14 英德上的 BLEU 为 27.1。")]
    out = detect_memory_conflicts(evs, claims)
    assert len(out) == 1 and out[0]["relation"] == "contradicts"
    # 标签 + 引导语叠加
    evs2 = [_ev("实验记录：我测得推荐模型单次推理延迟为 250 毫秒。")]
    claims2 = [_claim("推荐模型单次推理延迟为 300 毫秒。")]
    assert len(detect_memory_conflicts(evs2, claims2)) == 1


def test_leadin_strip_does_not_rewrite_polarity_or_content():
    from app.memory.conflict import _label_strip

    assert _label_strip("我不认为 dropout 有用") == "我不认为 dropout 有用"   # 否定不动
    assert _label_strip("我用 8 卡训练了 12 小时") == "我用 8 卡训练了 12 小时"  # 非引导动词不动
    assert _label_strip("我记录方法 A 准确率为 82%") == "方法 A 准确率为 82%"
    assert _label_strip("我们发现，批大小不影响收敛。") == "批大小不影响收敛。"
    assert _label_strip("方法 A 准确率为 82%") == "方法 A 准确率为 82%"


# ---------- LLM 语义档（修复四轮收口：规则档模板对不上时的补充） ----------

_MEM_GPU = "我记录：The base models were trained on one machine equipped with 4 NVIDIA P100 GPUs."
_CLAIM_GPU = "All models (including base models) were trained on one machine with 8 NVIDIA P100 GPUs."


def test_llm_tier_catches_paraphrased_paper_claim(monkeypatch):
    """两遍法真跑的形态：论文侧换个说法（equipped with 4 → with 8），规则档模板对不上；
    候选对（已剥引导语）送 LLM 档，判 contradicts 才产出，source 如实标 llm、置信度不编数。"""
    import app.memory.conflict as mc

    sent: list = []

    def fake_tier(pairs, *, use_llm=False, cache=None, gate=None, diag=None):
        sent.append((list(pairs), use_llm, gate, diag))
        return {mc._pair_key(a, b): {"relation": "contradicts", "confidence": None,
                                     "relation_source": "llm", "reason": "GPU 数不同"}
                for a, b in pairs}

    monkeypatch.setattr(mc, "llm_relation_tier", fake_tier)
    monkeypatch.setattr(mc.settings, "memory_conflict_llm", True)
    diag: dict = {}
    out = mc.detect_memory_conflicts([_ev(_MEM_GPU)], [_claim(_CLAIM_GPU)], diag=diag)
    assert len(out) == 1 and out[0]["source"] == "llm" and out[0]["confidence"] is None
    assert out[0]["memory_id"] == "M1" and out[0]["memory_text"] == _MEM_GPU
    assert out[0]["claim_text"] == _CLAIM_GPU and out[0]["evidence"]["eid"] == "E1"
    assert sent == [([("The base models were trained on one machine equipped with 4 NVIDIA P100 GPUs.",
                       _CLAIM_GPU)], True, True, diag)]          # 诊断字典原样透传


def test_llm_tier_only_when_rule_tier_found_nothing(monkeypatch):
    """规则档已检出 → 不送 LLM（不覆盖规则结果）；LLM 档判不出 contradicts → 不产出。"""
    import app.memory.conflict as mc

    calls: list = []
    monkeypatch.setattr(mc, "llm_relation_tier", lambda pairs, **kw: calls.append(list(pairs)) or {})
    monkeypatch.setattr(mc.settings, "memory_conflict_llm", True)
    evs = [_ev("我记录 Transformer 在 WMT14 英德上的 BLEU 为 28.4。")]
    out = mc.detect_memory_conflicts(evs, [_claim("Transformer 在 WMT14 英德上的 BLEU 为 27.1。")])
    assert len(out) == 1 and out[0]["source"] == "rule" and calls == []
    # 规则档判不出、LLM 档也没有结论 → 保持规则档口径（空）
    assert mc.detect_memory_conflicts([_ev(_MEM_GPU)], [_claim(_CLAIM_GPU)]) == []
    assert len(calls) == 1 and calls[0][0][1] == _CLAIM_GPU


def test_llm_tier_switch_off_keeps_rule_tier_only(monkeypatch):
    import app.memory.conflict as mc

    calls: list = []
    monkeypatch.setattr(mc, "llm_relation_tier", lambda pairs, **kw: calls.append(list(pairs)) or {})
    monkeypatch.setattr(mc.settings, "memory_conflict_llm", False)
    assert mc.detect_memory_conflicts([_ev(_MEM_GPU)], [_claim(_CLAIM_GPU)]) == []
    assert calls == []


def test_share_topic_is_a_loose_subject_filter():
    from app.memory.conflict import _share_topic

    assert _share_topic("thebasemodelsweretrainedon8p100", "allmodelsweretrainedononep100")   # 共享 4-gram
    assert _share_topic("roberta使用16k序列训练", "roberta 使用 8k 序列训练")                  # 共享拉丁词
    assert _share_topic("编码器由堆叠的n=6个相同层组成", "编码器由n=12个相同的层堆叠组成")       # 汉字二元组
    # 只是粗筛：同指标不同主体（「批大小」对「批大小」）也会送 LLM，由 LLM 判 none
    assert _share_topic("方法b的批大小为256", "roberta的批大小为8k")
    assert not _share_topic("方法b的批大小为256", "roberta在后期实验中使用8k序列训练")        # 主体指标都不同
    assert not _share_topic("", "x")
