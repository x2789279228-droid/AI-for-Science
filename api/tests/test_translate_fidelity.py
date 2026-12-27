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


def _best_ms(src: str, dst: str, runs: int = 3):
    """微基准：取 runs 次中最快一次，按进程 CPU 时间计（并行分片时其他进程抢占只会
    抬墙钟、不抬 CPU 时间；单进程时两者等价；函数回归仍会每次 >20ms 失败）。"""
    best = float("inf")
    out = None
    for _ in range(max(1, runs)):
        t0 = time.process_time()
        out = check_fidelity(src, dst)
        align_sentences(src, dst)
        best = min(best, (time.process_time() - t0) * 1000)
    return best, out


def test_perf_under_20ms():
    src = ("论文正文块。模型在 8 块 P100 GPU 上训练 3.5 天，达到 28.4 BLEU [1][2]。"
           "该方法基于自注意力机制，参数量 110M。") * 6   # ~1500 字
    dst = ("Body text. The model trains 3.5 days on 8 P100 GPUs, reaching 28.4 BLEU [1][2]. "
           "The method is based on self-attention with 110M parameters.") * 6
    ms, _ = _best_ms(src, dst)
    assert ms < 20, f"检查须 ≤20ms/块（方案 V9），最快实得 {ms:.2f}ms"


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
    ms, out = _best_ms(src, dst)
    assert out and out["fidelity_ok"] in (True, False)
    assert ms < 20, f"检查 + 对齐应 ≤20ms/块，最快实得 {ms:.2f}ms"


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

    from app import db, translate
    from app.main import app
    db.init_db()
    src = "The model does not converge."
    monkeypatch.setattr(translate, "load_blocks",
                        lambda pid: {"blocks": [{"id": "b1", "type": "paragraph", "text": src}]})
    with db.tx() as c:
        c.execute("DELETE FROM translations WHERE paper_id='p_ep'")
        c.execute("INSERT INTO translations(paper_id,block_id,lang,text,src_hash,format_ok,"
                  "fidelity_json,fidelity_ok,alignment_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,0)",
                  ('p_ep', 'b1', 'zh|academic', '译文', translate.src_hash(src), 1,
                   '[{"code":"negation_drop","detail":"x","severity":"high"}]', 0, '{}'))
    try:
        client = TestClient(app)
        r = client.get("/api/papers/p_ep/translation")
        assert r.status_code == 200
        b = r.json()["blocks"]["b1"]
        assert b["fidelity_ok"] is False and b["fidelity_warnings"]
    finally:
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


# ---- 修复二轮：写法等价不算丢失（自然译文上的误报），真丢失照报 ----

def _number_warnings(src: str, dst: str) -> list[str]:
    return [w["detail"] for w in check_fidelity(src, dst)["warnings"] if w["code"].startswith("number")]


def _missing_entities(src: str, dst: str) -> set[str]:
    return {w["detail"] for w in check_fidelity(src, dst)["warnings"] if w["code"] == "entity_missing"}


def test_scale_words_are_expanded_before_counting():
    """110 million / 110M / 1.1 亿 / 250 万 是同一个数：哪一侧写哪种都抵得上。"""
    cases = [
        ("The model has 110 million parameters.", "该模型有 1.1 亿参数。"),
        ("The model has 110M parameters.", "该模型有 11000 万参数。"),
        ("It costs 2.5 million dollars and 3 billion FLOPs.", "它花费 250 万美元和 30 亿 FLOP。"),
        ("It costs 2.5 million dollars.", "它花费 2500000 美元。"),
    ]
    for src, dst in cases:
        assert not _number_warnings(src, dst), (src, dst)


def test_real_scale_change_still_reported():
    """量级词展开后，真改了数量级照样报：2.5 million → 2500 万 是十倍。"""
    w = _number_warnings("It costs 2.5 million dollars.", "它花费 2500 万美元。")
    assert any("2500000" in d for d in w) and any("25000000" in d for d in w), w


