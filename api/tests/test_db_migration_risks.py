"""数据库迁移风险 F1/F2/F5 回归（A3-e）：先红后绿的独立库测试。

F1 迁移事务原子性（失败完整回滚、重试自愈）；F2 FTS 与 chunks 内容一次性重新同步；
F5 rollback 失败不再静默且不掩盖原异常。全部在 tmp_path 独立库上，不碰 data/。
"""
from __future__ import annotations

import sqlite3
import threading

import pytest

from app import db
from app.db import migrations as mig
from app.textutil import cjk_bigram


@pytest.fixture()
def isolated_db(tmp_path, monkeypatch):
    """独立 tmp_path 库：替换 DB_PATH 与线程本地连接，并保证收尾恢复原 _local。"""
    import app.db._runtime as rt

    old_local = rt._local
    rt._local = threading.local()
    path = tmp_path / "risk.db"
    monkeypatch.setattr(db, "DB_PATH", path)
    yield path
    conn = getattr(rt._local, "conn", None)
    if conn is not None:
        conn.close()
    rt._local = old_local


def _close_local_conn(path):
    """关闭 db 线程本地连接（必要时刷新 WAL），便于用裸 sqlite3 检查落盘状态。"""
    import app.db._runtime as rt
    conn = getattr(rt._local, "conn", None)
    if conn is not None:
        conn.close()
    rt._local = threading.local()


def _cols(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')}


# ---------- F1：迁移原子性（失败完整回滚 + 重试自愈） ----------

def test_f1_init_db_rolls_back_whole_migration_on_failure_then_retries(isolated_db, monkeypatch):
    """旧 chunks_fts(text 列) 库：后续迁移注入失败时，cjk 迁移的 DROP/ALTER/回填全部回滚。"""
    path = isolated_db
    conn = sqlite3.connect(path)
    conn.executescript("""
    CREATE TABLE chunks(id TEXT PRIMARY KEY, paper_id TEXT, seq INTEGER, text TEXT);
    INSERT INTO chunks(id,paper_id,seq,text) VALUES('c1','p1',0,'注意力 attention');
    CREATE VIRTUAL TABLE chunks_fts USING fts5(
      chunk_id UNINDEXED, paper_id UNINDEXED, text, tokenize='unicode61');
    INSERT INTO chunks_fts(chunk_id,paper_id,text) VALUES('c1','p1','注意力 attention');
    """)
    conn.commit()
    conn.close()

    orig = db._migrate_qa_doc_mode
    monkeypatch.setattr(db, "_migrate_qa_doc_mode",
                        lambda c: (_ for _ in ()).throw(RuntimeError("注入失败")))
    with pytest.raises(RuntimeError, match="注入失败"):
        db.init_db()
    _close_local_conn(path)

    raw = sqlite3.connect(path)
    try:
        assert "text_cjk" not in _cols(raw, "chunks"), "失败后 ALTER 必须回滚（不得半迁移）"
        fts_cols = _cols(raw, "chunks_fts")
        assert "text" in fts_cols and "text_cjk" not in fts_cols, \
            "失败后旧 chunks_fts 必须原样保留（不得已 DROP/重建为新 schema）"
        assert raw.execute("SELECT COUNT(*) FROM chunks_fts").fetchone()[0] == 1
    finally:
        raw.close()

    # 恢复被注入的迁移后再执行：应能自愈完成升级
    monkeypatch.setattr(db, "_migrate_qa_doc_mode", orig)
    db.init_db()
    _close_local_conn(path)
    raw = sqlite3.connect(path)
    try:
        assert "text_cjk" in _cols(raw, "chunks")
        assert "text_cjk" in _cols(raw, "chunks_fts") and "text" not in _cols(raw, "chunks_fts")
        row = raw.execute("SELECT text_cjk FROM chunks WHERE id='c1'").fetchone()
        assert row and row[0] == cjk_bigram("注意力 attention")
        fts = raw.execute("SELECT text_cjk FROM chunks_fts WHERE chunk_id='c1'").fetchone()
        assert fts and fts[0] == cjk_bigram("注意力 attention")
    finally:
        raw.close()


# ---------- F2：FTS 旧行内容一次性重新同步 ----------

def test_f2_stale_fts_content_resynced_once_and_marker_prevents_rerun(isolated_db):
    """半迁移库已有 FTS 行但 text_cjk 过期：首次 init_db 按 chunks 同步；marker 置位后不再重扫。"""
    path = isolated_db
    conn = sqlite3.connect(path)
    from app.db.schema import SCHEMA
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO chunks(id,paper_id,seq,text,text_cjk) VALUES(?,?,?,?,?)",
                 ("c1", "p1", 0, "原始正文 attention", "正确的大写 bigram"))
    conn.execute("INSERT INTO chunks_fts(chunk_id,paper_id,text_cjk) VALUES(?,?,?)",
                 ("c1", "p1", "STALE OLD TEXT"))
    conn.commit()
    conn.close()

    db.init_db()
    _close_local_conn(path)
    raw = sqlite3.connect(path)
    try:
        fts = raw.execute("SELECT text_cjk FROM chunks_fts WHERE chunk_id='c1'").fetchone()
        assert fts and fts[0] == "正确的大写 bigram", "已有 FTS 行必须按 chunks.text_cjk 重新同步"
        marker = raw.execute("PRAGMA user_version").fetchone()[0]
        assert marker >= 1, "同步完成后必须置一次性 marker（PRAGMA user_version）"
        # 再次制造脏行后重跑：一次性 marker 生效，不再做全量内容检测/重同步
        raw.execute("UPDATE chunks_fts SET text_cjk='STALE AGAIN' WHERE chunk_id='c1'")
        raw.commit()
    finally:
        raw.close()

    db.init_db()
    _close_local_conn(path)
    raw = sqlite3.connect(path)
    try:
        fts2 = raw.execute("SELECT text_cjk FROM chunks_fts WHERE chunk_id='c1'").fetchone()
        assert fts2[0] == "STALE AGAIN", "marker 已置位后启动不应重跑全量内容检测"
        assert raw.execute("PRAGMA user_version").fetchone()[0] == marker
    finally:
        raw.close()


