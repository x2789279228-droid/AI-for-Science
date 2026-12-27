"""评审批修复回归（LLM client / agent runtime / export）：

1. diagram id 清洗（注入 id 三格式均安全；干净 id 逐字节不变）
2. 流截断如实上报（stream_chat on_close + responder stream_interrupted 护栏）
3. chat 重试计数（一次真实重试计一次，4xx 不误标 retried）
4. _pdf_parse wait_s 钳制
5. python_sandbox 最小 env + 审计钩子（不泄漏机密 / 禁网 / 禁子进程）+ 不对 agent 暴露
6. bilingual 导出只为已翻译页插译文页
7. runner 收尾记账失败也必须 done 收尾（客户端不悬挂）
"""
from __future__ import annotations

import json
import os
import queue as queue_mod
import re
import uuid
from pathlib import Path

import fitz
import pytest

os.environ.setdefault("SCHOLAR_DATA_DIR",
                      str(Path(__file__).parent / f"_rvw_{uuid.uuid4().hex[:8]}"))
os.environ["LLM_PROVIDER"] = ""
os.environ["LLM_API_KEY"] = ""
os.environ["DEEPSEEK_API_KEY"] = ""
os.environ["MINIMAX_API_KEY"] = ""
os.environ["LLM_BASE_URL"] = ""
os.environ["EMBEDDING_BACKEND"] = "off"
os.environ["MINERU_ENABLED"] = "off"
os.environ["EMBEDDING_API_KEY"] = ""

from app import db, translate
from app.agents import runner
from app.agents.graph import build_graph
from app.agents.tools import registry as tools_registry
from app.config import DATA_DIR, DOCIR_DIR, UPLOAD_DIR
from app.export import pdf_export
from app.llm import client as llm_client
from app.parsing.pipeline import parse_pdf
from app.rag import indexing
from app.rag.chunking import chunk_docir
from tests.fixtures_pdf import make_paper_pdf


@pytest.fixture(scope="module")
def indexed_paper() -> str:
    """与 test_agents 同款：真实 PDF → DocIR → 索引 → papers 表（模块级清理）。"""
    db.init_db()
    pdf = Path(os.environ["SCHOLAR_DATA_DIR"]) / "rvw.pdf"
    make_paper_pdf(pdf, "Attention Is All You Need",
                   body_facts=["The model was trained on 8 NVIDIA P100 GPUs for 3.5 days.",
                               "The base model reaches 27.3 BLEU on English-to-German."],
                   refs=["Vaswani et al. 2017. Attention Is All You Need. arXiv:1706.03762"])
    docir = parse_pdf(pdf)
    chunks = chunk_docir(docir)
    indexing.index_chunks("p_rvw", chunks)
    with db.tx() as conn:
        conn.execute("INSERT OR REPLACE INTO papers (id,title,arxiv_id,file_path,file_hash,"
                     "page_count,docir_path,version,supersedes,created_at,meta_json) "
                     "VALUES ('p_rvw','Attention Is All You Need','1706.03762',"
                     "'rvw.pdf','h_rvw',1,'','','','0','{}')")
    yield "p_rvw"
    with db.tx() as conn:
        conn.execute("DELETE FROM chunks WHERE paper_id='p_rvw'")
        conn.execute("DELETE FROM chunks_fts WHERE paper_id='p_rvw'")
        conn.execute("DELETE FROM papers WHERE id='p_rvw'")
        conn.execute("DELETE FROM \"references\" WHERE paper_id='p_rvw'")


# ---------- 1. diagram id 清洗 ----------

_INJECT_A = 'a"x"; __import__("os").system'   # `"` 越出 DOT 字符串 / 恶意调用
_INJECT_B = "b) {bad}"                        # `)`/`{` 破坏 TikZ 节点名与配平


