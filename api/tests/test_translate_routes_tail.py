"""翻译路由收尾补测（A1-b）：translate_routes.py 的拒绝路径 / worker 异常 / 术语导入。

全部经 TestClient（FastAPI 路由真实解析）；worker 打桩为同步执行、不发真实 LLM；
DB 隔离在 tmp_path 并复位线程本地连接与懒初始化标志；数据文件不碰 data/。
"""
from __future__ import annotations

import json
import threading

import pytest
from fastapi.testclient import TestClient

from app import db, threads_store, trace_store, translate
from app.api_routes import translate_routes
from app.rag import version_diff


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    """tmp_path 独立 SQLite：替换 DB_PATH + 线程本地连接 + 懒初始化标志。"""
    import app.db._runtime as _rt

    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "translate_routes.db"))
    monkeypatch.setattr(_rt, "_local", threading.local())
    monkeypatch.setattr(threads_store, "_inited", False)
    monkeypatch.setattr(trace_store, "_inited", False)
    db.init_db()
    yield tmp_path


@pytest.fixture()
def client(fresh_db):
    from app.main import app

    return TestClient(app)


def _docir(text: str = "English source sentence") -> dict:
    return {"meta": {"title": "T"},
            "blocks": [{"id": "b1", "type": "paragraph", "text": text}],
            "tables": [], "figures": []}


def _sse_events(response) -> list[tuple[str, object]]:
    events: list[tuple[str, object]] = []
    event = ""
    for line in response.iter_lines():
        if line.startswith("event:"):
            event = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            raw = line.split(":", 1)[1].strip()
            try:
                payload = json.loads(raw)
            except ValueError:
                payload = raw
            events.append((event, payload))
    return events


# ---------- translate_paper_sse：不存在的论文 / 路径穿越 / 方向校验 ----------

def test_translate_paper_missing_and_traversal_ids_return_404(client):
    """不存在的 paper_id 与路径穿越 id（load_docir 拒绝）都走 404，不读库外文件。"""
    for pid in ("none_xyz", "..%5Csecret", "..%5C..%5Cdata%5Cevil"):
        r = client.post(f"/api/papers/{pid}/translate", json={"lang": "zh"})
        assert r.status_code == 404, pid
        assert "未解析或不存在" in r.json()["detail"]


def test_translate_paper_validated_dir_rejections_via_http(client, monkeypatch):
    """方向校验每条拒绝路径：target/mode/source 非法 + 源与目标同语（含 auto 检测）。"""
    docir = _docir("这是中文段落用于自动检测。")
    monkeypatch.setattr(version_diff, "load_docir_for", lambda pid: docir)
    monkeypatch.setattr(translate, "load_blocks", lambda pid: docir)

    cases = [
        ({"lang": "fr"}, 400, "target_lang 只支持 zh | en"),
        ({"target_lang": "de"}, 400, "target_lang 只支持 zh | en"),
        ({"mode": "weird"}, 400, "mode 只支持 academic | literal"),
        ({"source_lang": "fr"}, 400, "source_lang 只支持 auto | zh | en"),
        ({"target_lang": "zh", "source_lang": "zh"}, 400,
         "检测到源语言(zh)与目标语言(zh)相同"),
        ({"target_lang": "zh", "source_lang": "auto"}, 400,
         "检测到源语言(zh)与目标语言(zh)相同"),   # 中文样本自动检测 → zh
    ]
    for body, status, fragment in cases:
        r = client.post("/api/papers/p_val/translate", json=body)
        assert r.status_code == status, (body, r.text)
        assert fragment in r.json()["detail"], (body, r.json())

    # 英文样本 auto 检测为 en，目标 zh → 通过校验（不因同语拒绝）
    en_docir = _docir("English source paragraph for language detection.")
    monkeypatch.setattr(version_diff, "load_docir_for", lambda pid: en_docir)
    monkeypatch.setattr(translate, "load_blocks", lambda pid: en_docir)
    assert translate_routes._validated_dir(
        "p_val", translate_routes.TranslateBody(target_lang="zh", source_lang="auto")) == "zh"


