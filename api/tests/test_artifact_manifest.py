"""V1 证据清单（manifest）单测：确定性、可重放、不含全文。

验收口径（纵向拓展方针 V1）：
- manifest 确定性：键排序、空白归一、排除时间戳——同输入两次构建逐字节相等；
- 证据文本截断要如实标 truncated=true 并存完整块 hash（重放才对得上）；
- manifest 只存引用与 hash，不存全文（体积/隐私）；
- eid（本次回答内编号）必须映射到稳定 chunk_id。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.verification.manifest import build_manifest


def _eid_map() -> dict[int, dict]:
    return {
        1: {"text": "Alpha 方法在 2024 年报告了 12.5% 的提升。\n第二行。",
            "page": 6, "section_path": "Experiments", "chunk_id": "c_aaa",
            "block_ids": ["b1", "b2"]},
        2: {"text": "Beta 数据集包含 8,000 篇论文。",
            "page": 2, "section_path": "Dataset", "chunk_id": "c_bbb",
            "block_ids": ["b3"]},
    }


def _claims() -> list[dict]:
    return [
        {"text": "Alpha 方法提升了 12.5%。", "status": "supported",
         "quote_status": "verified", "semantic_status": "yes",
         "support": [{"eid": "E1", "page": 7, "chunk_id": "c_aaa",
                      "quote": "12.5% 的提升", "block_id": "b2"}]},
        {"text": "未检索到 Beta 的失败率。", "status": "absent",
         "quote_status": "", "semantic_status": "no", "support": []},
    ]


def test_manifest_deterministic():
    """同输入两次构建（含键序扰动）→ manifest JSON 逐字节相等。"""
    m1 = build_manifest("answer", "答案文本 [E1]", _claims(), ["quote_unverified:1"],
                        _eid_map(), paper_ids=["p_2", "p_1"], model="m", prompt_version="1.0")
    m2 = build_manifest("answer", "答案文本 [E1]", _claims(), ["quote_unverified:1"],
                        _eid_map(), paper_ids=["p_1", "p_2"], model="m", prompt_version="1.0")
    s1 = __import__("json").dumps(m1, sort_keys=True, ensure_ascii=False)
    s2 = __import__("json").dumps(m2, sort_keys=True, ensure_ascii=False)
    assert s1 == s2, "同输入必须产出同一 manifest（paper_ids 顺序不敏感）"
    assert "time" not in s1 and "created" not in s1, "manifest 不含时间戳（排除时间戳）"


def test_manifest_no_full_text():
    """manifest 存引用与 hash，不存全文。"""
    import json
    m = build_manifest("answer", "答案文本", _claims(), [], _eid_map(),
                       paper_ids=[], model="", prompt_version="")
    raw = json.dumps(m, ensure_ascii=False)
    full_text = _eid_map()[1]["text"]
    assert full_text not in raw, "证据全文不得进入 manifest"
    assert "答案文本" not in raw.replace("text_len", ""), "产物全文不得进入 manifest"


def test_manifest_truncation_flag():
    """证据被 text[:1200] 截断时 truncated=true，且 hash 针对完整块文本。"""
    long_text = "X" * 3000
    em = {1: {"text": long_text, "page": 0, "section_path": "s",
              "chunk_id": "c_long", "block_ids": ["b1"]}}
    m = build_manifest("answer", "t", [], [], em, paper_ids=[], model="", prompt_version="")
    ev = m["evidence"][str(1)] if "1" in m.get("evidence", {}) else m["evidence"]["E1"]
    assert ev["truncated"] is True
    assert ev["text_sha256"] != "" and ev["text_len"] == 3000


def test_manifest_eid_maps_to_stable_ids():
    """E#（会话内编号）必须映射到稳定 chunk_id，重放不靠 E#。"""
    m = build_manifest("answer", "t", _claims(), [], _eid_map(),
                       paper_ids=[], model="", prompt_version="")
    e1 = m["evidence"]["E1"]
    assert e1["chunk_id"] == "c_aaa"
    claim_support = m["claims"][0]["support"][0]
    assert claim_support["chunk_id"] == "c_aaa", "support 也要落稳定 chunk_id"
    assert claim_support.get("block_id") == "b2"


def test_manifest_claim_coverage():
    """每条 claim 有 hash 与状态；无 support 的 claim（absent）不假装有证据。"""
    m = build_manifest("answer", "t", _claims(), [], _eid_map(),
                       paper_ids=[], model="", prompt_version="")
    c0, c1 = m["claims"][0], m["claims"][1]
    assert c0["status"] == "supported" and c0["text_sha256"]
    assert c1["status"] == "absent" and c1["support"] == []