def test_diagram_injected_ids_sanitized_three_formats():
    from app.agents import diagram
    spec = diagram.DiagramSpec.model_validate({
        "nodes": [{"id": _INJECT_A, "label": "Evil"},
                  {"id": _INJECT_B, "label": "B"}, {"id": "n1", "label": "Clean"}],
        "edges": [{"from": _INJECT_A, "to": _INJECT_B},
                  {"from": _INJECT_B, "to": "n1", "label": "ok"}]})
    mermaid = diagram.render_mermaid(spec)
    dot = diagram.render_dot(spec)
    tikz = diagram.render_tikz(spec)
    ids = diagram._safe_ids(spec)
    # 全部清洗 id 只含 [A-Za-z0-9_]
    for v in ids.values():
        assert re.fullmatch(r"[A-Za-z0-9_]+", v), v
    # 原始注入 id 不得出现在任何脚本里
    blob = mermaid + "\n" + dot + "\n" + tikz
    for raw in (_INJECT_A, _INJECT_B):
        assert raw not in blob
    # 边端点在三种格式下引用同一组清洗 id（一致性）
    for e in spec.edges:
        for fmt_src in (mermaid, dot, tikz):
            assert ids[e.from_] in fmt_src and ids[e.to] in fmt_src
    # 语法健全性：注入后的脚本仍配平（引号不越界/括号不破坏）
    assert diagram.validate_syntax("mermaid", mermaid)["ok"]
    assert diagram.validate_syntax("dot", dot)["ok"], dot
    assert diagram.validate_syntax("tikz", tikz)["ok"], tikz
    assert dot.count('"') % 2 == 0
    # 标签照旧走 _safe/esc，不受 id 清洗影响
    assert "Clean" in mermaid and "Clean" in dot and "Clean" in tikz


def test_diagram_clean_ids_render_byte_identical():
    """干净 id 输出必须与旧实现逐字节一致（既有 golden 钉死渲染脚本）。"""
    from app.agents import diagram
    spec = diagram.DiagramSpec.model_validate({
        "nodes": [{"id": "n1", "label": "A"}, {"id": "n2", "label": "B"}],
        "edges": [{"from": "n1", "to": "n2"}]})
    assert diagram.render_mermaid(spec) == (
        'graph TD\n'
        '    n1["A"]\n'
        '    n2["B"]\n'
        '    n1 --> n2')
    assert diagram.render_dot(spec) == (
        'digraph G {\n'
        '  rankdir=TB;\n'
        '  node [shape=box, style=rounded, fontname="Helvetica"];\n'
        '  "n1" [label="A"];\n'
        '  "n2" [label="B"];\n'
        '  "n1" -> "n2";\n'
        '}')
    assert diagram.render_tikz(spec) == (
        '\\documentclass[tikz,border=6pt]{standalone}\n'
        '\\usetikzlibrary{arrows.meta}\n'
        '\\begin{document}\n'
        '\\begin{tikzpicture}[node distance=18mm,\n'
        '  box/.style={draw, rounded corners, align=center, minimum width=22mm, font=\\small}]\n'
        '  \\node[box] (n1) at (0.0,0.0) {A};\n'
        '  \\node[box] (n2) at (2.6,0.0) {B};\n'
        '  \\draw[-{Stealth}] (n1) -- (n2);\n'
        '\\end{tikzpicture}\n'
        '\\end{document}')


def test_diagram_id_collision_dedup_deterministic():
    from app.agents import diagram
    # 不同原始 id 清洗后相撞（"a-b"/"a b" → "a_b"）→ 按节点顺序追加 _2 确定性去重
    spec = diagram.DiagramSpec.model_validate({
        "nodes": [{"id": "a-b", "label": "first"}, {"id": "a b", "label": "second"}],
        "edges": [{"from": "a-b", "to": "a b"}]})
    ids = diagram._safe_ids(spec)
    assert ids == {"a-b": "a_b", "a b": "a_b_2"}, "碰撞确定性去重"
    dot = diagram.render_dot(spec)
    assert '"a_b" -> "a_b_2";' in dot
    # 相同原始 id（重复节点）映射恒等——与旧行为逐字节一致
    spec2 = diagram.DiagramSpec.model_validate({
        "nodes": [{"id": "dup", "label": "first"}, {"id": "dup", "label": "second"}],
        "edges": [{"from": "dup", "to": "dup"}]})
    assert diagram._safe_ids(spec2) == {"dup": "dup"}
    assert diagram.render_dot(spec2).count('"dup"') == 4


