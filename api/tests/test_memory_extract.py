"""模块七 R2：轮末记忆抽取单测（全离线——测试环境无 LLM，规则兜底路径本身即被测对象；
LLM 路用假 chat 测纯函数与来源纪律的确定性复核）。

对应改造清单 §三#4（双路抽取 + 诚实降级）、§2.8（e_refs 双链 / 失败审计）。
2026-12 审查修复（来源纪律）：此前「提问 + 回答」一锅端地抽，线上库里论文结论被记成
「用户提出研究假设」、记忆问答的回答轮末再被抽一遍滚出二阶记忆（53 条事件里 43 条真实
事件绝大多数属于这两类）。下面的回归用例取自线上库的真实形态。
"""
from __future__ import annotations

import json
import time

from app import db
from app.agents import runner
from app.llm import prompts
from app.llm.client import LLMResult
from app.memory import extract, store

# ---------- 规则兜底路径：本人陈述只从用户提问里抽 ----------

def test_rule_extraction_kinds():
    question = ("我假设稀疏化注意力可以将显存降低三成。"
                "实验结果表明该方法在长文本上提速 1.8 倍。"
                "我决定采用 BLEU 作为主要评测指标。"
                "我们的实验数据显示基线被超过了。")
    out = extract.extract_turn(question, "本文提出了一种高效的检索增强问答框架。",
                               conversation_id="r2a", turn=1, thread_id="r2a:1")
    assert out["engine"] == "rule", "无 LLM key → 必须走规则兜底"
    assert out["error"] == ""
    kinds = [e["kind"] for e in out["created"]]
    assert "hypothesis" in kinds and "experiment_result" in kinds and "decision" in kinds
    for e in out["created"]:
        assert e["source"] == "rule", "降级路径 source 必须如实标注 rule"
        assert e["meta"]["origin"] == "user", "出自用户提问的陈述是本人陈述"
        assert e["conversation_id"] == "r2a" and e["turn"] == 1
        assert e["thread_id"] == "r2a:1"
        assert 1 <= e["importance"] <= 10
    # 事件确实入库可查
    rows = store.list_events(conversation_id="r2a")
    assert {r["id"] for r in rows} >= {e["id"] for e in out["created"]}


def test_no_match_creates_nothing():
    out = extract.extract_turn("这篇论文讲什么？", "本文提出了一种高效的检索增强问答框架。",
                               conversation_id="r2b", turn=1)
    assert out["created"] == []
    assert store.list_events(conversation_id="r2b") == []


def test_answer_is_not_a_source_of_own_claims():
    """回归：助手回答里的「我假设 / 我决定 / 我们发现」不得记成用户本人的假设与决定——
    那是回答对旧记忆的复述或对论文的转述（线上库：「用户提出研究假设：稀疏注意力模式能够
    提升长文档的处理效果」出自对 Longformer 论文的回答，用户从未这样说过）。"""
    answer = ("你之前的假设已被推翻。我假设稀疏注意力能把长文本推理的显存占用降低 40%。"
              "我决定采用 BLEU 作为主要评测指标。我们发现稀疏注意力适合长文档。")
    out = extract.extract_turn("我之前的假设现在怎么样了？", answer,
                               conversation_id="r2b2", turn=1, e_refs=[])
    kinds = [e["kind"] for e in out["created"]]
    assert "hypothesis" not in kinds and "decision" not in kinds
    assert out["created"] == [], "记忆问答轮次没有引用任何证据：回答与提问都不该产出事件"


def test_memory_qa_question_without_citations_creates_nothing():
    """回归：记忆问答的回答是旧记忆的复述，轮末再抽一遍就滚出「用户自 2019 年起提出猜想」
    这类二阶记忆。本轮无引用 → 回答不进抽取；提问是询问句 → 不产事件。"""
    memory_answer = ("以下是你记忆时间线中的相关记录：\n- [M1] 用户自2019年起提出猜想："
                     "稀疏注意力模式能够助力长文档处理。（当前状态：已支持）")
    out = extract.extract_turn("我之前的假设现在怎么样了？", memory_answer,
                               conversation_id="r2b3", turn=1, e_refs=[])
    assert out["created"] == []


def test_interrogative_sentence_is_not_a_statement():
    """「我们的实验结果显示显存降了多少？」是在问，不是在陈述自己的实验结果。"""
    out = extract.extract_turn("我们的实验结果显示显存降了多少？", "",
                               conversation_id="r2b4", turn=1)
    assert out["created"] == []


