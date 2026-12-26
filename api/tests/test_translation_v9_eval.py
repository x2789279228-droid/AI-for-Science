"""V9 收口评测管线的单测（0 次 LLM、不碰开发库）。

覆盖 eval_translation_v9.py 的三段评测逻辑：
- 对齐留出集的句对级 P/R 与漏译句检出（monkeypatch 对齐实现，喂已知结果）；
- 保真挑战集的范围线 P/R、逐类命中/漏报/误报与能力外单列（monkeypatch check_fidelity）；
- 术语一致性覆盖率的真实路径（临时 SQLite + 临时 DocIR，含失效行剔除）。
金标构造本身的自检（参考切分与映射一致）在 scripts/build_goldset_v9.py 里，构建期已跑。
"""
from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

import pytest

os.environ.setdefault("SCHOLAR_DATA_DIR",
                      str(Path(__file__).parent / f"_v9e_{uuid.uuid4().hex[:8]}"))
os.environ["LLM_API_KEY"] = ""
os.environ["LLM_BASE_URL"] = ""
os.environ["LLM_PROVIDER"] = ""
os.environ["MINERU_ENABLED"] = "off"
os.environ["EMBEDDING_BACKEND"] = "off"

from app import db
from scripts import eval_translation_v9 as v9

db.init_db()


def _gold(items: list[dict], tmp_path: Path, name: str) -> Path:
    p = tmp_path / name
    p.write_text(json.dumps({"label_source": "test", "items": items}, ensure_ascii=False),
                 encoding="utf-8")
    return p


# ---- 1. 对齐留出集：句对级口径 ----

_AL = "Alpha begins here. Beta follows next."
_DL = "甲句在前。乙句在后。"


def _pairs(*pairs: tuple[str, str]) -> dict:
    return {"pairs": [{"src": s, "dst": d, "confidence": 1.0} for s, d in pairs],
            "unmatched_src": [], "unmatched_dst": [], "n_src": 2, "n_dst": 2}


def test_align_holdout_perfect_and_wrong_predictions(tmp_path, monkeypatch):
    """ perfectly 对上参考映射 → P=R=1；错配（甲对上乙句）→ 出 fp/fn；漏译句落 unmatched → 检出。"""
    items = [
        {"id": "t1", "category": "one_to_one", "src": _AL, "dst": _DL,
         "mapping": {"1": [1], "2": [2]}},
        {"id": "t2", "category": "omission", "src": _AL, "dst": "甲句在前。",
         "mapping": {"1": [1], "2": []}},                      # 第二句漏译
    ]
    # t1 完美；t2 预测把英文第一句对上唯一的中文句（正确），并把漏译句留在 unmatched
    fake = lambda src, dst: (_pairs(("Alpha begins here.", "甲句在前。"),
                                    ("Beta follows next.", "乙句在后。"))
                             if dst == _DL else
                             {"pairs": [{"src": "Alpha begins here.", "dst": "甲句在前。",
                                         "confidence": 1.0}],
                              "unmatched_src": ["Beta follows next."], "unmatched_dst": [],
                              "n_src": 2, "n_dst": 1})
    monkeypatch.setattr("app.translate.align_sentences", fake)
    out = v9.eval_align_holdout(_gold(items, tmp_path, "align.json"))
    assert out["unit_pair_micro"]["tp"] == 3 and out["unit_pair_micro"]["fp"] == 0
    assert out["unit_pair_micro"]["fn"] == 0
    assert out["unit_pair_micro"]["precision"] == 1.0 and out["unit_pair_micro"]["recall"] == 1.0
    assert out["omission_detection"] == {"n_omitted_sentences": 1, "found_in_unmatched_src": 1,
                                         "rate": 1.0}
    assert out["per_category_micro"]["omission"]["f1"] == 1.0


def test_align_holdout_wrong_pair_counts_as_fp_fn(tmp_path, monkeypatch):
    """预测把甲对上乙句（并漏掉乙本来的对）：fp=1 fn=2，漏译句不在 unmatched → 未检出。"""
    items = [{"id": "t1", "category": "one_to_one", "src": _AL, "dst": _DL,
              "mapping": {"1": [], "2": [1, 2]}}]           # 参考真值：第一句漏译、第二句对两句
    monkeypatch.setattr("app.translate.align_sentences",
                        lambda src, dst: _pairs(("Alpha begins here.", "乙句在后。")))   # 错：甲↔乙
    out = v9.eval_align_holdout(_gold(items, tmp_path, "align2.json"))
    m = out["unit_pair_micro"]
    assert (m["tp"], m["fp"], m["fn"]) == (0, 1, 2)
    assert out["omission_detection"]["found_in_unmatched_src"] == 0
    assert out["rows"][0]["omitted_not_in_unmatched"] == [1]


# ---- 2. 保真挑战集：范围线口径 ----

def _fid(codes: list[str]):
    def _f(src, dst, terms=None):
        return {"warnings": [{"code": c, "detail": "x", "severity": "high"} for c in codes],
                "fidelity_ok": not codes}
    return _f


