"""fixlib 回归（审查清单 #3 / #7 / #8 / #15a）：任务取消、删除级联、派生缓存失效、
列表任务状态。

解析流程经 jobs._run_parse 驱动：parse_document / 元数据抽取 / 去重打桩，DocIR 落盘与
切块索引走真实实现（密闭环境 embedding=off，无外部调用）。数据目录是 conftest 的会话
隔离目录；本文件自建的行与文件用完即清。
"""
from __future__ import annotations

import json
import shutil
import threading
import time
import uuid
from pathlib import Path

import pytest

from app import cache, db, jobs, library, translate
from app.config import DATA_DIR, DOCIR_DIR
from app.parsing._types import ParseCancelled

_TERMINAL = ("done", "error", "cancelled")
_FIGURES = DATA_DIR / "figures"
_EXPORTS = DATA_DIR / "exports"
_PARSING = DATA_DIR / "parsing"


def _pid() -> str:
    return f"p_fxp{uuid.uuid4().hex[:10]}"


def _paper(pid: str, *, title: str = "Fixlib Pipeline Paper", created: float | None = None,
           docir_path: str = "") -> None:
    with db.tx() as c:
        c.execute(
            "INSERT INTO papers(id,title,file_path,file_hash,created_at,meta_json,doc_type,"
            "docir_path) VALUES(?,?,?,?,?,?,?,?)",
            (pid, title, str(DATA_DIR / "uploads" / f"{pid}.pdf"), f"h_{pid}",
             created if created is not None else time.time(), "{}", "paper", docir_path))


def _docir(texts: dict[str, str]) -> dict:
    """最小可索引 DocIR（切块/索引的真实输入形状）。"""
    return {"meta": {"title": "Fixlib Pipeline Paper", "page_count": 1},
            "toc": [], "tables": [], "references": [], "figures": [],
            "blocks": [{"id": bid, "type": "paragraph", "text": txt, "page": 0,
                        "bbox": [0.1, 0.1, 0.9, 0.2], "section_path": "1 Intro"}
                       for bid, txt in texts.items()]}


def _wait_until(pred, timeout: float = 30.0) -> None:
    t0 = time.time()
    while time.time() - t0 < timeout:
        if pred():
            return
        time.sleep(0.05)
    raise TimeoutError("条件在限定时间内未成立")