def test_f2_legacy_fts_drop_rebuild_is_transactional_no_implicit_commit(isolated_db, monkeypatch):
    """F1 的 `executescript(SCHEMA)` 中间提交已移除：cjk 迁移内部不再隐式提交挂起事务。"""
    path = isolated_db
    conn = sqlite3.connect(path)
    conn.executescript("""
    CREATE TABLE chunks(id TEXT PRIMARY KEY, paper_id TEXT, seq INTEGER, text TEXT);
    INSERT INTO chunks(id,paper_id,seq,text) VALUES('c1','p1',0,'attention text');
    CREATE VIRTUAL TABLE chunks_fts USING fts5(
      chunk_id UNINDEXED, paper_id UNINDEXED, text, tokenize='unicode61');
    INSERT INTO chunks_fts(chunk_id,paper_id,text) VALUES('c1','p1','attention text');
    """)
    conn.commit()
    conn.close()

    # 直接用裸连接开显式事务：跑迁移后回滚应回到旧 schema（无隐式提交）
    raw = sqlite3.connect(path)
    raw.row_factory = sqlite3.Row
    raw.isolation_level = None
    try:
        raw.execute("BEGIN")
        # 只调用 cjk 迁移；它内部若有 executescript 会先 COMMIT，使下面 rollback 无法还原
        mig._migrate_cjk_index(raw)
        raw.execute("ROLLBACK")
        assert "text_cjk" not in _cols(raw, "chunks"), "cjk 迁移不得隐式提交事务"
        assert "text" in _cols(raw, "chunks_fts")
    finally:
        raw.close()


# ---------- F5：rollback 失败不再静默，且不掩盖原异常 ----------

class _FakeLogger:
    def __init__(self):
        self.errors: list[tuple[str, dict]] = []
        self.warnings: list[tuple[str, dict]] = []

    def error(self, msg, **kw):
        self.errors.append((str(msg), kw))

    def warning(self, msg, **kw):
        self.warnings.append((str(msg), kw))