def test_percent_fraction_and_time_units_are_equivalent():
    """10% → 0.1、50% → 百分之五十、twelve hours → 0.5 天、90 minutes → 1.5 小时（两个方向）。"""
    cases = [
        ("It uses 10% of the compute.", "它用了 0.1 的计算量。"),
        ("It uses 50% of the compute.", "它用了百分之五十的计算量。"),
        ("The number of parameters is about 10 % of the total.", "参数数量约占总数的 0.1。"),
        ("Trained for twelve hours on 8 GPUs.", "在 8 块 GPU 上训练了 0.5 天。"),
        ("It takes 90 minutes.", "需要 1.5 小时。"),
        ("It takes 1.5 hours.", "需要 90 分钟。"),
    ]
    for src, dst in cases:
        assert not _number_warnings(src, dst), (src, dst)


def test_chinese_number_writings_are_equivalent():
    """中文数字、逐位读法的年份、小数、英文数词 ↔ 阿拉伯数字。"""
    cases = [
        ("It reached 28.4 BLEU in 2019 with 12 layers.", "二零一九 年用十二层达到 28.4 BLEU。"),
        ("The layer is 3.5× wider.", "层宽扩大到三点五倍。"),
        ("There are two examples and a third one.", "有两个例子，还有第三个。"),
        ("We use 12 heads and 43 layers.", "我们使用十二个头和四十三层。"),
    ]
    for src, dst in cases:
        assert not _number_warnings(src, dst), (src, dst)


def test_split_digits_with_detached_percent_sign():
    """PDF 把 '10 \\%' 拆成 '1 0 \\%'：两个数位加分离的百分号 = 0.1。"""
    assert not _number_warnings("The ratio is about1 0 \\%of the total count.", "该比例约占总数的 0.1。")
    assert not _number_warnings("We train for about1 0 steps.", "我们训练了大约 10 步。")


def test_citation_markers_are_not_numbers():
    """引用序号 / 年份键不参与数字比对；键的个数或内容变了报 medium 的 citation_count，不报数字。"""
    out = check_fidelity("Prior work [2, 19] and [GSL18, NK19] showed it.",
                         "先前的工作 ⟦2, 19⟧ 和 ⟦GSL18, NK19⟧ 表明了这一点。")
    assert out["warnings"] == []
    out = check_fidelity("Prior work [2, 19] showed it.", "先前的工作 [2] 表明了这一点。")
    assert [w["code"] for w in out["warnings"]] == ["citation_count"]
    assert out["fidelity_ok"] is True


def test_long_brackets_are_math_not_citations():
    """括号内容超过 24 字符的是数学式，不是引用：里面的数字照常比对。"""
    src = "The matrix [a_{11} + b_{22} + c_{33} + d_{44} + e_{55} + f_{66}] has 5 entries."
    w = _number_warnings(src, "该矩阵有 5 个元素。")
    assert any(d.startswith("11") for d in w), w


def test_author_list_translated_to_chinese_is_not_entity_loss():
    """名单块：整份作者名单译成汉字（含带连字符的名 Wei-Ying）不算专名丢失。"""
    src = ("Kaiming He, Wei-Ying Ma, Maosong Sun, Yuxuan Song, Zhiyuan Liu and Hao Zhou. "
           "ACDit: Interpolating autoregressive modeling. Transactions on Machine Learning Research, 2026.")
    dst = ("何恺明、马维英、孙茂松、宋宇轩、刘志远和周浩。ACDit：自回归建模的插值方法。"
           "《机器学习研究汇刊》，2026 年。")
    assert not _missing_entities(src, dst)


def test_hyphen_model_name_in_author_block_still_checked():
    """名单块里只放过的 Title case 人名；带连字符的模型名（BERT-base）照查。"""
    src = ("Kaiming He, Wei-Ying Ma, Maosong Sun, Yuxuan Song and Zhiyuan Liu compared BERT-base "
           "with the baseline.")
    dst = "何恺明、马维英、孙茂松、宋宇轩和刘志远将该模型与基线进行了比较。"
    assert "BERT-base" in _missing_entities(src, dst)


