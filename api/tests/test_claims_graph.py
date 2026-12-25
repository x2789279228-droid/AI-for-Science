"""V2 论断级证据图谱单测：抽取归一化 / 去重 / 否定不合并 / 冲突规则 / 存取闭环。

验收口径（纵向拓展方针 V2）：
- 同一 claim 换三种问法 → 1 个节点、3 条 evidence（近似去重）；
- 否定句不合并（polarity 不同绝不并入）；
- 数值不一致 + 同主体同指标 → contradicts 候选（规则口径，relation_source=rule）。
"""
from __future__ import annotations

import sys
import tempfile
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.rag.claims.extract import claim_id_for, normalize_claim_text, polarity_of
from app.rag.claims.relations import rule_relation
from app.rag.claims.store import upsert_claims


def test_normalize_strips_whitespace_and_width():
    assert normalize_claim_text("BERT  有  110M 参数。") == "bert有110m参数"
    assert normalize_claim_text("ＢＥＲＴ base 110M") == normalize_claim_text("bert base 110M")


def test_polarity_negation():
    assert polarity_of("dropout 不能防止过拟合") == "negative"
    assert polarity_of("dropout does not prevent overfitting") == "negative"
    assert polarity_of("dropout 可以防止过拟合") == "positive"
    assert polarity_of("大约 12 小时") == "positive"   # 「不」不在则正


def test_negation_not_merged():
    """同形文本差一个否定词 → 不同 claim id（去重键含 polarity）。"""
    a = claim_id_for("dropout 可以防止过拟合", "")
    b = claim_id_for("dropout 不能防止过拟合", "")
    assert a != b, "否定句绝不并入正句"


def test_claim_id_deterministic():
    assert claim_id_for("同一句话", "paper") == claim_id_for(" 同一句 话 ", "paper")
    assert claim_id_for("同一句话", "paper") != claim_id_for("同一句话", "experiment")


def test_rule_relation_conflict_and_replicate():
    a = "模型在 ImageNet 上达到 88.55% 的准确率"
    b = "模型在 ImageNet 上达到 90.10% 的准确率"   # 同模板单数值位不同
    c = "模型在 ImageNet 上达到 88.55% 准确率"     # 改述（数值相同、模板不同、sim≥0.9）
    rel_ab = rule_relation(a, b)
    rel_ac = rule_relation(a, c)
    assert rel_ab is not None and rel_ab["relation"] == "contradicts"
    assert rel_ab["relation_source"] == "rule"
    assert rel_ac is not None and rel_ac["relation"] == "replicates"
    assert rule_relation(a, a) is None, "同一条论断不产出关系"


def test_rule_relation_unrelated_is_none():
    assert rule_relation("BERT 用 MLM 预训练", "ViT 把图像切块成序列") is None


@pytest.fixture()
def fresh_db(monkeypatch):
    """隔离库（标准 fixture：monkeypatch 保证恢复）——**不能**直接赋值 db.DB_PATH，
    那会污染同进程后续所有测试（2026-12-24 实测 59 连败的根因）。"""
    from app import db
    target = Path(tempfile.mkdtemp()) / "claims.db"
    monkeypatch.setattr(db, "DB_PATH", str(target))
    import app.db._runtime as _rt
    _rt._local = threading.local()
    db.init_db()
    yield target
    import app.db._runtime as _rt
    _rt._local = threading.local()


