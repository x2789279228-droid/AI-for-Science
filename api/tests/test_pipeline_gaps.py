"""library/pipeline.py 定向补测：_run_parse 全路径、签名落库、分级续建、派生清理。

所有外部边界（parse_document / 元数据抽取 / 嵌入 / 切块索引 / 去重 / 续建提交 /
psutil 读数）全部打桩；DocIR 落盘指向 tmp_path，会话库只建本文件用到的行并在
用例结束后清干净。整文件不触网、不调用真实模型。
"""
from __future__ import annotations

import copy
import hashlib
import io
import json
import threading
import time
import types
import uuid

import pytest

from app import cache, config, db, jobs
from app.config import settings
from app.library import pipeline
from app.library.cleanup import delete_paper
from app.parsing._types import ParseCancelled
from app.rag import fingerprint, indexing
from app.rag.media_desc import formula_block_key

# ---------- 夹具 ----------

@pytest.fixture(autouse=True)
def _join_sampler_threads(monkeypatch):
    """_run_parse 起真实 daemon 采样线程且 finally 只 set 不 join：跟踪并在收尾 join。"""
    created: list[threading.Thread] = []
    real_thread = threading.Thread

    class _TrackedThread(real_thread):
        def start(self):
            created.append(self)
            super().start()

    monkeypatch.setattr(pipeline, "threading", types.SimpleNamespace(
        Thread=_TrackedThread, Event=threading.Event))
    yield
    for t in created:
        t.join(timeout=3.0)
    alive = [t.name for t in created if t.is_alive()]
    assert alive == [], f"采样线程未在测试内退出：{alive}"


_CLEAN_TABLES = ("chunks", "chunks_fts", "chunks_fts_ctx", "chunks_fts_ctx_llm",
                 "references", "translations", "formula_reads", "figure_descs",
                 "chunk_contexts", "embed_ledger", "jobs", "dedup_alerts")


def _pid() -> str:
    return f"p_pl{uuid.uuid4().hex[:10]}"


@pytest.fixture()
def env(monkeypatch, tmp_path):
    """临时 DocIR 目录 + 显式钉住 pipeline 读的全部 settings 字段 + 行级清理。"""
    data = tmp_path / "data"
    docir_dir = data / "docir"
    docir_dir.mkdir(parents=True)
    monkeypatch.setattr(pipeline, "DOCIR_DIR", docir_dir)
    monkeypatch.setattr(config, "DOCIR_DIR", docir_dir)
    monkeypatch.setattr(settings, "embedding_model", "test-embed-model")
    monkeypatch.setattr(settings, "long_doc_sync_pages", 120)
    monkeypatch.setattr(settings, "long_doc_index_pages", 600)
    monkeypatch.setattr(settings, "visual_channel_enabled", False)
    monkeypatch.setattr(settings, "figure_index_enabled", True)
    warm_calls: list[tuple] = []
    monkeypatch.setattr("app.memory.worker.schedule_warm",
                        lambda *a, **k: warm_calls.append((a, k)) or False)
    made: list[str] = []

    def track(pid: str) -> str:
        made.append(pid)
        return pid

    state = types.SimpleNamespace(docir_dir=docir_dir, data=data, made=made, warm_calls=warm_calls)
    state.track = track
    yield state
    with db.tx() as c:
        for pid in made:
            for tbl in _CLEAN_TABLES:
                if tbl == "dedup_alerts":
                    c.execute("DELETE FROM dedup_alerts WHERE new_paper_id=? OR existing_paper_id=?",
                              (pid, pid))
                else:
                    c.execute(f'DELETE FROM "{tbl}" WHERE paper_id=?', (pid,))
            c.execute("DELETE FROM version_diffs WHERE base_id=? OR target_id=?", (pid, pid))
            c.execute("DELETE FROM papers WHERE id=?", (pid,))


def _insert_paper(pid: str, *, title: str = "Pipeline Test Paper", doc_type: str = "paper",
                  meta_json: str | None = None, docir_path: str = "") -> None:
    if meta_json is None:   # 默认与 upload_pdf 同口径：标题 = 原文件名去扩展名
        meta_json = json.dumps({"orig_filename": f"{title}.pdf"}, ensure_ascii=False)
    with db.tx() as c:
        c.execute(
            "INSERT INTO papers(id,title,file_path,file_hash,page_count,docir_path,created_at,"
            "meta_json,doc_type) VALUES(?,?,?,?,?,?,?,?,?)",
            (pid, title, f"uploads/{pid}.pdf", f"h_{pid}", 0, docir_path,
             time.time(), meta_json, doc_type))


def _paper_row(pid: str) -> dict:
    rows = db.query("SELECT * FROM papers WHERE id=?", (pid,))
    assert rows, f"paper {pid} 不存在"
    return dict(rows[0])


def _docir(blocks: list[dict] | None = None, *, title: str = "Pipeline Test Paper",
           page_count: int = 2, **meta_extra) -> dict:
    if blocks is None:
        blocks = [
            {"id": "b1", "type": "paragraph", "text": "First body text about methods.",
             "page": 0, "bbox": [0.1, 0.1, 0.9, 0.2], "section_path": ""},
            {"id": "b2", "type": "paragraph", "text": "Second body text with results.",
             "page": 1, "bbox": [0.1, 0.1, 0.9, 0.2], "section_path": ""},
        ]
    return {"paper_id": "x", "meta": {"title": title, "page_count": page_count, **meta_extra},
            "toc": [], "blocks": blocks, "tables": [], "figures": [], "references": []}


def _read_docir(docir_dir, pid: str) -> dict:
    return json.loads((docir_dir / f"{pid}.json").read_text(encoding="utf-8"))


def _setup_run(monkeypatch, *, docir_factory, backend: str = "off", on_parse=None,
               index_hook=None, sampled=None, build_cap_note=None):
    """给 pipeline._run_parse 装一组边界桩，返回调用记录。docir_factory 每次调用给新对象。"""
    rec: dict = {"metadata": [], "signature": [], "purge": [], "dedup": [], "fig_desc": [],
                 "index_tail": [], "rebuild": [], "caps": [], "index_calls": [], "warm": []}

    def parse_document(pdf_path, progress=None, paper_id="", cancel_check=None):
        if cancel_check is not None:
            assert cancel_check() is False, "正常路径取消探测必须为 False"
        if progress is not None:
            progress(0.5, "解析进行中")
        if sampled is not None:
            assert sampled.wait(3.0), "内存采样线程未取到首次读数"
        if on_parse is not None:
            on_parse(paper_id, progress)
        return docir_factory()

    def fake_index(pid, chunks, progress=None):
        rec["index_calls"].append((pid, chunks, progress))
        if index_hook is not None:
            index_hook(pid, chunks, progress)
        return len(chunks)

    def sync_cap(docir, cap=None):
        rec["caps"].append(cap)
        return [{"id": "c1"}, {"id": "c2"}]

    monkeypatch.setattr(jobs, "parse_document", parse_document)
    monkeypatch.setattr(pipeline, "extract_and_store_metadata",
                        lambda pid, d: rec["metadata"].append((pid, d)))
    monkeypatch.setattr(pipeline, "_store_paper_signature",
                        lambda pid, d: rec["signature"].append((pid, d)))
    monkeypatch.setattr(pipeline, "_purge_stale_derived",
                        lambda pid, d: rec["purge"].append((pid, d)))
    monkeypatch.setattr(pipeline, "build_index_chunks", sync_cap)
    monkeypatch.setattr(pipeline.indexing, "index_chunks", fake_index)
    monkeypatch.setattr(pipeline.indexing, "_backend_mode", lambda: backend)
    monkeypatch.setattr(jobs, "post_parse_dedup", lambda pid: rec["dedup"].append(pid))
    monkeypatch.setattr(jobs, "submit_figure_desc",
                        lambda pid: rec["fig_desc"].append(pid) or "job_fd")
    monkeypatch.setattr(jobs, "submit_index_tail",
                        lambda pid, lo, hi: rec["index_tail"].append((pid, lo, hi)) or "job_it")
    monkeypatch.setattr(jobs, "rebuild_families", lambda: rec["rebuild"].append(1))
    return rec


@pytest.fixture()
def fake_proc(monkeypatch):
    """psutil.Process 打桩：可控 RSS 读数 / 可控失败，首次读取置 sampled 事件。"""
    state = {"rss": 128 * 1024 * 1024, "fail": False, "calls": 0,
             "sampled": threading.Event()}

    class _Proc:
        def memory_info(self):
            state["calls"] += 1
            if state["fail"]:
                raise RuntimeError("psutil denied")
            state["sampled"].set()
            return types.SimpleNamespace(rss=state["rss"])

    monkeypatch.setattr(pipeline.psutil, "Process", lambda: _Proc())
    return state