def test_f5_rollback_failure_logs_error_with_both_exceptions_and_returns_false():
    import app.db._runtime as rt

    class _BadConn:
        in_transaction = True

        def rollback(self):
            raise sqlite3.OperationalError("disk I/O error on rollback")

    fake = _FakeLogger()
    orig_logger = getattr(rt, "logger", None)
    rt.logger = fake
    try:
        original = ValueError("迁移原异常 boom")
        ok = rt._rollback_quietly(_BadConn(), original=original)
        assert ok is False
        assert fake.errors, "rollback 失败必须 logger.error，不得静默"
        msg, kw = fake.errors[-1]
        assert "disk I/O error on rollback" in msg
        assert "ValueError" in msg and "迁移原异常 boom" in msg, "日志必须带原始异常"
        assert kw.get("module") == "db"
        assert any("rollback" in n.lower() for n in getattr(original, "__notes__", []))
    finally:
        if orig_logger is not None:
            rt.logger = orig_logger


def test_f5_tx_preserves_original_exception_when_rollback_also_fails(monkeypatch):
    import app.db._runtime as rt

    class _BadConn:
        in_transaction = True

        def rollback(self):
            raise sqlite3.OperationalError("rollback exploded")

        def commit(self):
            pass

    fake = _FakeLogger()
    monkeypatch.setattr(rt, "logger", fake)
    monkeypatch.setattr(rt, "connect", lambda: _BadConn())
    monkeypatch.setattr(rt, "_local", threading.local())
    with pytest.raises(ValueError, match="原始业务异常"), rt.tx():
        raise ValueError("原始业务异常")
    assert rt._local.tx_depth == 0, "tx_depth 必须复位"
    assert fake.errors, "rollback 失败不得静默"
    assert any("rollback exploded" in m and "原始业务异常" in m for m, _ in fake.errors)


# ---------- F3：papers (file_hash, doc_type) 重复去重 ----------