# ---------- 2. 流截断如实上报 ----------

class _FakeResp:
    def __init__(self, lines, boom: bool = False):
        self._lines = lines
        self._boom = boom

    def raise_for_status(self):
        pass

    def iter_lines(self):
        if self._boom and self._lines:   # 已吐出部分 delta 后传输中断
            yield self._lines[0]
            raise RuntimeError("connection reset mid-stream")
        yield from self._lines


class _FakeStreamCM:
    def __init__(self, lines, boom: bool = False):
        self._lines, self._boom = lines, boom

    def __enter__(self):
        return _FakeResp(self._lines, self._boom)

    def __exit__(self, *args):
        return False


def test_stream_chat_on_close_reports_completion(monkeypatch):
    """完整流（[DONE]）→ done=True；行耗尽无 [DONE] → done=False/eof；异常 → error。"""
    holder = {"lines": [], "boom": False}

    def fake_stream(method, url, **kw):
        return _FakeStreamCM(holder["lines"], holder["boom"])

    monkeypatch.setattr(llm_client, "_endpoint", lambda: ("stub", "k", "stub"))
    monkeypatch.setattr(llm_client.httpx, "stream", fake_stream)
    closes: list[dict] = []

    holder["lines"] = ['data: {"choices":[{"delta":{"content":"Hel"}}]}',
                       'data: {"choices":[{"delta":{"content":"lo"}}]}',
                       "data: [DONE]"]
    pieces = list(llm_client.stream_chat([{"role": "user", "content": "q"}],
                                         on_close=closes.append))
    assert "".join(pieces) == "Hello", "content 产出契约不变"
    assert closes == [{"done": True, "reason": "done"}]

    closes.clear()
    holder["lines"] = ['data: {"choices":[{"delta":{"content":"par"}}]}']   # 无 [DONE]
    pieces = list(llm_client.stream_chat([{"role": "user", "content": "q"}],
                                         on_close=closes.append))
    assert pieces == ["par"]
    assert closes == [{"done": False, "reason": "eof"}]

    closes.clear()
    holder["boom"] = True   # 已产出 delta 后断流（旧实现静默吞掉）
    holder["lines"] = ['data: {"choices":[{"delta":{"content":"part"}}]}']
    pieces = list(llm_client.stream_chat([{"role": "user", "content": "q"}],
                                         on_close=closes.append))
    assert pieces == ["part"]
    assert closes == [{"done": False, "reason": "error"}]


_CLAIMS_JSON = json.dumps({"claims": [{"text": "8 GPUs on one machine", "evidence_ids": [1],
                                       "quote": "trained on 8 NVIDIA P100 GPUs"}]})


def _stub_llm_env(monkeypatch):
    monkeypatch.setattr(llm_client, "available", lambda force=False: True)
    monkeypatch.setattr(llm_client, "_endpoint", lambda: ("stub", "k", "stub"))
    monkeypatch.setattr(llm_client, "chat",
                        lambda msgs, **kw: {"text": _CLAIMS_JSON, "model": "stub"})


def test_responder_flags_stream_interrupted(indexed_paper, monkeypatch):
    """已出部分 delta 后断流（无 [DONE]、非用户停止）→ final 带 stream_interrupted 护栏，
    答案按已显示部分收尾（不静默重答、不冒充完整）。"""
    _stub_llm_env(monkeypatch)

    def truncating_stream(msgs, **kw):
        close = kw.get("on_close")

        def gen():
            yield "The model was trained on 8 P100 GPUs [E1]."
            if close is not None:
                close({"done": False, "reason": "eof"})

        return gen()

    monkeypatch.setattr(llm_client, "stream_chat", truncating_stream)
    final = build_graph().invoke(
        {"question": "How many GPUs?", "paper_ids": [indexed_paper], "retries": 0},
        {"recursion_limit": 40})
    assert "stream_interrupted" in final["guardrails"]
    assert final["answer"] == "The model was trained on 8 P100 GPUs [E1].", \
        "截断答案不回退非流式补全（旧实现静默截断）"