# ---------- _run_parse：主干 ----------

def test_run_parse_success_writes_docir_metadata_signature_and_indexes(env, monkeypatch):
    """解析成功全链路：落 DocIR、元数据、签名、切块索引、引用落库、状态 done、缓存失效。"""
    pid = env.track(_pid())
    _insert_paper(pid, title="orig", meta_json='{"orig_filename": "orig.pdf"}')
    base = _docir(title="Extracted Pipeline Title", page_count=2, abstract="An abstract.",
                  arxiv_id="2401.10001v3", parse_engine="pymupdf")
    base["references"] = [{"index": 1, "raw": "[1] Ref A", "title": "Ref A", "arxiv_id": "",
                           "doi": "10.1/x", "authors": "A B", "year": 2024, "venue": "V",
                           "title_norm": "ref a"}]
    rec = _setup_run(monkeypatch, docir_factory=lambda: copy.deepcopy(base))
    job = db.create_job("parse", paper_id=pid)
    rev_before = cache.get_revision()

    pipeline._run_parse(job, pid)

    job_row = db.get_job(job)
    assert job_row["status"] == "done", job_row["message"]
    assert job_row["progress"] == 1.0
    assert job_row["message"].startswith("完成：2 chunks")
    assert "refs 1" in job_row["message"] and "pymupdf" in job_row["message"]
    assert [x[0] for x in rec["metadata"]] == [pid]
    assert [x[0] for x in rec["signature"]] == [pid], "学术文献必须计算论文级签名"
    assert rec["dedup"] == [pid]
    assert [x[0] for x in rec["purge"]] == [pid]
    assert rec["caps"] == [None], "非长文档不截索引视图"
    assert len(rec["index_calls"]) == 1 and len(rec["index_calls"][0][1]) == 2
    assert rec["fig_desc"] == [] and rec["index_tail"] == [] and rec["rebuild"] == []
    assert len(env.warm_calls) == 1, "入库完成后触发事件预热"
    assert cache.get_revision() > rev_before

    row = _paper_row(pid)
    assert row["title"] == "Extracted Pipeline Title"
    assert row["arxiv_id"] == "2401.10001", "arxiv_id 存剥离 vN 的基 id"
    assert row["version"] == "v3"
    assert row["page_count"] == 2
    assert row["docir_path"] == str(env.docir_dir / f"{pid}.json")
    written = _read_docir(env.docir_dir, pid)
    assert written["meta"]["title"] == "Extracted Pipeline Title"
    assert written["meta"]["parse_engine"] == "pymupdf"
    assert "parse_memory" in written["meta"] and "peak_mb" in written["meta"]["parse_memory"]
    assert screen_refs(pid) == [{"idx": 1, "raw": "[1] Ref A", "title": "Ref A",
                                 "year": 2024, "title_norm": "ref a", "doi": "10.1/x"}]


def screen_refs(pid: str) -> list[dict]:
    rows = db.query('SELECT idx, raw, title, year, title_norm, doi FROM "references" '
                    "WHERE paper_id=? ORDER BY idx", (pid,))
    return [dict(r) for r in rows]


def test_run_parse_general_doc_skips_signature_dedup_and_clears_academic_fields(env, monkeypatch):
    """general 文档：跳签名/语义去重，显式清空 arxiv_id/version，只写标题/页数/DocIR 路径。"""
    pid = env.track(_pid())
    _insert_paper(pid, title="uploaded", doc_type="general",
                  meta_json='{"orig_filename": "uploaded.pdf"}')
    base = _docir(title="General Extracted", page_count=3, arxiv_id="2401.99999v1")
    rec = _setup_run(monkeypatch, docir_factory=lambda: copy.deepcopy(base))
    job = db.create_job("parse", paper_id=pid)

    pipeline._run_parse(job, pid)

    assert db.get_job(job)["status"] == "done"
    row = _paper_row(pid)
    assert row["title"] == "General Extracted"
    assert row["arxiv_id"] == "" and row["version"] == "", "普通文档不得留下学术身份字段"
    assert row["page_count"] == 3
    assert row["docir_path"] == str(env.docir_dir / f"{pid}.json")
    assert rec["signature"] == [], "普通文档跳过论文级签名"
    assert rec["dedup"] == [], "普通文档不做语义去重"
    assert rec["metadata"] and rec["purge"] and rec["index_calls"]


def test_run_parse_cancelled_at_stage_boundary_marks_cancelled(env, monkeypatch):
    """解析返回后的阶段边界发现取消请求：落 cancelled，不再写 DocIR/继续后续阶段。"""
    pid = env.track(_pid())
    _insert_paper(pid)
    base = _docir()
    job = db.create_job("parse", paper_id=pid)

    def cancel_during_parse(paper_id, progress):
        db.update_job(job, status="cancel_requested")

    rec = _setup_run(monkeypatch, docir_factory=lambda: copy.deepcopy(base),
                     on_parse=cancel_during_parse)
    pipeline._run_parse(job, pid)

    job_row = db.get_job(job)
    assert job_row["status"] == "cancelled"
    assert "已在「解析」阶段取消" in job_row["message"]
    assert not (env.docir_dir / f"{pid}.json").exists(), "取消后不得写 DocIR"
    assert rec["metadata"] == [] and rec["index_calls"] == [] and rec["dedup"] == []
    assert env.warm_calls == []


def test_run_parse_parse_cancelled_exception_marks_cancelled(env, monkeypatch):
    """引擎协作式取消（ParseCancelled）：任务落 cancelled 而非 error。"""
    pid = env.track(_pid())
    _insert_paper(pid)
    job = db.create_job("parse", paper_id=pid)
    monkeypatch.setattr(jobs, "parse_document",
                        lambda *a, **k: (_ for _ in ()).throw(ParseCancelled("用户取消")))
    pipeline._run_parse(job, pid)
    job_row = db.get_job(job)
    assert job_row["status"] == "cancelled" and job_row["message"] == "解析已取消"
    assert not (env.docir_dir / f"{pid}.json").exists()


def test_run_parse_engine_error_marks_error_with_reason(env, monkeypatch):
    """解析引擎抛异常：任务落 error 并如实记类型与消息。"""
    pid = env.track(_pid())
    _insert_paper(pid)
    job = db.create_job("parse", paper_id=pid)
    monkeypatch.setattr(jobs, "parse_document",
                        lambda *a, **k: (_ for _ in ()).throw(ValueError("bad pdf")))
    pipeline._run_parse(job, pid)
    job_row = db.get_job(job)
    assert job_row["status"] == "error"
    assert job_row["message"] == "ValueError: bad pdf"
    assert not (env.docir_dir / f"{pid}.json").exists()


def test_run_parse_missing_paper_row_marks_error(env, monkeypatch):
    """任务指向的论文行不存在：不开采样线程不解析，直接 error=paper not found。"""
    pid = env.track(_pid())
    job = db.create_job("parse", paper_id=pid)
    called: list[int] = []
    monkeypatch.setattr(jobs, "parse_document", lambda *a, **k: called.append(1))
    pipeline._run_parse(job, pid)
    job_row = db.get_job(job)
    assert job_row["status"] == "error" and job_row["message"] == "paper not found"
    assert called == []


def test_run_parse_memory_sampling_records_peak_and_skips_on_sampler_error(env, monkeypatch,
                                                                          fake_proc):
    """内存采样：成功时 peak_mb/samples 如实写进 DocIR；采样抛错跳过且计数为 0。"""
    pid = env.track(_pid())
    _insert_paper(pid)
    base = _docir()
    _setup_run(monkeypatch, docir_factory=lambda: copy.deepcopy(base),
               sampled=fake_proc["sampled"])
    job = db.create_job("parse", paper_id=pid)
    pipeline._run_parse(job, pid)
    assert db.get_job(job)["status"] == "done"
    mem = _read_docir(env.docir_dir, pid)["meta"]["parse_memory"]
    assert mem["peak_mb"] == 128.0 and mem["samples"] >= 1

    fake_proc["fail"] = True
    fake_proc["sampled"] = threading.Event()
    pid2 = env.track(_pid())
    _insert_paper(pid2)
    _setup_run(monkeypatch, docir_factory=lambda: copy.deepcopy(base))
    job2 = db.create_job("parse", paper_id=pid2)
    pipeline._run_parse(job2, pid2)
    assert db.get_job(job2)["status"] == "done"
    mem2 = _read_docir(env.docir_dir, pid2)["meta"]["parse_memory"]
    assert mem2 == {"peak_mb": 0.0, "samples": 0}, "采样失败只跳过，不阻断解析"