def test_upsert_three_paraphrases_one_node_three_evidence(fresh_db, monkeypatch):
    """近似改述 → 1 节点 + 3 条 evidence（near 合并），evidence 落稳定 chunk_id。

    近似合并走 embedding 路径（方针 V2：difflib 字符级抓不住 CJK 语序改述，实测
    「总参数量为110m」vs「一共有110m参数」仅 0.686）。测试桩按内容信号（含 110m）
    给同向向量，模拟 embedding 引擎的语义相似；引擎真实质量由 goldset 去重精度
    验收（≥0.95）另行覆盖。"""
    import app.rag.claims.store as st

    def fake_embed(texts):
        return [[1.0, 0.0] if "110m" in t else [0.0, 1.0] for t in texts]

    monkeypatch.setattr(st, "_embed_texts_safe", fake_embed)
    runs = [
        {"text": "BERT base 的总参数量为 110M。", "status": "supported",
         "support": [{"eid": "E1", "chunk_id": "c1", "page": 4,
                      "quote": "110M parameters", "paper_id": "p_bert"}]},
        {"text": "BERT base 的总参数量是 110M。", "status": "supported",
         "support": [{"eid": "E2", "chunk_id": "c2", "page": 4,
                      "quote": "110M", "paper_id": "p_bert"}]},
        {"text": "BERT-Base 一共有 110M 参数。", "status": "supported",
         "support": [{"eid": "E3", "chunk_id": "c3", "page": 8,
                      "quote": "Total Parameters=110M", "paper_id": "p_bert"}]},
    ]
    ids = st.upsert_claims(runs, thread_id="t1", paper_ids=["p_bert"], artifact_id="art_1")
    assert len(set(ids)) == 1, f"三种改述应合并到 1 节点，实得 {len(set(ids))}"
    from app import db
    ev = db.query("SELECT * FROM claim_evidence")
    assert len(ev) == 3, "3 条 evidence"
    assert {dict(r)["chunk_id"] for r in ev} == {"c1", "c2", "c3"}
    aliases = db.query("SELECT * FROM claim_aliases WHERE method='near0.90'")
    assert len(aliases) == 2, "两个改述变体入 alias 账本"


def test_upsert_same_text_dedups_exact(fresh_db):
    run = {"text": "训练用了 8 块 P100。", "status": "supported",
           "support": [{"eid": "E1", "chunk_id": "c1", "page": 7,
                        "quote": "8 NVIDIA P100 GPUs", "paper_id": "p_attn"}]}
    ids1 = upsert_claims([run], thread_id="t1", paper_ids=["p_attn"], artifact_id="art_1")
    ids2 = upsert_claims([run], thread_id="t2", paper_ids=["p_attn"], artifact_id="art_2")
    assert ids1 == ids2, "同文本跨轮去重（exact）"
    from app import db
    n_claims = len(db.query("SELECT * FROM claims"))
    n_ev = len(db.query("SELECT * FROM claim_evidence"))
    assert n_claims == 1 and n_ev == 2, f"1 节点 + 2 条 evidence，实得 {n_claims}/{n_ev}"


def test_unsupported_claim_still_persisted_with_empty_support(fresh_db):
    """无支撑论断也入库（fabrication 风险类是图谱的核心审计对象），support 为空。"""
    ids = upsert_claims([{"text": "未检索到 ViT 的许可证信息。", "status": "absent",
                          "support": []}],
                        thread_id="t1", paper_ids=["p_vit"], artifact_id="art_1")
    assert len(ids) == 1
    from app import db
    row = dict(db.query("SELECT * FROM claims")[0])
    assert row["polarity"] == "negative" or "未检索到" in row["text_norm"]


def test_conflicts_route_not_shadowed(fresh_db):
    """/conflicts 是静态路径，必须先于 /{claim_id} 匹配（2026-12-24 踩过）。"""
    from fastapi.testclient import TestClient
    upsert_claims([{"text": "模型达到 88.55% 准确率", "status": "supported",
                    "support": [{"eid": "E1", "chunk_id": "c1", "page": 1,
                                 "quote": "88.55%", "paper_id": "p_x"}]}],
                  thread_id="t1", paper_ids=["p_x"], artifact_id="a1")
    upsert_claims([{"text": "模型达到 90.10% 准确率", "status": "supported",
                    "support": [{"eid": "E2", "chunk_id": "c2", "page": 1,
                                 "quote": "90.10%", "paper_id": "p_x"}]}],
                  thread_id="t2", paper_ids=["p_x"], artifact_id="a2")
    from app.main import app
    client = TestClient(app)
    r = client.get("/api/claims/conflicts")
    assert r.status_code == 200, f"/conflicts 被 /{{claim_id}} 吃掉：{r.status_code}"
    assert "conflicts" in r.json() and len(r.json()["conflicts"]) == 1


