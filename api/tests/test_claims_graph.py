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


# ---- F1 保守冲突规则（模板相同 + 单数值位不同）----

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
        # 改了措辞（模板不同）→ 不产 contradicts
        ("模型在 ImageNet 上达到 88.55% 的准确率", "模型在 ImageNet 上的准确率为 90.10%"),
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
    # sim_conflict 参数保留但不再开启旧宽松口径：改述模板不同 → 不判 contradicts
    rel_old = rule_relation("模型在 ImageNet 上的准确率为 10%",
                            "模型在 ImageNet 上准确率达到 20%", sim_conflict=0.70)
    assert not (rel_old and rel_old["relation"] == "contradicts")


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