def test_appositive_abbreviation_follows_its_name():
    """「多词专名, 别称缩写」整对译成中文不算丢失；列表里的下一个缩写、「In NLP, BERT」照查。"""
    ents = _missing_entities("Tri Dao is with the University at Buffalo, SUNY, and uses BERT.",
                             "Tri Dao 就职于纽约州立大学布法罗分校，并使用 BERT。")
    assert not ents, ents
    ents = _missing_entities("We evaluate on SuperGLUE, RTE and the Stanford Question Answering Dataset, SQuAD.",
                             "我们在 SuperGLUE 上评测。")
    assert "RTE" in ents and "SQuAD" not in ents, ents
    ents = _missing_entities("In NLP, BERT achieves strong results.", "在自然语言处理领域，该模型取得了很强的结果。")
    assert "BERT" in ents, ents


def test_abbreviation_with_chinese_equivalent_is_kept():
    """缩写译成中文全称（NLP → 自然语言处理、GPU → 显卡）、月份写成数字都算保留。"""
    src = "Published in January 2026; the model handles NLP and GPU training."
    dst = "发表于 2026 年 1 月；该模型处理自然语言处理和显卡训练。"
    assert not _missing_entities(src, dst), _missing_entities(src, dst)


def test_pdf_glued_letter_and_capitalized_common_words():
    """PDF 把公式字母粘到下一个词上（Llayers = L layers）、普通词被首字母大写（Conference）都不是专名。"""
    ents = _missing_entities("Machine Learning uses Llayers and Pparameters; the Conference was held.",
                             "机器学习使用 L 层和 P 个参数；会议已举行。")
    assert not ents, ents


def test_weak_negation_words_do_not_create_alarms():
    """「无关」这类弱否定不算译文多出的否定；一句核心否定译成弱否定不报；真少一句才报 medium。"""
    out = check_fidelity("This may not correlate with actual speed.", "这可能与实际速度无关。")
    assert not [w for w in out["warnings"] if w["code"].startswith("negation")], out["warnings"]
    src = "It does not use recurrence. It is not limited by sequence length."
    out = check_fidelity(src, "它不使用循环结构。它受序列长度限制。")
    assert [w["severity"] for w in out["warnings"] if w["code"] == "negation_drop"] == ["medium"]
    assert check_fidelity(src, "它不使用循环结构。它不受序列长度限制。")["fidelity_ok"] is True


def test_negation_words_with_other_senses():
    """avoid / independent of 是否定；全丢了报 high，译出来就不报。"""
    src = "The model is independent of the task and avoids recurrence."
    assert "negation_drop" in {w["code"] for w in check_fidelity(
        src, "该模型依赖任务，并使用循环结构。")["warnings"]}
    assert not [w for w in check_fidelity(src, "该模型与任务无关，并避免使用循环结构。")["warnings"]
                if w["code"].startswith("negation")]


# ---- 修复二轮：真实译文对照（894 块）里暴露的写法 ----

def test_pdf_split_digits_in_formulas():
    """PDF 把公式里的数拆成单个数位：'3 0 7 2' = 3072、'2 ^ { 1 9 } = 5 2 4 { , } 2 8 8'、'0 . 9 8'；
    残骸两侧的数位不能拼到一起（'2 5 6 \\times 2 5 6' = 256 × 256）；'3 4 \\mathrm { B }' = 34B。"""
    cases = [
        ("The inner dimensionality is d _ { \\mathrm { f f } } = 3 0 7 2 followed by a ReLU.",
         "内层维度为 d_{ff} = 3072，随后是 ReLU。"),
        ("We pre-train each model for2 ^ { 1 9 } = 5 2 4 { , } 2 8 8steps with rate 0 . 9 8.",
         "我们将每个模型预训练 ⟨2^19 = 524,288⟩ 步，比率为 0.98。"),
        ("We conduct experiments at a resolution of2 5 6 \\times 2 5 6.",
         "我们以 256 × 256 的分辨率进行实验。"),
        ("We only pre-train on2 ^ { 3 5 } \\approx 3 4 \\mathrm { B }tokens.",
         "我们仅在 ⟨2^{35} \\approx 34B⟩ 个 token 上进行预训练。"),
    ]
    for src, dst in cases:
        assert not _number_warnings(src, dst), (src, dst)