# ---- F5 数值归一 + 极性边界（修前失败：5.0 与 50 同 ID；非常/未来判 negative）----

def test_number_decimal_and_percent_preserved_in_id():
    assert claim_id_for("BLEU 得分为 5.0") != claim_id_for("BLEU 得分为 50")
    assert normalize_claim_text("BLEU 得分为 5.0") != normalize_claim_text("BLEU 得分为 50")
    assert normalize_claim_text("准确率 88.55%") != normalize_claim_text("准确率 88.55")
    assert normalize_claim_text("学习率 0.9，") == "学习率0.9"


def test_polarity_non_negation_words_positive():
    for t in ("该方法非常有效", "未来工作值得关注", "无论数据集大小都适用"):
        assert polarity_of(t) == "positive", t


def test_polarity_english_negation_boundaries():
    for t in ("This method does not use recurrence.", "No significant difference was found.",
              "The model isn't robust.", "Without extra data the result holds."):
        assert polarity_of(t) == "negative", t
    assert polarity_of("The model knows nothing about the note") == "positive"


def test_canonical_number_equivalents():
    from app.rag.claims.extract import canonical_number
    assert canonical_number("5.0") == canonical_number("5")
    assert canonical_number("1,000") == canonical_number("1000")
    assert canonical_number("88.55%") == canonical_number("0.8855")
    assert canonical_number("110M") == canonical_number("110000000")
    assert canonical_number("0.50") == canonical_number("0.5")


def test_claim_id_for_raw_text_polarity():
    a = claim_id_for(normalize_claim_text("dropout does not prevent overfitting"),
                     raw_text="dropout does not prevent overfitting")
    b = claim_id_for(normalize_claim_text("dropout prevents overfitting"),
                     raw_text="dropout prevents overfitting")
    assert a != b


# ---- F1 保守冲突规则（模板相同 + 单数值位不同）；修复二轮放宽：内容词框架 ----

def test_conservative_conflict_rejections():
    pairs = [
        # base/big、BERT_BASE/LARGE、ByteNet/GNMT：不同主体
        ("Transformer base 的参数量为 65M", "Transformer big 的参数量为 213M"),
        ("BERT base 的参数量为 110M", "BERT large 的参数量为 340M"),
        ("ByteNet 在 EN-DE 上达到 23.75 BLEU", "GNMT 在 EN-DE 上达到 24.6 BLEU"),
        # 同主体不同条件（embedding 维度也变）
        ("embedding 64 得到 10M", "embedding 128 得到 12M"),
        # 数值等价（百分号换算）
        ("模型达到 88.55% 准确率", "模型达到 0.8855 准确率"),
        # 极性不同
        ("该方法降低误差 5%", "该方法未降低误差 8%"),
        # 版本/型号差异（数字紧贴字母留在模板）
        ("GPT-3 有 175B 参数", "GPT-4 有 175B 参数"),
        # 同模板数值全等 → 同一条论断
        ("BERT base 的参数量为 110M", "BERT base 的参数量为 110M"),
    ]
    for a, b in pairs:
        rel = rule_relation(a, b)
        assert not (rel and rel["relation"] == "contradicts"), (a, b, rel)


def test_conservative_conflict_accepts_same_template_single_number():
    rel = rule_relation("BERT base 的参数量为 110M", "BERT base 的参数量为 220M")
    assert rel is not None and rel["relation"] == "contradicts"
    assert rel["relation_source"] == "rule"
    rel2 = rule_relation("方法 A 在 ImageNet 上准确率为 82%",
                         "方法 A 在 ImageNet 上准确率为 88.55%")
    assert rel2 is not None and rel2["relation"] == "contradicts"


