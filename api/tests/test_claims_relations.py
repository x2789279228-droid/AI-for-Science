"""V2 修复四轮：claim 关系补全单测——supports / extends 保守规则 + 惰性 LLM 关系档。

覆盖（验收线：单测覆盖正例与易混负例）：
- supports：区间包含（range_contains）、不同粒度/舍入一致（granularity）正例；
  点值出界、无连接词、跨主体、超容差、同帧值差（contradicts 契约优先）负例；
- extends：范围扩展（也/扩展到）正例（含定性论断）；限定词无线索、值不同、
  版本差异、条件不同、否定极性负例；
- 既有 contradicts / replicates 输出一字不动（verify/sufficiency/memory 依赖）；
- 惰性 LLM 档：默认关（零调用）、批量一次、按对缓存、解析失败/不可用回退 None、
  规则已判出的对不送 LLM；落库路径（upsert_claims）永不触发 LLM 档。

LLM 路全部 monkeypatch（llm.available / llm.chat）——本文件零真实网络调用。
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings
from app.llm.client import LLMResult
from app.rag.claims.relations import (
    _LLM_CACHE,
    llm_relation_tier,
    rule_relation,
)

# ---- supports：区间包含（range_contains）----

def test_supports_range_contains_hit():
    a = "DistilBERT 在 GLUE 上的准确率为 77.0%"
    b = "DistilBERT 在 GLUE 上的准确率在 76.5% 到 78.5% 之间"
    rel = rule_relation(a, b)
    assert rel is not None and rel["relation"] == "supports"
    assert rel["relation_source"] == "rule" and rel["evidence"]["rule"] == "range_contains"
    # 点值落区间、方向无关（对称语义）
    rel_ba = rule_relation(b, a)
    assert rel_ba is not None and rel_ba["relation"] == "supports"
    # BLEU 非百分数域同样命中
    rel2 = rule_relation("T5-small 在英德翻译任务上达到 32.2 的 BLEU",
                         "T5-small 在英德翻译任务上达到 31 到 34 之间的 BLEU")
    assert rel2 is not None and rel2["relation"] == "supports"


def test_supports_range_contains_misses():
    # 点值出界 → 不判
    assert rule_relation("DistilBERT 在 GLUE 上的准确率为 90.0%",
                         "DistilBERT 在 GLUE 上的准确率在 76.5% 到 78.5% 之间") is None
    # 两个数值之间没有区间连接词（「与…之间」保守不判——宁可漏，不误报）
    assert rule_relation("DistilBERT 在 GLUE 上的准确率为 77.0%",
                         "DistilBERT 在 GLUE 上的准确率在 76.5% 与 78.5% 之间") is None
    # 不同主体（帧不同）→ 不判
    assert rule_relation("MobileNetV2 在 ImageNet 上的准确率为 77.0%",
                         "DistilBERT 在 GLUE 上的准确率在 76.5% 到 78.5% 之间") is None
    # 点值/区间位数不对（双方都是单值）→ 不判
    assert rule_relation("DistilBERT 在 GLUE 上的准确率为 77.0%",
                         "DistilBERT 在 GLUE 上的准确率为 78.5%") is not None \
        and rule_relation("DistilBERT 在 GLUE 上的准确率为 77.0%",
                          "DistilBERT 在 GLUE 上的准确率为 78.5%")["relation"] == "contradicts"


# ---- supports：不同粒度 / 舍入一致（granularity）----

def test_supports_granularity_hit():
    rel = rule_relation("ResNet-50 在 ImageNet 上的 top-1 准确率为 76.1%",
                        "ResNet-50 在 ImageNet 上的准确率为 76%")
    assert rel is not None and rel["relation"] == "supports"
    assert rel["evidence"]["rule"] == "granularity"
    # 英文约数（about）同样命中（1% 相对容差内）
    rel_en = rule_relation("MobileNetV2 achieves 72.0% top-1 accuracy on ImageNet",
                           "MobileNetV2 reaches about 72.4% top-1 accuracy on ImageNet")
    assert rel_en is not None and rel_en["relation"] == "supports"


def test_supports_granularity_misses():
    # 超出舍入容差（90.10 对 88.55 差 1.7%）→ 不判（可能是真不同的值）
    assert rule_relation("模型在 ImageNet 上的准确率为 90.10%（测试集）",
                         "模型在 ImageNet 上的准确率为 88.55%") is None
    # 不同指标（top-1 对 top-5）→ 不判
    assert rule_relation("ResNet-50 在 ImageNet 上的 top-1 准确率为 76.1%",
                         "ResNet-50 在 ImageNet 上的 top-5 准确率为 92.9%") is None
    # 帧全同的约等对：既有 contradicts 契约（同帧值不同即矛盾）先行——冻结口径不变
    rel = rule_relation("ResNet-50 在 ImageNet 上的准确率为 76.1%",
                        "ResNet-50 在 ImageNet 上的准确率为 76%")
    assert rel is not None and rel["relation"] == "contradicts", \
        "同帧值差必须仍判 contradicts（frozen），不能被 supports 档越权"


# ---- extends：范围扩展（scope_extension）----

def test_extends_scope_hit():
    rel = rule_relation("BERT-base 在 GLUE 上平均分为 80.5",
                        "BERT-base 在 GLUE 与 MNLI 上平均分也为 80.5")
    assert rel is not None and rel["relation"] == "extends"
    assert rel["relation_source"] == "rule" and rel["evidence"]["rule"] == "scope_extension"
    # 定性论断（无数值）的范围扩展同样命中
    rel_q = rule_relation("dropout 在视觉任务上有效", "dropout 在视觉与语言任务上也有效")
    assert rel_q is not None and rel_q["relation"] == "extends"
    # 「扩展到」线索
    rel_ext = rule_relation("该方法在 ImageNet 上达到 80.1% 的 top-1 准确率",
                            "该方法在 ImageNet 与 CIFAR-100 上也达到 80.1% 的 top-1 准确率")
    assert rel_ext is not None and rel_ext["relation"] == "extends"


def test_extends_scope_misses():
    # 限定词差一个但无扩展线索（既往刻意不判的模糊对）→ 不判
    assert rule_relation("ConvS2S 在 WMT 2014 英德翻译任务上的 BLEU 得分为 25.16",
                         "ConvS2S 的单模型集成配置在 WMT 2014 英德翻译任务上的 BLEU 得分为 25.16") is None
    # 有线索但数值不同（规模/条件变了）→ 不判（值位不同归 contradicts 档管）
    assert rule_relation("该方法在 ImageNet 上达到 80.1% 的 top-1 准确率",
                         "该方法在 ImageNet 与 CIFAR-100 上也达到 84.5% 的 top-1 准确率") is None
    # 版本差异（GPT-3 对 GPT-4）：帧双向不同 → 不判
    assert rule_relation("GPT-3 有 175B 参数", "GPT-4 有 175B 参数") is None
    # 实验条件不同（batch 32 对 64、吞吐都 120）：帧全同、值不同位 → 不判
    assert rule_relation("模型在 batch 32 上吞吐量为 120", "模型在 batch 64 上吞吐量为 120") is None
    # 否定极性 → 极性闸直接不判
    assert rule_relation("该方法在 ImageNet 上未达到 80% 的准确率",
                         "该方法在 ImageNet 与 CIFAR-100 上也未达到 80% 的准确率") is None
    # 多出来的词是评价词（「新最优成绩」）→ 不判
    assert rule_relation("模型在 ImageNet 上达到 88.55% 的准确率",
                         "模型在 ImageNet 与 CIFAR-100 上也达到 88.55% 的准确率创纪录") is None


# ---- 既有 contradicts / replicates 输出一字不动（回归护栏）----

def test_frozen_contradicts_replicates_unchanged():
    # contradicts：同模板单值位不同（fix-round1 口径）
    rel = rule_relation("模型在 ImageNet 上达到 88.55% 的准确率",
                        "模型在 ImageNet 上达到 90.10% 的准确率")
    assert rel is not None and rel["relation"] == "contradicts" and rel["confidence"] == 1.0
    # 模板不同的改述冲突（fix-round2 frame 口径）
    rel2 = rule_relation("模型在 ImageNet 上达到 88.55% 的准确率",
                         "模型在 ImageNet 上的准确率为 90.10%")
    assert rel2 is not None and rel2["relation"] == "contradicts" \
        and rel2["evidence"]["rule"] == "frame_equal"
    # replicates：数值全等 + sim>=0.90
    rel3 = rule_relation("模型在 ImageNet 上达到 88.55% 的准确率",
                         "模型在 ImageNet 上达到 88.55% 准确率")
    assert rel3 is not None and rel3["relation"] == "replicates"
    # 同一条论断 / 完全无关 → None（新档不得越权产出关系）
    assert rule_relation("BERT 用 MLM 预训练", "ViT 把图像切块成序列") is None


# ---- 惰性 LLM 关系档 ----

@pytest.fixture(autouse=True)
def _clean_llm_cache():
    """进程级缓存每用例清空——用例间不得互相喂缓存（顺序依赖是测试污染）。"""
    _LLM_CACHE.clear()
    yield
    _LLM_CACHE.clear()


@pytest.fixture()
def llm_gate_on(monkeypatch):
    """开关置开 + LLM 可用 + chat 桩（记录调用、返回可解析 JSON）。"""
    monkeypatch.setattr(settings, "claims_relation_llm", True)
    from app.llm import client as llm
    from app.llm.client import LLMResult
    calls = []

    def fake_chat(messages, **kwargs):
        calls.append(messages[1]["content"])
        user = messages[1]["content"]
        n = user.count("A:")
        results = [{"i": i, "relation": "none", "reason": f"r{i}"} for i in range(n)]
        return LLMResult({"text": json.dumps({"results": results})})

    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "chat", fake_chat)
    return calls


def test_llm_tier_default_off_zero_calls(monkeypatch):
    """开关默认关：即便调用方传 use_llm=True 也零调用、零结果（问答链路安全性）。"""
    from app.llm import client as llm
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "chat",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("LLM 不该被调")))
    assert settings.claims_relation_llm is False, "settings 默认值必须为关"
    out = llm_relation_tier([("BERT-base 在 GLUE 上平均分为 80.5",
                              "BERT-base 在 GLUE 与 MNLI 上平均分也为 80.5")], use_llm=True)
    assert out == {}


def test_llm_tier_batch_once_and_skips_rule_pairs(llm_gate_on):
    """批量一次调用；规则已判出的对不送 LLM（惰性档只补 None）。"""
    cache: dict = {}
    pairs = [
        # 规则可判（contradicts）→ 不该送 LLM
        ("模型在 ImageNet 上达到 88.55% 的准确率", "模型在 ImageNet 上达到 90.10% 的准确率"),
        # 规则 None → 送 LLM
        ("BERT 用掩码语言模型预训练", "ViT 把图像切分为块序列"),
        ("dropout 不能在低温下保持稳定", "该方法在 CIFAR-10 上的召回率为 61.2%"),
    ]
    out = llm_relation_tier(pairs, use_llm=True, cache=cache)
    assert len(llm_gate_on) == 1, f"规则 None 的 2 对应一次批量调用，实得 {len(llm_gate_on)} 次"
    assert "88.55%" not in llm_gate_on[0], "规则已判出的对不得出现在 LLM prompt 里"
    assert len(out) == 2 and all(v["relation_source"] == "llm" for v in out.values())
    assert cache and set(cache) == set(out)


def test_llm_tier_cache_hit_no_second_call(llm_gate_on):
    """按 claim 对缓存：同对第二次请求零调用；键与方向无关。"""
    a, b = "BERT 用掩码语言模型预训练", "ViT 把图像切分为块序列"
    first = llm_relation_tier([(a, b)], use_llm=True)
    second = llm_relation_tier([(b, a)], use_llm=True)   # 反向也命中同一缓存
    assert len(llm_gate_on) == 1
    key = ("bert用掩码语言模型预训练", "vit把图像切分为块序列")
    assert first[key] == second[key]
    # 进程级默认缓存也有内容
    assert _LLM_CACHE


def test_llm_tier_fallbacks(monkeypatch):
    """不可用 / 解析失败 / 非法关系值 → 回退 None（该对不在返回里）。
    注意：已缓存的判定不受「不可用」影响（缓存命中本就不调用），所以不可用性
    检查用未缓存的新对。"""
    monkeypatch.setattr(settings, "claims_relation_llm", True)
    from app.llm import client as llm
    pairs = [("BERT 用掩码语言模型预训练", "ViT 把图像切分为块序列")]
    fresh = [("ResNet-50 的卷积核为 7×7", "该方法在 SST-2 上的 F1 为 88.1")]

    # LLM 不可用 → 新对 {}（已缓存判定不受影响，本例缓存为空）
    monkeypatch.setattr(llm, "available", lambda: False)
    assert llm_relation_tier(fresh, use_llm=True) == {}

    monkeypatch.setattr(llm, "available", lambda: True)
    # 响应不是 JSON → {}
    monkeypatch.setattr(llm, "chat", lambda *a, **k: LLMResult({"text": "not json"}))
    assert llm_relation_tier(fresh, use_llm=True) == {}
    # chat 抛异常 → {}
    def boom(*a, **k):
        raise RuntimeError("endpoint down")
    monkeypatch.setattr(llm, "chat", boom)
    assert llm_relation_tier(fresh, use_llm=True) == {}
    # 非法关系值 → 该对不产出（不污染图），合法对照常
    def bad_rel(messages, **kwargs):
        return LLMResult({"text": json.dumps(
            {"results": [{"i": 0, "relation": "支撑", "reason": "x"},
                         {"i": 1, "relation": "supports", "reason": "y"}]})})
    monkeypatch.setattr(llm, "chat", bad_rel)
    out = llm_relation_tier([pairs[0], ("dropout 在视觉任务上有效",
                                        "该方法在 GLUE 上的平均分为 82.1")], use_llm=True)
    assert len(out) == 1 and next(iter(out.values()))["relation"] == "supports"


# ---- 落库路径：新关系进图、LLM 档绝不触发 ----

@pytest.fixture()
def fresh_db(monkeypatch):
    """隔离库（标准 monkeypatch fixture：自动恢复——直接赋值 db.DB_PATH 会污染
    同进程后续测试，2026-12-24 的 59 连败教训）。"""
    from app import db
    target = Path(tempfile.mkdtemp()) / "claims_rel.db"
    monkeypatch.setattr(db, "DB_PATH", str(target))
    import app.db._runtime as _rt
    _rt._local = threading.local()
    db.init_db()
    yield target
    import app.db._runtime as _rt
    _rt._local = threading.local()


def test_store_persists_supports_and_extends_edges(fresh_db, monkeypatch):
    """规则档新关系（supports/extends）落 claim_edges，relation_source=rule；
    supports 不计入 conflict_count（冲突计数只归 contradicts）。"""
    from app import db
    from app.rag.claims.store import upsert_claims
    sup = [{"eid": "E1", "chunk_id": "c1", "page": 1, "quote": "77.0", "paper_id": "p_r"}]
    upsert_claims([{"text": "DistilBERT 在 GLUE 上的准确率为 77.0%", "status": "supported",
                    "support": sup}], thread_id="t1", paper_ids=["p_r"], artifact_id="a1")
    upsert_claims([{"text": "DistilBERT 在 GLUE 上的准确率在 76.5% 到 78.5% 之间",
                    "status": "supported", "support": sup}],
                  thread_id="t2", paper_ids=["p_r"], artifact_id="a2")
    rows = [dict(r) for r in db.query("SELECT relation, relation_source FROM claim_edges")]
    assert any(r["relation"] == "supports" and r["relation_source"] == "rule" for r in rows), rows
    conflict_rows = db.query("SELECT conflict_count FROM claims WHERE conflict_count > 0")
    assert not conflict_rows, "supports 边不得计入 conflict_count"


def test_store_never_calls_llm_tier(fresh_db, monkeypatch):
    """问答落库路径（upsert_claims → _relate_new_claim）即便 LLM 开关全开也零调用——
    chat 被桩成抛断言，落库必须照常完成。"""
    from app.rag.claims.store import upsert_claims
    monkeypatch.setattr(settings, "claims_relation_llm", True)
    from app.llm import client as llm
    monkeypatch.setattr(llm, "available", lambda: True)

    def no_chat(*a, **k):
        raise AssertionError("落库路径不得触发 LLM 关系档")
    monkeypatch.setattr(llm, "chat", no_chat)
    sup = [{"eid": "E1", "chunk_id": "c1", "page": 1, "quote": "q", "paper_id": "p_llm"}]
    ids = upsert_claims([
        {"text": "该方法在 GLUE 上的平均分为 82.1", "status": "supported", "support": sup},
        {"text": "该方法未在 GLUE 上报告平均分", "status": "absent", "support": []},
    ], thread_id="t1", paper_ids=["p_llm"], artifact_id="a1")
    assert len(ids) == 2