def test_translate_paper_worker_streams_deltas_with_fidelity_alignment_and_final(client, monkeypatch):
    """worker 正常路径：t_delta 带 fidelity/alignment 附加字段（None 不下发），final/done 收尾。"""
    docir = _docir()
    monkeypatch.setattr(version_diff, "load_docir_for", lambda pid: docir)
    monkeypatch.setattr(translate, "load_blocks", lambda pid: docir)
    monkeypatch.setattr(translate, "select_block_ids", lambda *a, **k: ["b1", "b2"])
    monkeypatch.setattr(
        translate_routes.sse_mod, "spawn",
        lambda target, args=(), kwargs=None: target(*(args or ()), **(kwargs or {})))
    captured: dict = {}
    alignment = {"pairs": [{"src": "a", "dst": "b"}], "n_src": 1, "n_dst": 1}

    def fake_translate_blocks(paper_id, ids, *, lang="zh", mode="academic", progress=None,
                              should_stop=None, on_fidelity=None, on_alignment=None):
        captured.update(paper_id=paper_id, ids=ids, lang=lang, mode=mode,
                        stopped=should_stop())
        on_fidelity("b1", {"fidelity_ok": True, "warnings": ["warn"]})
        on_alignment("b1", alignment)
        progress(1, 2, "b1", "译文一", True)
        on_fidelity("b2", None)
        on_alignment("b2", None)
        progress(2, 2, "b2", "译文二", False)
        return {"done": 2, "cached": 0, "failed": 0, "format_bad": 0}

    monkeypatch.setattr(translate, "translate_blocks", fake_translate_blocks)
    with client.stream("POST", "/api/papers/p_ok/translate",
                       json={"source_lang": "en", "target_lang": "zh",
                             "mode": "literal", "include_extras": True}) as r:
        assert r.status_code == 200
        events = _sse_events(r)
    deltas = [p for e, p in events if e == "t_delta"]
    assert len(deltas) == 2
    assert deltas[0]["block_id"] == "b1" and deltas[0]["text"] == "译文一"
    assert deltas[0]["format_ok"] is True and deltas[0]["done"] == 1 and deltas[0]["total"] == 2
    assert deltas[0]["fidelity_ok"] is True and deltas[0]["fidelity_warnings"] == ["warn"]
    assert deltas[0]["alignment"] == alignment
    assert "fidelity_ok" not in deltas[1] and "alignment" not in deltas[1], "None 不下发字段"
    final = next(p for e, p in events if e == "final")
    assert final == {"done": 2, "total": 2, "cached": 0, "failed": 0, "format_bad": 0,
                     "stopped": False}
    assert events[-1][0] == "done"
    assert captured == {"paper_id": "p_ok", "ids": ["b1", "b2"], "lang": "zh",
                        "mode": "literal", "stopped": False}


def test_get_translation_endpoint_passes_hashes_or_empty_on_missing_docir(client, monkeypatch):
    """GET /translation：有 DocIR 传 current_src_hashes；DocIR 缺失传 {} 不 404。"""
    seen: dict = {}

    def fake_cached(paper_id, lang, mode, current_src_hashes=None):
        seen.update(paper_id=paper_id, lang=lang, mode=mode, hashes=current_src_hashes)
        return {"b1": {"text": "译文", "format_ok": True}}

    monkeypatch.setattr(translate, "cached_translations", fake_cached)

    def raise_missing(_pid):
        raise FileNotFoundError("docir_missing")

    monkeypatch.setattr(translate, "load_blocks", raise_missing)
    r = client.get("/api/papers/p_gone/translation?lang=en&mode=literal")
    assert r.status_code == 200
    assert r.json() == {"lang": "en", "mode": "literal",
                        "blocks": {"b1": {"text": "译文", "format_ok": True}}}
    assert seen["hashes"] == {} and seen["lang"] == "en" and seen["mode"] == "literal"

    docir = _docir("当前源文本")
    monkeypatch.setattr(translate, "load_blocks", lambda pid: docir)
    r2 = client.get("/api/papers/p_ok/translation")
    assert r2.status_code == 200 and seen["lang"] == "zh" and seen["mode"] == "academic"
    assert seen["hashes"] == translate.current_src_hashes(docir)
    assert seen["hashes"]["b1"] == translate.src_hash("当前源文本")