def test_conservative_conflict_multiple_number_diff_is_condition():
    rel = rule_relation("模型在 batch 32 上训练 10 天", "模型在 batch 64 上训练 20 天")
    assert rel is None, "两个数值位不同 = 条件不同，不判矛盾"


def test_conservative_conflict_paraphrase_same_number_replicates():
    a = "模型在 ImageNet 上达到 88.55% 的准确率"
    b = "模型在 ImageNet 上达到 88.55% 准确率"
    rel = rule_relation(a, b)
    assert rel is not None and rel["relation"] == "replicates"
    # sim_conflict 参数只是签名兼容：给什么值结果都一样（放宽走的是内容词框架，不是相似度）
    x = rule_relation("模型在 ImageNet 上的准确率为 10%", "模型在 ImageNet 上准确率达到 20%",
                      sim_conflict=0.70)
    y = rule_relation("模型在 ImageNet 上的准确率为 10%", "模型在 ImageNet 上准确率达到 20%",
                      sim_conflict=0.99)
    assert x == y


# ---- F5 近似合并极性门控：否定句绝不合并 ----

def test_near_merge_polarity_gate(fresh_db, monkeypatch):
    """向量桩返回完全相同的向量：正反两句必须 2 个节点；同极性改述仍合并。

    变异检查：删掉 store 的 `if pol_other != pol: continue` → 本测试变红。"""
    import app.rag.claims.store as st
    monkeypatch.setattr(st, "_embed_texts_safe",
                        lambda texts: [[1.0, 0.0] for _ in texts])
    sup = [{"eid": "E1", "chunk_id": "c1", "paper_id": "p_bert"}]

    def cl(text: str) -> dict:
        return {"text": text, "status": "supported", "support": sup}

    ids = st.upsert_claims([
        cl("该方法降低了误差"),
        cl("该方法未降低误差"),
        cl("该方法降低了误差数值"),
    ], thread_id="t1", paper_ids=["p_bert"], artifact_id="a1")
    from app import db
    n = db.query("SELECT COUNT(*) n FROM claims")[0]["n"]
    assert n == 2, f"正反两句必须 2 个节点（同极性改述合并），实得 {n}"
    assert ids[0] != ids[1], "否定句绝不合并"
    assert ids[0] == ids[2], "同极性改述仍合并"


def test_near_pool_batch_polarity_gate(fresh_db, monkeypatch):
    """批内（同一 upsert 内）新节点也带极性：同批正反不合并。"""
    import app.rag.claims.store as st
    monkeypatch.setattr(st, "_embed_texts_safe",
                        lambda texts: [[1.0, 0.0] for _ in texts])
    sup = [{"eid": "E1", "chunk_id": "c1", "paper_id": "p_bert"}]
    ids = st.upsert_claims([
        {"text": "The model uses recurrence", "status": "supported", "support": sup},
        {"text": "The model does not use recurrence", "status": "supported",
         "support": sup},
    ], thread_id="t1", paper_ids=["p_bert"], artifact_id="a1")
    assert ids[0] != ids[1], "英文否定（does not）也不得与肯定句合并"
    from app import db
    assert db.query("SELECT COUNT(*) n FROM claims")[0]["n"] == 2


# ---- 修复二轮：模板不同的改述（内容词相同只换一个值）----