def test_run_parse_long_doc_sets_sync_cap_and_hands_off_tail(env, monkeypatch):
    """长文档：同步段按 long_doc_sync_pages 截视图，尾部窗口交 submit_index_tail。"""
    monkeypatch.setattr(settings, "long_doc_sync_pages", 100)
    monkeypatch.setattr(settings, "long_doc_index_pages", 250)
    monkeypatch.delenv("SCHOLAR_DISABLE_INDEX_TAIL", raising=False)
    pid = env.track(_pid())
    _insert_paper(pid)
    base = _docir(title="Long Book", page_count=300, long_doc=True)
    rec = _setup_run(monkeypatch, docir_factory=lambda: copy.deepcopy(base))
    job = db.create_job("parse", paper_id=pid)

    pipeline._run_parse(job, pid)

    job_row = db.get_job(job)
    assert job_row["status"] == "done", job_row["message"]
    assert "长文档：前 100 页同步索引" in job_row["message"]
    assert rec["caps"] == [100], "build_index_chunks 必须收到同步段上限"
    assert rec["index_tail"] == [(pid, 100, 250)], "尾部窗口 hi=min(600,300) 受页数约束"


def test_run_parse_long_doc_skips_tail_when_disabled_by_env(env, monkeypatch):
    """SCHOLAR_DISABLE_INDEX_TAIL=1：长文档照常同步索引，但不提交后段续建作业。"""
    monkeypatch.setenv("SCHOLAR_DISABLE_INDEX_TAIL", "1")
    pid = env.track(_pid())
    _insert_paper(pid)
    base = _docir(title="Long Book", page_count=300, long_doc=True)
    rec = _setup_run(monkeypatch, docir_factory=lambda: copy.deepcopy(base))
    job = db.create_job("parse", paper_id=pid)
    pipeline._run_parse(job, pid)
    assert db.get_job(job)["status"] == "done"
    assert rec["index_tail"] == []
    assert rec["caps"] == [120]


def test_run_parse_index_progress_reports_each_24_chunk_bucket(env, monkeypatch):
    """同步段嵌入进度：每 24 条一个桶、重复桶去重、越界钳制，文案带 done/total。"""
    pid = env.track(_pid())
    _insert_paper(pid)
    base = _docir()
    real_update = db.update_job
    updates: list[dict] = []

    def spy_update(job_id, **fields):
        updates.append(dict(fields))
        return real_update(job_id, **fields)

    monkeypatch.setattr(pipeline.db, "update_job", spy_update)

    def hook(pid_, chunks, progress_):
        for done, total in [(0, 50), (23, 50), (24, 50), (25, 50), (25, 50),
                            (48, 50), (50, 50), (999, 50), (5, 0)]:
            progress_(done, total)

    _setup_run(monkeypatch, docir_factory=lambda: copy.deepcopy(base), index_hook=hook)
    job = db.create_job("parse", paper_id=pid)
    pipeline._run_parse(job, pid)

    assert db.get_job(job)["status"] == "done"
    idx_updates = [u for u in updates if "建索引" in str(u.get("message", ""))]
    assert [u["progress"] for u in idx_updates] == [0.92, 0.945, 0.97, 0.97]
    assert "第 1/3 批（0/50 条）" in idx_updates[0]["message"]
    assert "第 2/3 批（25/50 条）" in idx_updates[1]["message"]
    assert "第 3/3 批（50/50 条）" in idx_updates[2]["message"]
    # 空 total 视作 1，done 钳到 total
    total0 = [u for u in updates if "（1/1 条）" in str(u.get("message", ""))]
    assert len(total0) == 1, "total=0 时按 1 兜底且桶号钳制"


def test_run_parse_index_progress_update_failure_is_side_channel(env, monkeypatch):
    """进度更新落库失败只记日志，不影响索引完成与任务 done。"""
    pid = env.track(_pid())
    _insert_paper(pid)
    base = _docir()
    real_update = db.update_job

    def flaky(job_id, **fields):
        if "建索引" in str(fields.get("message", "")):
            raise RuntimeError("db busy")
        return real_update(job_id, **fields)

    monkeypatch.setattr(pipeline.db, "update_job", flaky)
    rec = _setup_run(monkeypatch, docir_factory=lambda: copy.deepcopy(base),
                     index_hook=lambda pid_, chunks, progress_: progress_(10, 10))
    job = db.create_job("parse", paper_id=pid)
    pipeline._run_parse(job, pid)
    assert db.get_job(job)["status"] == "done"
    assert len(rec["index_calls"]) == 1


def test_run_parse_vector_note_reflects_database_rows_and_embed_error(env, monkeypatch):
    """向量说明：非 off 后端按 chunks 实际向量数报 1/2；0 条时带上次嵌入错误原因。"""
    pid = env.track(_pid())
    _insert_paper(pid)
    base = _docir()

    def insert_vec(pid_, chunks, progress_):
        with db.tx() as c:
            c.execute("INSERT INTO chunks(id,paper_id,seq,text,page,vec) VALUES(?,?,?,?,?,?)",
                      (f"c_{pid_}", pid_, 0, "text", 0, b"\x00\x00\x80?"))

    _setup_run(monkeypatch, docir_factory=lambda: copy.deepcopy(base), backend="api",
               index_hook=insert_vec)
    job = db.create_job("parse", paper_id=pid)
    pipeline._run_parse(job, pid)
    assert "向量 1/2" in db.get_job(job)["message"]

    pid2 = env.track(_pid())
    _insert_paper(pid2)
    monkeypatch.setattr(pipeline.indexing, "last_embed_error", lambda: "rate limited")
    _setup_run(monkeypatch, docir_factory=lambda: copy.deepcopy(base), backend="api")
    job2 = db.create_job("parse", paper_id=pid2)
    pipeline._run_parse(job2, pid2)
    assert "向量 0/2（rate limited）" in db.get_job(job2)["message"]


def test_run_parse_submits_figure_desc_for_figures_or_latex_only_when_enabled(env, monkeypatch):
    """图描述作业触发条件：有图 / 有真 latex 公式且开关打开；none/空白 latex 不触发。"""
    # 1) 有图 → 提交
    p1 = env.track(_pid())
    _insert_paper(p1)
    with_fig = _docir()
    with_fig["figures"] = [{"id": "f1", "page": 0, "caption": "c",
                            "bbox": [0, 0, 0.5, 0.5], "image_path": ""}]
    r1 = _setup_run(monkeypatch, docir_factory=lambda: copy.deepcopy(with_fig))
    j1 = db.create_job("parse", paper_id=p1)
    pipeline._run_parse(j1, p1)
    assert r1["fig_desc"] == [p1]

    # 2) 仅 latex 公式 → 提交
    p2 = env.track(_pid())
    _insert_paper(p2)
    with_latex = _docir(blocks=[
        {"id": "b1", "type": "paragraph", "text": "body", "page": 0, "bbox": [0, 0, 1, 1],
         "section_path": "", "latex": None},
        {"id": "b2", "type": "formula", "text": "E=mc^2", "page": 0, "bbox": [0, 0, 1, 1],
         "section_path": "", "latex": " E=mc^2 "},
    ])
    r2 = _setup_run(monkeypatch, docir_factory=lambda: copy.deepcopy(with_latex))
    j2 = db.create_job("parse", paper_id=p2)
    pipeline._run_parse(j2, p2)
    assert r2["fig_desc"] == [p2]

    # 3) 无图且 latex 只有 none/空白 → 不提交
    p3 = env.track(_pid())
    _insert_paper(p3)
    no_media = _docir(blocks=[
        {"id": "b1", "type": "paragraph", "text": "plain body", "page": 0,
         "bbox": [0, 0, 1, 1], "section_path": "", "latex": "none"},
        {"id": "b2", "type": "paragraph", "text": "plain body 2", "page": 0,
         "bbox": [0, 0, 1, 1], "section_path": "", "latex": "   "},
    ])
    r3 = _setup_run(monkeypatch, docir_factory=lambda: copy.deepcopy(no_media))
    j3 = db.create_job("parse", paper_id=p3)
    pipeline._run_parse(j3, p3)
    assert r3["fig_desc"] == []

    # 4) 开关关闭 → 有图也不提交
    monkeypatch.setattr(settings, "figure_index_enabled", False)
    p4 = env.track(_pid())
    _insert_paper(p4)
    r4 = _setup_run(monkeypatch, docir_factory=lambda: copy.deepcopy(with_fig))
    j4 = db.create_job("parse", paper_id=p4)
    pipeline._run_parse(j4, p4)
    assert r4["fig_desc"] == []