def test_formula_placeholders_are_not_citations():
    """⟦2 ^ { 1 8 }⟧ / ⟦4 \\times⟧ 是公式占位符：清掉残骸后会变成纯数字，不能当引用序号去掉。"""
    assert not _number_warnings("We fine-tune for2 ^ { 1 8 } = 2 6 2 , 1 4 4steps.",
                                "我们微调了 ⟨2^18 = 262,144⟩ 步。")
    out = check_fidelity("Baseline uses4 \\timesthe computation.", "基线使用了⟦4 \\times⟧的计算量。")
    assert not [w for w in out["warnings"] if w["code"] in ("number_missing", "citation_count")], out["warnings"]
    # ⟦HLW+20⟧ 是引用键：要在清残骸之前判，否则 + 被换掉就认不出来
    out = check_fidelity("For instance [ \\mathrm { \\bar { [ H L W ^ { + } 2 0 ] } }observe that models overfit.",
                         "例如，⟦HLW+20⟧ 观察到模型会过拟合。")
    assert not [w for w in out["warnings"] if w["code"] == "number_extra"], out["warnings"]


def test_model_names_and_identifiers():
    """型号名里的数字（译文把重复的 GPT-3 写成「该模型」）、维度后缀（1D → 一维）不算数；
    标识符只把断行接回去再比，所以 arXiv 号 / ISSN 被改照样报。"""
    assert not _number_warnings("GPT-3 is big. GPT-3 is big. GPT-3 is big. GPT-3 is big.",
                                "该模型很大。GPT-3 很大。该模型很大。GPT-3 很大。")
    assert not _number_warnings("A frame-wise 1D convolution aggregates features.",
                                "逐帧的一维卷积聚合特征。")
    assert not _number_warnings("See arXiv preprint arXiv:\n2608.16887, 2026 and ISSN 2835-8856.",
                                "见 arXiv 预印本 arXiv:2608.16887，2026 年，ISSN 2835-8856。")
    assert _number_warnings("See arXiv:1704.04861.", "见 arXiv:1704.05861。")
    assert _number_warnings("ISSN 2835-8856.", "ISSN 2835-9856。")


def test_independent_sense_and_non_negation_phrases():
    """independent heads / sweeps 不是否定，task-independent、independent of 是；not only / yes/no 不是。"""
    for src, dst in [
        ("The heads are independent components. Not only is it fast, but it is also accurate.",
         "这些头是独立的组件。它不仅速度快，而且准确。"),
        ("We use a yes/no question and three independent sweeps.", "我们使用正误题和三次独立扫描。"),
    ]:
        assert not [w for w in check_fidelity(src, dst)["warnings"] if w["code"].startswith("negation")], (src, dst)
    src = "It learns task-independent sentence representations."
    assert "negation_drop" in {w["code"] for w in check_fidelity(src, "它学习了任务相关的句子表示。")["warnings"]}
    assert not [w for w in check_fidelity(src, "它学习了与任务无关的句子表示。")["warnings"]
                if w["code"].startswith("negation")]


