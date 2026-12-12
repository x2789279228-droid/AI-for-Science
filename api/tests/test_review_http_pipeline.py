"""审查批回归（HTTP 层与入库管线）：SSRF 护栏、上传体量预检、标题长度、术语导入上限、
任务池关闭、SSE 队列关闭、限流豁免口径、重解析派生缓存清理。

数据目录是 conftest 的会话隔离目录；本文件自建的行与文件用完即清。全程离线：
SSRF 用例只用字面量 IP（不触发 DNS）。
"""
from __future__ import annotations

import asyncio
import time
import uuid

import pytest
from fastapi import HTTPException

from app import db, jobs, translate


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient

    from app.main import app
    return TestClient(app)


def _pid() -> str:
    return f"p_rv{uuid.uuid4().hex[:10]}"


def _paper(pid: str, title: str = "Review Paper") -> None:
    with db.tx() as c:
        c.execute(
            "INSERT INTO papers(id,title,file_path,file_hash,created_at,meta_json,doc_type) "
            "VALUES(?,?,?,?,?,?,?)",
            (pid, title, "", f"h_{pid}", time.time(), "{}", "paper"))


# ---------- SSRF 护栏（app/netguard.py） ----------

@pytest.mark.parametrize("url", [
    "http://169.254.169.254/latest/meta-data/",   # 云元数据地址
    "http://127.0.0.1:8100/api/health",           # 环回
    "http://10.0.0.5/x.pdf", "http://192.168.1.1/", "http://172.16.0.1/",
    "http://0.0.0.0/",
    "http://[::1]/", "http://[::ffff:127.0.0.1]/",   # IPv4 映射写法不得混过私网判断
    "http://localhost/x.pdf",
    "file:///etc/passwd", "ftp://8.8.8.8/x",      # 协议
    "http://user:pw@8.8.8.8/x.pdf",               # 凭据
    "http://", "", "http://8.8.8.8 /x.pdf",       # 结构 / 空白
])
def test_ssrf_guard_rejects(url):
    from app.netguard import ensure_public_http_url

    with pytest.raises(ValueError):
        ensure_public_http_url(url)


@pytest.mark.parametrize("url", ["https://8.8.8.8/x.pdf", "http://1.1.1.1:8080/a%20b.pdf",
                                 "https://[2606:4700:4700::1111]/x.pdf"])
def test_ssrf_guard_allows_public_literals(url):
    from app.netguard import ensure_public_http_url

    ensure_public_http_url(url)   # 不抛


def test_download_route_rejects_private_pdf_url(monkeypatch, client):
    """路由层：内网 pdf_url / 非法 arxiv_id 在调用工具之前就 400。"""
    from app.api_routes import discover_routes

    calls: list[dict] = []

    def _stub(agent, name, _ctx, **kw):
        calls.append(kw)
        # 文件相同 → 复用库内论文：路由在此提前返回，不再触发解析
        return {"ok": True, "data": {"dedup": "exact_file", "paper_id": "p_review_stub"}}

    monkeypatch.setattr(discover_routes, "call_tool", _stub)
    r = client.post("/api/discover/download",
                    json={"pdf_url": "http://169.254.169.254/latest/meta-data/"})
    assert r.status_code == 400 and "pdf_url 不可用" in r.json()["detail"]
    r = client.post("/api/discover/download", json={"arxiv_id": "../../etc/passwd"})
    assert r.status_code == 400 and "arxiv_id" in r.json()["detail"]
    assert calls == [], "不合规的入参不得走到下载工具"
    # 合法形态放行（旧式分类编号亦可），随后由工具接管
    r = client.post("/api/discover/download", json={"arxiv_id": " 1706.03762v7 "})
    assert r.status_code == 200 and calls[-1]["arxiv_id"] == "1706.03762v7"
    r = client.post("/api/discover/download", json={"arxiv_id": "cs.CL/0001001"})
    assert r.status_code == 200


def test_paper_download_tool_rejects_private_url(monkeypatch):
    """工具层同样设防（可经 Agent 调用进来）：不得发起任何网络请求。"""
    from app.agents.tools import impls

    monkeypatch.setattr(impls.httpx, "stream",
                        lambda *a, **k: pytest.fail("内网地址不得被请求"))
    out = impls._paper_download("", "http://127.0.0.1:9/x.pdf")
    assert out["ok"] is False and out["error"].startswith("pdf_url_rejected")


# ---------- 上传：大小预检 + 同步重活不占事件循环 ----------