def test_preference_without_first_person_still_own():
    out = extract.extract_turn("请一直用中文回答。", "", conversation_id="r2b5", turn=1)
    assert [e["kind"] for e in out["created"]] == ["preference"]
    assert out["created"][0]["meta"]["origin"] == "user"


def test_meta_e_refs_dual_chain():
    out = extract.extract_turn("为什么选它？我假设瓶颈在索引层。", "",
                               conversation_id="r2c", turn=2, user_id="u_r2c",
                               e_refs=["E2", "E5"])
    assert out["created"], "规则兜底应命中"
    for e in out["created"]:
        assert e["meta"]["e_refs"] == ["E2", "E5"], "M#↔E# 双链映射必须入 meta"


def test_rule_cap_per_turn():
    long_question = "。".join(f"我假设编号{i}的方案可行" for i in range(12)) + "。"
    out = extract.extract_turn(long_question, "", conversation_id="r2d", turn=1)
    assert len(out["created"]) <= extract._MAX_EVENTS_PER_TURN


# ---------- 文献摘录（origin=literature）：回答里的论文结论，须有被引用的证据 ----------

def test_literature_notes_require_cited_evidence():
    answer = ("实验结果表明稀疏注意力显存占用下降 38% [E2]。"
              "研究表明该方法适合长文档 [E3]。")
    q = "Longformer 的实验结果如何？"
    out = extract.extract_turn(q, answer, conversation_id="r2lit", turn=1, user_id="u_lit",
                               e_refs=["E2", "E3"])
    notes = out["created"]
    assert notes, "本轮有引用 → 回答里的结论句应记为文献摘录"
    assert all(e["meta"]["origin"] == "literature" for e in notes)
    assert all(e["kind"] in ("finding", "experiment_result") for e in notes)
    assert all(e["meta"]["e_refs"] == ["E2", "E3"] for e in notes), "规则路：回落为本轮全部被引用 E#"
    assert all("[E" not in e["content"] for e in notes), "E# 是轮内编号，摘录正文不留引用标记"
    # 没有任何引用（拒答 / 记忆问答 / 无引用的抽取式）→ 不从回答里抽
    out2 = extract.extract_turn(q, answer, conversation_id="r2lit2", turn=1, user_id="u_lit",
                                e_refs=[])
    assert out2["created"] == []


def test_literature_notes_near_duplicate_skipped():
    answer = "研究表明 BigBird 通过理论分析证明稀疏 Transformer 是序列函数的通用逼近器 [E1]。"
    a = extract.extract_turn("BigBird 的结论？", answer, conversation_id="r2nd1", turn=1,
                             user_id="u_nd", e_refs=["E1"])
    paraphrase = ("研究表明 BigBird（2020）通过理论分析证明，"
                  "稀疏 Transformer 是序列函数的通用近似器 [E1]。")
    b = extract.extract_turn("BigBird 证明了什么？", paraphrase, conversation_id="r2nd2",
                             turn=1, user_id="u_nd", e_refs=["E1"])
    assert a["created"] and b["created"] == [], "同一结论换个说法再问一次不应重复入库"


def test_exact_duplicate_across_conversations_skipped():
    q = "我假设去重规则生效"
    a = extract.extract_turn(q, "", conversation_id="r2d1", turn=1, user_id="u_dd")
    b = extract.extract_turn(q, "", conversation_id="r2d2", turn=1, user_id="u_dd")
    assert a["created"] and b["created"] == [], "跨会话复述同一句话不重复入库"
    store.supersede_event(a["created"][0]["id"], why="测试终态")
    c = extract.extract_turn(q, "", conversation_id="r2d3", turn=1, user_id="u_dd")
    assert len(c["created"]) == 1, "原假设已被取代后再次提出 → 新事件"


# ---------- LLM 路：解析器（离线环境直接测纯函数） ----------

