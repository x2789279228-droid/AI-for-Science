"""V9 译文保真与句级对齐单测（0 次 LLM）。

验收口径（纵向拓展方针 V9）：
- 数字保留 ≥0.98 / 实体 ≥0.95 / 否定 ≥0.90：机器可测的是**检出能力**——
  数字丢失/实体丢失/否定丢失必须报 high 警告（fidelity_ok=False）；
- 警告不阻断交付（format_ok 口径不动）；
- 句级对齐不强行 1:1，多余句落 unmatched，置信度入册；
- 检查 ≤20ms/块（性能断言）。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.translate import align_sentences, check_fidelity


def test_clean_pair_passes():
    src = "BERT base 有 110M 参数，在 8 块 P100 上训练了 1.5 天 [3]。"
    dst = ("BERT base has 110M parameters, trained for 1.5 days on 8 P100 GPUs [3].")
    out = check_fidelity(src, dst)
    assert out["fidelity_ok"] is True
    assert out["warnings"] == []


def test_number_loss_detected_high():
    src = "模型达到 28.4 BLEU，参数量 110M。"
    dst = "The model achieves 28.4 BLEU."
    out = check_fidelity(src, dst)
    codes = {w["code"] for w in out["warnings"]}
    assert "number_missing" in codes
    assert out["fidelity_ok"] is False
    assert any("110M" in w["detail"] or "110" in w["detail"]
               for w in out["warnings"] if w["code"] == "number_missing")


def test_negation_flip_detected():
    src = "该方法并未解决长距离依赖问题。"
    dst = "This method solves the long-range dependency problem."
    out = check_fidelity(src, dst)
    codes = {w["code"] for w in out["warnings"]}
    assert "negation_drop" in codes
    assert out["fidelity_ok"] is False


def test_entity_loss_detected():
    src = "实验基于 arXiv:1810.04805 数据集与 GPT-3 模型。"
    dst = "The experiment is based on the dataset and the model."
    out = check_fidelity(src, dst)
    codes = {w["code"] for w in out["warnings"]}
    assert "entity_missing" in codes
    assert out["fidelity_ok"] is False


def test_citation_count_mismatch_medium():
    src = "如文献 [1] 与 [2] 所示。"
    dst = "As shown in [1]."
    out = check_fidelity(src, dst)
    codes = {w["code"] for w in out["warnings"]}
    assert "citation_count" in codes
    # medium 级不清空 fidelity_ok（若无 high）——该例还缺 [2] 源数字? 无数字 → ok
    assert out["fidelity_ok"] is True


def test_term_missing_medium():
    src = "该方法使用自注意力机制。"
    dst = "The method uses self-attention."
    out = check_fidelity(src, dst, terms=[{"term": "自注意力机制", "translation": "self-attention"}])
    codes = {w["code"] for w in out["warnings"]}
    assert "term_missing" not in codes   # 译法在场
    out2 = check_fidelity(src, "The method uses attention.", terms=[{"term": "自注意力机制", "translation": "self-attention"}])
    assert any(w["code"] == "term_missing" for w in out2["warnings"])


def test_perf_under_20ms():
    src = ("论文正文块。模型在 8 块 P100 GPU 上训练 3.5 天，达到 28.4 BLEU [1][2]。"
           "该方法基于自注意力机制，参数量 110M。") * 6   # ~1500 字
    dst = ("Body text. The model trains 3.5 days on 8 P100 GPUs, reaching 28.4 BLEU [1][2]. "
           "The method is based on self-attention with 110M parameters.") * 6
    t0 = time.perf_counter()
    check_fidelity(src, dst)
    align_sentences(src, dst)
    assert (time.perf_counter() - t0) * 1000 < 20, "检查须 ≤20ms/块（方案 V9）"


def test_align_sentences_no_forced_one_to_one():
    src = "第一句。第二句。第三句。"
    dst = "First sentence. Second sentence."
    out = align_sentences(src, dst)
    assert out["n_src"] == 3 and out["n_dst"] == 2
    assert len(out["pairs"]) == 2          # 不强行 1:1
    assert out["unmatched_src"] == ["第三句。"]
    assert all(0 < p["confidence"] <= 1 for p in out["pairs"])
    # 置信度按长度比与数量差联合给：去掉 or True 后须真断言（不恒真）
    assert out["pairs"][0]["confidence"] >= out["pairs"][1]["confidence"]


# ---- F3（修复一轮）：方向、边界、实体、暴露、开关 ----

def test_en_to_zh_negation_drop_high():
    """生产方向英→中：源有否定/译无否定 → negation_drop high。"""
    out = check_fidelity("The model does not use recurrence.",
                         "该模型使用循环结构。")
    codes = {w["code"] for w in out["warnings"]}
    assert "negation_drop" in codes
    assert out["fidelity_ok"] is False
    w = next(w for w in out["warnings"] if w["code"] == "negation_drop")
    assert w["severity"] == "high"


def test_zh_to_en_non_negation_words_no_false_positive():
    """中→英方向：「未来/非常/无论/除非/不断」不误报否定。"""
    out = check_fidelity("未来的工作非常有前景，无论数据集大小都适用。",
                         "Future work is very promising and applies regardless of dataset size.")
    assert not any("negation" in w["code"] for w in out["warnings"]), out["warnings"]
    assert out["fidelity_ok"] is True


def test_negation_extra_medium():
    out = check_fidelity("该模型使用循环结构。", "The model does not use recurrence.")
    assert any(w["code"] == "negation_extra" and w["severity"] == "medium"
               for w in out["warnings"])


def test_upper_mixed_entity_loss():
    """常见专名（ImageNet/BERT 混合大小写/全大写）丢失 → 检出。"""
    out = check_fidelity("BERT 在 ImageNet 上预训练。", "The model is pre-trained on the dataset.")
    ents = {w["detail"] for w in out["warnings"] if w["code"] == "entity_missing"}
    assert "BERT" in ents and "ImageNet" in ents, out["warnings"]
    # 全大写 ≥2 字母与混合大小写属普通专名 → medium（strong 的 arXiv/DOI 仍 high）
    assert all(w["severity"] == "medium" for w in out["warnings"]
               if w["code"] == "entity_missing")


def test_arxiv_entity_loss_still_high():
    out = check_fidelity("见 arXiv:1810.04805。", "See the paper.")
    w = next(w for w in out["warnings"] if w["code"] == "entity_missing")
    assert w["severity"] == "high"


def test_check_term_consistency(monkeypatch):
    """check_term_consistency：术语表命中且译法在场 → 覆盖；缺失 → 如实列出。"""
    from app import db, translate
    docir = {"blocks": [{"id": "b1", "type": "paragraph",
                         "text": "The Transformer uses attention.", "page": 0,
                         "section_path": "1"}]}
    monkeypatch.setattr(translate, "load_blocks", lambda pid: docir)
    db.init_db()
    with db.tx() as c:
        c.execute("DELETE FROM terminology WHERE term='Transformer'")
        c.execute("DELETE FROM translations WHERE paper_id='p_tc'")
        c.execute("INSERT INTO terminology(term, translation, source, created_at)"
                  " VALUES('Transformer','变换器','test',0)")
        c.execute("INSERT INTO translations(paper_id,block_id,lang,text,src_hash,"
                  "format_ok,created_at) VALUES('p_tc','b1','zh|academic',"
                  "'变换器使用注意力。','h',1,0)")
    out = translate.check_term_consistency("p_tc", "zh|academic")
    assert out["blocks"] == 1 and out["coverage"] == 1.0
    with db.tx() as c:
        c.execute("UPDATE translations SET text='模型使用注意力。' WHERE paper_id='p_tc'")
    out2 = translate.check_term_consistency("p_tc", "zh|academic")
    assert out2["coverage"] == 0.0
    assert any(d["term"] == "Transformer" for d in out2["missing_details"])
    with db.tx() as c:
        c.execute("DELETE FROM terminology WHERE term='Transformer'")
        c.execute("DELETE FROM translations WHERE paper_id='p_tc'")


def test_real_length_block_perf_under_20ms():
    """真实长度块（~600 字中 / ~600 词英）检查 + 对齐仍 ≤20ms。"""
    src = ("Transformer 采用多头自注意力机制 [1][2]。编码器由 6 层堆叠，"
           "每层包含自注意力与前馈网络，参数量 65M；大模型 213M，训练 3.5 天。"
           "该模型并不使用循环结构，而是使用注意力。") * 4
    dst = ("The Transformer uses multi-head self-attention [1][2]. The encoder stacks 6 layers, "
           "each with self-attention and feed-forward networks; the base model has 65M parameters, "
           "the big model 213M and was trained for 3.5 days. The model does not use recurrence "
           "but attention.") * 4
    t0 = time.perf_counter()
    out = check_fidelity(src, dst)
    align_sentences(src, dst)
    ms = (time.perf_counter() - t0) * 1000
    assert out["fidelity_ok"] in (True, False)
    assert ms < 20, f"检查 + 对齐应 ≤20ms/块，实得 {ms:.2f}ms"


def test_cached_translation_exposes_fidelity_and_old_rows_null(monkeypatch):
    """F3：cached_translations 暴露 fidelity_ok/fidelity_warnings；旧行（NULL）为 null。"""
    from app import db, translate
    db.init_db()
    with db.tx() as c:
        c.execute("DELETE FROM translations WHERE paper_id IN ('p_fid','p_old')")
        c.execute("INSERT INTO translations(paper_id,block_id,lang,text,src_hash,format_ok,"
                  "fidelity_json,fidelity_ok,alignment_json,created_at) VALUES("
                  "'p_fid','b1','zh|academic','译文','h',1,?,1,'{}',0)",
                  ('[{"code":"number_missing","detail":"x","severity":"high"}]',))
        c.execute("INSERT INTO translations(paper_id,block_id,lang,text,src_hash,format_ok,"
                  "created_at) VALUES('p_old','b1','zh|academic','旧译文','h',1,0)")
    new = translate.cached_translations("p_fid", "zh", "academic")["b1"]
    assert new["fidelity_ok"] is True
    assert new["fidelity_warnings"] and new["fidelity_warnings"][0]["code"] == "number_missing"
    old = translate.cached_translations("p_old", "zh", "academic")["b1"]
    assert old["fidelity_ok"] is None and old["fidelity_warnings"] is None
    with db.tx() as c:
        c.execute("DELETE FROM translations WHERE paper_id IN ('p_fid','p_old')")


def test_translation_endpoint_exposes_fidelity_fields(monkeypatch):
    from fastapi.testclient import TestClient

    from app import db
    from app.main import app
    db.init_db()
    with db.tx() as c:
        c.execute("DELETE FROM translations WHERE paper_id='p_ep'")
        c.execute("INSERT INTO translations(paper_id,block_id,lang,text,src_hash,format_ok,"
                  "fidelity_json,fidelity_ok,alignment_json,created_at) VALUES("
                  "'p_ep','b1','zh|academic','译文','h',1,?,0,'{}',0)",
                  ('[{"code":"negation_drop","detail":"x","severity":"high"}]',))
    client = TestClient(app)
    r = client.get("/api/papers/p_ep/translation")
    assert r.status_code == 200
    b = r.json()["blocks"]["b1"]
    assert b["fidelity_ok"] is False and b["fidelity_warnings"]
    with db.tx() as c:
        c.execute("DELETE FROM translations WHERE paper_id='p_ep'")


def test_switch_off_writes_no_fidelity_columns(monkeypatch):
    """translation_fidelity_check 关：不写三列（NULL）。"""
    from app import db, translate
    from app.config import settings
    db.init_db()
    with db.tx() as c:
        c.execute("DELETE FROM translations WHERE paper_id='p_sw'")
    docir = {"blocks": [{"id": "b1", "type": "paragraph", "text": "Hello world.",
                         "page": 0, "section_path": "1"}]}
    monkeypatch.setattr(translate, "load_blocks", lambda pid: docir)
    monkeypatch.setattr(translate, "_llm_translate", lambda *a, **k: "你好世界。")
    monkeypatch.setattr(settings, "translation_fidelity_check", False)
    stats = translate.translate_blocks("p_sw", ["b1"])
    assert stats["done"] == 1
    row = db.query("SELECT fidelity_json, fidelity_ok, alignment_json FROM translations"
                   " WHERE paper_id='p_sw' AND block_id='b1'")[0]
    assert row["fidelity_json"] is None and row["fidelity_ok"] is None
    assert row["alignment_json"] is None
    with db.tx() as c:
        c.execute("DELETE FROM translations WHERE paper_id='p_sw'")