def test_upload_size_precheck_skips_read():
    from app.api_routes.papers_routes import _MAX_UPLOAD, _read_upload

    class TooBig:
        size = _MAX_UPLOAD + 1

        async def read(self):
            pytest.fail("已知超限的文件不得再读进内存")

    with pytest.raises(HTTPException) as e:
        asyncio.run(_read_upload(TooBig()))
    assert e.value.status_code == 413

    class Unknown:
        size = None   # 解析器没给大小时退回按读到的字节数判断

        async def read(self):
            return b"%PDF-1.4"

    assert asyncio.run(_read_upload(Unknown())) == b"%PDF-1.4"


# ---------- 载荷上限 ----------

def test_rename_title_is_capped(client):
    pid = _pid()
    _paper(pid)
    from app.config import DOCIR_DIR
    try:
        r = client.patch(f"/api/papers/{pid}", json={"title": "长" * 301})
        assert r.status_code == 400, "超长标题不得原样落库"
        r = client.patch(f"/api/papers/{pid}", json={"title": "合" * 300})
        assert r.status_code == 200
        assert db.query("SELECT title FROM papers WHERE id=?", (pid,))[0]["title"] == "合" * 300
    finally:
        with db.tx() as c:
            c.execute("DELETE FROM papers WHERE id=?", (pid,))
        (DOCIR_DIR / f"{pid}.json").unlink(missing_ok=True)


def test_terminology_import_is_capped(client):
    r = client.post("/api/terminology/import",
                    json={"csv": "term,translation\n" + "x,y\n" * 6000})
    assert r.status_code == 413, "条数超限的导入不得落库"
    r = client.post("/api/terminology/import",
                    json={"csv": "term,translation\n" + "z" * 300_000 + ",y\n"})
    assert r.status_code == 413, "文本超限的导入不得落库"
    assert db.query("SELECT 1 FROM terminology WHERE term='x'") == []


def test_terminology_import_batches_in_one_transaction(client):
    t0 = time.time()
    r = client.post("/api/terminology/import",
                    json={"csv": "term,translation\n" + "".join(f"rv{i},译{i}\n" for i in range(3000))})
    assert r.status_code == 200 and r.json()["imported"] == 3000
    assert time.time() - t0 < 20, "整批一个事务：3000 行不应再按每行一个事务地慢"
    try:
        assert db.query("SELECT COUNT(*) c FROM terminology WHERE term LIKE 'rv%'")[0]["c"] == 3000
    finally:
        with db.tx() as c:
            c.execute("DELETE FROM terminology WHERE term LIKE 'rv%'")


# ---------- 任务池生命周期 ----------

def test_job_pool_stop_then_restart():
    try:
        jobs.stop()
        with pytest.raises(RuntimeError):
            jobs._pool.submit(lambda: None)   # 关闭后不再接单
        assert jobs._pool_stopped
    finally:
        jobs.start()   # 同进程再次启动 → 换新池
    assert not jobs._pool_stopped
    assert jobs._pool.submit(lambda: 40 + 2).result(timeout=10) == 42


# ---------- SSE 队列：响应结束后 worker 的事件不再堆积 ----------

async def _collect(agen, *, first_only: bool = False) -> list[str]:
    out: list[str] = []
    async for chunk in agen:
        out.append(chunk)
        if first_only:
            break
    return out


def test_event_queue_closes_on_done_and_drops_late_puts():
    from app import sse as sse_mod

    q = sse_mod.new_queue()
    q.put(("delta", {"t": 1}))
    q.put(("done", {}))
    resp = sse_mod.sse_response(q, timeout_s=5, on_timeout="chat")
    assert asyncio.run(_collect(resp.body_iterator)) == [
        'event: delta\ndata: {"t": 1}\n\n', 'event: done\ndata: {}\n\n']
    assert q.closed and q.qsize() == 0
    q.put(("delta", {"late": True}))          # worker 收尾时仍在推
    q.put_nowait(("done", {}))
    assert q.qsize() == 0, "关闭后的 put 必须丢弃，而不是堆在无人消费的队列里"


def test_event_queue_closes_on_client_disconnect():
    from app import sse as sse_mod

    q = sse_mod.new_queue()
    resp = sse_mod.sse_response(q, timeout_s=60, on_timeout="chat")
    q.put(("delta", {"t": "first"}))
    gen = resp.body_iterator
    assert asyncio.run(_collect(gen, first_only=True))[0].startswith("event: delta")
    asyncio.run(gen.aclose())                 # 客户端断开：生成器被关闭
    assert q.closed
    q.put(("delta", {"t": "after-disconnect"}))
    assert q.qsize() == 0