def _rm(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
    else:
        path.unlink(missing_ok=True)


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient

    from app.main import app
    return TestClient(app)


@pytest.fixture()
def _stub_pipeline(monkeypatch):
    """解析管线桩：元数据抽取与去重打桩（外部调用面），其余走真实实现。"""
    monkeypatch.setattr(library.pipeline, "extract_and_store_metadata", lambda pid, d: None)
    monkeypatch.setattr(jobs, "post_parse_dedup", lambda pid: None)


@pytest.fixture()
def _clean():
    made: list[str] = []
    yield made
    for pid in made:
        try:
            jobs.delete_paper(pid)
        except LookupError:
            pass
        with db.tx() as c:
            for sql in ("DELETE FROM dedup_alerts WHERE new_paper_id=? OR existing_paper_id=?",
                        "DELETE FROM version_diffs WHERE base_id=? OR target_id=?",
                        "DELETE FROM chunks WHERE paper_id=?",
                        "DELETE FROM chunks_fts WHERE paper_id=?",
                        "DELETE FROM chunks_fts_ctx WHERE paper_id=?",
                        "DELETE FROM chunks_fts_ctx_llm WHERE paper_id=?",
                        'DELETE FROM "references" WHERE paper_id=?',
                        "DELETE FROM translations WHERE paper_id=?",
                        "DELETE FROM jobs WHERE paper_id=?",
                        "DELETE FROM figure_descs WHERE paper_id=?",
                        "DELETE FROM formula_reads WHERE paper_id=?",
                        "DELETE FROM chunk_contexts WHERE paper_id=?",
                        "DELETE FROM citation_intents WHERE paper_id=?",
                        "DELETE FROM translation_exports WHERE paper_id=?",
                        "DELETE FROM papers WHERE id=?"):
                c.execute(sql, (pid, pid) if " OR " in sql else (pid,))
        if pid.startswith("p_fxp"):
            _rm(DOCIR_DIR / f"{pid}.json")
            for f in _FIGURES.glob(f"{pid}_*"):
                _rm(f)
            for f in _EXPORTS.glob(f"{pid}.*"):
                _rm(f)
            for f in _PARSING.glob(f"{pid}_[0-9]*"):
                _rm(f)


# ---------- #3 排队中被取消的任务不得开工 ----------

def test_cancelled_before_start_parse_never_runs(monkeypatch, client, _clean):
    pid = _pid()
    _clean.append(pid)
    _paper(pid)
    called: list[str] = []
    monkeypatch.setattr(jobs, "parse_document",
                        lambda *a, **k: called.append("parse") or _docir({"b1": "x"}))
    job = db.create_job("parse", paper_id=pid)
    assert client.post(f"/api/jobs/{job}/cancel").json()["status"] == "cancel_requested"
    jobs._run_parse(job, pid)          # 线程池此刻才轮到它（worker 开工）
    assert db.get_job(job)["status"] == "cancelled", "排队期间已取消 → 直接落 cancelled"
    assert called == [], "已取消的排队任务不得开工"
    assert not db.query("SELECT 1 FROM chunks WHERE paper_id=?", (pid,))


def test_cancelled_before_start_version_diff_and_figure_desc(client, _clean):
    target = _pid()
    _clean.append(target)
    _paper(target)
    jobs_ = [("version_diff", db.create_job("version_diff", paper_id=target),
              lambda j: jobs._run_version_diff(j, "p_fxp_base", target)),
             ("figure_desc", db.create_job("figure_desc", paper_id=target),
              lambda j: jobs._run_figure_desc(j, target))]
    for kind, job, run in jobs_:
        client.post(f"/api/jobs/{job}/cancel")
        run(job)
        assert db.get_job(job)["status"] == "cancelled", f"{kind}：排队期间已取消不得开工"


def test_cancelled_queued_job_in_pool_never_starts(monkeypatch, client, _clean):
    """端到端：占满线程池 → 第 N+1 个任务排队 → 取消 → 轮到它时不得开工。"""
    n = jobs._pool._max_workers
    gate = threading.Event()
    started: list[str] = []
    lock = threading.Lock()

    def blocking_parse(pdf_path, progress=None, paper_id="", cancel_check=None):
        with lock:
            started.append(paper_id)
        gate.wait(30)
        raise ParseCancelled("fixlib gate")

    monkeypatch.setattr(jobs, "parse_document", blocking_parse)
    monkeypatch.setattr(jobs, "post_parse_dedup", lambda pid: None)
    pids = [_pid() for _ in range(n + 1)]
    _clean.extend(pids)
    for pid in pids:
        _paper(pid)
    busy = [jobs.submit_parse(p) for p in pids[:n]]
    try:
        _wait_until(lambda: len(started) == n)
        queued = jobs.submit_parse(pids[-1])
        assert db.get_job(queued)["status"] == "queued"
        assert client.post(f"/api/jobs/{queued}/cancel").json()["status"] == "cancel_requested"
        gate.set()
        _wait_until(lambda: all(db.get_job(j)["status"] in _TERMINAL for j in busy + [queued]))
        assert db.get_job(queued)["status"] == "cancelled"
        assert pids[-1] not in started, "排队中被取消的任务不得执行解析"
    finally:
        gate.set()


# ---------- #7 删除级联 ----------

_DERIVED_TABLES = ("chunks_fts_ctx", "chunks_fts_ctx_llm", "translation_exports",
                   "citation_intents", "figure_descs", "formula_reads", "chunk_contexts",
                   "annotations")


def _seed_derived(pid: str) -> None:
    """给论文铺满此前 delete_paper 漏清的派生表的行。"""
    with db.tx() as c:
        for tbl, cols, vals in (
                ("chunks_fts_ctx", "chunk_id,paper_id,text_cjk", ("c_fx", pid, "t")),
                ("chunks_fts_ctx_llm", "chunk_id,paper_id,text_cjk", ("c_fx", pid, "t")),
                ("translation_exports", "id,paper_id,fmt,path,created_at", ("e_fx", pid, "md",
                                                                           "x", 0.0)),
                ("citation_intents", "paper_id,idx,created_at", (pid, 0, 0.0)),
                ("figure_descs", "figure_key,paper_id,figure_id,created_at", ("k", pid, "f1", 0.0)),
                ("formula_reads", "block_key,paper_id,block_id,created_at", ("k", pid, "b1", 0.0)),
                ("chunk_contexts", "paper_id,block_key,created_at", (pid, "k", 0.0))):
            c.execute(f"INSERT INTO {tbl}({cols}) VALUES({','.join('?' * len(vals))})", vals)
        c.execute("INSERT INTO annotations(id,user_id,paper_id,block_id,created_at) "
                  "VALUES('an_fx','local',?,'b1',0.0)", (pid,))


def _counts(pid: str) -> dict[str, int]:
    out = {}
    with db.tx() as c:
        for tbl in _DERIVED_TABLES:
            out[tbl] = c.execute(f"SELECT COUNT(*) FROM {tbl} WHERE paper_id=?",
                                 (pid,)).fetchone()[0]
    return out


def test_delete_cascade_covers_all_derived_tables(client, _clean):
    pid = _pid()
    _clean.append(pid)
    _paper(pid)
    client.get("/api/annotations", params={"paper_id": pid})    # annotations 表懒建
    _seed_derived(pid)
    assert set(_counts(pid).values()) == {1}, "测试前提：各派生表均有本篇的行"

    assert client.delete(f"/api/papers/{pid}").status_code == 200
    assert set(_counts(pid).values()) == {0}, "删除论文必须级联清理全部派生表"
    assert client.delete(f"/api/papers/{pid}").status_code == 404


def test_delete_cascade_removes_paper_files_only(client, _clean):
    pid, other = _pid(), _pid()
    _clean.extend([pid, other])
    _paper(pid)
    _paper(other)
    own_dir = _PARSING / f"{pid}_1700000000000"
    docir_fig = _FIGURES / f"{pid}_p2_f3.png"                       # DocIR 记录的裁图
    stale_fig = _FIGURES / f"{pid}_p9_f9.png"                       # 上一次解析遗留的裁图
    own_files = [docir_fig, stale_fig, _EXPORTS / f"{pid}.zh.academic.md",
                 _EXPORTS / f"{pid}.zh.academic.bi.html",
                 own_dir / pid / "auto" / "images" / "a.jpg"]
    others = [_FIGURES / "sandbox" / "keep.png", _FIGURES / f"{other}_p0_f1.png",
              _EXPORTS / f"{other}.en.academic.md", _PARSING / "chunks_keep_1" / "seg.pdf",
              _PARSING / f"{other}_1700000000000" / "keep.json"]
    try:
        for f in own_files + others:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b"x")
        docir = _docir({"b1": "text"})
        docir["figures"] = [{"id": "f3", "page": 0, "caption": "c", "bbox": [0, 0, 1, 1],
                             "image_path": str(docir_fig)}]
        docir["meta"]["mineru_output"] = str(own_dir / pid / "auto")
        (DOCIR_DIR / f"{pid}.json").write_text(json.dumps(docir, ensure_ascii=False),
                                               encoding="utf-8")
        with db.tx() as c:
            c.execute("UPDATE papers SET docir_path=? WHERE id=?",
                      (str(DOCIR_DIR / f"{pid}.json"), pid))

        assert client.delete(f"/api/papers/{pid}").status_code == 200
        assert not any(f.exists() for f in own_files), "本篇的裁图/导出件/MinerU 输出必须清理"
        assert not own_dir.exists() and not (DOCIR_DIR / f"{pid}.json").exists()
        for keep in others:                   # 他人资产与公共目录不受影响
            assert keep.exists(), f"不得误删：{keep}"
        assert db.query("SELECT 1 FROM papers WHERE id=?", (other,))
    finally:
        for f in own_files + others:
            _rm(f)
        _rm(own_dir)
        _rm(_PARSING / "chunks_keep_1")
        _rm(_PARSING / f"{other}_1700000000000")