def test_caps_heading_compound_and_year_suffix():
    """全大写标题里的连字符复合词（PIXEL-SPACE）是普通词；正文里的仍是专名；2026b 是年份后缀不是字节数。"""
    ents = _missing_entities("JVT: JUST VIDEO TRANSFORMER MAKES\nPIXEL-SPACE VIDEO DIFFUSION SIMPLE",
                             "JVT：纯视频 Transformer 让像素空间视频扩散模型变得简单")
    assert "PIXEL-SPACE" not in ents, ents
    assert "PIXEL-SPACE" in _missing_entities(
        "We compare PIXEL-SPACE models with latent models.", "我们将该类模型与潜空间模型进行比较。")
    # 2026b 是参考文献的年份后缀，不是「2026 字节」；人名译成汉字在非名单块里照报（设计如此）
    ents = _missing_entities("Published June 2026b by Wei-Ying Ma.", "由马维英于 2026 年 6 月 b 发表。")
    assert "2026b" not in ents, ents


def test_common_hyphen_compounds_are_not_entities():
    """每段都是普通英文词的连字符复合修饰语（Follow-up / fine-tuning / cross-entropy）译成汉字不算专名
    丢失；复合名里带非普通词的段（Longformer-large）照查；全大写复合词在正文里照查（见上一条）。"""
    for src, dst in [("Prior work [1] used dropout. Follow-up work [2] added layer norm.",
                      "先前工作[1]使用了 dropout。后续工作[2]加入了层归一化。"),
                     ("We perform fine-tuning on the GLUE benchmark with cross-entropy loss.",
                      "我们在 GLUE 基准上用交叉熵损失进行微调。"),
                     ("The state-of-the-art result is a trade-off between bias and variance.",
                      "这一最先进结果是偏差与方差之间的权衡。")]:
        assert not _missing_entities(src, dst), (src, _missing_entities(src, dst))
    assert "Longformer-large" in _missing_entities(
        "We evaluate Longformer-large on the QA task.", "我们在问答任务上评估了大号长文档模型。")


def test_heading_words_are_not_entities():
    """标题这类短块（没有句末标点；'3.4' 里的小数点不算）每个词都首字母大写，大写不等于专名。"""
    ents = _missing_entities("3.4 Measuring and Preventing Memorization Of Benchmarks",
                             "3.4 基准测试记忆的测量与预防")
    assert not ents, ents
    # 正文里的短句照查（上一轮的单测口径）
    assert _missing_entities("BERT 在 ImageNet 上预训练。", "The model is pre-trained on the dataset.")


def test_chemical_formula_written_as_name():
    """PDF 把化学式的下标和符号拆开（O 2）；译成「氧气」或写成「O₂」不算丢数字（译成 O2 本来就不算）。
    真丢的照报：式子里没有的数、译文既没写名称也没写下标、名称比式子少的那几次。"""
    cases = [
        ("Increased O 2 concentration helps displace carbon monoxide.", "肺部氧气浓度的增加有助于置换出一氧化碳。"),
        ("Hyperbaric medicine uses O 2 and N 2 chambers with C O 2 scrubbers.",
         "高压医学使用氧气舱和氮气舱，并配有二氧化碳洗涤器。"),
        ("The cells were washed with H 2 O 2 solution.", "细胞用过氧化氢溶液清洗。"),
        ("We dissolve 3 g of the salt in water and measure O 2 twice.", "我们将 3 克盐溶于水，并两次测量氧气。"),
        ("The chamber is filled with O _ { 2 }.", "舱内充满了氧气。"),
        ("The chamber is filled with O 2.", "舱内充满了 O₂。"),
        ("O 2 is measured, then O 2 is stored.", "先测量氧气，再将 O₂ 储存。"),
    ]
    for src, dst in cases:
        assert not _number_warnings(src, dst), (src, dst)
    assert _number_warnings("We use O 2 and 3072 units.", "我们使用氧气。")
    assert _number_warnings("The chamber is filled with O 2.", "舱内充满了气体。")
    assert _number_warnings("O 2 is measured, then O 2 is stored.", "先测量氧气，再储存起来。")
    assert _number_warnings("We use O 2 and 3072 units.", "我们使用 O₂。")


# ---- O2（修复三轮）：流式 t_delta 下发保真字段 + 缓存命中路径 ----