def test_responder_complete_stream_no_interrupted_guardrail(indexed_paper, monkeypatch):
    """完整流（done=True 上报）与旧式 fake（无 on_close）都不得误报 stream_interrupted。"""
    _stub_llm_env(monkeypatch)

    def complete_stream(msgs, **kw):
        close = kw.get("on_close")

        def gen():
            yield "The model was trained on 8 P100 GPUs [E1]."
            if close is not None:
                close({"done": True, "reason": "done"})

        return gen()

    monkeypatch.setattr(llm_client, "stream_chat", complete_stream)
    final = build_graph().invoke(
        {"question": "How many GPUs?", "paper_ids": [indexed_paper], "retries": 0},
        {"recursion_limit": 40})
    assert "stream_interrupted" not in final["guardrails"]
    assert final["mode"] == "generative"

    # 旧式 stub（不调 on_close）→ 上报缺省 → 行为与修复前一致
    monkeypatch.setattr(llm_client, "stream_chat",
                        lambda msgs, **kw: iter(["The model was trained on 8 P100 GPUs [E1]."]))
    final2 = build_graph().invoke(
        {"question": "How many GPUs?", "paper_ids": [indexed_paper], "retries": 0},
        {"recursion_limit": 40})
    assert "stream_interrupted" not in final2["guardrails"]


# ---------- 3. chat 重试计数 ----------

class _FakeHttpResp:
    def __init__(self, status: int):
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise llm_client.httpx.HTTPStatusError(
                f"{self.status_code} error", request=None, response=None)

    def json(self):
        return {"choices": [{"message": {"content": "pong"}}], "usage": {}}


def test_chat_retry_counted_once_per_actual_retry(monkeypatch):
    monkeypatch.setattr(llm_client, "_endpoint", lambda: ("stub", "k", "stub"))
    monkeypatch.setattr(llm_client.time, "sleep", lambda s: None)   # 退避不真睡
    audit: list[dict] = []
    monkeypatch.setattr(llm_client.db, "log_qa", lambda **kw: audit.append(kw))

    # 429 → 重试一次 → 成功：llm_retry:1（一次真实重试计一次）
    codes = iter([429, 200])
    monkeypatch.setattr(llm_client.httpx, "post", lambda url, **kw: _FakeHttpResp(next(codes)))
    res = llm_client.chat([{"role": "user", "content": "ping"}], module="t")
    assert res["text"] == "pong"
    assert audit[-1]["guardrail"] == "llm_retry:1"

    # 429→500→500（末次仍失败）：恰好两次真实重试 → retried2（旧实现重复计数到 4）
    codes = iter([429, 500, 500])
    monkeypatch.setattr(llm_client.httpx, "post", lambda url, **kw: _FakeHttpResp(next(codes)))
    res2 = llm_client.chat([{"role": "user", "content": "ping"}], module="t")
    assert not res2["text"]
    assert audit[-1]["guardrail"] == "llm_error:HTTPStatusError(retried2)"

    # 4xx 不重试：无 retried 后缀（旧实现误标 retried1）
    codes = iter([404])
    monkeypatch.setattr(llm_client.httpx, "post", lambda url, **kw: _FakeHttpResp(next(codes)))
    res3 = llm_client.chat([{"role": "user", "content": "ping"}], module="t")
    assert not res3["text"]
    assert audit[-1]["guardrail"] == "llm_error:HTTPStatusError"


# ---------- 4. _pdf_parse wait_s 钳制 ----------

