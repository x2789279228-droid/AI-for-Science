r"""深挖工程 1a.4：元数据回填单测——采纳规则 / 幂等 / dry-run 零写入 /
backfill_ref_years 不冲外部年份。全部离线（网络与缓存打桩）。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from app import db


@pytest.fixture(autouse=True)
def _isolated_db(tmp_path, monkeypatch):
    """独立 tmp_path 库：backfill main() 扫描全表 references，不能依赖会话库无他人遗留行。"""
    import threading

    import app.db._runtime as rt

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "backfill_ref_meta.db")
    old_local = rt._local
    rt._local = threading.local()
    db.init_db()
    yield
    conn = getattr(rt._local, "conn", None)
    if conn is not None:
        conn.close()
    rt._local = old_local


def test_adopt_rule_equality_and_containment():
    import backfill_ref_meta as bm
    assert bm.adopted("BERT: Pre-training of Deep Bidirectional Transformers",
                      "bert pretraining of deep bidirectional transformers")
    # 包含关系（较短边 ≥25）
    assert bm.adopted("Exploring the limits of transfer learning with a unified "
                      "text-to-text transformer, 2019",
                      "Exploring the Limits of Transfer Learning with a Unified "
                      "Text-to-Text Transformer")
    # 短标题包含不采（防误配）
    assert not bm.adopted("BERT: Pre-training of Deep Bidirectional Transformers for "
                          "Language Understanding", "BERT")
    # 无关标题不采
    assert not bm.adopted("Attention Is All You Need", "Deep residual learning for image recognition")


def _seed_refs(pid: str) -> None:
    db.init_db()
    with db.tx() as c:
        c.execute("INSERT OR REPLACE INTO papers(id,title,file_path,file_hash,created_at,"
                  "meta_json) VALUES (?,?,?,?,?,?)", (pid, pid, "x.pdf", pid, 0, "{}"))
        c.execute('DELETE FROM "references" WHERE paper_id=?', (pid,))
        c.execute('INSERT INTO "references"(id,paper_id,idx,raw,title,arxiv_id,year) '
                  "VALUES(?,?,?,?,?,?,?)", (f"{pid}_r1", pid, 1, "raw1",
                                            ("BERT: Pre-training of Deep Bidirectional "
                                            "Transformers for Language Understanding"),
                                            "1810.04805", 2018))
        c.execute('INSERT INTO "references"(id,paper_id,idx,raw,title,arxiv_id,year) '
                  "VALUES(?,?,?,?,?,?,?)", (f"{pid}_r2", pid, 2, "raw2",
                                            "Attention Is All You Need", "", 0))


class _FakeResp:
    def __init__(self, payload):
        self._p = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._p


def test_backfill_meta_apply_idempotent_and_dry(monkeypatch):
    """dry-run 不落库；--apply 幂等（第二次改动 0 行）。"""
    import backfill_ref_meta as bm
    pid = "p_bfm_test"
    _seed_refs(pid)
    # 桩：S2 batch 返回 BERT 元数据；标题解析返回 ATT 元数据
    def fake_post(url, **kw):
        ids = kw.get("json", {}).get("ids", [])
        out = []
        for sid in ids:
            if sid.startswith("ARXIV:"):
                out.append({"title": "BERT: Pre-training of Deep Bidirectional "
                                     "Transformers for Language Understanding",
                            "year": 2019, "externalIds": {"ArXiv": "1810.04805"},
                            "citationCount": 9000, "authors": [{"name": "J. Devlin"}],
                            "abstract": "", "openAccessPdf": None, "venue": "NAACL"})
            else:
                out.append(None)
        return _FakeResp(out)

    def fake_get(url, **kw):
        return _FakeResp({})

    monkeypatch.setattr(bm.Limiter, "post", lambda self, url, **kw: fake_post(url, **kw))
    monkeypatch.setattr(bm.Limiter, "get", lambda self, url, **kw: fake_get(url, **kw))
    monkeypatch.setattr(bm, "_openalex_provider", lambda q, limit: {
        "ok": True, "entries": [{"title": "Attention Is All You Need", "year": 2017,
                                 "doi": "", "arxiv_id": "1706.03762", "citation_count": 50,
                                 "venue": "NIPS", "authors": [], "abstract": "",
                                 "sources": ["openalex"], "pdf_url": ""}] if "Attention" in q
        else {"ok": True, "entries": []}})
    monkeypatch.setattr(bm, "_tool_cache_read", lambda ns, k: None)
    monkeypatch.setattr(bm, "_tool_cache_write", lambda ns, k, v: None)
    monkeypatch.setattr("app.rag.discovery._tool_cache_write", lambda ns, k, v: None)
    monkeypatch.setattr("app.rag.discovery._tool_cache_read", lambda ns, k: None)

    import io
    # dry-run：不写库
    monkeypatch.setattr(sys, "argv", ["backfill_ref_meta"])
    buf = io.StringIO()
    monkeypatch.setattr(sys, "stdout", buf)
    bm.main()
    assert "dry-run" in buf.getvalue()
    r = db.query('SELECT year, ext_source FROM "references" WHERE id=?', (f"{pid}_r1",))[0]
    assert r["ext_source"] == "" and int(r["year"]) == 2018, "dry-run 不得写库"
    # apply：写库（外部年份 2019 覆盖解析 2018，year_source=external）
    monkeypatch.setattr(sys, "argv", ["backfill_ref_meta", "--apply"])
    bm.main()
    r1 = db.query('SELECT year, year_source, ext_source, ext_title FROM "references" '
                  'WHERE id=?', (f"{pid}_r1",))[0]
    assert int(r1["year"]) == 2019 and r1["year_source"] == "external"
    assert r1["ext_source"] == "s2" and "BERT" in r1["ext_title"]
    r2 = db.query('SELECT year, ext_source, resolved_at FROM "references" WHERE id=?',
                  (f"{pid}_r2",))[0]
    assert int(r2["year"]) == 2017 and r2["ext_source"] == "openalex"
    # 幂等：第二次 apply 后 resolved_at 行不再进更新流（改动 0）
    resolved_before = db.query('SELECT resolved_at FROM "references" WHERE id=?',
                               (f"{pid}_r1",))[0]["resolved_at"]
    monkeypatch.setattr(sys, "argv", ["backfill_ref_meta", "--apply"])
    buf2 = io.StringIO()
    monkeypatch.setattr(sys, "stdout", buf2)
    bm.main()
    resolved_after = db.query('SELECT resolved_at FROM "references" WHERE id=?',
                              (f"{pid}_r1",))[0]["resolved_at"]
    assert resolved_before == resolved_after, "已解析行重跑不得重写（断点续跑语义）"
    assert "待处理 (arxiv 0 / doi 0 / title 0)" in buf2.getvalue()
    with db.tx() as c:
        c.execute('DELETE FROM "references" WHERE paper_id=?', (pid,))
        c.execute("DELETE FROM papers WHERE id=?", (pid,))


def test_backfill_years_never_overwrites_external(monkeypatch):
    """1a.4 协调：year_source=external 的行不被解析规则冲掉。"""
    import backfill_ref_years as by
    pid = "p_bfy_test"
    _seed_refs(pid)
    with db.tx() as c:
        c.execute('UPDATE "references" SET year=?, year_source=? WHERE id=?',
                  (2019, "external", f"{pid}_r1"))     # 外部年份 2019；raw 里可推出 2018
        c.execute('UPDATE "references" SET year=?, year_source=? WHERE id=?',
                  (1999, "parse", f"{pid}_r2"))        # parse 行会被重算
    monkeypatch.setattr(sys, "argv", ["backfill_ref_years", "--apply"])
    import io
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    by.main()
    r1 = db.query('SELECT year FROM "references" WHERE id=?', (f"{pid}_r1",))[0]
    assert int(r1["year"]) == 2019, "外部年份不得被解析规则覆盖"
    with db.tx() as c:
        c.execute('DELETE FROM "references" WHERE paper_id=?', (pid,))
        c.execute("DELETE FROM papers WHERE id=?", (pid,))
