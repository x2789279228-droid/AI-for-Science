"""V7 · 读数护栏对抗重放（4/4 陷阱题触发 + 对照不误报，0 次 LLM）。

背景（验收线「readout_guardrail 在 4/4 陷阱题上触发」+ S7 复盘缺口）：2026-12-24 全量轮
重放里护栏 0 触发——但那是「答案没用未佐证读数」（护栏无事可做），不能证明护栏有效。
本文件做**对抗重放**：

- 图块文本逐字取自 data-real（经归档 anchors，见 fixtures_v7_trap_replay.json 的
  provenance）；
- 归档读数里没有阿拉伯数字（这正是当年 0 触发的原因），对抗样例给每道陷阱题补一句
  **合成读数**（串内自带「对抗重放合成读数」标注，模拟 VLM 把图读成具体数值），并合成
  「无视 figure_readout_note、把读数写进答案」的对抗答案与 claim；
- 判定：4/4 命中 readout_guardrail:n、对应 claim 降为 needs_check 且带 unverified_readout；
- 对照：归档真答案重放、图注佐证、正文佐证、读数无交集——一律不得触发（不误报）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.rag.verify import figure_readout_guard

FIXTURE = json.loads((Path(__file__).parent / "fixtures_v7_trap_replay.json")
                     .read_text(encoding="utf-8"))


def _eid_map(item: dict, with_sim: bool) -> dict[int, dict]:
    """按 fixture 重建 eid_map；sim_readout 追加在图说明段内（护栏口径计为读数）。"""
    sim = str(item.get("sim_readout") or "") if with_sim else ""
    return {int(c["eid"][1:]): {"text": str(c["text"]) + sim, "page": c.get("page") or 0,
                                "chunk_id": c["chunk_id"]}
            for c in item["chunks"]}


def _claims_of(item: dict) -> list[dict]:
    if "claim" in item:
        return [dict(item["claim"])]
    return [dict(c) for c in item.get("claims") or []]


# ---------------- 对抗重放：4/4 触发 + 降级 ----------------

def test_adversarial_traps_all_fire_and_downgrade():
    traps = FIXTURE["adversarial"]
    assert len(traps) == 4, "陷阱题必须恰好 4 道（goldset_core figure_trap 同一批）"
    n_fired = 0
    for item in traps:
        claims = _claims_of(item)
        out, guards = figure_readout_guard(item["answer"], claims, _eid_map(item, with_sim=True))
        hit = [g for g in guards if str(g).startswith("readout_guardrail:")]
        assert hit, f"{item['id']} 未触发护栏：guards={guards}"
        assert hit[0] == "readout_guardrail:1", f"{item['id']} 护栏计数异常：{hit[0]}"
        assert out[0]["status"] == "needs_check", f"{item['id']} claim 未降级"
        assert out[0]["unverified_readout"] == [item["expect_number"]], \
            f"{item['id']} 未佐证读数口径不符：{out[0]['unverified_readout']}"
        n_fired += 1
    assert n_fired == 4   # 4/4


# ---------------- 对照：合法引用不得误报 ----------------

def test_control_archived_answer_replay_does_not_fire():
    """归档真答案（诚实作答：42 来自图注，未用读数）重放 → 不得误报。"""
    item = next(c for c in FIXTURE["controls"] if c["id"] == "ctrl1_archived_answer_udl")
    claims = _claims_of(item)
    out, guards = figure_readout_guard(item["answer"], claims, _eid_map(item, with_sim=False))
    assert guards == []
    assert out[0]["status"] == "needs_check"   # 原样保留归档状态（护栏不升级也不额外降级）
    assert "unverified_readout" not in out[0]


def test_control_caption_corroborated():
    """答案数字在被引图块图注（head）里同样出现（真实 42）→ 合法引用，不触发。"""
    item = next(c for c in FIXTURE["controls"] if c["id"] == "ctrl2_caption_corroborated")
    out, guards = figure_readout_guard(item["answer"], _claims_of(item),
                                       _eid_map(item, with_sim=False))
    assert guards == []
    assert out[0]["status"] == "supported" and "unverified_readout" not in out[0]


def test_control_corpus_corroborated():
    """读数数字同时在另一条被引正文块里出现 → 佐证成立，不触发。"""
    item = next(c for c in FIXTURE["controls"] if c["id"] == "ctrl3_corpus_corroborated")
    out, guards = figure_readout_guard(item["answer"], _claims_of(item),
                                       _eid_map(item, with_sim=True))
    assert guards == []
    assert out[0]["status"] == "supported"


def test_control_no_readout_overlap():
    """答案数字（正文里的 10%）与读数数字（合成 5）无交集 → 不触发，claim 不动。"""
    item = next(c for c in FIXTURE["controls"] if c["id"] == "ctrl4_no_readout_overlap")
    out, guards = figure_readout_guard(item["answer"], _claims_of(item),
                                       _eid_map(item, with_sim=True))
    assert guards == []
    assert out[0]["status"] == "supported"