def test_pdf_parse_wait_s_clamped(monkeypatch):
    from app.agents.tools import impls
    clock = {"t": 0.0}
    monkeypatch.setattr(impls.time, "time", lambda: clock["t"])
    monkeypatch.setattr(impls.time, "sleep",
                        lambda s: clock.__setitem__("t", clock["t"] + s))
    monkeypatch.setattr(impls.db, "query", lambda *a, **k: [])
    monkeypatch.setattr(impls.jobs, "submit_parse", lambda pid: "job_x")
    monkeypatch.setattr(impls.db, "get_job",
                        lambda jid: {"status": "running", "progress": 1, "message": ""})
    out = impls._pdf_parse("p1", wait_s=10 ** 9)   # 未钳制将死循环（测试超时即红）
    assert out["status"] == "running" and out["job_id"] == "job_x"
    assert clock["t"] <= 301, f"等待 {clock['t']}s 未被钳制到 300s"
    clock["t"] = 0.0
    out2 = impls._pdf_parse("p1", wait_s=-50)
    assert out2["status"] == "running"
    assert clock["t"] == 0.0, "负值钳到 0（不等待）"


# ---------- 5. python_sandbox 加固 ----------

def test_python_sandbox_env_scrubbed_and_socket_blocked(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "sk-secret-review-test")
    monkeypatch.setenv("REVIEW_SECRET_TOKEN", "t0p")
    code = (
        "import os\n"
        "print('LEAK' if os.environ.get('LLM_API_KEY') else 'CLEAN')\n"
        "print('SECRETS', [k for k in os.environ if 'SECRET' in k or 'API' in k])\n"
        "try:\n"
        "    import socket\n"
        "    socket.socket()\n"
        "    print('SOCKET_OK')\n"
        "except Exception as e:\n"
        "    print('SOCKET_BLOCKED', type(e).__name__)\n"
        "try:\n"
        "    import subprocess\n"
        "    subprocess.run(['echo', 'x'])\n"
        "    print('SUBPROC_OK')\n"
        "except Exception as e:\n"
        "    print('SUBPROC_BLOCKED', type(e).__name__)\n"
    )
    from app.agents.tools import impls
    out = impls._python_sandbox(code)
    assert out["ok"], out["stderr"]
    assert "CLEAN" in out["stdout"], f"env 未清洗: {out['stdout']}"
    assert "SECRETS []" in out["stdout"], out["stdout"]
    assert "SOCKET_BLOCKED" in out["stdout"], out["stdout"]
    assert "SUBPROC_BLOCKED" in out["stdout"], out["stdout"]


def test_python_sandbox_not_exposed_to_agents():
    # 不再对 reader/writer 暴露（唯一调用方 diagram 直接导入函数，不经注册表）
    assert "python_sandbox" in tools_registry.TOOLS, "注册表条目保留（14 工具契约）"
    for agent in ("reader", "writer", "compare", "graph", "viz", "explore"):
        with pytest.raises(tools_registry.ToolDenied):
            tools_registry.assert_allowed(agent, "python_sandbox")


# ---------- 6. bilingual 导出只为已翻译页插页 ----------

_BI_PID = "p_rvw_bi"
_W, _H = 612.0, 792.0