def test_parse_aborts_when_paper_deleted_mid_parse(monkeypatch, _stub_pipeline, _clean):
    """解析进行中点删除：解析线程结束后不得把 DocIR/chunks/引用/裁图写回来。"""
    pid = _pid()
    _clean.append(pid)
    _paper(pid)
    crop = _FIGURES / f"{pid}_p0_f1.png"
    crop.parent.mkdir(parents=True, exist_ok=True)
    crop.write_bytes(b"x")
    own_dir = _PARSING / f"{pid}_1700000000001"
    mineru_img = own_dir / pid / "auto" / "images" / "a.jpg"
    mineru_img.parent.mkdir(parents=True, exist_ok=True)
    mineru_img.write_bytes(b"x")
    docir = _docir({"b1": "text one", "b2": "text two"})
    docir["figures"] = [{"id": "f1", "page": 0, "caption": "c", "bbox": [0, 0, 1, 1],
                         "image_path": str(crop)}]
    docir["meta"]["mineru_output"] = str(mineru_img.parents[1])

    def delete_during_parse(pdf_path, progress=None, paper_id="", cancel_check=None):
        jobs.delete_paper(paper_id)      # 用户在解析进行中点了删除
        return docir

    monkeypatch.setattr(jobs, "parse_document", delete_during_parse)
    job = db.create_job("parse", paper_id=pid)
    jobs._run_parse(job, pid)
    assert not db.query("SELECT 1 FROM chunks WHERE paper_id=?", (pid,)), "不得写回 chunks"
    assert not db.query('SELECT 1 FROM "references" WHERE paper_id=?', (pid,))
    assert not (DOCIR_DIR / f"{pid}.json").exists(), "不得写回 DocIR"
    assert not crop.exists() and not own_dir.exists(), "本次解析产出的文件须回收"
    assert not db.query("SELECT 1 FROM jobs WHERE id=?", (job,)), "任务行随删除清掉，不得写回"