def test_run_parse_side_effect_failures_do_not_block_done(env, monkeypatch):
    """元数据/派生清理/去重/图描述提交/续建提交/预热失败都只记日志，任务仍 done。"""
    monkeypatch.delenv("SCHOLAR_DISABLE_INDEX_TAIL", raising=False)
    monkeypatch.setattr(settings, "long_doc_sync_pages", 50)
    pid = env.track(_pid())
    _insert_paper(pid)
    base = _docir(title="Degraded", page_count=200, long_doc=True)
    base["figures"] = [{"id": "f1", "page": 0, "caption": "c", "bbox": [0, 0, 1, 1],
                        "image_path": ""}]

    def boom(*a, **k):
        raise RuntimeError("down")

    _setup_run(monkeypatch, docir_factory=lambda: copy.deepcopy(base))
    monkeypatch.setattr(pipeline, "extract_and_store_metadata", boom)
    monkeypatch.setattr(pipeline, "_purge_stale_derived", boom)
    monkeypatch.setattr(jobs, "post_parse_dedup", boom)
    monkeypatch.setattr(jobs, "submit_figure_desc", boom)
    monkeypatch.setattr(jobs, "submit_index_tail", boom)
    monkeypatch.setattr("app.memory.worker.schedule_warm", boom)
    job = db.create_job("parse", paper_id=pid)

    pipeline._run_parse(job, pid)

    job_row = db.get_job(job)
    assert job_row["status"] == "done", job_row["message"]
    assert job_row["message"].startswith("完成：")
    assert _paper_row(pid)["docir_path"] == str(env.docir_dir / f"{pid}.json")


def test_run_parse_signature_failure_does_not_block_done(env, monkeypatch):
    """论文签名落库抛错：记 warning（module=dedup），解析仍 done 并继续切块索引。"""
    from app.log import logger

    pid = env.track(_pid())
    _insert_paper(pid)
    base = _docir(title="Signature Failure")
    rec = _setup_run(monkeypatch, docir_factory=lambda: copy.deepcopy(base))

    def boom(paper_id, docir):
        raise RuntimeError("signature store failed")

    monkeypatch.setattr(pipeline, "_store_paper_signature", boom)
    sink = io.StringIO()
    sink_id = logger.add(sink, format="{message} || {extra}")
    try:
        job = db.create_job("parse", paper_id=pid)
        pipeline._run_parse(job, pid)
        log_text = sink.getvalue()
    finally:
        logger.remove(sink_id)
    job_row = db.get_job(job)
    assert job_row["status"] == "done", job_row["message"]
    assert job_row["progress"] == 1.0
    assert job_row["message"].startswith("完成：")
    assert _paper_row(pid)["title"] == "Signature Failure"
    assert len(rec["index_calls"]) == 1, "签名失败后仍须继续切块索引"
    assert rec["dedup"] == [pid], "签名失败后仍走内容去重"
    warn_lines = [ln for ln in log_text.splitlines() if "签名" in ln or "_store_paper_signature" in ln]
    assert any("_store_paper_signature 失败（不阻塞 parse）" in ln
               and "RuntimeError: signature store failed" in ln
               and "'module': 'dedup'" in ln for ln in warn_lines), log_text


def test_run_parse_parse_empty_adds_warning_to_done_message(env, monkeypatch):
    """0 文本产出：meta.parse_empty 已标注 → done 文案带诚实警告。"""
    pid = env.track(_pid())
    _insert_paper(pid)
    base = _docir(parse_empty=True)
    _setup_run(monkeypatch, docir_factory=lambda: copy.deepcopy(base))
    job = db.create_job("parse", paper_id=pid)
    pipeline._run_parse(job, pid)
    msg = db.get_job(job)["message"]
    assert db.get_job(job)["status"] == "done"
    assert "解析产出为空" in msg and "内容缺失已如实标注" in msg


def test_run_parse_rename_during_parse_keeps_user_title_and_rebuilds_family(env, monkeypatch):
    """解析期间被改名：收尾保留用户标题、回填 DocIR、按用户标题重算族键并重建族。"""
    pid = env.track(_pid())
    _insert_paper(pid, title="orig-title", meta_json='{"orig_filename": "orig-title.pdf"}')
    base = _docir(title="Extracted Title", page_count=2)

    def rename(paper_id, progress):
        with db.tx() as c:
            c.execute("UPDATE papers SET title=? WHERE id=?", ("My Chosen Title", paper_id))

    rec = _setup_run(monkeypatch, docir_factory=lambda: copy.deepcopy(base),
                     on_parse=rename)
    job = db.create_job("parse", paper_id=pid)
    pipeline._run_parse(job, pid)

    row = _paper_row(pid)
    assert row["title"] == "My Chosen Title", "改名不得被抽取标题冲掉"
    assert row["family_id"] == fingerprint.family_id("", "My Chosen Title")
    assert row["family_id"] != fingerprint.family_id("", "Extracted Title")
    assert _read_docir(env.docir_dir, pid)["meta"]["title"] == "My Chosen Title"
    assert rec["rebuild"] == [1], "改名后须重建论文族对齐族键"
    assert db.get_job(job)["status"] == "done"


def test_run_parse_cancelled_before_start_never_parses(env, monkeypatch):
    """排队期间已取消：不在 running 上覆盖取消请求，直接落 cancelled，不调用解析。"""
    pid = env.track(_pid())
    _insert_paper(pid)
    called: list[int] = []
    monkeypatch.setattr(jobs, "parse_document", lambda *a, **k: called.append(1))
    job = db.create_job("parse", paper_id=pid)
    db.update_job(job, status="cancel_requested")
    pipeline._run_parse(job, pid)
    assert db.get_job(job)["status"] == "cancelled"
    assert "排队" in db.get_job(job)["message"]
    assert called == []


def test_run_parse_cancelled_at_metadata_and_index_stages(env, monkeypatch):
    """元数据阶段 / 切块索引阶段取消：落 cancelled，不再写引用、不改标题。"""
    pid = env.track(_pid())
    _insert_paper(pid, title="stage-meta")
    base = _docir(title="Extracted Meta Stage")
    rec = _setup_run(monkeypatch, docir_factory=lambda: copy.deepcopy(base))
    job = db.create_job("parse", paper_id=pid)
    monkeypatch.setattr(pipeline, "extract_and_store_metadata",
                        lambda p, d: db.update_job(job, status="cancel_requested"))
    pipeline._run_parse(job, pid)
    assert db.get_job(job)["status"] == "cancelled"
    assert "元数据抽取" in db.get_job(job)["message"]
    assert rec["index_calls"] == []
    assert _paper_row(pid)["title"] == "stage-meta"

    pid2 = env.track(_pid())
    _insert_paper(pid2, title="stage-index")
    base2 = _docir(title="Extracted Index Stage")
    base2["references"] = [{"index": 1, "raw": "[1] Ref"}]
    job2 = db.create_job("parse", paper_id=pid2)

    def cancel_in_index(paper_id, chunks, progress):
        db.update_job(job2, status="cancel_requested")

    rec2 = _setup_run(monkeypatch, docir_factory=lambda: copy.deepcopy(base2),
                      index_hook=cancel_in_index)
    pipeline._run_parse(job2, pid2)
    assert db.get_job(job2)["status"] == "cancelled"
    assert "切块索引" in db.get_job(job2)["message"]
    assert rec2["dedup"] == [], "取消后不做去重"
    assert not screen_refs(pid2), "取消后不得写 references"
    assert _paper_row(pid2)["title"] == "stage-index"


def test_run_parse_abandons_if_deleted_after_docir_write(env, monkeypatch):
    """DocIR 落盘后论文被删（写盘与检查之间的窗口）：停手且不再抽元数据/建索引。"""
    pid = env.track(_pid())
    _insert_paper(pid)
    base = _docir()
    rec = _setup_run(monkeypatch, docir_factory=lambda: copy.deepcopy(base))
    real_write = pipeline.write_docir

    def write_then_delete(paper_id, docir):
        path = real_write(paper_id, docir)
        with db.tx() as c:
            c.execute("DELETE FROM papers WHERE id=?", (paper_id,))
        return path

    monkeypatch.setattr(pipeline, "write_docir", write_then_delete)
    job = db.create_job("parse", paper_id=pid)
    pipeline._run_parse(job, pid)
    assert rec["metadata"] == [] and rec["index_calls"] == []
    assert not db.query("SELECT 1 FROM papers WHERE id=?", (pid,))