def test_translate_paper_worker_reports_file_not_found_and_generic_errors_sse(client, monkeypatch):
    """worker 的 FileNotFoundError / 其它异常：SSE 下发 error 事件（消息如实）+ done。"""
    docir = _docir()
    monkeypatch.setattr(version_diff, "load_docir_for", lambda pid: docir)
    monkeypatch.setattr(translate, "load_blocks", lambda pid: docir)
    monkeypatch.setattr(translate, "select_block_ids", lambda *a, **k: ["b1"])
    # 同步执行 worker：不新起线程、不留下存活后台线程
    monkeypatch.setattr(
        translate_routes.sse_mod, "spawn",
        lambda target, args=(), kwargs=None: target(*(args or ()), **(kwargs or {})))

    # 1) DocIR 在 worker 期间消失 → FileNotFoundError 分支
    def raise_fnf(*a, **k):
        raise FileNotFoundError("docir_missing:p_err")

    monkeypatch.setattr(translate, "translate_blocks", raise_fnf)
    with client.stream("POST", "/api/papers/p_err/translate",
                       json={"source_lang": "en", "target_lang": "zh"}) as r:
        assert r.status_code == 200
        events = _sse_events(r)
    kinds = [e for e, _ in events]
    assert "error" in kinds and "done" in kinds
    err = next(p for e, p in events if e == "error")
    assert err["message"] == "docir_missing:p_err"

    # 2) 任意异常 → RuntimeError: boom，事件协议仍以 done 收尾
    def raise_boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(translate, "translate_blocks", raise_boom)
    with client.stream("POST", "/api/papers/p_err/translate",
                       json={"source_lang": "en", "target_lang": "zh"}) as r:
        assert r.status_code == 200
        events = _sse_events(r)
    kinds = [e for e, _ in events]
    assert "error" in kinds and "done" in kinds
    err = next(p for e, p in events if e == "error")
    assert err["message"] == "RuntimeError: boom"


# ---------- translate_selection ----------

def test_translate_selection_rejects_empty_invalid_and_oversized(client, monkeypatch):
    """划词翻译：空输入 400、非法 target/mode 400、超长 text/context 413；不调用翻译函数。"""
    called: list = []
    monkeypatch.setattr(translate, "translate_selection",
                        lambda *a, **k: called.append((a, k)) or {"ok": True})

    r = client.post("/api/translate/selection", json={"text": "   \n\t "})
    assert r.status_code == 400 and r.json()["detail"] == "text 为空"
    for body in ({"text": "hi", "target_lang": "fr"}, {"text": "hi", "mode": "bad"}):
        r = client.post("/api/translate/selection", json=body)
        assert r.status_code == 400
        assert r.json()["detail"] == "target_lang/mode 参数不合法"
    r = client.post("/api/translate/selection",
                    json={"text": "x" * (translate_routes._MAX_SELECTION_CHARS + 1)})
    assert r.status_code == 413 and "text/context 过长" in r.json()["detail"]
    r = client.post("/api/translate/selection",
                    json={"text": "hi", "context": "y" * (translate_routes._MAX_SELECTION_CHARS + 1)})
    assert r.status_code == 413
    assert called == [], "非法/超长请求不得进入翻译函数"


def test_translate_selection_success_and_unavailable_fallback(client, monkeypatch):
    """划词翻译：参数 strip 后传给翻译函数并原样返回；失败且空译文 → 友好降级文案。"""
    captured: dict = {}

    def fake_selection(text, context="", *, target_lang="zh", mode="academic"):
        captured.update(text=text, context=context, target_lang=target_lang, mode=mode)
        return {"ok": True, "translation": "译文", "term_hit": None}

    monkeypatch.setattr(translate, "translate_selection", fake_selection)
    r = client.post("/api/translate/selection",
                    json={"text": "  RAG improves grounding.  ", "context": "  ctx  ",
                          "target_lang": "en", "mode": "literal"})
    assert r.status_code == 200 and r.json() == {
        "ok": True, "translation": "译文", "term_hit": None}
    assert captured == {"text": "RAG improves grounding.", "context": "ctx",
                        "target_lang": "en", "mode": "literal"}

    monkeypatch.setattr(translate, "translate_selection",
                        lambda *a, **k: {"ok": False, "translation": "", "term_hit": None})
    r2 = client.post("/api/translate/selection", json={"text": "RAG"})
    assert r2.status_code == 200
    body = r2.json()
    assert body["ok"] is False and "翻译不可用" in body["translation"]
    assert body["term_hit"] is None


# ---------- 术语表：新增校验 / 导入跳过与重复 ----------

def test_add_terminology_rejects_blank_term_or_translation(client):
    """新增术语：term / translation 任一空白 → 400；合法写入返回最新术语表。"""
    for body in ({"term": "  ", "translation": "x"},
                 {"term": "x", "translation": ""},
                 {"term": "\t", "translation": "\n"}):
        r = client.post("/api/terminology", json=body)
        assert r.status_code == 400
        assert r.json()["detail"] == "term/translation 均不能为空"
    r = client.post("/api/terminology", json={"term": "RAG", "translation": "检索增强生成"})
    assert r.status_code == 200 and r.json()["ok"] is True
    terms = {t["term"]: t["translation"] for t in r.json()["terms"]}
    assert terms["RAG"] == "检索增强生成"