# ---------- #8 派生缓存在 DocIR 被重写后失效 ----------

def test_reparse_purges_stale_translations_and_diffs(monkeypatch, _stub_pipeline, _clean):
    pid, other = _pid(), _pid()
    _clean.extend([pid, other])
    _paper(other)
    library.pipeline.write_docir(pid, _docir(
        {"b1": "stable text block", "b2": "old wording here", "b9": "vanishing block"}))
    _paper(pid, docir_path=str(DOCIR_DIR / f"{pid}.json"))
    texts = {"b1": "stable text block", "b2": "old wording here", "b9": "vanishing block",
             "b7": "already stale"}
    with db.tx() as c:
        for bid, txt in texts.items():
            c.execute("INSERT INTO translations(paper_id,block_id,lang,text,src_hash,format_ok,"
                      "created_at) VALUES(?,?,?,?,?,?,?)",
                      (pid, bid, "zh|academic", f"译:{bid}", translate.src_hash(txt), 1, 0.0))
    db.save_version_diff(other, pid, {"sections_changed": 1}, {"summary": {"engine": "old"}})
    v2 = _docir({"b1": "stable text block", "b2": "new wording here", "b3": "added block"})
    monkeypatch.setattr(jobs, "parse_document", lambda *a, **k: v2)

    job = db.create_job("parse", paper_id=pid)
    jobs._run_parse(job, pid)
    assert db.get_job(job)["status"] == "done", db.get_job(job)["message"]
    left = {r["block_id"] for r in db.query(
        "SELECT block_id FROM translations WHERE paper_id=?", (pid,))}
    assert left == {"b1"}, "原文已变/块已消失的旧译文清除；原文未变的保留"
    assert db.get_version_diff(other, pid) is None, "重解析后旧版本差异缓存失效"