def test_translate_blocks_on_fidelity_callback_fresh_and_cached(monkeypatch):
    """on_fidelity 旁路回调：新译块拿到 check_fidelity 结果；缓存命中从行里读回同一结果。"""
    from app import db, translate
    db.init_db()
    with db.tx() as c:
        c.execute("DELETE FROM translations WHERE paper_id='p_o2'")
    docir = {"blocks": [{"id": "b1", "type": "paragraph",
                         "text": "The model has 110M parameters.", "page": 0,
                         "section_path": "1"}]}
    monkeypatch.setattr(translate, "load_blocks", lambda pid: docir)
    monkeypatch.setattr(translate, "_llm_translate", lambda *a, **k: "该模型有参数。")
    got: list[tuple[str, dict | None]] = []
    translate.translate_blocks("p_o2", ["b1"], on_fidelity=lambda bid, f: got.append((bid, f)))
    assert len(got) == 1 and got[0][0] == "b1"
    assert got[0][1] and got[0][1]["fidelity_ok"] is False, got
    assert any(w["code"] == "number_missing" for w in got[0][1]["warnings"])
    # 缓存命中：同结果从缓存行读回（不调 LLM）
    got2: list[tuple[str, dict | None]] = []
    calls = {"n": 0}
    monkeypatch.setattr(translate, "_llm_translate",
                        lambda *a, **k: calls.__setitem__("n", calls["n"] + 1) or "")
    translate.translate_blocks("p_o2", ["b1"], on_fidelity=lambda bid, f: got2.append((bid, f)))
    assert calls["n"] == 0 and got2[0][1] and got2[0][1]["fidelity_ok"] is False
    with db.tx() as c:
        c.execute("DELETE FROM translations WHERE paper_id='p_o2'")


def test_translate_sse_t_delta_carries_fidelity_fields(monkeypatch):
    """GET/POST /translate SSE 的 t_delta 带 fidelity_ok/fidelity_warnings（O2 阅读器小标数据源）；
    开关关时旧行/未检查不下发这两个字段（不误报）。"""
    import json as _json

    from fastapi.testclient import TestClient

    from app import db, translate
    from app.config import settings
    from app.main import app
    from app.rag import version_diff
    db.init_db()
    pid = "p_o2_sse"
    docir = {"meta": {"title": "T"},
             "blocks": [{"id": "b1", "type": "paragraph",
                         "text": "The model has 110M parameters.", "page": 0,
                         "section_path": "1"}]}
    monkeypatch.setattr(translate, "load_blocks", lambda p: docir)
    monkeypatch.setattr(version_diff, "load_docir_for", lambda p: docir if p == pid else None)
    with db.tx() as c:
        c.execute("DELETE FROM translations WHERE paper_id=?", (pid,))
    # 行 1：直接种一条带 fidelity 的缓存行，验证缓存命中路径的 SSE 字段
    txt = docir["blocks"][0]["text"]
    with db.tx() as c:
        c.execute("INSERT INTO translations(paper_id,block_id,lang,text,src_hash,format_ok,"
                  "fidelity_json,fidelity_ok,alignment_json,created_at) VALUES("
                  "?,?,?,?,?,?,?,?,?,?)",
                  (pid, "b1", "zh|academic", "该模型有参数。", translate.src_hash(txt), 1,
                   _json.dumps([{"code": "number_missing", "detail": "110",
                                 "severity": "high"}]), 0, "{}", 0))
    client = TestClient(app)
    events: list[tuple[str, dict]] = []
    with client.stream("POST", f"/api/papers/{pid}/translate",
                       json={"lang": "zh", "page": 0, "block_ids": ["b1"]}) as r:
        assert r.status_code == 200
        ev = ""
        for line in r.iter_lines():
            if line.startswith("event: "):
                ev = line[7:].strip()
            elif line.startswith("data: ") and ev:
                events.append((ev, _json.loads(line[6:])))
    t_delta = [d for e, d in events if e == "t_delta"]
    assert t_delta and t_delta[0]["fidelity_ok"] is False
    assert t_delta[0]["fidelity_warnings"][0]["code"] == "number_missing"
    # 开关关：不写三列 → 旧行/未检查 → t_delta 不带 fidelity 字段
    with db.tx() as c:
        c.execute("DELETE FROM translations WHERE paper_id=?", (pid,))
        c.execute("INSERT INTO translations(paper_id,block_id,lang,text,src_hash,format_ok,"
                  "created_at) VALUES(?,?,?,?,?,?,?)",
                  (pid, "b1", "zh|academic", "旧译文", translate.src_hash(txt), 1, 0))
    events2: list[tuple[str, dict]] = []
    with client.stream("POST", f"/api/papers/{pid}/translate",
                       json={"lang": "zh", "page": 0, "block_ids": ["b1"]}) as r:
        ev = ""
        for line in r.iter_lines():
            if line.startswith("event: "):
                ev = line[7:].strip()
            elif line.startswith("data: ") and ev:
                events2.append((ev, _json.loads(line[6:])))
    t2 = [d for e, d in events2 if e == "t_delta"]
    assert t2 and "fidelity_ok" not in t2[0] and "fidelity_warnings" not in t2[0]
    assert settings.translation_fidelity_check is True
    with db.tx() as c:
        c.execute("DELETE FROM translations WHERE paper_id=?", (pid,))


