"""library/upload.py 定向补测：upload_pdf 的入口护栏、路径安全、去重与竞态兜底。

与 test_doc_mode.py / test_m1_batch.py 的 HTTP 端到端用例互补：这里直接打桩文件落盘
目录与解析任务提交（jobs.submit_parse），覆盖 upload_pdf 内部每个分支；不重复既有
接口层用例的完整上传→解析链路。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import uuid

import pytest

from app import db, jobs
from app.library import upload as upload_mod


class _HugePdf(bytes):
    """伪超长字节串：前缀合法但 len() 超过 200MB 上限（不真的分配 200MB 内存）。"""

    def __len__(self):
        return 200 * 1024 * 1024 + 1


def _pdf(tag: bytes | None = None, size: int = 2048) -> bytes:
    """最小合法 PDF 字节流（%PDF- 开头、≥1KB、按 tag 唯一化用于 hash 隔离）。"""
    tag = tag if tag is not None else uuid.uuid4().bytes
    body = tag
    while len(body) + 6 < size:
        body += tag
    return b"%PDF-1.7" + body[: size - 8]


@pytest.fixture()
def env(monkeypatch, tmp_path):
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    monkeypatch.setattr(upload_mod, "UPLOAD_DIR", upload_dir)
    bumps: list[int] = []
    monkeypatch.setattr(upload_mod.cache, "bump_revision", lambda: bumps.append(1) or 1)
    submits: list[str] = []
    monkeypatch.setattr(jobs, "submit_parse",
                        lambda paper_id: submits.append(paper_id) or f"job_{paper_id}")
    made: list[str] = []

    def track(pid: str) -> str:
        made.append(pid)
        return pid

    yield {"upload_dir": upload_dir, "bumps": bumps, "submits": submits, "track": track}
    with db.tx() as c:
        for pid in made:
            c.execute("DELETE FROM papers WHERE id=?", (pid,))
            c.execute("DELETE FROM jobs WHERE paper_id=?", (pid,))


def _insert_existing(pid: str, content: bytes, *, title: str = "winner title",
                     doc_type: str = "paper") -> None:
    with db.tx() as c:
        c.execute("INSERT INTO papers(id,title,file_path,file_hash,created_at,meta_json,doc_type)"
                  " VALUES(?,?,?,?,?,?,?)",
                  (pid, title, str(upload_mod.UPLOAD_DIR / f"{pid}.pdf"),
                   hashlib.sha256(content).hexdigest(), time.time(),
                   json.dumps({"orig_filename": "winner.pdf"}), doc_type))


# ---------- 入口护栏 ----------

def test_upload_rejects_bad_doc_type_and_non_pdf_content(env):
    """非 paper|general 类型、空文件、过小或冒充 PDF 的内容一律 ValueError 且不落盘。"""
    with pytest.raises(ValueError, match="bad_doc_type"):
        upload_mod.upload_pdf("x.pdf", _pdf(), doc_type="novel")
    with pytest.raises(ValueError, match="bad_doc_type"):
        upload_mod.upload_pdf("x.pdf", _pdf(), doc_type="")

    bad_contents = [
        b"",                                        # 空文件
        b"%PDF-1.7",                                # 不足 1KB
        b"not a pdf at all" * 200,                  # 只改后缀的任意文件
        b" " * 1024,                                # 长度够但魔数不对
    ]
    for content in bad_contents:
        with pytest.raises(ValueError, match="not_a_pdf"):
            upload_mod.upload_pdf("fake.pdf", content)
    assert list(env["upload_dir"].iterdir()) == [], "被拒的上传不得残留文件"
    assert env["submits"] == [] and env["bumps"] == []
    assert not db.query("SELECT 1 FROM papers WHERE title LIKE 'fake%' LIMIT 1")


def test_upload_accepts_exactly_1kb_pdf_boundary(env):
    """恰好 1024 字节、%PDF- 开头的文件通过下限；落盘内容逐字节一致。"""
    content = _pdf(size=1024)
    assert len(content) == 1024 and content.startswith(b"%PDF-")
    result = upload_mod.upload_pdf("boundary.pdf", content)
    env["track"](result["paper_id"])
    assert result["paper_id"].startswith("p_")
    dest = env["upload_dir"] / f"{result['paper_id']}.pdf"
    assert dest.exists() and dest.read_bytes() == content


def test_upload_rejects_oversized_file(env):
    """超过 200MB 上限：ValueError=file_too_large，先于 hash 计算/落盘被拒。"""
    huge = _HugePdf(b"%PDF-1.7" + b"x" * 64)
    with pytest.raises(ValueError, match="file_too_large"):
        upload_mod.upload_pdf("huge.pdf", huge)
    assert list(env["upload_dir"].iterdir()) == []
    assert env["submits"] == []


# ---------- 正常落盘 ----------

def test_upload_writes_dest_by_generated_id_and_returns_fields(env):
    """成功路径：按生成的 paper_id 落盘（文件名路径穿越无效）、建行、提交解析、bump 缓存。"""
    filename = "../../etc/passwd.pdf"
    content = _pdf()
    result = upload_mod.upload_pdf(filename, content)

    pid = env["track"](result["paper_id"])
    assert result == {"paper_id": pid, "dedup": None, "job_id": f"job_{pid}"}
    dest = env["upload_dir"] / f"{pid}.pdf"
    assert dest.exists() and dest.read_bytes() == content
    assert sorted(p.name for p in env["upload_dir"].iterdir()) == [f"{pid}.pdf"], \
        "落盘路径只由生成的 paper_id 决定，文件名里的 ../ 不产生目录穿越"
    assert not (env["upload_dir"].parent / "etc").exists()
    assert env["submits"] == [pid], "解析任务按 paper_id 提交"
    assert env["bumps"] == [1], "新文献入库必须 bump 列表缓存"

    row = dict(db.query("SELECT * FROM papers WHERE id=?", (pid,))[0])
    assert row["title"] == "../../etc/passwd"
    assert row["file_path"] == str(dest)
    assert row["file_hash"] == hashlib.sha256(content).hexdigest()
    assert row["doc_type"] == "paper"
    assert json.loads(row["meta_json"]) == {"orig_filename": filename}


def test_upload_sanitizes_and_caps_title_but_keeps_original_filename_in_meta(env):
    """标题去控制字符、折叠空白、截到 300 字；meta_json.orig_filename 保留原值。"""
    filename = "a\r\nb\t" + "x" * 400 + ".pdf"
    content = _pdf()
    result = upload_mod.upload_pdf(filename, content)
    pid = env["track"](result["paper_id"])
    row = dict(db.query("SELECT * FROM papers WHERE id=?", (pid,))[0])
    assert len(row["title"]) == 300
    assert row["title"].startswith("a b xxx")
    assert not any(ord(ch) < 32 or ord(ch) == 127 for ch in row["title"])
    assert json.loads(row["meta_json"])["orig_filename"] == filename


def test_upload_same_content_same_type_is_exact_file_reuse(env):
    """同 hash + 同 doc_type：直接复用既有记录，不落新文件、不建行、不提交任务、不 bump。"""
    content = _pdf()
    first = upload_mod.upload_pdf("first.pdf", content)
    pid = env["track"](first["paper_id"])
    assert env["submits"] == [pid] and env["bumps"] == [1]

    again = upload_mod.upload_pdf("second-name.pdf", content)
    assert again == {"paper_id": pid, "dedup": "exact_file",
                     "existing_title": "first", "job_id": None}
    assert sorted(p.name for p in env["upload_dir"].iterdir()) == [f"{pid}.pdf"]
    assert env["submits"] == [pid], "重复上传不得再提交解析"
    assert env["bumps"] == [1], "重复上传未入库，不 bump revision"
    assert len(db.query("SELECT 1 FROM papers WHERE file_hash=? AND doc_type='paper'",
                        (hashlib.sha256(content).hexdigest(),))) == 1


def test_upload_same_content_other_doc_type_creates_separate_record(env):
    """同一文件允许以 paper / general 两种类型各存一份（精确去重按 doc_type 作用域）。"""
    content = _pdf()
    paper = upload_mod.upload_pdf("dual.pdf", content)
    general = upload_mod.upload_pdf("dual.pdf", content, doc_type="general")
    p1 = env["track"](paper["paper_id"])
    p2 = env["track"](general["paper_id"])
    assert p1 != p2 and general["dedup"] is None
    assert general["job_id"] == f"job_{p2}"
    types = {r["doc_type"] for r in db.query(
        "SELECT doc_type FROM papers WHERE file_hash=?",
        (hashlib.sha256(content).hexdigest(),))}
    assert types == {"paper", "general"}
    assert len([p for p in env["upload_dir"].iterdir()]) == 2


# ---------- 唯一索引竞态兜底 ----------

class _TxConflictProxy:
    """只把 tx() 换成抛 IntegrityError 的上下文管理器，其余委托真实 db。"""

    def __init__(self, real_db):
        self._db = real_db
        self._first_query = True

    def query(self, sql, params=()):
        if "WHERE file_hash=? AND doc_type=?" in sql and self._first_query:
            self._first_query = False
            return []                      # 模拟并发前预查还没看到对手
        return self._db.query(sql, params)

    def tx(self):
        class _Ctx:
            def __enter__(inner):
                raise sqlite3.IntegrityError("UNIQUE constraint failed: papers.file_hash")

            def __exit__(inner, *exc):
                return False
        return _Ctx()

    def __getattr__(self, name):
        return getattr(self._db, name)


def test_upload_unique_index_race_reuses_existing_and_removes_orphan_file(env, monkeypatch):
    """插入撞唯一索引（跨进程并发同 hash）：清理本进程孤儿文件并复用既有记录。"""
    content = _pdf()
    winner = env["track"]("p_winner_race")
    _insert_existing(winner, content, title="winner title")
    monkeypatch.setattr(upload_mod, "db", _TxConflictProxy(db))

    result = upload_mod.upload_pdf("loser.pdf", content)

    assert result == {"paper_id": winner, "dedup": "exact_file",
                      "existing_title": "winner title", "job_id": None}
    assert list(env["upload_dir"].iterdir()) == [], "失败插入写的孤儿 PDF 必须删除"
    assert env["submits"] == [] and env["bumps"] == []
    assert len(db.query("SELECT 1 FROM papers WHERE file_hash=? AND doc_type='paper'",
                        (hashlib.sha256(content).hexdigest(),))) == 1


def test_upload_unique_index_race_without_existing_reraises_and_cleans_orphan(env, monkeypatch):
    """撞唯一索引且二次查询仍无记录：清理孤儿文件后原样抛出异常。"""
    content = _pdf()
    monkeypatch.setattr(upload_mod, "db", _TxConflictProxy(db))
    with pytest.raises(sqlite3.IntegrityError):
        upload_mod.upload_pdf("loser.pdf", content)
    assert list(env["upload_dir"].iterdir()) == [], "异常路径同样清理孤儿 PDF"
    assert env["submits"] == [] and env["bumps"] == []