def test_reworded_same_content_different_value_is_conflict():
    """模板不同但内容词相同、只换了一个值的改述 → contradicts（置信 0.9）。一轮时这类一律不判，
    G1 召回 0.125；放宽后同主体同指标的不同值才算冲突，限定词不同仍然不判。"""
    rel = rule_relation("模型在 ImageNet 上达到 88.55% 的准确率", "模型在 ImageNet 上的准确率为 90.10%")
    assert rel is not None and rel["relation"] == "contradicts"
    assert rel["relation_source"] == "rule" and rel["evidence"]["rule"] == "frame_equal"
    assert rel["confidence"] == 0.9
    # 中英指标词互换、语序调换
    a = "ResNet-50 在 ImageNet 上的 top-1 准确率是 76.1%。"
    b = "在 ImageNet 上，ResNet-50 取得 78.4% 的 top-1 accuracy。"
    assert (rule_relation(a, b) or {}).get("relation") == "contradicts"
    # 指标名里的数字（Recall@20）不是值：值写在名字前面也一样
    a = "LightGCN 在 Amazon-Book 上的 Recall@20 达到 0.041。"
    b = "LightGCN 在 Amazon-Book 上取得 0.052 的 Recall@20。"
    assert (rule_relation(a, b) or {}).get("relation") == "contradicts"


def test_reworded_conflict_rejections():
    """放宽的边界：多一个限定词、指标不同、只差条件数字、值后面还有数字、单位不同——都不判。"""
    pairs = [
        ("GNMT + RL 在 WMT 2014 上的 BLEU 为 24.6", "GNMT + RL 集成模型在 WMT 2014 上的 BLEU 为 26.3"),
        ("模型在 ImageNet 上的 top-1 准确率为 76.1%", "模型在 ImageNet 上的 top-5 准确率为 92.9%"),
        ("模型在 ImageNet 上的准确率为 76.1%", "模型在 ImageNet 上的 F1 为 82.1"),
        # 只有条件数字不同、值相同（一轮的严格路径会把它判成矛盾——修复二轮补上「不同的必须是值位」）
        ("模型在 batch size=32 时吞吐量为 120", "模型在 batch size=64 时吞吐量为 120"),
        # 值后面还有数字（年份）：最后一个数值不是值，按不冲突处理（宁可漏，不误报）
        ("模型在 ImageNet 上的准确率为 76.1%（2023 年）", "模型在 ImageNet 上的准确率为 78.4%（2023 年）"),
        # 单位不同
        ("模型在训练集上的收敛时间为 3.5 天", "模型在训练集上的收敛时间为 84 小时"),
        ("Whisper-small 的推理延迟为 20 ms", "Whisper-small 的推理延迟为 0.02 秒"),
    ]
    for a, b in pairs:
        rel = rule_relation(a, b)
        assert not (rel and rel["relation"] == "contradicts"), (a, b, rel)


def test_trailing_evaluative_clause_is_conflict():
    """一方在值之后多一段评价（「为单模型维度的新最优成绩」）：多出的内容词都在值之后且含评价词
    → contradicts（置信 0.8）。值之后的从句不含评价词（限定测试集）→ 不判。"""
    a = "big Transformer在WMT 2014英译法翻译任务上取得的BLEU分数为41.0"
    b = "big Transformer在WMT 2014英译法翻译任务上取得的41.8 BLEU分数为单模型维度的新最优成绩"
    rel = rule_relation(a, b)
    assert rel is not None and rel["relation"] == "contradicts"
    assert rel["evidence"]["rule"] == "trailing_eval" and rel["confidence"] == 0.8
    c = "模型在 ImageNet 上的准确率为 90.10%（测试集）"
    d = "模型在 ImageNet 上的准确率为 88.55%"
    assert (rule_relation(c, d) or {}).get("relation") != "contradicts"


def test_number_slots_ignore_partial_decimals_and_metric_names():
    from app.rag.claims.relations import _template_and_numbers
    assert _template_and_numbers("延迟为 0.02s 的方案")[1] == []            # 不再回溯成 0
    assert _template_and_numbers("训练图像数为 1,281,167 张")[1] == ["1281167"]
    assert _template_and_numbers("Recall@20 达到 0.041")[1] == ["0.041"]     # 指标名里的数字不是值