def test_import_terminology_empty_csv_and_skipped_rows_and_duplicates(client):
    """术语导入：空 csv 400；空行/空术语/空译文/表头/『术语』行计入 skipped；重复项更新去重。"""
    r = client.post("/api/terminology/import", json={"csv": "   \n"})
    assert r.status_code == 400 and r.json()["detail"] == "csv 为空"
    r_missing = client.post("/api/terminology/import", json={})
    assert r_missing.status_code == 400

    csv_text = (
        "term,translation\n"
        "\n"
        ",orphan\n"
        "emptytrans,\n"
        "术语,翻译\n"
        "BERT,BERT 语言模型\n"
        "Transformer,变换器\n"
        "BERT,BERT 模型 v2\n"
    )
    r2 = client.post("/api/terminology/import", json={"csv": csv_text})
    assert r2.status_code == 200, r2.text
    body = r2.json()
    assert body["imported"] == 3, "有效行 3 条（含重复 BERT 行）"
    assert body["skipped"] == 5, "表头+空行+,orphan+空译文+『术语』行"
    terms = {t["term"]: t["translation"] for t in body["terms"]}
    assert terms["BERT"] == "BERT 模型 v2", "同批重复项按最后一条 upsert"
    assert terms["Transformer"] == "变换器"
    assert "orphan" not in terms and "emptytrans" not in terms and "术语" not in terms

    # 再导入一遍（已有重复项）：不产生重复术语行，仍按最后一条更新
    r3 = client.post("/api/terminology/import",
                     json={"csv": "term,translation\nBERT,BERT 模型 v3\n"})
    assert r3.status_code == 200
    assert r3.json()["imported"] == 1
    bert_rows = [t for t in r3.json()["terms"] if t["term"] == "BERT"]
    assert len(bert_rows) == 1 and bert_rows[0]["translation"] == "BERT 模型 v3"

    # 兼容分号 / 制表符分隔
    r4 = client.post("/api/terminology/import",
                     json={"csv": "term;translation\nSemi;分号\n"})
    assert r4.status_code == 200 and r4.json()["imported"] == 1
    assert any(t["term"] == "Semi" and t["translation"] == "分号" for t in r4.json()["terms"])
    r5 = client.post("/api/terminology/import",
                     json={"csv": "term\ttranslation\nTab\t制表\n"})
    assert r5.status_code == 200 and r5.json()["imported"] == 1
    assert any(t["term"] == "Tab" and t["translation"] == "制表" for t in r5.json()["terms"])


def test_import_terminology_enforces_char_and_row_limits(client, monkeypatch):
    """导入护栏：csv 字符超上限 413；条数超上限 413（阈值用 monkeypatch 调小测边界）。"""
    big = "a" * (translate_routes._MAX_IMPORT_CHARS + 1)
    r = client.post("/api/terminology/import", json={"csv": big})
    assert r.status_code == 413 and "csv 过大" in r.json()["detail"]

    monkeypatch.setattr(translate_routes, "_MAX_IMPORT_ROWS", 2)
    r2 = client.post("/api/terminology/import",
                     json={"csv": "term,translation\nA,甲\nB,乙\nC,丙\n"})
    assert r2.status_code == 413 and "术语条数超过上限" in r2.json()["detail"]


def test_remove_terminology_deletes_and_returns_remaining(client):
    """DELETE /terminology/{term}：删除后返回最新术语表。"""
    client.post("/api/terminology", json={"term": "待删", "translation": "x"})
    client.post("/api/terminology", json={"term": "保留", "translation": "y"})
    r = client.delete("/api/terminology/待删")
    assert r.status_code == 200 and r.json()["ok"] is True
    terms = {t["term"] for t in r.json()["terms"]}
    assert "待删" not in terms and "保留" in terms


def test_get_terminology_and_export_after_seed(client):
    """术语读接口与导出：读回种子数据；导出 CSV 含中和公式（= 开头被转义）。"""
    client.post("/api/terminology", json={"term": "=cmd()", "translation": "危险"})
    r = client.get("/api/terminology")
    assert r.status_code == 200 and any(t["term"] == "=cmd()" for t in r.json()["terms"])
    exp = client.get("/api/terminology/export")
    assert exp.status_code == 200
    assert "'=cmd()" in exp.text, "导出必须中和以 = 开头的公式注入"
    assert "term,translation,source" in exp.text