# ---- V9 句级对齐（修复四轮）：带字符区间的序列对齐 + 读侧/流式下发 ----

def test_align_dp_spans_are_verbatim_substrings():
    """pairs 的 src/dst 是原文/译文的逐字子串，区间可直接切片（阅读器高亮用）。"""
    src = ("Self-attention computes attention in constant memory. FlashAttention "
           "achieves 2.7x speedup on GPT-2 [3]. It is exact.")
    dst = "自注意力以常数内存计算注意力。FlashAttention 在 GPT-2 上取得 2.7 倍加速 [3]。它是精确的。"
    out = align_sentences(src, dst)
    assert out["method"] == "dp"
    assert len(out["pairs"]) == 3 and all(p["n_src"] == 1 and p["n_dst"] == 1 for p in out["pairs"])
    for p in out["pairs"]:
        assert src[p["src_span"][0]:p["src_span"][1]] == p["src"]
        assert dst[p["dst_span"][0]:p["dst_span"][1]] == p["dst"]
    assert out["unmatched_src"] == [] and out["unmatched_dst"] == []


def test_align_dp_merges_split_sentence():
    """译文把一句拆成两句 → 1↔2 并组（区间覆盖两句），不强行 1:1。"""
    src = "The base model has 65M parameters and was trained for 100k steps. It is exact."
    dst = "基础模型有 6500 万参数。它训练了 10 万步。它是精确的。"
    out = align_sentences(src, dst)
    assert out["n_src"] == 2 and out["n_dst"] == 3
    assert [(p["n_src"], p["n_dst"]) for p in out["pairs"]] == [(1, 2), (1, 1)]
    first = out["pairs"][0]
    assert first["dst_span"][0] == 0 and dst[:first["dst_span"][1]] == first["dst"]
    assert out["unmatched_src"] == [] and out["unmatched_dst"] == []


def test_align_dp_skips_untranslated_middle_sentence():
    """中间一句漏译 → 该句留空，其余各归其位，不错位（旧实现按序号贪心会把后半段全部错配）。"""
    src = ("The encoder has 6 layers. The decoder was removed entirely. "
           "Training took 3.5 days on 8 GPUs.")
    dst = "编码器有 6 层。训练在 8 块 GPU 上进行了 3.5 天。"
    out = align_sentences(src, dst)
    assert [p["src"] for p in out["pairs"]] == ["The encoder has 6 layers.",
                                                "Training took 3.5 days on 8 GPUs."]
    assert [p["dst"] for p in out["pairs"]] == ["编码器有 6 层。", "训练在 8 块 GPU 上进行了 3.5 天。"]
    assert out["unmatched_src"] == ["The decoder was removed entirely."]