def test_fidelity_challenge_scope_and_rates(tmp_path, monkeypatch):
    """flag 命中 → tp；clean 告警 → fp；能力外（主客体）单列、不进范围线。"""
    items = [
        {"id": "a", "category": "number_changed", "src": "x", "dst": "y",
         "expected": "flag", "expected_codes": ["number_missing"]},
        {"id": "b", "category": "number_changed", "src": "x", "dst": "y",
         "expected": "clean", "expected_codes": ["number_missing"]},
        {"id": "c", "category": "subject_object_swapped", "src": "x", "dst": "y",
         "expected": "flag", "expected_codes": []},
        {"id": "d", "category": "negation_flipped", "src": "x", "dst": "y",
         "expected": "flag", "expected_codes": ["negation_drop"]},
    ]
    gold_path = _gold(items, tmp_path, "chal.json")
    monkeypatch.setattr("app.translate.check_fidelity",
                        lambda src, dst, terms=None: _fid(["number_missing"])(src, dst))
    out = v9.eval_fidelity_challenge(gold_path)
    # 恒定告警的桩：两条范围内 flag（a、d）都命中 → tp=2；clean b 告警 → fp=1；无 fn
    assert (out["in_scope"]["tp"], out["in_scope"]["fp"], out["in_scope"]["fn"]) == (2, 1, 0)
    assert out["in_scope"]["precision"] == round(2 / 3, 3) and out["in_scope"]["recall"] == 1.0
    assert out["out_of_scope"]["subject_object_swapped"]["detected"] == 1     # 也告警了，但单列
    assert out["per_category"]["number_changed"]["hit"] == 1
    assert out["per_category"]["number_changed"]["false_alarm"] == ["b"]
    assert out["per_category"]["negation_flipped"]["hit"] == 1


def test_fidelity_challenge_miss_and_codes(tmp_path, monkeypatch):
    """flag 未告警 → miss；告警码进逐类表。"""
    items = [{"id": "a", "category": "term_swapped", "src": "x", "dst": "y",
              "expected": "flag", "expected_codes": ["entity_missing"]}]
    monkeypatch.setattr("app.translate.check_fidelity",
                        lambda src, dst, terms=None: _fid([])(src, dst))
    out = v9.eval_fidelity_challenge(_gold(items, tmp_path, "chal2.json"))
    assert out["in_scope"] == {"precision": None, "recall": 0.0, "f1": None,
                               "tp": 0, "fp": 0, "fn": 1}
    assert out["per_category"]["term_swapped"]["missed"] == ["a"]
    assert out["per_category"]["term_swapped"]["detection_rate"] == 0.0


def test_fidelity_challenge_terms_passed_through(tmp_path, monkeypatch):
    got = {}

    def spy(src, dst, terms=None):
        got["terms"] = terms
        return _fid([])(src, dst)

    monkeypatch.setattr("app.translate.check_fidelity", spy)
    items = [{"id": "a", "category": "term_swapped", "src": "我们使用 Transformer。",
              "dst": "We use BERT.", "expected": "flag",
              "expected_codes": ["term_missing"],
              "terms": [{"term": "Transformer", "translation": "Transformer"}]}]
    v9.eval_fidelity_challenge(_gold(items, tmp_path, "chal3.json"))
    assert got["terms"] == [{"term": "Transformer", "translation": "Transformer"}]


# ---- 4. --live 真跑管线：桩掉 LLM，只验证管线与统计口径 ----

def test_run_live_pipeline_with_stub_llm(tmp_path, monkeypatch):
    """守规矩的 LLM（保留占位符）→ format_ok 且干净；吃掉拆分数字占位符 → format_bad 计数。"""
    from app import translate as tr

    items = [
        {"id": "ok", "category": "number_changed", "src": "The model reaches 28.4 BLEU on the test set.",
         "dst": "-", "expected": "flag", "expected_codes": ["number_missing"]},
        {"id": "bad", "category": "unit_conversion", "src": "about\n1 5 \\%of them are larger",
         "dst": "-", "expected": "flag", "expected_codes": ["number_missing"]},
    ]
    gold = _gold(items, tmp_path, "live.json")

    def fake_llm(protected, terms, target_lang="zh", mode="academic"):
        if "⟦" in protected:
            return "其中 5% 的文档更长。"           # 模拟事故：吃掉拆分数字占位符
        return "该模型在测试集上达到 28.4 BLEU。"

    # 守规矩的分支在本 goldset 里不出现（唯一带占位符的条目被桩成事故回复）——
    # 下面再验一条占位符完整保留的正路径
    monkeypatch.setattr(tr, "_llm_translate", fake_llm)
    # 术语表走库：run_live 对不带 terms 的条目自动查术语表，同一分片里前面的用例可能往共享
    # 测试库写过术语行（并行全量真出现过：BLEU 被当成术语占位 → 桩回复「吃掉占位符」）——
    # 本用例只验占位符守规矩与否，术语命中钉死为空
    monkeypatch.setattr(tr, "hit_terms", lambda text: [])
    out = v9.run_live(gold)
    assert out["n_items"] == 2
    by_id = {r["id"]: r for r in out["rows"]}
    assert by_id["ok"]["format_ok"] is True and by_id["ok"]["codes"] == []
    assert by_id["bad"]["format_ok"] is False                 # 占位符被吃 → 回退原文
    assert out["n_format_bad"] == 1
    monkeypatch.setattr(tr, "_llm_translate",
                        lambda p, t, target_lang="zh", mode="academic": "其中 ⟦1⟧ 的文档更长。")
    out2 = v9.run_live(gold)
    assert {r["id"]: r for r in out2["rows"]}["bad"]["format_ok"] is True   # 占位符保留 → 交付