def test_parse_llm_payload_tolerant():
    text = '```json\n{"events": [{"kind": "hypothesis", "content": "假设 X", ' \
           '"subject": "X", "entities": ["A", "B"], "importance": 8.0}, ' \
           '{"kind": "bad_kind", "content": "应被丢弃"}, ' \
           '{"kind": "finding", "content": ""}, ' \
           '{"kind": "topic", "content": "主题", "importance": 99}]}\n```'
    out = extract._parse_llm_payload(text)
    assert [e["kind"] for e in out] == ["hypothesis", "topic"]
    assert out[0]["importance"] == 8
    assert out[1]["importance"] == 5, "非法 importance 回落默认 5"
    # origin 缺失 → 按 kind 推断（假设 → user；结论 / 实验 → literature）
    assert out[0]["origin"] == "user" and out[1]["origin"] == "user"
    assert extract._parse_llm_payload("没有 json") == []
    assert extract._parse_llm_payload('{"events": "不是列表"}') == []
    lit = extract._parse_llm_payload(
        '{"events": [{"origin": "bogus", "kind": "finding", "content": "x", "e_refs": ["E3"]}]}')
    assert lit[0]["origin"] == "literature" and lit[0]["e_refs"] == ["E3"]


def _fake_llm(monkeypatch, events: list[dict]) -> list[str]:
    """LLM 可用 + 假 chat；返回每次收到的 user 消息（断言「无引用时不送回答」用）。"""
    seen: list[str] = []

    def chat(messages, **_k):
        seen.append(messages[1]["content"])
        return LLMResult({"text": json.dumps({"events": events}, ensure_ascii=False)})

    monkeypatch.setattr(extract.llm, "available", lambda: True)
    monkeypatch.setattr(extract.llm, "chat", chat)
    return seen


def test_llm_paper_claim_labelled_user_hypothesis_is_dropped(monkeypatch):
    """回归：抽取器把论文结论自报成 user 假设（线上库实证）→ 确定性复核丢弃；
    文献摘录的 e_refs 只认本轮被引用过的 E#。"""
    _fake_llm(monkeypatch, [
        {"origin": "user", "kind": "hypothesis", "importance": 7,
         "content": "用户提出研究假设：稀疏注意力模式能够提升长文档的处理效果"},
        {"origin": "literature", "kind": "finding", "importance": 6,
         "content": "Longformer 的稀疏注意力可随序列长度线性扩展 [E3]", "e_refs": ["E3"]},
        {"origin": "literature", "kind": "finding", "importance": 6,
         "content": "BigBird 证明稀疏 Transformer 是通用逼近器", "e_refs": ["E9"]},
    ])
    out = extract.extract_turn("Longformer 的注意力机制是怎么设计的？", "…… [E3]",
                               conversation_id="r2llm", turn=1, user_id="u_llm",
                               e_refs=["E2", "E3"])
    assert out["engine"] == "llm" and out["error"] == ""
    pairs = [(e["meta"]["origin"], e["kind"]) for e in out["created"]]
    assert ("user", "hypothesis") not in pairs, "论文结论不是用户假设"
    assert pairs == [("literature", "finding"), ("literature", "finding")]
    assert [e["meta"]["e_refs"] for e in out["created"]] == [["E3"], ["E2", "E3"]]
    assert "[E3]" not in out["created"][0]["content"]


def test_llm_user_statement_kept_as_own(monkeypatch):
    _fake_llm(monkeypatch, [
        {"kind": "hypothesis", "importance": 7,
         "content": "我假设稀疏注意力可以把长文本推理的显存占用降低 40%"},
        {"kind": "preference", "importance": 8, "content": "以后回答都用中文"},
    ])
    out = extract.extract_turn(
        "我假设稀疏注意力可以把长文本推理的显存占用降低 40%，帮我找相关论文。以后回答都用中文。",
        "", conversation_id="r2llm2", turn=1, user_id="u_llm", e_refs=["E1"])
    assert [(e["kind"], e["meta"]["origin"]) for e in out["created"]] == \
        [("hypothesis", "user"), ("preference", "user")]
    assert all(e["meta"]["e_refs"] == ["E1"] for e in out["created"])


def test_asking_about_hypothesis_is_not_proposing_one(monkeypatch):
    """「我之前的假设现在怎么样了？」是询问——抽取器借提问里的词编出一条新假设（线上库：
    「用户自 2019 年起提出猜想」滚了三代）→ 内容大半不在用户话里，丢弃。"""
    _fake_llm(monkeypatch, [
        {"origin": "user", "kind": "hypothesis", "importance": 7,
         "content": "用户假设稀疏注意力能把长文本推理的显存占用降低 40%"}])
    out = extract.extract_turn("我之前关于稀疏注意力的假设现在怎么样了？", "",
                               conversation_id="r2llm3", turn=1, user_id="u_llm")
    assert out["created"] == []


