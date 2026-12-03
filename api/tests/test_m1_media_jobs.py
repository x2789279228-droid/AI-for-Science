"""图描述/公式读法作业链路（jobs.submit_figure_desc → _run_figure_desc）单测。

R3 拆分前补测（G4：jobs.py 语句覆盖率拆前 ≥80%）：作业提交与执行体此前零覆盖。
media_desc/chunking/indexing 全部 monkeypatch——被测对象是作业编排（进度/消息/
缓存重建/失败不翻转入库语义），不是描述生成本身。
"""
from __future__ import annotations

import json
import time

import pytest

from app import cache, config, db, jobs


@pytest.fixture()
def parsed_paper(monkeypatch):
    """造一篇已入库 + DocIR 落盘的论文（含 figure 与 latex 块，满足媒体作业触发条件）。

    DocIR 写进真实会话 DOCIR_DIR（conftest 密闭目录，按进程一次性）——jobs 模块以
    `from .config import DOCIR_DIR` 模块级绑定该路径，patch config 无效，写真实目录最稳。
    """
    import uuid
    paper_id = f"p_media_{uuid.uuid4().hex[:8]}"
    docir = {
        "meta": {"title": "Media Test", "page_count": 1, "long_doc": False},
        "toc": [],
        "blocks": [
            {"id": "b1", "type": "paragraph", "text": "body text", "page": 0,
             "bbox": [0, 0, 10, 10], "section_path": "1"},
            {"id": "b2", "type": "formula", "text": "E=mc^2", "latex": "E=mc^2",
             "page": 0, "bbox": [0, 0, 5, 5], "section_path": "1"},
        ],
        "tables": [],
        "references": [],
        "figures": [{"id": "f1", "page": 0, "caption": "fig", "bbox": [0, 0, 8, 8]}],
    }
    docir_path = config.DOCIR_DIR / f"{paper_id}.json"
    docir_path.write_text(json.dumps(docir), encoding="utf-8")
    with db.tx() as c:
        c.execute("INSERT INTO papers(id,title,arxiv_id,file_path,file_hash,page_count,"
                  "docir_path,created_at,doc_type) VALUES(?,?,?,?,?,?,?,?,?)",
                  (paper_id, "Media Test", "2401.00001", str(config.UPLOAD_DIR / f"{paper_id}.pdf"),
                   f"hash_{paper_id}", 1, str(docir_path), 1.0, "paper"))
    return paper_id, docir


def _seed_desc_and_read(paper_id: str) -> None:
    """media_desc 真实函数会写缓存表——假实现同样落库，作业读回 descs/reads 才有值。"""
    with db.tx() as c:
        c.execute("INSERT INTO figure_descs(figure_key,paper_id,figure_id,descr,created_at)"
                  " VALUES('k1',?,?,?,?)", (paper_id, "f1", "fig desc", time.time()))
        c.execute("INSERT INTO formula_reads(block_key,paper_id,block_id,reading,created_at)"
                  " VALUES('k2',?,?,?,?)", (paper_id, "b2", "质能等价", time.time()))


def test_figure_desc_job_success_and_index_rebuild(parsed_paper, monkeypatch):
    """成功路径：descs/reads 进 chunk 参数、索引重建、done 消息带统计、revision bump。"""
    paper_id, _ = parsed_paper
    calls: dict = {}
    _seed_desc_and_read(paper_id)

    monkeypatch.setattr("app.rag.media_desc.ensure_figure_descs",
                        lambda pid, d: calls.__setitem__("descs", (pid, d)) or (1, 0, 0))
    monkeypatch.setattr("app.rag.media_desc.ensure_formula_reads",
                        lambda pid, d: (1, 0, 0))

    def fake_chunk(view, figure_descs=None, formula_reads=None):
        calls["chunk_kwargs"] = {"figure_descs": figure_descs, "formula_reads": formula_reads}
        return [{"id": "c1", "paper_id": paper_id, "seq": 0, "text": "t", "page": 0,
                 "bbox": [0, 0, 1, 1], "kind": "detail", "section_path": ""}]

    captured: dict = {}
    monkeypatch.setattr("app.rag.chunking.chunk_docir", fake_chunk)
    monkeypatch.setattr("app.rag.indexing.index_chunks",
                        lambda pid, chunks: captured.update(pid=pid, n=len(chunks)) or len(chunks))

    rev_before = cache.get_revision()
    job_id = jobs.submit_figure_desc(paper_id)
    _wait_job_done(job_id)

    job = db.get_job(job_id)
    assert job["status"] == "done"
    assert "图描述 +1" in job["message"] and "读法 +1" in job["message"]
    assert calls["chunk_kwargs"]["figure_descs"] == {"f1": "fig desc"}
    assert calls["chunk_kwargs"]["formula_reads"] == {"b2": "质能等价"}
    assert captured == {"pid": paper_id, "n": 1}
    assert cache.get_revision() > rev_before
    assert calls["descs"][0] == paper_id


def test_figure_desc_job_failure_is_honest(parsed_paper, monkeypatch):
    """失败路径：worker 异常 → job error 如实标注（3.2 语义：不影响论文入库）。"""
    paper_id, _ = parsed_paper

    def boom(pid, d):
        raise RuntimeError("vlm down")

    monkeypatch.setattr("app.rag.media_desc.ensure_figure_descs", boom)

    job_id = jobs.submit_figure_desc(paper_id)
    _wait_job_done(job_id)
    job = db.get_job(job_id)
    assert job["status"] == "error"
    assert "RuntimeError" in job["message"]
    # 论文行不受作业失败影响
    assert db.query("SELECT id FROM papers WHERE id=?", (paper_id,))


def _wait_job_done(job_id: str, timeout: float = 15.0) -> None:
    t0 = time.time()
    while time.time() - t0 < timeout:
        job = db.get_job(job_id)
        if job and job["status"] in ("done", "error", "cancelled"):
            return
        time.sleep(0.05)
    raise TimeoutError(f"job {job_id} not finished")