def test_event_queue_closes_on_timeout_and_sets_stop():
    import threading

    from app import sse as sse_mod

    q = sse_mod.new_queue()
    stop = threading.Event()
    resp = sse_mod.sse_response(q, timeout_s=1, on_timeout="error",
                                timeout_message="demo timeout", stop=stop)
    assert asyncio.run(_collect(resp.body_iterator)) == [
        'event: error\ndata: {"message":"demo timeout"}\n\n']
    assert stop.is_set() and q.closed


# ---------- 限流豁免口径 ----------

def test_rate_limit_header_literal_testclient_is_not_exempt(monkeypatch, client):
    from app import main

    monkeypatch.setattr(main._limiter, "rate", 1)
    main._limiter.reset()

    def post(uid: str) -> int:
        return client.post("/api/papers", headers={"X-User-Id": uid},
                           files={"file": ("x.pdf", b"x", "application/pdf")}).status_code

    assert post("testclient") == 400, "首次放行（文件体本身不合法 → 400）"
    assert post("testclient") == 429, "带字面量 testclient 的请求头不再豁免限流"
    assert main._is_heavy_post("/api/memory/brief")
    assert main._is_heavy_post("/api/tracking/refresh")
    assert main._is_heavy_post("/api/terminology/import")
    assert not main._is_heavy_post("/api/metrics")
    main._limiter.reset()


# ---------- 重解析：按块 id 缓存的派生物只留下仍对得上原文的 ----------

def test_purge_stale_derived_keeps_only_matching_rows():
    from app.library.pipeline import _purge_stale_derived
    from app.rag.media_desc import formula_block_key

    pid = _pid()
    v2 = {"blocks": [{"id": "b1", "type": "paragraph", "text": "stable text", "latex": "x^3"},
                     {"id": "b2", "type": "paragraph", "text": "new text"}],
          "tables": [{"id": "t1", "markdown": "| b |"}],
          "figures": []}
    try:
        with db.tx() as c:
            for bid, txt in (("b1", "stable text"), ("b2", "old text"), ("t1", "| a |"),
                             ("f1", "cap")):
                c.execute("INSERT INTO translations(paper_id,block_id,lang,text,src_hash,"
                          "format_ok,created_at) VALUES(?,?,?,?,?,?,?)",
                          (pid, bid, "zh|academic", f"译:{bid}", translate.src_hash(txt), 1, 0.0))
            for bid, latex in (("b1", "x^2"), ("b3", "y^2")):
                c.execute("INSERT INTO formula_reads(block_key,paper_id,block_id,prompt_version,"
                          "created_at) VALUES(?,?,?,?,?)",
                          (formula_block_key(latex, "1.0"), pid, bid, "1.0", 0.0))
            c.execute("INSERT INTO figure_descs(figure_key,paper_id,figure_id,created_at) "
                      "VALUES(?,?,?,?)", ("k", pid, "f1", 0.0))
        _purge_stale_derived(pid, v2)
        left = {r["block_id"] for r in db.query(
            "SELECT block_id FROM translations WHERE paper_id=?", (pid,))}
        assert left == {"b1"}, "原文未变的保留；文本变了 / 表格变了 / 图没了的清除"
        assert db.query("SELECT 1 FROM formula_reads WHERE paper_id=?", (pid,)) == [], \
            "公式变了的与块没了的读法都应清除"
        assert db.query("SELECT 1 FROM figure_descs WHERE paper_id=?", (pid,)) == []
    finally:
        with db.tx() as c:
            for tbl in ("translations", "formula_reads", "figure_descs"):
                c.execute(f"DELETE FROM {tbl} WHERE paper_id=?", (pid,))


# ---------- 术语占位符：ASCII 术语要求词边界，同一术语共用一个占位符 ----------

def test_term_placeholder_reuse_restores_every_occurrence():
    protected, mapping = translate.protect("(BERT) BERT-large BERTology", terms=[
        {"term": "BERT", "translation": "双向编码器"}])
    assert protected == "(⟦1⟧) ⟦1⟧-large BERTology" and mapping == {1: "双向编码器"}
    restored, ok = translate.restore("这是 (⟦1⟧) 与 ⟦1⟧-large 的译文", mapping)
    assert ok and restored == "这是 (双向编码器) 与 双向编码器-large 的译文"


def test_cjk_term_boundary_keeps_substring_match():
    protected, _ = translate.protect("本文采用深度神经网络模型。", terms=[
        {"term": "神经网络", "translation": "neural network"}])
    assert protected == "本文采用深度⟦1⟧模型。"
    # ASCII 术语紧贴汉字（中文里常见的写法）仍算命中
    protected, _ = translate.protect("使用AI技术", terms=[{"term": "AI", "translation": "人工智能"}])
    assert protected == "使用⟦1⟧技术"