def test_run_parse_skips_figure_desc_when_paper_deleted_at_tail(env, monkeypatch):
    """收尾阶段论文被删：不再派生图描述作业（删除后不留无主作业）。"""
    pid = env.track(_pid())
    _insert_paper(pid)
    base = _docir()
    base["figures"] = [{"id": "f1", "page": 0, "caption": "c", "bbox": [0, 0, 1, 1],
                        "image_path": ""}]
    rec = _setup_run(monkeypatch, docir_factory=lambda: copy.deepcopy(base))

    def warm_and_delete(*a, **k):
        with db.tx() as c:
            c.execute("DELETE FROM papers WHERE id=?", (pid,))
        return False

    monkeypatch.setattr("app.memory.worker.schedule_warm", warm_and_delete)
    job = db.create_job("parse", paper_id=pid)
    pipeline._run_parse(job, pid)
    assert rec["fig_desc"] == [], "论文已删不得再提交图描述作业"
    assert rec["index_tail"] == []


# ---------- _renamed_title ----------

def test_renamed_title_first_parse_and_reparse_baselines(env):
    """首次解析基线=文件名标题；重新解析基线=开工时标题；无行返回空串。"""
    pid = env.track(_pid())
    _insert_paper(pid, title="myname", meta_json='{"orig_filename": "myname.pdf"}')
    paper = _paper_row(pid)
    with db.tx() as c:
        assert pipeline._renamed_title(c, paper, pid) == "", "未改名 → 空串"
        c.execute("UPDATE papers SET title=? WHERE id=?", ("  New Title  ", pid))
        assert pipeline._renamed_title(c, paper, pid) == "New Title", "改名 → 返回用户标题"
        assert pipeline._renamed_title(c, paper, "p_no_such_row") == ""

    bad = env.track(_pid())
    _insert_paper(bad, title="untitled", meta_json="{bad json")
    paper_bad = _paper_row(bad)
    with db.tx() as c:
        assert pipeline._renamed_title(c, paper_bad, bad) == "", "坏 meta_json 基线下落 untitled"
        c.execute("UPDATE papers SET title=? WHERE id=?", ("Other", bad))
        assert pipeline._renamed_title(c, paper_bad, bad) == "Other"

    rep = env.track(_pid())
    _insert_paper(rep, title="Old Title", docir_path=f"docir/{rep}.json")
    paper2 = _paper_row(rep)
    with db.tx() as c:
        assert pipeline._renamed_title(c, paper2, rep) == ""
        c.execute("UPDATE papers SET title=? WHERE id=?", ("Renamed", rep))
        assert pipeline._renamed_title(c, paper2, rep) == "Renamed", "重解析：开工后改名保留"


def test_renamed_title_non_dict_meta_json_treated_as_empty(env):
    """首次解析 meta_json 为合法非 dict（"[1]" / "42"）：按空 dict 语义处理，不抛。"""
    pairs = [("untitled", ""), ("Some Title", "Some Title")]
    for title, want in pairs:
        for raw in ("{}", "[1]", "42"):
            pid = env.track(_pid())
            _insert_paper(pid, title=title, meta_json=raw)
            paper = _paper_row(pid)
            with db.tx() as c:
                assert pipeline._renamed_title(c, paper, pid) == want,                     f"meta_json={raw!r} title={title!r} 应与空 dict 基线一致"


# ---------- 分级续建（_run_index_tail / _tail_hi / _index_tail_disabled / _index_view） ----------