def _fam(pid: str) -> str:
    return db.query("SELECT family_id FROM papers WHERE id=?", (pid,))[0]["family_id"]


def test_rename_keeps_decided_family_together(client, _clean):
    x, y = _pid(), _pid()
    _clean.extend([x, y])
    t0 = 1_700_000_000.0
    _paper(x, title="Fixlib Rename Family Paper", created=t0)
    _paper(y, title="Fixlib Rename Family Paper Extended", created=t0 + 60)
    with db.tx() as c:
        c.execute("INSERT INTO dedup_alerts(id,new_paper_id,existing_paper_id,score,breakdown_json,"
                  "reason,status,created_at) VALUES(?,?,?,?,?,?,'coexist',?)",
                  (f"da_{uuid.uuid4().hex[:10]}", y, x, 0.9, "{}", "决策", t0))
    jobs.rebuild_families()
    assert _fam(x) == _fam(y) != "", "测试前提：人工决策对经族重建同族"
    r = client.patch(f"/api/papers/{x}", json={"title": "Fixlib Renamed Family Paper"})
    assert r.status_code == 200, r.text
    assert _fam(x) == _fam(y) != "", "无 arXiv 号的论文改名后不得把同族拆成两个单成员族"
    groups = [{v["id"] for v in f["versions"]}
              for f in client.get("/api/families").json()["families"]]
    assert any({x, y} <= g for g in groups), "族视图仍把两篇归在同一族"


# ---------- #15(a) 列表载荷带最近解析任务状态 ----------

def test_list_payload_carries_latest_parse_job(client, _clean):
    pid = _pid()
    _clean.append(pid)
    _paper(pid)
    j1 = db.create_job("parse", paper_id=pid)
    db.update_job(j1, status="done", progress=1.0)
    j2 = db.create_job("parse", paper_id=pid)
    db.update_job(j2, status="error", progress=0.4, message="RuntimeError: boom")
    db.create_job("figure_desc", paper_id=pid)      # 非解析任务不参与「解析状态」
    cache.bump_revision()
    row = next(p for p in client.get("/api/papers").json()["papers"] if p["id"] == pid)
    assert row["parsed"] is False
    assert row["last_job"] == {"id": j2, "status": "error", "progress": 0.4,
                               "message": "RuntimeError: boom"}, \
        "未解析论文须带最近一次解析任务的状态与原因（刷新/重进页面后可见）"


# ---------- 解析收尾不得覆盖用户改的标题（20261224 e2e ㊺ 实证） ----------

_EXTRACTED = "Attention Is All You Need"   # 解析抽取出的标题（DocIR meta.title）
_USER = "E2E 改名后的标题"


def _uploaded(pid: str, filename: str = "e2e-mini-paper.pdf") -> None:
    """按 upload_pdf 的口径造首次解析的行：标题取自文件名，meta_json 记 orig_filename。"""
    from app.library.upload import title_from_filename

    _paper(pid, title=title_from_filename(filename))
    with db.tx() as c:
        c.execute("UPDATE papers SET meta_json=? WHERE id=?",
                  (json.dumps({"orig_filename": filename}, ensure_ascii=False), pid))


def _title(pid: str) -> str:
    return db.query("SELECT title FROM papers WHERE id=?", (pid,))[0]["title"]


def _titles(pid: str) -> tuple[str, str]:
    """(papers.title, DocIR meta.title)——两者在收尾后必须一致。"""
    docir = json.loads((DOCIR_DIR / f"{pid}.json").read_text(encoding="utf-8"))
    return _title(pid), docir["meta"]["title"]