@pytest.fixture(scope="module", autouse=True)
def _setup_bilingual_paper():
    """3 页 PDF，只有第 1/3 页有译文（第 2 页未翻译）→ 译文页只应插 2 页。"""
    db.init_db()
    DOCIR_DIR.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    pdf = UPLOAD_DIR / f"{_BI_PID}.pdf"
    doc = fitz.open()
    for i in range(3):
        pg = doc.new_page(width=_W, height=_H)
        pg.insert_text(fitz.Point(72, 88), f"Page {i} body text.", fontsize=11)
    doc.save(str(pdf))
    doc.close()
    blocks = [{"id": f"pb{i}", "type": "paragraph", "text": f"Page {i} body text.",
               "page": i,
               "bbox": [round(70 / _W, 4), round(74 / _H, 4), round(320 / _W, 4), round(96 / _H, 4)],
               "section_path": "1"} for i in range(3)]
    docir = {"meta": {"title": "Bilingual Partial", "arxiv_id": "", "page_count": 3},
             "toc": [], "figures": [], "blocks": blocks, "tables": []}
    (DOCIR_DIR / f"{_BI_PID}.json").write_text(json.dumps(docir), encoding="utf-8")
    with db.tx() as c:
        c.execute("INSERT OR REPLACE INTO papers(id,title,file_path,docir_path,file_hash,"
                  "created_at) VALUES(?,?,?,?,?,?)",
                  (_BI_PID, "Bilingual Partial", str(pdf), str(DOCIR_DIR / f"{_BI_PID}.json"),
                   f"h_{_BI_PID}", 0.0))
        for bid, txt in (("pb0", "第零页译文。"), ("pb2", "第二页译文。")):
            c.execute("INSERT INTO translations(paper_id,block_id,lang,text,src_hash,format_ok,"
                      "created_at) VALUES(?,?,?,?,?,?,?) "
                      "ON CONFLICT(paper_id,block_id,lang) DO UPDATE SET text=excluded.text",
                      (_BI_PID, bid, "zh|academic", txt,
                       translate.src_hash(f"Page {bid[-1]} body text."), 1, 0.0))
    yield
    with db.tx() as c:
        c.execute("DELETE FROM translations WHERE paper_id=?", (_BI_PID,))
        c.execute("DELETE FROM translation_exports WHERE paper_id=?", (_BI_PID,))
        c.execute("DELETE FROM papers WHERE id=?", (_BI_PID,))
    for f in (DATA_DIR / "exports").glob(f"{_BI_PID}.*"):
        f.unlink(missing_ok=True)


def test_bilingual_only_translated_pages_get_inserted():
    out = pdf_export.export_pdf(_BI_PID, target_lang="zh", mode="academic",
                                layout="bilingual")
    doc = fitz.open(out["path"])
    # 3 原页 + 2 译文页 = 5（旧实现为每一页都插 → 6，其中一页近空）
    assert doc.page_count == 5, f"bilingual 页数异常: {doc.page_count}"
    marks = [p for p in range(doc.page_count) if "译文页" in doc[p].get_text()]
    # 倒序插入后的页序：[原0, 译0, 原1, 原2, 译2] → 译文页在索引 1、4
    assert marks == [1, 4], f"译文页只应有两页（译0/译2）: {marks}"
    assert "第零页译文" in doc[1].get_text()
    assert "第二页译文" in doc[4].get_text()
    # 未翻译原页（第 2 页）原样保留，其后不再插近空译文页
    assert "Page 1 body text." in doc[2].get_text()
    assert "Page 2 body text." in doc[3].get_text()
    assert out["translated_pages"] == 2 and out["source_pages"] == 3
    doc.close()


# ---------- 7. runner 收尾记账失败也必须 done ----------

def test_run_stream_done_enqueued_despite_bookkeeping_failure(indexed_paper, monkeypatch):
    """无 LLM（凭据已密闭）→ 抽取式图正常完成；finish_thread 首调抛错（模拟 DB 故障）
    → final（bookkeeping_error 护栏）+ done 仍必须入队，客户端不悬挂到 SSE 超时。"""
    real_finish = runner.threads_store.finish_thread
    calls = {"n": 0}

    def flaky_finish(thread_id, status, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("db down")
        return real_finish(thread_id, status, **kw)

    monkeypatch.setattr(runner.threads_store, "finish_thread", flaky_finish)
    q: queue_mod.Queue = queue_mod.Queue()
    runner.run_stream("How many GPUs was the model trained on?", [indexed_paper], q)
    events = []
    while True:
        kind, data = q.get(timeout=60)
        events.append((kind, data))
        if kind == "done":
            break
    kinds = [k for k, _ in events]
    assert kinds[-1] == "done", "done 必须收尾（旧实现 worker 崩溃 → 客户端悬挂）"
    finals = [d for k, d in events if k == "final"]
    assert len(finals) == 1
    assert any(g.startswith("bookkeeping_error:") for g in finals[0]["guardrails"])
    assert "graph_error" not in "".join(finals[0]["guardrails"]), "图本身是成功的"
    assert finals[0]["answer"], "答案已完整生成，error final 仍应携带回答"
    assert kinds.index("final") == len(kinds) - 2, "final 在 done 之前"