def test_align_dp_tie_break_aligns_from_start():
    """等长、无锚点时「留空首句」与「留空末句」代价相同：从头对齐，留空留给靠后的句。"""
    out = align_sentences("第一句。第二句。第三句。", "First sentence. Second sentence.")
    assert out["unmatched_src"] == ["第三句。"] and out["unmatched_src_spans"] == [[8, 12]]
    assert [p["src"] for p in out["pairs"]] == ["第一句。", "第二句。"]


def test_alignment_from_row_and_cached_view(monkeypatch):
    """缓存行的 alignment_json → 读侧 alignment；旧行/空值为 None；兼容 sqlite3.Row 与 dict。"""
    import json as _json

    from app import db, translate
    db.init_db()
    al = {"pairs": [{"src": "a", "dst": "b", "confidence": 1.0, "src_span": [0, 1],
                     "dst_span": [0, 1]}], "unmatched_src": [], "unmatched_dst": [],
          "n_src": 1, "n_dst": 1}
    with db.tx() as c:
        c.execute("DELETE FROM translations WHERE paper_id IN ('p_al','p_al_old')")
        c.execute("INSERT INTO translations(paper_id,block_id,lang,text,src_hash,format_ok,"
                  "fidelity_json,fidelity_ok,alignment_json,created_at) VALUES("
                  "'p_al','b1','zh|academic','译文','h',1,NULL,NULL,?,0)",
                  (_json.dumps(al, ensure_ascii=False),))
        c.execute("INSERT INTO translations(paper_id,block_id,lang,text,src_hash,format_ok,"
                  "created_at) VALUES('p_al_old','b1','zh|academic','旧译文','h',1,0)")
    row = db.query("SELECT block_id, alignment_json FROM translations WHERE paper_id='p_al'")[0]
    assert translate._alignment_from_row(row)["pairs"][0]["dst"] == "b"     # sqlite3.Row
    assert translate._alignment_from_row(dict(row))["n_src"] == 1          # dict
    assert translate._alignment_from_row({"alignment_json": None}) is None
    assert translate.cached_translations("p_al", "zh", "academic")["b1"]["alignment"]["n_src"] == 1
    assert translate.cached_translations("p_al_old", "zh", "academic")["b1"]["alignment"] is None
    with db.tx() as c:
        c.execute("DELETE FROM translations WHERE paper_id IN ('p_al','p_al_old')")


def test_translate_blocks_on_alignment_callback_fresh_and_cached(monkeypatch):
    """on_alignment 旁路回调：新译块拿到对齐结果；缓存命中从库里读回同一结果。"""
    from app import db, translate
    db.init_db()
    with db.tx() as c:
        c.execute("DELETE FROM translations WHERE paper_id='p_o2b'")
    docir = {"blocks": [{"id": "b1", "type": "paragraph",
                         "text": "The model has 110M parameters. It is exact.", "page": 0,
                         "section_path": "1"}]}
    monkeypatch.setattr(translate, "load_blocks", lambda pid: docir)
    monkeypatch.setattr(translate, "_llm_translate", lambda *a, **k: "该模型有 110M 参数。它是精确的。")
    got: list[tuple[str, dict | None]] = []
    translate.translate_blocks("p_o2b", ["b1"], on_alignment=lambda bid, a: got.append((bid, a)))
    assert len(got) == 1 and got[0][0] == "b1" and got[0][1]["n_src"] == 2
    got2: list[tuple[str, dict | None]] = []
    translate.translate_blocks("p_o2b", ["b1"], on_alignment=lambda bid, a: got2.append((bid, a)))
    assert got2[0][1] and got2[0][1]["pairs"] == got[0][1]["pairs"]   # 缓存命中回放同一对齐
    with db.tx() as c:
        c.execute("DELETE FROM translations WHERE paper_id='p_o2b'")