def test_f3_duplicate_papers_keep_policy_repoints_derived_and_fts(isolated_db, monkeypatch):
    """F3 重复 papers：按 created_at/派生量留一行；归档 loser；改挂派生+同步 FTS；文件不删。"""
    import json

    path = isolated_db
    db.init_db()
    _close_local_conn(path)
    loser_file = path.parent / "loser-paper.pdf"
    loser_file.write_bytes(b"%PDF-loser")

    raw = sqlite3.connect(path)
    setup_sql = """
    DROP INDEX IF EXISTS idx_papers_file_type_hash;
    INSERT INTO papers(id,title,file_path,file_hash,created_at,doc_type,docir_path)
      VALUES('p_old','Old Duplicate', '__LOSER_FILE__', 'dup_hash_1', 100.0, 'paper', ''),
             ('p_new','New Winner', 'winner.pdf', 'dup_hash_1', 200.0, 'paper', '');
    INSERT INTO papers(id,title,file_path,file_hash,created_at,doc_type)
      VALUES('p_a_poor','Poor Prefix', 'poor.pdf', 'dup_hash_2', 100.0, 'general'),
             ('p_z_rich','Rich Winner', 'rich.pdf', 'dup_hash_2', 100.0, 'general');

    INSERT INTO chunks(id,paper_id,seq,text,text_cjk)
      VALUES('c_lose','p_old',0,'graph matching chunk','graph matching chunk'),
            ('c_win_rich','p_z_rich',0,'rich body','rich body');
    INSERT INTO chunks_fts(chunk_id,paper_id,text_cjk)
      VALUES('c_lose','p_old','graph matching chunk');
    INSERT INTO chunks_fts_ctx(chunk_id,paper_id,text_cjk)
      VALUES('c_lose','p_old','ctx graph');
    INSERT INTO "references"(id,paper_id,idx,raw,title)
      VALUES('r_lose','p_old',0,'[1] Lose Ref','Lose Ref');
    INSERT INTO translations(paper_id,block_id,lang,text,src_hash,format_ok,created_at)
      VALUES('p_new','b1','zh','winner trans','h1',1,1.0),
            ('p_old','b1','zh','loser trans','h1',1,1.0);
    INSERT INTO dedup_alerts(id,new_paper_id,existing_paper_id,score,breakdown_json,reason,
                             status,created_at)
      VALUES('da_lose_paper','p_old','p_other',0.9,'{}','dup','pending',1.0);
    INSERT INTO version_diffs(id,base_id,target_id,created_at)
      VALUES('vd_lose_paper','p_old','p_other',1.0);
    INSERT INTO memory_events(id,user_id,ts,kind,content,status)
      VALUES('me_json_ref','local',1.0,'finding','{"paper_id": "p_old"}','active');
    """
    raw.executescript(setup_sql.replace("__LOSER_FILE__", str(loser_file).replace("'", "''")))
    raw.commit()
    raw.close()

    fake = _FakeLogger()
    monkeypatch.setattr(mig, "logger", fake, raising=False)
    db.init_db()
    _close_local_conn(path)

    raw = sqlite3.connect(path)
    raw.row_factory = sqlite3.Row
    try:
        papers = {r["id"]: r for r in raw.execute("SELECT * FROM papers")}
        assert "p_new" in papers and "p_old" not in papers, "created_at 最新者保留"
        assert "p_z_rich" in papers and "p_a_poor" not in papers, "同时间派生数据多者保留"
        idx = {r["name"] for r in raw.execute("PRAGMA index_list(papers)")}
        assert "idx_papers_file_type_hash" in idx
        with pytest.raises(sqlite3.IntegrityError):
            raw.execute("INSERT INTO papers(id,title,file_path,file_hash,created_at,doc_type) "
                        "VALUES('p_dupbad','bad','x.pdf','dup_hash_1',1.0,'paper')")

        # 归档：整行 JSON 在 meta（含原 file_path）；loser 磁盘文件未删
        arch = raw.execute("SELECT value FROM meta WHERE key='dup_archive:papers:p_old'").fetchone()
        assert arch is not None
        archived = json.loads(arch[0])
        assert archived["id"] == "p_old" and archived["file_path"] == str(loser_file)
        assert loser_file.exists(), "迁移不得删除用户文件（文件留盘）"
        assert any("文件未删除" in m and "p_old" in m and "p_new" in m
                   for m, _ in fake.warnings), "审计日志须注明保留/删除/文件未删除"
        assert any("JSON" in m and "未自动" in m for m, _ in fake.warnings),             "日志须注明 JSON 载荷内引用不自动改挂"

        # 派生行改挂（含唯一键冲突残留归档删除）
        chunk = raw.execute("SELECT paper_id FROM chunks WHERE id='c_lose'").fetchone()
        assert chunk["paper_id"] == "p_new"
        ref = raw.execute("SELECT paper_id FROM \"references\" WHERE id='r_lose'").fetchone()
        assert ref["paper_id"] == "p_new"
        alerts = raw.execute("SELECT new_paper_id FROM dedup_alerts "
                             "WHERE id='da_lose_paper'").fetchone()
        assert alerts["new_paper_id"] == "p_new"
        diffs = raw.execute("SELECT base_id FROM version_diffs "
                            "WHERE id='vd_lose_paper'").fetchone()
        assert diffs["base_id"] == "p_new"
        trans = raw.execute("SELECT paper_id,text FROM translations WHERE block_id='b1'").fetchall()
        assert [(r["paper_id"], r["text"]) for r in trans] == [("p_new", "winner trans")],             "联合唯一键冲突的 loser 行归档后删除，winner 行保留"
        # JSON 载荷内 id 不自动改挂（已知限制）
        me = raw.execute("SELECT content FROM memory_events WHERE id='me_json_ref'").fetchone()
        assert json.loads(me["content"])["paper_id"] == "p_old"

        # FTS：不直接 UPDATE 虚表；改挂后重同步（paper_id 更新、integrity-check 通过、可命中）
        fts_rows = raw.execute("SELECT chunk_id, paper_id FROM chunks_fts").fetchall()
        assert ("c_lose", "p_new") in [(r["chunk_id"], r["paper_id"]) for r in fts_rows]
        assert not raw.execute("SELECT 1 FROM chunks_fts WHERE paper_id='p_old'").fetchone()
        ctx = raw.execute("SELECT paper_id FROM chunks_fts_ctx WHERE chunk_id='c_lose'").fetchone()
        assert ctx["paper_id"] == "p_new"
        raw.execute("INSERT INTO chunks_fts(chunks_fts) VALUES('integrity-check')")
        hit = raw.execute("SELECT chunk_id FROM chunks_fts WHERE chunks_fts MATCH 'graph' "
                          "AND paper_id='p_new'").fetchall()
        assert [r["chunk_id"] for r in hit] == ["c_lose"], "FTS 查询必须命中改挂后的 winner 行"
        raw.commit()
    finally:
        raw.close()

    warn_count = len(fake.warnings)
    db.init_db()   # 幂等：索引已存在 → 完整跳过修复/删除/日志
    _close_local_conn(path)
    assert len(fake.warnings) == warn_count, "再次启动不得重复去重/告警"
    raw = sqlite3.connect(path)
    try:
        assert raw.execute("SELECT COUNT(*) FROM papers").fetchone()[0] == 2
        assert raw.execute("SELECT COUNT(*) FROM meta WHERE key LIKE 'dup_archive:%'"
                           ).fetchone()[0] >= 2
    finally:
        raw.close()


