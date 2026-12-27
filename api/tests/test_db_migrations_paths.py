"""数据库迁移路径补测：旧 schema 升级、文本/索引回填、幂等与全量 init_db。

所有测试库都在 tmp_path 下手工建旧 schema（只含旧列/旧索引并插 2–3 行），
绝不打开 data/ 或 data-real/。迁移函数是幂等 ALTER / CREATE IF NOT EXISTS。
"""
from __future__ import annotations

import sqlite3
import threading

import pytest

from app import db
from app.db import migrations as mig
from app.textutil import cjk_bigram


def _conn(path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def _cols(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')}


def _indexes(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f'PRAGMA index_list("{table}")')}


def _dump(path) -> dict:
    """DDL + 全部用户表数据快照（用于幂等/无写入断言）。"""
    conn = _conn(path)
    try:
        objects = [tuple(r) for r in conn.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' ORDER BY type, name")]
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' AND name NOT LIKE 'chunks_fts%' ORDER BY name")]
        rows = {}
        for t in tables:
            try:
                rows[t] = [tuple(r) for r in conn.execute(f'SELECT * FROM "{t}" ORDER BY rowid')]
            except sqlite3.OperationalError:
                rows[t] = []
        return {"objects": objects, "rows": rows}
    finally:
        conn.close()


# ---------- 缺表早退（迁移在空库/缺表上静默跳过） ----------

def test_migrations_skip_missing_tables_without_error(tmp_path):
    """空库上调各迁移：缺目标表的分支直接返回（不建假表），chunks_context 建 FTS 影子表。"""
    conn = _conn(tmp_path / "empty.db")
    try:
        mig._migrate_tracked_items_meta(conn)
        mig._migrate_references_rich(conn)
        mig._migrate_reference_meta(conn)
        mig._migrate_papers_module1(conn)
        mig._migrate_papers_dedup2(conn)
        mig._migrate_papers_doc_type(conn)
        mig._migrate_chunks_context(conn)
        mig._migrate_qa_prompt_version(conn)
        mig._migrate_qa_run_tag(conn)
        mig._migrate_qa_doc_mode(conn)
        mig._migrate_writing_drafts_v6(conn)
        mig._migrate_translations_v9(conn)
        conn.commit()
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        assert "papers" not in tables and "chunks" not in tables, "缺表迁移不得顺手建表"
        assert "chunks_fts_ctx" in tables and "chunks_fts_ctx_llm" in tables
        # 缺表时 qa/papers 迁移的列探测分支未抛错
        assert _cols(conn, "chunks") == set()
    finally:
        conn.close()


# ---------- papers：三代列升级 + 唯一索引替换 ----------

def test_old_papers_schema_upgrades_columns_and_dedup_index(tmp_path):
    """旧 papers：补 module1/dedup2/doc_type 三批列；旧单列唯一索引换成复合唯一索引。"""
    conn = _conn(tmp_path / "old_papers.db")
    try:
        conn.executescript("""
        CREATE TABLE papers (
          id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', arxiv_id TEXT DEFAULT '',
          file_path TEXT NOT NULL, file_hash TEXT NOT NULL, page_count INTEGER DEFAULT 0,
          docir_path TEXT DEFAULT '', version TEXT DEFAULT '', supersedes TEXT DEFAULT '',
          created_at REAL NOT NULL, meta_json TEXT DEFAULT '{}');
        CREATE UNIQUE INDEX idx_papers_file_hash ON papers(file_hash);
        INSERT INTO papers(id,title,file_path,file_hash,created_at,meta_json)
          VALUES('p_old1','Old Paper One','a.pdf','hash_a',1.0,'{}'),
                ('p_old2','Old Paper Two','b.pdf','hash_b',2.0,'{}');
        """)
        mig._migrate_papers_module1(conn)
        mig._migrate_papers_dedup2(conn)
        mig._migrate_papers_doc_type(conn)
        conn.commit()

        cols = _cols(conn, "papers")
        for name in ("family_id", "status", "superseded_by", "abstract", "authors_json",
                     "content_sig", "paper_vec", "meta_source", "doi", "pub_year", "venue",
                     "doc_type"):
            assert name in cols, f"缺迁移列 {name}"
        rows = {r["id"]: r for r in conn.execute("SELECT * FROM papers")}
        assert rows["p_old1"]["title"] == "Old Paper One"
        assert rows["p_old1"]["file_hash"] == "hash_a" and rows["p_old2"]["file_hash"] == "hash_b"
        assert rows["p_old1"]["status"] == "active"
        assert rows["p_old1"]["doc_type"] == "paper"
        assert rows["p_old1"]["authors_json"] == "[]" and rows["p_old1"]["meta_source"] == ""
        assert rows["p_old1"]["doi"] == "" and rows["p_old1"]["pub_year"] == 0
        assert rows["p_old1"]["venue"] == "" and rows["p_old1"]["abstract"] == ""

        idx = {r["name"]: r for r in conn.execute("PRAGMA index_list(papers)")}
        assert "idx_papers_file_hash" not in idx, "旧单列唯一索引必须被替换"
        assert "idx_papers_file_type_hash" in idx
        assert idx["idx_papers_file_type_hash"]["unique"] == 1

        # 复合唯一语义：同 file_hash 可存另一 doc_type，同类型重复插入被拒
        conn.execute("INSERT INTO papers(id,title,file_path,file_hash,created_at,doc_type) "
                     "VALUES('p_dup','dup','c.pdf','hash_a',3.0,'general')")
        conn.commit()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO papers(id,title,file_path,file_hash,created_at,doc_type) "
                         "VALUES('p_dup2','dup','d.pdf','hash_a',4.0,'paper')")
        conn.rollback()

        before = _dump(tmp_path / "old_papers.db")
        mig._migrate_papers_module1(conn)
        mig._migrate_papers_dedup2(conn)
        mig._migrate_papers_doc_type(conn)
        conn.commit()
        assert _dump(tmp_path / "old_papers.db") == before, "再迁移一次必须零变化"
    finally:
        conn.close()


# ---------- chunks / qa_logs / references / tracked_items 列升级 ----------

def test_old_chunks_qa_references_tracked_columns_upgraded_rows_preserved(tmp_path):
    """旧 chunks/qa_logs/references/tracked_items：补所有新列且默认值正确、旧行逐字段保留。"""
    conn = _conn(tmp_path / "old_misc.db")
    try:
        conn.executescript("""
        CREATE TABLE chunks(id TEXT PRIMARY KEY, paper_id TEXT, seq INTEGER, text TEXT);
        INSERT INTO chunks(id,paper_id,seq,text) VALUES
          ('c1','p1',0,'old chunk one'), ('c2','p1',1,'old chunk two');
        CREATE TABLE qa_logs(id INTEGER PRIMARY KEY, question TEXT, ts REAL);
        INSERT INTO qa_logs(id,question,ts) VALUES(1,'old question',10.0);
        CREATE TABLE "references"(id TEXT PRIMARY KEY, paper_id TEXT, idx INTEGER, raw TEXT);
        INSERT INTO "references"(id,paper_id,idx,raw) VALUES('r1','p1',0,'[1] Old ref');
        CREATE TABLE tracked_items(id TEXT PRIMARY KEY, title TEXT);
        INSERT INTO tracked_items(id,title) VALUES('ti1','Tracked old title');
        """)
        mig._migrate_chunks_context(conn)
        mig._migrate_qa_prompt_version(conn)
        mig._migrate_qa_run_tag(conn)
        mig._migrate_qa_doc_mode(conn)
        mig._migrate_references_rich(conn)
        mig._migrate_reference_meta(conn)
        mig._migrate_tracked_items_meta(conn)
        conn.commit()

        chunks = {r["id"]: r for r in conn.execute("SELECT * FROM chunks")}
        chunk_cols = _cols(conn, "chunks")
        for name in ("text_index", "section_hier", "pages_json", "vec_ctx", "text_index_llm",
                     "vec_ctx_llm", "figure_id", "has_formula"):
            assert name in chunk_cols, f"chunks 缺列 {name}"
        assert chunks["c1"]["text"] == "old chunk one"
        assert chunks["c1"]["text_index"] == "" and chunks["c1"]["section_hier"] == ""
        assert chunks["c1"]["pages_json"] == "[]" and chunks["c1"]["has_formula"] == 0
        assert chunks["c1"]["vec_ctx"] is None and chunks["c1"]["figure_id"] == ""

        qa = conn.execute("SELECT * FROM qa_logs WHERE id=1").fetchone()
        assert qa["question"] == "old question" and qa["ts"] == 10.0
        assert qa["prompt_version"] == "" and qa["run_tag"] == "" and qa["doc_mode"] == ""

        ref = conn.execute('SELECT * FROM "references" WHERE id=\'r1\'').fetchone()
        assert ref["raw"] == "[1] Old ref"
        assert ref["authors"] == "" and ref["year"] == 0 and ref["venue"] == ""
        assert ref["title_norm"] == ""
        assert ref["year_source"] == "" and ref["ext_source"] == "" and ref["ext_id"] == ""
        assert ref["ext_title"] == "" and ref["citation_count"] == 0 and ref["resolved_at"] == 0
        assert "idx_refs_title_norm" in _indexes(conn, "references")

        ti = conn.execute("SELECT * FROM tracked_items WHERE id='ti1'").fetchone()
        assert ti["title"] == "Tracked old title"
        assert ti["abstract"] == "" and ti["venue"] == "" and ti["citation_count"] is None

        before = _dump(tmp_path / "old_misc.db")
        mig._migrate_chunks_context(conn)
        mig._migrate_qa_prompt_version(conn)
        mig._migrate_qa_run_tag(conn)
        mig._migrate_qa_doc_mode(conn)
        mig._migrate_references_rich(conn)
        mig._migrate_reference_meta(conn)
        mig._migrate_tracked_items_meta(conn)
        conn.commit()
        assert _dump(tmp_path / "old_misc.db") == before, "重复迁移不得新增列/改数据"
    finally:
        conn.close()


# ---------- cjk 回填 + 旧 FTS 重建 ----------

def test_cjk_migration_adds_column_backfills_and_rebuilds_legacy_fts(tmp_path):
    """旧 chunks 无 text_cjk、旧 chunks_fts 用 text 列：迁移补列并回填 bigram、重建 FTS 并补行。"""
    conn = _conn(tmp_path / "old_cjk.db")
    try:
        conn.executescript("""
        CREATE TABLE chunks(id TEXT PRIMARY KEY, paper_id TEXT, seq INTEGER, text TEXT);
        INSERT INTO chunks(id,paper_id,seq,text) VALUES
          ('c1','p1',0,'注意力机制'), ('c2','p1',1,'plain ascii text');
        CREATE VIRTUAL TABLE chunks_fts USING fts5(chunk_id UNINDEXED, paper_id UNINDEXED, text);
        INSERT INTO chunks_fts(chunk_id,paper_id,text) VALUES('legacy','p1','legacy text');
        """)
        mig._migrate_cjk_index(conn)
        conn.commit()

        assert "text_cjk" in _cols(conn, "chunks")
        rows = {r["id"]: r["text_cjk"] for r in conn.execute("SELECT id,text_cjk FROM chunks")}
        assert rows["c1"] == cjk_bigram("注意力机制") and rows["c1"]
        assert rows["c2"] == cjk_bigram("plain ascii text")

        fts_cols = _cols(conn, "chunks_fts")
        assert "text_cjk" in fts_cols and "text" not in fts_cols, "旧 FTS 表必须按新 schema 重建"
        fts_rows = {r["chunk_id"]: r["text_cjk"] for r in conn.execute(
            "SELECT chunk_id,text_cjk FROM chunks_fts")}
        assert set(fts_rows) == {"c1", "c2"}, "旧孤儿行清掉，缺行按 chunks 补齐"
        assert fts_rows["c1"] == rows["c1"] and fts_rows["c2"] == rows["c2"]
        hits = conn.execute("SELECT chunk_id FROM chunks_fts WHERE chunks_fts MATCH ?",
                            ("注意",)).fetchall()
        assert {r[0] for r in hits} == {"c1"}, "FTS 检索命中回填后的中文 bigram"

        # 幂等：再跑一次不新增重复行 / 不改值
        mig._migrate_cjk_index(conn)
        conn.commit()
        assert {r["id"]: r["text_cjk"] for r in conn.execute(
            "SELECT id,text_cjk FROM chunks")} == rows
        assert conn.execute("SELECT COUNT(*) FROM chunks_fts").fetchone()[0] == 2
    finally:
        conn.close()


# ---------- 全量 init_db 升级路径（临时库，不碰 data/） ----------

def test_init_db_upgrades_legacy_db_and_second_run_changes_nothing(tmp_path, monkeypatch):
    """完整 init_db：旧库升级后旧数据逐字段保留、新列/索引到位；第二次执行 DDL/数据零变化。"""
    db_file = tmp_path / "legacy.db"
    pre = _conn(db_file)
    try:
        pre.executescript("""
        CREATE TABLE papers (
          id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', arxiv_id TEXT DEFAULT '',
          file_path TEXT NOT NULL, file_hash TEXT NOT NULL, page_count INTEGER DEFAULT 0,
          docir_path TEXT DEFAULT '', version TEXT DEFAULT '', supersedes TEXT DEFAULT '',
          created_at REAL NOT NULL, meta_json TEXT DEFAULT '{}');
        CREATE UNIQUE INDEX idx_papers_file_hash ON papers(file_hash);
        INSERT INTO papers(id,title,file_path,file_hash,created_at,meta_json)
          VALUES('p_legacy','Legacy Paper','old.pdf','hash_legacy',1.0,'{"k":"v"}');
        CREATE TABLE chunks(id TEXT PRIMARY KEY, paper_id TEXT, seq INTEGER, text TEXT);
        INSERT INTO chunks VALUES('c_legacy','p_legacy',0,'遗留正文 legacy text');
        CREATE VIRTUAL TABLE chunks_fts USING fts5(chunk_id UNINDEXED, paper_id UNINDEXED, text);
        CREATE TABLE qa_logs(id INTEGER PRIMARY KEY, question TEXT, ts REAL);
        INSERT INTO qa_logs(id,question,ts) VALUES(7,'legacy q',5.0);
        CREATE TABLE "references"(id TEXT PRIMARY KEY, paper_id TEXT, idx INTEGER, raw TEXT);
        INSERT INTO "references" VALUES('r_legacy','p_legacy',0,'[1] Legacy ref');
        CREATE TABLE tracked_items(id TEXT PRIMARY KEY, title TEXT);
        INSERT INTO tracked_items VALUES('ti_legacy','Legacy tracked');
        """)
        pre.commit()
    finally:
        pre.close()

    monkeypatch.setattr(db, "DB_PATH", db_file)
    import app.db._runtime as rt
    old_local = rt._local
    rt._local = threading.local()
    try:
        db.init_db()
        conn = _conn(db_file)
        try:
            paper = conn.execute("SELECT * FROM papers WHERE id='p_legacy'").fetchone()
            assert paper["title"] == "Legacy Paper" and paper["file_hash"] == "hash_legacy"
            assert paper["meta_json"] == '{"k":"v"}'
            assert paper["doc_type"] == "paper" and paper["status"] == "active"
            assert "idx_papers_file_type_hash" in _indexes(conn, "papers")
            chunk = conn.execute("SELECT * FROM chunks WHERE id='c_legacy'").fetchone()
            assert chunk["text"] == "遗留正文 legacy text"
            assert chunk["text_cjk"] == cjk_bigram("遗留正文 legacy text")
            assert "text_index" in _cols(conn, "chunks")
            fts = conn.execute("SELECT chunk_id,text_cjk FROM chunks_fts").fetchall()
            assert {r[0] for r in fts} == {"c_legacy"}
            qa = conn.execute("SELECT * FROM qa_logs WHERE id=7").fetchone()
            assert qa["question"] == "legacy q" and qa["prompt_version"] == ""
            ref = conn.execute("SELECT * FROM \"references\" WHERE id='r_legacy'").fetchone()
            assert ref["raw"] == "[1] Legacy ref" and ref["title_norm"] == ""
            ti = conn.execute("SELECT * FROM tracked_items WHERE id='ti_legacy'").fetchone()
            assert ti["title"] == "Legacy tracked" and ti["abstract"] == ""
        finally:
            conn.close()

        before = _dump(db_file)
        temp_conn = getattr(rt._local, "conn", None)
        if temp_conn is not None:
            temp_conn.close()
        rt._local = threading.local()
        db.init_db()
        assert _dump(db_file) == before, "已是新 schema 的库再次 init_db：DDL 与数据零变化"
    finally:
        temp_conn = getattr(rt._local, "conn", None)
        if temp_conn is not None:
            temp_conn.close()
        rt._local = old_local


# ---------- FTS 重复/孤儿治理与 future_checks 去重键 ----------

def test_cjk_migration_dedupes_fts_keeps_orphan_cleanup_and_backfills_missing(tmp_path):
    """FTS 已有重复行时保留最小 rowid；孤儿行删除；缺失 chunk 行补齐（三路同跑）。"""
    conn = _conn(tmp_path / "cjk_dups.db")
    try:
        conn.executescript("""
        CREATE TABLE chunks(id TEXT PRIMARY KEY, paper_id TEXT, seq INTEGER, text TEXT);
        INSERT INTO chunks(id,paper_id,seq,text) VALUES
          ('c1','p1',0,'dup chunk text'), ('c2','p1',1,'missing chunk text');
        CREATE VIRTUAL TABLE chunks_fts USING fts5(
          chunk_id UNINDEXED, paper_id UNINDEXED, text_cjk, tokenize='unicode61');
        INSERT INTO chunks_fts(chunk_id,paper_id,text_cjk) VALUES
          ('c1','p1','dup old one'), ('c1','p1','dup old two'),
          ('ghost','p1','orphan row');
        """)
        mig._migrate_cjk_index(conn)
        conn.commit()
        rows = conn.execute("SELECT chunk_id, text_cjk FROM chunks_fts").fetchall()
        assert sorted(r[0] for r in rows) == ["c1", "c2"], "重复只留一条、孤儿清掉、缺行补齐"
        by_id = {r[0]: r[1] for r in rows}
        assert by_id["c1"] == cjk_bigram("dup chunk text"),             "F2 修复后已有 FTS 行按 chunks.text_cjk 重新同步（不再保留旧脏文本）"
        assert by_id["c2"] == cjk_bigram("missing chunk text"), "缺失行按回填后的 chunks.text_cjk 补齐"
        mig._migrate_cjk_index(conn)   # 幂等
        conn.commit()
        assert conn.execute("SELECT COUNT(*) FROM chunks_fts").fetchone()[0] == 2
    finally:
        conn.close()


def test_migrate_indexes_dedupes_future_checks_and_adds_unique_index(tmp_path):
    """future_checks 重复 idea_sig：保留 checked_at 最新（平局取大 rowid），再建唯一索引。"""
    conn = _conn(tmp_path / "indexes.db")
    try:
        conn.executescript("""
        CREATE TABLE qa_logs(id INTEGER PRIMARY KEY, ts REAL);
        CREATE TABLE jobs(id TEXT PRIMARY KEY, created_at REAL);
        CREATE TABLE recommendations(id INTEGER PRIMARY KEY, user_id TEXT);
        CREATE TABLE annotations(id TEXT PRIMARY KEY, user_id TEXT, paper_id TEXT);
        CREATE TABLE "references"(id TEXT PRIMARY KEY, paper_id TEXT, idx INTEGER);
        CREATE TABLE memory_events(id TEXT PRIMARY KEY, user_id TEXT, ts REAL);
        CREATE TABLE future_checks(id INTEGER PRIMARY KEY, idea_sig TEXT, checked_at REAL,
                                   payload TEXT DEFAULT '');
        INSERT INTO future_checks(id,idea_sig,checked_at,payload) VALUES
          (1,'sig_a',10.0,'old'), (2,'sig_a',20.0,'newest'),
          (3,'sig_b',30.0,'first'), (4,'sig_b',30.0,'tie-later'),
          (5,'sig_c',5.0,'only');
        """)
        mig._migrate_indexes(conn)
        conn.commit()
        kept = {r[0]: r[1] for r in conn.execute(
            "SELECT idea_sig, payload FROM future_checks")}
        assert kept == {"sig_a": "newest", "sig_b": "tie-later", "sig_c": "only"}
        idx = {r["name"]: r for r in conn.execute("PRAGMA index_list(future_checks)")}
        assert "idx_future_checks_sig" in idx
        assert idx["idx_future_checks_sig"]["unique"] == 1
        before = _dump(tmp_path / "indexes.db")
        mig._migrate_indexes(conn)   # 幂等：已无重复、唯一索引已存在
        conn.commit()
        assert _dump(tmp_path / "indexes.db") == before
    finally:
        conn.close()