def test_run_index_tail_non_long_doc_and_small_window_short_circuit(env, monkeypatch):
    """非长文档 / 目标上限 ≤ 同步段：直接 done，不切块不嵌入。"""
    monkeypatch.setattr("app.rag.chunking.chunk_docir",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应切块")))
    pid = env.track(_pid())
    (env.docir_dir / f"{pid}.json").write_text(json.dumps({"meta": {"page_count": 10}}),
                                               encoding="utf-8")
    job = db.create_job("index_tail", paper_id=pid)
    pipeline._run_index_tail(job, pid, 0, 0)
    assert db.get_job(job)["status"] == "done"
    assert db.get_job(job)["message"] == "非长文档，无需续建"

    pid2 = env.track(_pid())
    docir2 = _docir(page_count=200, long_doc=True)
    (env.docir_dir / f"{pid2}.json").write_text(json.dumps(docir2), encoding="utf-8")
    job2 = db.create_job("index_tail", paper_id=pid2)
    pipeline._run_index_tail(job2, pid2, 150, 120)
    assert db.get_job(job2)["status"] == "done"
    assert db.get_job(job2)["message"] == "目标覆盖 ≤ 同步段（p150），无需续建"


def test_run_index_tail_fills_window_with_descs_reads_and_progress(env, monkeypatch):
    """续建窗口：按页码过滤 blocks/tables/figures、带图描述/公式读法、进度与终态如实。"""
    pid = env.track(_pid())
    blocks = [
        {"id": "b_out", "type": "paragraph", "text": "early", "page": 50, "bbox": [0, 0, 1, 1]},
        {"id": "b_in1", "type": "paragraph", "text": "tail one", "page": 120,
         "bbox": [0, 0, 1, 1]},
        {"id": "b_in2", "type": "paragraph", "text": "tail two", "page": 180,
         "bbox": [0, 0, 1, 1]},
        {"id": "b_after", "type": "paragraph", "text": "beyond", "page": 250,
         "bbox": [0, 0, 1, 1]},
    ]
    docir = _docir(blocks, page_count=200, long_doc=True)
    docir["tables"] = [{"id": "t1", "page": 130, "markdown": "| a |"},
                       {"id": "t2", "page": 210, "markdown": "| b |"}]
    docir["figures"] = [{"id": "fig_in", "page": 140, "caption": "in"},
                        {"id": "fig_out", "page": 300, "caption": "out"}]
    (env.docir_dir / f"{pid}.json").write_text(json.dumps(docir), encoding="utf-8")
    with db.tx() as c:
        c.execute("INSERT INTO figure_descs(figure_key,paper_id,figure_id,descr,created_at)"
                  " VALUES(?,?,?,?,?)", ("k1", pid, "fig_in", "desc in", 1.0))
        c.execute("INSERT INTO formula_reads(block_key,paper_id,block_id,reading,created_at)"
                  " VALUES(?,?,?,?,?)", ("k2", pid, "b_in1", "read in", 1.0))

    captured: dict = {}
    real_update = db.update_job
    updates: list[dict] = []

    def spy_update(job_id, **fields):
        updates.append(dict(fields))
        return real_update(job_id, **fields)

    monkeypatch.setattr(pipeline.db, "update_job", spy_update)

    def fake_chunk(window, figure_descs=None, formula_reads=None):
        captured["window"] = window
        captured["descs"] = figure_descs
        captured["reads"] = formula_reads
        return [{"id": "c1"}, {"id": "c2"}]

    def fake_range(paper_id, chunks, *, page_lo, page_hi=0, progress=None, cancel_cb=None,
                   embed_seg=200):
        captured["range"] = {"pid": paper_id, "n": len(chunks), "lo": page_lo, "hi": page_hi}
        captured["cancel_cb"] = cancel_cb
        progress(0.5)
        return len(chunks)

    monkeypatch.setattr("app.rag.chunking.chunk_docir", fake_chunk)
    monkeypatch.setattr(pipeline.indexing, "index_chunks_range", fake_range)
    kg_calls: list[int] = []
    monkeypatch.setattr(pipeline.kg_build, "schedule", lambda delay=0.0: kg_calls.append(1))
    rev_before = cache.get_revision()
    job = db.create_job("index_tail", paper_id=pid)

    pipeline._run_index_tail(job, pid, 100, 500)

    job_row = db.get_job(job)
    assert job_row["status"] == "done", job_row["message"]
    assert job_row["message"] == "后段索引完成：p101-200 落库 2 块（全书检索覆盖）"
    assert captured["range"] == {"pid": pid, "n": 2, "lo": 100, "hi": 200}, "hi 必须钳到页数"
    assert [b["id"] for b in captured["window"]["blocks"]] == ["b_in1", "b_in2"]
    assert [t["id"] for t in captured["window"]["tables"]] == ["t1"]
    assert [f["id"] for f in captured["window"]["figures"]] == ["fig_in"]
    assert captured["descs"] == {"fig_in": "desc in"}
    assert captured["reads"] == {"b_in1": "read in"}
    assert callable(captured["cancel_cb"])
    mid = [u for u in updates if "嵌入 50%" in str(u.get("message", ""))]
    assert mid and mid[0]["progress"] == 0.5
    assert "后段索引 p101-200：2 块（嵌入约 0 分钟）" in [
        str(u.get("message", "")) for u in updates]
    assert cache.get_revision() > rev_before
    assert kg_calls == [1], "后段落库后按全文重算实体图"

    # page_hi=0 → 开区间到末页（不按页数钳制）
    captured.clear()
    job2 = db.create_job("index_tail", paper_id=pid)
    pipeline._run_index_tail(job2, pid, 100, 0)
    assert captured["range"]["hi"] == 0
    assert [b["id"] for b in captured["window"]["blocks"]] == ["b_in1", "b_in2", "b_after"]
    assert db.get_job(job2)["message"].startswith("后段索引完成：p101-末页")


def test_run_index_tail_cancel_queued_and_during_embedding(env, monkeypatch):
    """续建取消：排队期取消直接落 cancelled；嵌入中取消经 cancel_cb 抛 ParseCancelled。"""
    pid = env.track(_pid())
    job = db.create_job("index_tail", paper_id=pid)
    db.update_job(job, status="cancel_requested")
    monkeypatch.setattr("app.rag.chunking.chunk_docir",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应切块")))
    pipeline._run_index_tail(job, pid, 100, 200)
    assert db.get_job(job)["status"] == "cancelled"
    assert "排队" in db.get_job(job)["message"]

    pid2 = env.track(_pid())
    docir = _docir(page_count=200, long_doc=True)
    (env.docir_dir / f"{pid2}.json").write_text(json.dumps(docir), encoding="utf-8")
    monkeypatch.setattr("app.rag.chunking.chunk_docir", lambda *a, **k: [{"id": "c1"}])
    job2 = db.create_job("index_tail", paper_id=pid2)
    seen_stage: list[str] = []
    real_update = db.update_job

    def spy_update(job_id, **fields):
        if "阶段取消" in str(fields.get("message", "")):
            seen_stage.append(str(fields["message"]))
        return real_update(job_id, **fields)

    monkeypatch.setattr(pipeline.db, "update_job", spy_update)

    def range_that_cancels(paper_id, chunks, *, page_lo, page_hi=0, progress=None,
                           cancel_cb=None, embed_seg=200):
        db.update_job(job2, status="cancel_requested")
        cancel_cb()
        return len(chunks)

    monkeypatch.setattr(pipeline.indexing, "index_chunks_range", range_that_cancels)
    pipeline._run_index_tail(job2, pid2, 100, 200)
    assert db.get_job(job2)["status"] == "cancelled"
    assert db.get_job(job2)["message"] == "后段索引已取消"
    assert seen_stage == ["已在「后段嵌入」阶段取消"]


def test_run_index_tail_missing_docir_marks_error(env):
    """DocIR 文件缺失：异常不冒出，任务落 error 并带异常类型。"""
    pid = env.track(_pid())
    job = db.create_job("index_tail", paper_id=pid)
    pipeline._run_index_tail(job, pid, 100, 200)
    job_row = db.get_job(job)
    assert job_row["status"] == "error"
    assert job_row["message"].startswith("FileNotFoundError")


@pytest.mark.parametrize(("target", "page_count", "want"), [
    (0, 541, 541),          # <=0 视为全书
    (-5, 541, 541),
    (600, 541, 541),        # 超过总页数 → 全书
    (541, 541, 541),
    (300, 541, 300),
    (600, 0, 600),          # 无页数信息：不回退到 0
], ids=["zero_is_full_book", "negative_is_full_book", "target_over_pages",
        "target_equals_pages", "target_under_pages", "no_page_count"])
def test_tail_hi_bounds(env, monkeypatch, target, page_count, want):
    """_tail_hi：min(long_doc_index_pages, page_count)，<=0 视为全书。"""
    monkeypatch.setattr(settings, "long_doc_index_pages", target)
    docir = {"meta": {"page_count": page_count}} if page_count else {"meta": {}}
    assert pipeline._tail_hi(docir) == want


@pytest.mark.parametrize(("raw", "want"), [
    ("1", True), ("true", True), ("TRUE", True), (" yes ", True), ("on", True),
    ("0", False), ("", False), ("off", False), ("no", False),
], ids=["one", "true_lower", "true_upper", "yes_spaces", "on",
        "zero", "empty", "off", "no"])
def test_index_tail_disabled_env_values(env, monkeypatch, raw, want):
    """_index_tail_disabled：1/true/yes/on（忽略大小写与空白）关闭自动续建。"""
    monkeypatch.setenv("SCHOLAR_DISABLE_INDEX_TAIL", raw)
    assert pipeline._index_tail_disabled() is want


def test_index_view_truncates_body_tables_figures_keeps_toc(env):
    """_index_view：blocks/tables/figures 截到前 cap 页，toc 不截，返回新 dict 不改原对象。"""
    docir = {
        "meta": {"title": "View"},
        "toc": [{"level": 1, "title": "Far", "page": 500}],
        "blocks": [{"id": f"b{p}", "page": p} for p in (0, 119, 120, 200)],
        "tables": [{"id": "t5", "page": 5}, {"id": "t150", "page": 150}],
        "figures": [{"id": "f0", "page": 0}, {"id": "f130", "page": 130}],
    }
    out = pipeline._index_view(docir, 120)
    assert [b["id"] for b in out["blocks"]] == ["b0", "b119"]
    assert [t["id"] for t in out["tables"]] == ["t5"]
    assert [f["id"] for f in out["figures"]] == ["f0"]
    assert out["toc"] == docir["toc"], "目录层不再随 cap 截断"
    assert out["meta"] is docir["meta"]
    assert len(docir["blocks"]) == 4, "不得原地改写源 DocIR"
    no_fig = {"blocks": [{"id": "b1", "page": 0}], "tables": [], "toc": []}
    out2 = pipeline._index_view(no_fig, 10)
    assert out2["figures"] == []


# ---------- _schedule_visual_index ----------

def test_schedule_visual_index_respects_switch_and_swallows_errors(env, monkeypatch):
    """视觉通道开关关 → 不排队；开 → 以 [paper_id] 排队；排队异常不抛。"""
    calls: list[list[str]] = []
    monkeypatch.setattr(pipeline.indexing, "schedule_backfill",
                        lambda ids: calls.append(list(ids)) or True)
    monkeypatch.setattr(settings, "visual_channel_enabled", False)
    pipeline._schedule_visual_index("p_vis")
    assert calls == []

    monkeypatch.setattr(settings, "visual_channel_enabled", True)
    pipeline._schedule_visual_index("p_vis")
    assert calls == [["p_vis"]]

    def boom(ids):
        raise RuntimeError("queue down")

    monkeypatch.setattr(pipeline.indexing, "schedule_backfill", boom)
    pipeline._schedule_visual_index("p_vis")   # 不得抛出
    assert calls == [["p_vis"]]


# ---------- _purge_stale_derived ----------

def test_purge_stale_derived_keeps_matching_and_drops_stale_rows(env, monkeypatch):
    """重解析后：译文/公式读法/图描述按内容键留新清旧，version_diffs 两端全失效。"""
    pid = env.track(_pid())
    o1, o2 = env.track(_pid()), env.track(_pid())
    docir = _docir(blocks=[
        {"id": "b_ok", "type": "paragraph", "text": "same text", "page": 0,
         "bbox": [0, 0, 1, 1], "section_path": ""},
        {"id": "b_changed", "type": "paragraph", "text": "new text", "page": 0,
         "bbox": [0, 0, 1, 1], "section_path": ""},
        {"id": "b_formula", "type": "formula", "text": "E=mc^2", "latex": "E=mc^2",
         "page": 0, "bbox": [0, 0, 1, 1], "section_path": ""},
        {"id": "b_formula2", "type": "formula", "text": "x^2", "latex": "x^2",
         "page": 0, "bbox": [0, 0, 1, 1], "section_path": ""},
        {"id": "b_blank", "type": "formula", "text": "?", "latex": "   ",
         "page": 0, "bbox": [0, 0, 1, 1], "section_path": ""},
    ])
    docir["tables"] = [{"id": "tb", "page": 0, "markdown": "| md |"}]
    docir["figures"] = [{"id": "fig_ok", "page": 0, "caption": " Cap text ",
                         "bbox": [0, 0, 1, 1]}]

    def src(text: str) -> str:
        from app import translate
        return translate.src_hash(text)

    with db.tx() as c:
        for bid, text, digest in [
                ("b_ok", "same text", None),
                ("b_changed", "old text", src("old text")),
                ("tb", "| md |", src("| md |")),
                ("fig_ok", "Cap text", src("Cap text")),
                ("b_gone", "gone", src("gone"))]:
            h = digest if digest is not None else src(text)
            c.execute("INSERT INTO translations(paper_id,block_id,lang,text,src_hash,format_ok,"
                      "created_at) VALUES(?,?,?,?,?,?,?)",
                      (pid, bid, "zh", f"译:{bid}", h, 1, 0.0))
        c.execute("INSERT INTO formula_reads(block_key,paper_id,block_id,prompt_version,reading,"
                  "created_at) VALUES(?,?,?,?,?,?)",
                  (formula_block_key("E=mc^2", "v2"), pid, "b_formula", "v2", "读", 0.0))
        c.execute("INSERT INTO formula_reads(block_key,paper_id,block_id,prompt_version,reading,"
                  "created_at) VALUES(?,?,?,?,?,?)",
                  (formula_block_key("y^2", "v2"), pid, "b_formula2", "v2", "旧", 0.0))
        c.execute("INSERT INTO formula_reads(block_key,paper_id,block_id,prompt_version,reading,"
                  "created_at) VALUES(?,?,?,?,?,?)",
                  (formula_block_key("?", "v2"), pid, "b_blank", "v2", "空白", 0.0))
        c.execute("INSERT INTO formula_reads(block_key,paper_id,block_id,prompt_version,reading,"
                  "created_at) VALUES(?,?,?,?,?,?)",
                  (formula_block_key("z", "v2"), pid, "b_missing", "v2", "缺", 0.0))
        c.execute("INSERT INTO figure_descs(figure_key,paper_id,figure_id,descr,created_at)"
                  " VALUES(?,?,?,?,?)", ("k1", pid, "fig_ok", "desc", 0.0))
        c.execute("INSERT INTO figure_descs(figure_key,paper_id,figure_id,descr,created_at)"
                  " VALUES(?,?,?,?,?)", ("k2", pid, "fig_old", "old desc", 0.0))
        c.execute("INSERT INTO version_diffs(id,base_id,target_id,created_at) VALUES(?,?,?,?)",
                  ("vd1", o1, pid, 0.0))
        c.execute("INSERT INTO version_diffs(id,base_id,target_id,created_at) VALUES(?,?,?,?)",
                  ("vd2", pid, o2, 0.0))
        c.execute("INSERT INTO version_diffs(id,base_id,target_id,created_at) VALUES(?,?,?,?)",
                  ("vd3", o1, o2, 0.0))

    pipeline._purge_stale_derived(pid, docir)

    trans = {r["block_id"] for r in db.query(
        "SELECT block_id FROM translations WHERE paper_id=?", (pid,))}
    assert trans == {"b_ok", "tb", "fig_ok"}, "译文：原文未变的表格/图注保留，其余清除"
    reads = {r["block_id"] for r in db.query(
        "SELECT block_id FROM formula_reads WHERE paper_id=?", (pid,))}
    assert reads == {"b_formula"}
    figs = {r["figure_id"] for r in db.query(
        "SELECT figure_id FROM figure_descs WHERE paper_id=?", (pid,))}
    assert figs == {"fig_ok"}
    diffs = {r["id"] for r in db.query("SELECT id FROM version_diffs")}
    assert "vd1" not in diffs and "vd2" not in diffs and "vd3" in diffs


# ---------- _abandon_if_deleted ----------

def test_abandon_if_deleted_purges_rows_and_returns_truthy(env, monkeypatch):
    """论文不存在 → 清派生日志并返回 True；论文还在 → False 且不动行。"""
    pid = env.track(_pid())
    _insert_paper(pid)
    with db.tx() as c:
        c.execute("INSERT INTO chunks(id,paper_id,seq,text,page) VALUES(?,?,?,?,?)",
                  (f"c_{pid}", pid, 0, "t", 0))
    assert pipeline._abandon_if_deleted("job_x", pid, {"figures": [], "meta": {}}) is False
    assert db.query("SELECT 1 FROM chunks WHERE paper_id=?", (pid,)), "论文还在不得清行"

    with db.tx() as c:
        c.execute("DELETE FROM papers WHERE id=?", (pid,))
    assert pipeline._abandon_if_deleted("job_x", pid, {"figures": [], "meta": {}}) is True
    assert not db.query("SELECT 1 FROM chunks WHERE paper_id=?", (pid,)), "无主派生行必须回收"


def test_abandon_if_deleted_swallows_cleanup_errors(env, monkeypatch):
    """收尾（清行/删文件）抛错只记日志，仍返回 True 让调用方停手。"""
    pid = env.track(_pid())
    _insert_paper(pid)
    with db.tx() as c:
        c.execute("DELETE FROM papers WHERE id=?", (pid,))
    monkeypatch.setattr(pipeline, "purge_derived_rows",
                        lambda pid_: (_ for _ in ()).throw(RuntimeError("db locked")))
    monkeypatch.setattr(pipeline, "remove_paper_files",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应再调")))
    assert pipeline._abandon_if_deleted("job_y", pid) is True


# ---------- _store_paper_signature ----------

def test_store_paper_signature_writes_vec_sig_family_and_caches_vector(env, monkeypatch):
    """正常路径：title+abstract 向量 + 正文 MinHash + family_id 落库，缓存写 meta_json，账本入账。"""
    pid = env.track(_pid())
    _insert_paper(pid, meta_json="{}")
    docir = _docir(blocks=[
        {"id": "b0", "type": "paragraph", "text": "Shared Header", "page": 0},
        {"id": "b1", "type": "paragraph", "text": "Shared Header", "page": 0},
        {"id": "b2", "type": "paragraph", "text": "Shared Header", "page": 0},
        {"id": "b5", "type": "paragraph", "text": "Graph body content one.", "page": 0},
        {"id": "b6", "type": "paragraph", "text": "Graph body content two.", "page": 1},
        {"id": "b3", "type": "paragraph", "text": "References", "page": 2},
        {"id": "b4", "type": "paragraph", "text": "ignored ref text", "page": 2},
    ], title="Graph Learning", page_count=3, abstract="An abstract about graphs.",
        arxiv_id="2401.12345v3")
    vec_text = "Graph Learning\nAn abstract about graphs."
    embed_calls: list[list[str]] = []
    monkeypatch.setattr(pipeline.indexing, "_backend_mode", lambda: "api")
    monkeypatch.setattr(pipeline.indexing, "_embed_texts",
                        lambda texts: embed_calls.append(list(texts)) or [[0.5, -0.25]])
    ledger_calls: list[tuple] = []
    monkeypatch.setattr(pipeline.indexing, "record_ledger",
                        lambda pid_, cols=None: ledger_calls.append((pid_, cols)))

    pipeline._store_paper_signature(pid, docir)

    assert embed_calls == [[vec_text]]
    packed = indexing._pack([0.5, -0.25])
    row = _paper_row(pid)
    assert row["paper_vec"] == packed
    expected_text = "Graph body content one. Graph body content two."
    assert row["content_sig"] == fingerprint.minhash_sig(expected_text), "boilerplate/References 已滤除"
    assert row["family_id"] == "2401.12345", "有 arXiv 基 id 时族键取基 id"
    cache_key = ("sig_vec_cache:test-embed-model:"
                 + hashlib.sha1(vec_text.encode("utf-8")).hexdigest()[:16])
    meta = json.loads(row["meta_json"])
    assert meta[cache_key] == packed.hex()
    assert ledger_calls == [(pid, ("paper_vec",))]


def test_store_paper_signature_reuses_cache_and_trims_meta_keys(env, monkeypatch):
    """向量缓存命中不重调 embedding；未命中时保留最近 3 个旧键；坏 hex 视同未命中重算。"""
    monkeypatch.setattr(pipeline.indexing, "_backend_mode", lambda: "api")
    monkeypatch.setattr(pipeline.indexing, "record_ledger", lambda *a, **k: {})
    vec_text = "Cache Title\nCache abstract."
    cache_key = ("sig_vec_cache:test-embed-model:"
                 + hashlib.sha1(vec_text.encode("utf-8")).hexdigest()[:16])
    packed = indexing._pack([1.0, 2.0])

    pid = env.track(_pid())
    _insert_paper(pid, meta_json=json.dumps({"orig": "keep", cache_key: packed.hex()}))
    docir = _docir(title="Cache Title", abstract="Cache abstract.")
    monkeypatch.setattr(pipeline.indexing, "_embed_texts",
                        lambda texts: (_ for _ in ()).throw(AssertionError("命中缓存不得重调")))
    pipeline._store_paper_signature(pid, docir)
    row = _paper_row(pid)
    assert row["paper_vec"] == packed
    meta = json.loads(row["meta_json"])
    assert meta["orig"] == "keep" and meta[cache_key] == packed.hex()

    # 未命中 + 5 个旧键：保留最近 3 个（按插入顺序）+ 新键 = 4 个，其他字段保留
    pid2 = env.track(_pid())
    old = {f"sig_vec_cache:old:{i}": "aabb" for i in range(5)}
    _insert_paper(pid2, meta_json=json.dumps({"orig": "keep", **old}))
    calls2: list[list[str]] = []
    monkeypatch.setattr(pipeline.indexing, "_embed_texts",
                        lambda texts: calls2.append(list(texts)) or [[3.0]])
    docir2 = _docir(title="Trim Title", abstract="Trim abstract.")
    pipeline._store_paper_signature(pid2, docir2)
    meta2 = json.loads(_paper_row(pid2)["meta_json"])
    assert meta2["orig"] == "keep"
    assert "sig_vec_cache:old:0" not in meta2 and "sig_vec_cache:old:1" not in meta2
    assert all(f"sig_vec_cache:old:{i}" in meta2 for i in (2, 3, 4))
    assert len([k for k in meta2 if k.startswith("sig_vec_cache:")]) == 4
    assert len(calls2) == 1

    # 损坏的 hex 缓存：ValueError 被吞掉 → 重新嵌入并回写合法值
    pid3 = env.track(_pid())
    bad_key = ("sig_vec_cache:test-embed-model:"
               + hashlib.sha1(b"Bad Cache\nBad abstract.").hexdigest()[:16])
    _insert_paper(pid3, meta_json=json.dumps({bad_key: "zz-not-hex"}))
    calls3: list[list[str]] = []
    monkeypatch.setattr(pipeline.indexing, "_embed_texts",
                        lambda texts: calls3.append(list(texts)) or [[7.0]])
    pipeline._store_paper_signature(pid3, _docir(title="Bad Cache", abstract="Bad abstract."))
    meta3 = json.loads(_paper_row(pid3)["meta_json"])
    assert len(calls3) == 1, "坏缓存必须触发重算"
    assert meta3[bad_key] == indexing._pack([7.0]).hex()
    assert _paper_row(pid3)["paper_vec"] == indexing._pack([7.0])


def test_store_paper_signature_corrupt_meta_json_is_rebuilt(env, monkeypatch):
    """papers.meta_json 损坏（非法 JSON / 合法但非 dict：[]、[1]）时按空字典处理，仍落新签名。"""
    monkeypatch.setattr(pipeline.indexing, "_backend_mode", lambda: "api")
    monkeypatch.setattr(pipeline.indexing, "record_ledger", lambda *a, **k: {})
    calls: list[list[str]] = []
    monkeypatch.setattr(pipeline.indexing, "_embed_texts",
                        lambda texts: calls.append(list(texts)) or [[4.0]])
    for raw in ("{broken", "[]", "[1]"):
        pid = env.track(_pid())
        _insert_paper(pid, meta_json=raw)
        pipeline._store_paper_signature(pid, _docir(title="Corrupt Meta", abstract="Abs."))
        meta = json.loads(_paper_row(pid)["meta_json"])
        assert isinstance(meta, dict), f"meta_json={raw!r} 必须重建为 dict"
        assert any(k.startswith("sig_vec_cache:") for k in meta)
        assert _paper_row(pid)["paper_vec"] == indexing._pack([4.0]),             f"meta_json={raw!r} 不得阻断签名落库"
    assert len(calls) == 3, "三份损坏 meta_json 都必须重新嵌入并落库"


def test_store_paper_signature_embed_failure_and_off_backend_still_store_content_sig(env, monkeypatch):
    """嵌入关闭 / 返回 None：vec 为空但正文签名与族键照常落库，不阻断入库。"""
    pid = env.track(_pid())
    _insert_paper(pid)
    monkeypatch.setattr(pipeline.indexing, "_backend_mode", lambda: "off")
    monkeypatch.setattr(pipeline.indexing, "_embed_texts",
                        lambda texts: (_ for _ in ()).throw(AssertionError("off 后端不得嵌入")))
    ledger_calls: list[tuple] = []
    monkeypatch.setattr(pipeline.indexing, "record_ledger",
                        lambda pid_, cols=None: ledger_calls.append((pid_, cols)))
    pipeline._store_paper_signature(pid, _docir(title="Off Backend Title", abstract="Abs."))
    row = _paper_row(pid)
    assert row["paper_vec"] is None
    assert row["content_sig"], "正文 MinHash 仍须落库"
    assert row["family_id"] == fingerprint.family_id("", "Off Backend Title")
    assert ledger_calls == [(pid, ("paper_vec",))]
    assert not any(k.startswith("sig_vec_cache:") for k in json.loads(row["meta_json"]))

    for value in ([None], None, []):
        p = env.track(_pid())
        _insert_paper(p)
        monkeypatch.setattr(pipeline.indexing, "_backend_mode", lambda: "api")
        monkeypatch.setattr(pipeline.indexing, "_embed_texts", lambda texts, v=value: v)
        pipeline._store_paper_signature(p, _docir(title="Degraded Embed", abstract="Abs."))
        row_p = _paper_row(p)
        assert row_p["paper_vec"] is None and row_p["content_sig"]
        assert not any(k.startswith("sig_vec_cache:") for k in json.loads(row_p["meta_json"]))


def test_store_paper_signature_uses_first_page_head_when_abstract_missing(env, monkeypatch):
    """无摘要退化：取第 0 页文本头 1000 字作摘要；标题/摘要全空则完全不调嵌入。"""
    monkeypatch.setattr(pipeline.indexing, "_backend_mode", lambda: "api")
    monkeypatch.setattr(pipeline.indexing, "record_ledger", lambda *a, **k: {})
    calls: list[list[str]] = []
    monkeypatch.setattr(pipeline.indexing, "_embed_texts",
                        lambda texts: calls.append(list(texts)) or [[0.1, 0.2]])
    pid = env.track(_pid())
    _insert_paper(pid)
    docir = _docir(blocks=[
        {"id": "b0", "type": "paragraph", "text": "First page alpha.", "page": 0},
        {"id": "b1", "type": "paragraph", "text": "First page beta.", "page": 0},
        {"id": "b2", "type": "paragraph", "text": "Second page ignored.", "page": 1},
    ], title="Head Fallback", abstract="")
    pipeline._store_paper_signature(pid, docir)
    assert calls == [["Head Fallback\nFirst page alpha. First page beta."]]
    assert _paper_row(pid)["paper_vec"] == indexing._pack([0.1, 0.2])

    # 无摘要 + 第 0 页长文本：截断到 1000 字
    calls.clear()
    pid2 = env.track(_pid())
    _insert_paper(pid2)
    docir2 = _docir(blocks=[{"id": "b0", "type": "paragraph", "text": "A" * 1200, "page": 0}],
                    title="Long Head", abstract="")
    pipeline._store_paper_signature(pid2, docir2)
    assert calls[0][0] == "Long Head\n" + "A" * 1000

    # 标题与摘要全空（第 0 页无文本）→ 不嵌入；正文签名仍落库
    calls.clear()
    pid3 = env.track(_pid())
    _insert_paper(pid3)
    docir3 = _docir(blocks=[{"id": "b1", "type": "paragraph", "text": "Later page body.",
                             "page": 1}], title="", abstract="")
    pipeline._store_paper_signature(pid3, docir3)
    assert calls == [], "无标题无摘要不调嵌入"
    row3 = _paper_row(pid3)
    assert row3["paper_vec"] is None and row3["content_sig"] == fingerprint.minhash_sig(
        "Later page body.")


def test_store_paper_signature_is_cleared_when_paper_deleted(env, monkeypatch):
    """论文删除级联：papers 行（含 paper_vec/content_sig/family_id）与向量账本一并清除。"""
    monkeypatch.setattr(pipeline.indexing, "_backend_mode", lambda: "off")
    pid = env.track(_pid())
    _insert_paper(pid)
    pipeline._store_paper_signature(pid, _docir(title="Delete Me Title", abstract="Abs."))
    row = _paper_row(pid)
    assert row["content_sig"] and row["family_id"]
    assert db.query("SELECT 1 FROM embed_ledger WHERE paper_id=?", (pid,))

    delete_paper(pid)

    assert not db.query("SELECT 1 FROM papers WHERE id=?", (pid,)), "论文行含签名一并删除"
    assert not db.query("SELECT 1 FROM embed_ledger WHERE paper_id=?", (pid,)), \
        "向量账本行随删除级联清理"


def test_schedule_kg_build_swallows_queue_errors(env, monkeypatch):
    """_schedule_kg_build：排队失败只记日志不抛；成功时不抛。"""
    calls: list[int] = []
    monkeypatch.setattr(pipeline.kg_build, "schedule", lambda delay=0.0: calls.append(1))
    pipeline._schedule_kg_build()
    assert calls == [1]

    def boom(delay=0.0):
        raise RuntimeError("queue down")

    monkeypatch.setattr(pipeline.kg_build, "schedule", boom)
    pipeline._schedule_kg_build()   # 不得抛出