def _parse_with_extracted_title(monkeypatch, during_parse=None) -> None:
    """解析桩：交出标题为 _EXTRACTED 的 DocIR；during_parse 在「解析进行中」被调用。"""
    docir = _docir({"b1": "text one", "b2": "text two"})
    docir["meta"]["title"] = _EXTRACTED

    def parse(pdf_path, progress=None, paper_id="", cancel_check=None):
        if during_parse:
            during_parse()
        return docir

    monkeypatch.setattr(jobs, "parse_document", parse)


def test_parse_finalize_sets_extracted_title(monkeypatch, _stub_pipeline, _clean):
    """对照：没人改名 → 收尾照旧用抽取标题替换文件名标题。"""
    pid = _pid()
    _clean.append(pid)
    _uploaded(pid)
    job = db.create_job("parse", paper_id=pid)
    _parse_with_extracted_title(monkeypatch)
    jobs._run_parse(job, pid)
    assert db.get_job(job)["status"] == "done", db.get_job(job)["message"]
    assert _titles(pid) == (_EXTRACTED, _EXTRACTED)


def test_rename_during_parse_is_kept(client, monkeypatch, _stub_pipeline, _clean):
    """解析进行中改名：收尾不得用抽取标题冲掉它；DocIR meta.title 与族键同步为用户标题。"""
    from app.rag import fingerprint

    pid = _pid()
    _clean.append(pid)
    _uploaded(pid)
    job = db.create_job("parse", paper_id=pid)

    def rename() -> None:
        r = client.patch(f"/api/papers/{pid}", json={"title": _USER})
        assert r.status_code == 200, r.text

    _parse_with_extracted_title(monkeypatch, during_parse=rename)
    jobs._run_parse(job, pid)
    assert db.get_job(job)["status"] == "done", db.get_job(job)["message"]
    assert _titles(pid) == (_USER, _USER), "解析收尾把用户改的标题冲回了抽取标题"
    # 无 arXiv 号的论文族键取自标题：须按最终（用户）标题算，与改名路由同口径
    assert _fam(pid) == fingerprint.family_id("", _USER) != fingerprint.family_id("", _EXTRACTED)


def test_rename_while_queued_is_kept(client, monkeypatch, _stub_pipeline, _clean):
    """排队期间改名（任务还没开工）同样保留：批量上传后逐个改名是常见操作。"""
    pid = _pid()
    _clean.append(pid)
    _uploaded(pid)
    job = db.create_job("parse", paper_id=pid)
    r = client.patch(f"/api/papers/{pid}", json={"title": _USER})     # 上传后、开工前
    assert r.status_code == 200, r.text
    _parse_with_extracted_title(monkeypatch)
    jobs._run_parse(job, pid)
    assert db.get_job(job)["status"] == "done", db.get_job(job)["message"]
    assert _titles(pid) == (_USER, _USER)


def test_reparse_title_baseline_is_job_start(monkeypatch, _stub_pipeline, _clean):
    """重新解析的基线是开工时的标题：没人改名仍用新抽取结果替换；解析中改了名则保留。"""
    old = "Fixlib Pipeline Paper"                 # 上一次解析写入的标题
    for renamed, want in ((False, _EXTRACTED), (True, _USER)):
        pid = _pid()
        _clean.append(pid)
        _paper(pid, title=old, docir_path=str(DOCIR_DIR / f"{pid}.json"))

        def rename(pid: str = pid) -> None:
            with db.tx() as c:
                c.execute("UPDATE papers SET title=? WHERE id=?", (_USER, pid))

        _parse_with_extracted_title(monkeypatch, during_parse=rename if renamed else None)
        job = db.create_job("parse", paper_id=pid)
        jobs._run_parse(job, pid)
        assert db.get_job(job)["status"] == "done", db.get_job(job)["message"]
        assert _titles(pid) == (want, want), "重新解析：未改名用新抽取结果，解析中改名保留"
