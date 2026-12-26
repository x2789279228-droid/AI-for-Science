"""证据融合的「每步保底」（修复四轮）：同一检索面下规划出多步子查询时，每一步的最优命中都要进证据包。

真跑成因（V3 充分性确认集 B）：「BERT-Base 在 SST-2 开发集上的准确率是多少？BERT-Base 一共有
多少参数？」——强制 reader 时两步的 aspect 都是原问题，按面保底只剩一组；第二步（参数量，
top_k=1）的命中被第一步的 10 块挤出前 8，模型如实回答「证据未提及参数量」，sufficiency 判
partial（金标 sufficient）。
"""
from __future__ import annotations

from app.agents.nodes import fuse as fuse_mod


def _hits(prefix: str, n: int, top: float, step_id: str) -> list[dict]:
    return [{"chunk_id": f"{prefix}{i}", "paper_id": "p1", "aspect": "Q", "query": "q",
             "step_id": step_id, "score": round(top - i * 0.01, 4), "text": f"text {prefix}{i}"}
            for i in range(n)]


def _fuse(results: list[dict], monkeypatch) -> list[str]:
    from app.config import settings

    monkeypatch.setattr(settings, "rerank_mode", "off")
    monkeypatch.setattr(fuse_mod.indexing, "rerank_available", lambda: False)
    out = fuse_mod.fuse_node({"raw_hits": results, "question": "Q", "plan": {"mode": "single", "steps": []}})
    return [h["chunk_id"] for h in out["evidence"]]


def test_second_step_best_hit_survives_a_dominant_first_step(monkeypatch):
    """第一步 12 块高分、第二步只有 1 块低分：按面保底救不了它（同一面），按步保底可以。"""
    results = _hits("a", 12, 1.0, "s1-1") + _hits("b", 1, 0.05, "s1-2")
    cids = _fuse(results, monkeypatch)
    assert "b0" in cids
    assert len(cids) == 8 and len(set(cids)) == 8          # 证据包仍是 8 块、不重复
    assert cids[0] == "a0"                                  # 第一步的最优仍在首位


def test_single_step_plan_is_unchanged(monkeypatch):
    """单步计划没有「步」维度的新增保底——证据包与原口径一致（前 8）。"""
    results = _hits("a", 12, 1.0, "s1-1")
    assert _fuse(results, monkeypatch) == [f"a{i}" for i in range(8)]


def test_steps_sharing_their_best_chunk_are_deduped(monkeypatch):
    """两步最优是同一块时只进一次，名额留给其余命中。"""
    shared = {"chunk_id": "x", "paper_id": "p1", "aspect": "Q", "query": "q",
              "step_id": "s1-2", "score": 0.9, "text": "shared"}
    results = _hits("a", 12, 1.0, "s1-1") + [shared, shared]
    cids = _fuse(results, monkeypatch)
    assert cids.count("x") == 1 and len(cids) == 8


def test_step_whose_best_is_shared_falls_back_to_its_next_best(monkeypatch):
    """两步最优撞同一块：第二步退取该步排名最高的未入选块（修复五轮：compare
    层数/参数量两步都被 Table 6 占最优，参数量正文块必须补进证据包）。"""
    shared = {"chunk_id": "a0", "paper_id": "p1", "aspect": "Q", "query": "q",
              "step_id": "s1-2", "score": 0.99, "text": "shared"}
    second = {"chunk_id": "b0", "paper_id": "p1", "aspect": "Q", "query": "q",
              "step_id": "s1-2", "score": 0.05, "text": "second"}
    results = _hits("a", 12, 1.0, "s1-1") + [shared, second]
    cids = _fuse(results, monkeypatch)
    assert "b0" in cids, "撞块步退取下一未入选块"
    assert cids.count("a0") == 1 and len(cids) == 8 and len(set(cids)) == 8


def test_hits_without_step_id_fall_back_to_aspect_floor_only(monkeypatch):
    """旧轨迹 / 没有 step_id 的命中：只按面保底，不报错。"""
    results = [{k: v for k, v in h.items() if k != "step_id"} for h in _hits("a", 12, 1.0, "s1-1")]
    assert _fuse(results, monkeypatch) == [f"a{i}" for i in range(8)]