# ---- 3. 术语一致性：真实路径（临时库 + 临时 DocIR）----

_DOCIR = {"blocks": [
    {"id": "b1", "type": "paragraph", "text": "The GPT-2 model uses BPE tokenization on WebText.",
     "page": 0, "section_path": "1"},
    {"id": "b2", "type": "paragraph", "text": "GPT-2 is trained with BPE.", "page": 0,
     "section_path": "2"},
    {"id": "b3", "type": "paragraph", "text": "No key terms in this plain sentence.", "page": 0,
     "section_path": "3"},
]}


@pytest.fixture()
def _term_env(tmp_path):
    from app.translate import src_hash

    docir_dir = tmp_path / "docir"
    docir_dir.mkdir()
    (docir_dir / "p_t.json").write_text(json.dumps(_DOCIR), encoding="utf-8")
    db_path = tmp_path / "scholar.db"
    import sqlite3
    con = sqlite3.connect(db_path)
    con.execute("CREATE TABLE translations(paper_id TEXT, block_id TEXT, lang TEXT, text TEXT,"
                " src_hash TEXT)")
    rows = [
        ("p_t", "b1", "zh|academic", "GPT-2 模型在 WebText 上使用 BPE 分词。", src_hash(_DOCIR["blocks"][0]["text"])),
        ("p_t", "b2", "zh|academic", "该模型使用子词切分。", src_hash(_DOCIR["blocks"][1]["text"])),   # 术语全丢
        ("p_t", "b3", "zh|academic", "普通句子没有关键术语。", "stale-hash"),                          # 失效行
    ]
    con.executemany("INSERT INTO translations VALUES(?,?,?,?,?)", rows)
    con.commit()
    con.close()
    return str(db_path), str(docir_dir)


def test_term_consistency_coverage_and_stale_exclusion(_term_env):
    db_path, docir_dir = _term_env
    out = v9.eval_term_consistency(db_path, docir_dir)
    # b1/b2 共 (块,术语) 实例：b1 {GPT-2, BPE, WebText} 全留 = 3；b2 {GPT-2, BPE} 全丢 = 2
    assert out["n_translation_rows"] == 3 and out["n_stale_excluded"] == 1
    assert out["n_instances"] == 5 and out["n_blocks_with_terms"] == 2
    assert out["coverage_overall"] == round(3 / 5, 4)
    # model = GPT-2 ×2 + WebText ×1（驼峰）；abbreviation = BPE ×2（b1 留、b2 丢）
    assert out["coverage_by_class"]["model"]["total"] == 3
    assert out["coverage_by_class"]["model"]["kept"] == 2             # 只有 b1 全留
    assert out["coverage_by_class"]["model"]["coverage"] == round(2 / 3, 4)
    assert out["coverage_by_class"]["abbreviation"]["kept"] == 1
    assert out["coverage_by_class"]["abbreviation"]["total"] == 2
    assert out["coverage_by_class"]["abbreviation"]["coverage"] == 0.5
    # 跨块一致性：(GPT-2) 两块一留一丢 → 非缺失呈现形式唯一 → 一致；(BPE) 同理；(WebText) 只 1 块不进
    assert out["n_paper_terms_multi_block"] == 2 and out["n_paper_terms_all_missing"] == 0
    assert out["consistency_overall"] == 1.0
    assert any(m["term"] == "GPT-2" for m in out["top_missing_terms"])
    assert any(m["term"] == "BPE" for m in out["top_missing_terms"])


def test_term_extraction_filters_sentence_capitals():
    """口径自检：只有一个大写的句首词 / 作者姓不是术语；≥2 大写或含数字才算。"""
    assert v9._extract_terms("When Processed, Liu and Lee met.") == []
    got = v9._extract_terms("The GPT-2 model uses BPE tokenization; see URL.")
    assert "GPT-2" in got and "BPE" in got and "URL" in got
    assert v9._kept_rendering("GPU", "在显卡上训练") == "equiv:显卡"
    assert v9._kept_rendering("GPUs", "一块 GPU 就够") == "singular"
    assert v9._kept_rendering("DiT-style", "DiT 风格的扩散模型") == "parts"
    assert v9._kept_rendering("BERT", "该模型很强") == "missing"
    assert v9._term_class("SQuAD") == "dataset" and v9._term_class("BLEU") == "metric"
    assert v9._term_class("GPT-2") == "model" and v9._term_class("KL") == "abbreviation"


def test_term_extraction_allows_transformer():
    """Transformer 被普通词表过滤，必须显式放行（本语料的核心术语）。"""
    assert "Transformer" in v9._extract_terms("The Transformer architecture uses attention.")