def test_llm_own_finding_not_grounded_becomes_literature(monkeypatch):
    """用户没说过的话不能算本人的实验 / 结论；但它若出自有引用的回答，降为文献摘录。"""
    _fake_llm(monkeypatch, [
        {"origin": "user", "kind": "experiment_result", "importance": 8,
         "content": "Longformer 在 text8 字符级语言建模上取得当时最优结果", "e_refs": []}])
    out = extract.extract_turn("Longformer 的效果怎么样？", "…… [E4]",
                               conversation_id="r2llm4", turn=1, user_id="u_llm", e_refs=["E4"])
    assert [(e["kind"], e["meta"]["origin"], e["meta"]["e_refs"]) for e in out["created"]] == \
        [("experiment_result", "literature", ["E4"])]


def test_answer_not_sent_to_llm_without_citations(monkeypatch):
    seen = _fake_llm(monkeypatch, [])
    extract.extract_turn("这篇论文讲什么？", "回答正文", conversation_id="r2llm5", turn=1,
                         user_id="u_llm", e_refs=[])
    assert "<answer>" not in seen[0], "无引用 → 回答不进模型"
    extract.extract_turn("这篇论文讲什么？", "回答正文", conversation_id="r2llm6", turn=1,
                         user_id="u_llm", e_refs=["E1"])
    assert "<answer>" in seen[1] and "<cited_eids>E1</cited_eids>" in seen[1]


# ---------- 失败安全（清单 §2.8：抽取失败绝不影响问答闭环） ----------

def test_extract_never_raises_and_audits(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr(store, "add_event", boom)
    out = extract.extract_turn("我假设会失败。", "", conversation_id="r2e", turn=1,
                               user_id="u_boom")
    assert out["error"].startswith("RuntimeError")
    rows = db.query("SELECT guardrail FROM qa_logs WHERE guardrail LIKE 'memory_extract_error%'")
    assert rows, "失败必须落 qa_logs 审计"


# ---------- runner 钩子（done 之后 daemon 线程） ----------

def _wait_events(conv: str) -> list[dict]:
    deadline = time.time() + 8
    events: list[dict] = []
    while time.time() < deadline:
        events = store.list_events(conversation_id=conv)
        if events:
            break
        time.sleep(0.1)
    return events


def test_runner_hook_spawns_and_writes():
    conv = "r2hook"
    runner._spawn_memory_extraction(
        {"answer": "相关论文见证据。", "anchors": {"E1": {"page": 1}, "E2": {"page": 2}},
         "claims": [{"text": "t", "status": "supported", "support": [{"eid": "E2"}]}]},
        "我假设钩子在 done 之后运行。", f"{conv}:1", conv, 1)
    events = _wait_events(conv)
    assert events, "钩子必须异步产出记忆事件"
    assert events[0]["thread_id"] == f"{conv}:1"
    assert events[0]["meta"]["e_refs"] == ["E2"], "e_refs 只记本轮被引用的 E#（看过 ≠ 引用了）"


# ---------- prompt 版本化（进审计台账） ----------

def test_memory_extract_prompt_versioned():
    cat = {c["module"]: c for c in prompts.catalog()}
    assert "memory_extract" in cat, "记忆抽取 prompt 必须入审计目录"
    assert cat["memory_extract"]["version"] == "1.1.0"
    assert "default" in cat["memory_extract"]["slots"]
    p = prompts.get_prompt("memory_extract", "system_extract")
    assert p is not None and p.version == "1.1.0"
    assert 'origin="user"' in p.text and 'origin="literature"' in p.text, \
        "抽取 prompt 必须交代来源纪律"


# ---------- r9：A/B 公平性——use_memory=false 时整条链关闭 ----------

def test_runner_hook_skips_when_use_memory_false():
    """无记忆口径 = 完全不写入（否则旧系统轮次污染记忆池，A/B 不公平）。"""
    conv = "r9_nomem"
    runner._spawn_memory_extraction(
        {"answer": "我假设这轮不该被抽取入库。", "anchors": {}},
        "测试", f"{conv}:1", conv, 1, use_memory=False)
    time.sleep(1.2)                                   # 给假想的 daemon 线程留时间
    assert store.list_events(conversation_id=conv) == [], "关闭口径下不得写入任何记忆"


def test_runner_hook_writes_when_use_memory_true():
    conv = "r9_mem"
    runner._spawn_memory_extraction(
        {"answer": "相关论文见证据。", "anchors": {}},
        "我假设开启口径正常写入。", f"{conv}:1", conv, 1, use_memory=True)
    events = _wait_events(conv)
    assert events, "开启口径必须照常写入"