# ---------- F4：future_checks 重复 idea_sig 去重（含 NULL checked_at） ----------

def test_f4_future_checks_duplicates_keep_latest_null_oldest_and_archive(isolated_db, monkeypatch):
    """F4：保留 checked_at 最新（平局大 rowid），NULL 视最旧；归档删除其余行；建唯一索引。"""
    import json

    path = isolated_db
    db.init_db()
    _close_local_conn(path)

    raw = sqlite3.connect(path)
    raw.executescript("""
    DROP INDEX IF EXISTS idx_future_checks_sig;
    DROP TABLE future_checks;
    CREATE TABLE future_checks (
      id TEXT PRIMARY KEY, idea_sig TEXT NOT NULL, idea_text TEXT NOT NULL,
      source_paper TEXT DEFAULT '', verdict TEXT NOT NULL, confidence REAL DEFAULT 0.0,
      evidence TEXT DEFAULT '[]', external_count INTEGER DEFAULT 0, checked_at REAL);
    INSERT INTO future_checks(id,idea_sig,idea_text,verdict,checked_at)
      VALUES('fc_old','sig1','x','open',100.0),
            ('fc_new','sig1','x','open',300.0),
            ('fc_tie','sig1','x','open',300.0),
            ('fc_null','sig1','x','open',NULL),
            ('fc_n1','sig2','y','partial',NULL),
            ('fc_n2','sig2','y','partial',NULL);
    """)
    raw.commit()
    raw.close()

    fake = _FakeLogger()
    monkeypatch.setattr(mig, "logger", fake, raising=False)
    db.init_db()
    _close_local_conn(path)
    raw = sqlite3.connect(path)
    raw.row_factory = sqlite3.Row
    try:
        kept = {r["idea_sig"]: r["id"] for r in raw.execute("SELECT * FROM future_checks")}
        assert kept == {"sig1": "fc_tie", "sig2": "fc_n2"},             "最新 checked_at 平局取大 rowid；NULL 视为最旧，两个 NULL 取大 rowid"
        idx = {r["name"]: r for r in raw.execute("PRAGMA index_list(future_checks)")}
        assert "idx_future_checks_sig" in idx and idx["idx_future_checks_sig"]["unique"] == 1
        with pytest.raises(sqlite3.IntegrityError):
            raw.execute("INSERT INTO future_checks(id,idea_sig,idea_text,verdict,checked_at) "
                        "VALUES('fc_dup','sig1','x','open',999.0)")
        for deleted in ("fc_old", "fc_new", "fc_null", "fc_n1"):
            arch = raw.execute("SELECT value FROM meta WHERE key=?",
                               (f"dup_archive:future_checks:{deleted}",)).fetchone()
            assert arch is not None and json.loads(arch[0])["id"] == deleted
        warn_text = " | ".join(m for m, _ in fake.warnings)
        assert "sig1" in warn_text and "fc_tie" in warn_text and "fc_old" in warn_text
        assert "sig2" in warn_text and "fc_n2" in warn_text
        raw.commit()
    finally:
        raw.close()

    n_warn = len(fake.warnings)
    db.init_db()   # 唯一索引已存在 → 完全跳过，不再删/告警
    _close_local_conn(path)
    assert len(fake.warnings) == n_warn
    raw = sqlite3.connect(path)
    try:
        assert raw.execute("SELECT COUNT(*) FROM future_checks").fetchone()[0] == 2
    finally:
        raw.close()
