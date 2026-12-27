"""检索索引收尾补测（A1-b · 任务 5）：hybrid.py / visual.py / media_desc.py。

全部离线：嵌入/LLM/网络边界打桩，文件放 tmp_path，DB 用 tmp_path 独立 SQLite
（替换 DB_PATH + 线程本地连接 + 复位懒初始化标志）；后台回填线程用假 Thread 记录器。
"""
from __future__ import annotations

import io
import threading
import types
from collections import OrderedDict
from pathlib import Path

import fitz
import numpy as np
import pytest

from app import cache, db, threads_store, trace_store
from app.config import settings
from app.rag import indexing, media_desc
from app.rag.indexing import hybrid, visual
from app.rag.indexing.embeddings import _pack

# 模块导入期捕获原函数（conftest 的 autouse 夹具会把 visual.schedule_backfill 打成 no-op）
_ORIG_SCHEDULE_BACKFILL = visual.schedule_backfill


@pytest.fixture(autouse=True)
def _tasks_env(monkeypatch, tmp_path):
    """钉住本文件用到的 settings 字段 + 复位模块级可变状态。"""
    monkeypatch.setattr(settings, "embedding_backend", "off")
    monkeypatch.setattr(settings, "embedding_api_key", "")
    monkeypatch.setattr(settings, "embedding_base_url", "https://emb.example/v1")
    monkeypatch.setattr(settings, "embedding_model", "text-m")
    monkeypatch.setattr(settings, "vision_embedding_base_url", "")
    monkeypatch.setattr(settings, "vision_embedding_api_key", "")
    monkeypatch.setattr(settings, "vision_embedding_model", "")
    monkeypatch.setattr(settings, "visual_scope", "figure,table,formula")
    monkeypatch.setattr(settings, "summary_rrf_weight", 1.0)
    monkeypatch.setattr(settings, "kg_search_enabled", False)
    monkeypatch.setattr(settings, "kg_channel_weight", 1.0)
    monkeypatch.setattr(settings, "visual_channel_enabled", False)
    monkeypatch.setattr(settings, "visual_channel_weight", 1.0)
    monkeypatch.setattr(settings, "figure_index_enabled", False)
    monkeypatch.setattr(settings, "formula_read_enabled", False)
    monkeypatch.setattr(visual, "DATA_DIR", tmp_path)
    monkeypatch.setattr(visual, "_query_vec_cache", OrderedDict())
    monkeypatch.setattr(visual, "_dim_warned", set())
    monkeypatch.setattr(visual, "_backfill_running", {"flag": False})
    yield tmp_path


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    """tmp_path 独立 SQLite（复位线程本地连接与懒初始化标志）。"""
    import app.db._runtime as _rt

    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "indexing_tail.db"))
    monkeypatch.setattr(_rt, "_local", threading.local())
    monkeypatch.setattr(threads_store, "_inited", False)
    monkeypatch.setattr(trace_store, "_inited", False)
    db.init_db()
    return tmp_path


def _insert_chunk(pid: str, cid: str, *, kind: str = "detail", text: str = "", page: int = 0,
                  bbox_json: str = "[]", has_formula: int = 0, figure_id: str = "",
                  seq: int = 0, block_ids: str = "[]") -> None:
    with db.tx() as c:
        c.execute(
            "INSERT OR REPLACE INTO chunks(id,paper_id,seq,text,text_cjk,page,bbox_json,"
            "section_path,block_ids,kind,has_formula,figure_id) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (cid, pid, seq, text, text, page, bbox_json, "", block_ids, kind, has_formula,
             figure_id))


def _insert_vec(cid: str, pid: str, modality: str, model: str, vec: list[float],
                sig: str = "sig") -> None:
    with db.tx() as c:
        c.execute(
            "INSERT OR REPLACE INTO media_vecs(chunk_id,paper_id,modality,model,vec,img_sig,"
            "created_at) VALUES(?,?,?,?,?,?,?)",
            (cid, pid, modality, model, _pack(vec), sig, 0.0))


def _make_pdf(path: Path, size: int = 300) -> Path:
    doc = fitz.open()
    page = doc.new_page(width=size, height=size)
    page.insert_text(fitz.Point(20, 30), "visual test", fontsize=12)
    page.draw_rect(fitz.Rect(30, 30, 250, 250), color=(0, 0, 0), fill=(0.8, 0.8, 0.8))
    doc.save(str(path))
    doc.close()
    return path


# =====================================================================
# hybrid.py
# =====================================================================

def test_rrf_fuse_merges_aspects_sources_and_channel_weights():
    """RRF 多通道融合：同块聚合 aspects/sources、加权分数、单通道块补 aspects。"""
    bm25 = [{"chunk_id": "c1", "score": 2.0, "aspect": "A", "text": "一"},
            {"chunk_id": "c2", "score": 1.0, "aspect": "B", "text": "二"}]
    dense = [{"chunk_id": "c1", "score": 0.8, "aspect": "B", "text": "一"},
             {"chunk_id": "c3", "score": 0.5, "text": "三"}]
    ranks = hybrid.rrf_fuse(("bm25", bm25), ("dense", dense), k=60, top_k=10,
                            channel_weights={"dense": 2.0})
    by_id = {h["chunk_id"]: h for h in ranks}
    assert [h["chunk_id"] for h in ranks] == ["c1", "c3", "c2"]
    assert by_id["c1"]["aspects"] == ["A", "B"], "多面归并去重排序"
    assert by_id["c1"]["aspect"] == "A", "首分支 aspect 向后兼容保留"
    assert [s["channel"] for s in by_id["c1"]["sources"]] == ["bm25", "dense"]
    assert by_id["c2"]["aspects"] == ["B"], "仅出现一次的块也补 aspects"
    assert "aspects" not in by_id["c3"], "无 aspect 的块不凭空造 aspects"
    expected_c1 = round(1.0 / 61 + 2.0 / 61, 6)
    assert by_id["c1"]["rrf"] == expected_c1
    # top_k 截断 + 无 channel_weights 缺省权重
    assert len(hybrid.rrf_fuse(("bm25", bm25), top_k=1)) == 1


def test_table_and_kind_boost_rewrites_score_and_sorts():
    """_boost_table_hits / _boost_kind_hits：已命中块 ×factor 重排（支持 rrf 与 score 两键）。"""
    table_hits = [
        {"chunk_id": "t_score", "kind": "table", "score": 1.0},
        {"chunk_id": "t_rrf", "kind": "table", "rrf": 0.2},
        {"chunk_id": "text", "kind": "detail", "score": 9.9},
    ]
    out = hybrid._boost_table_hits(table_hits)
    by_id = {h["chunk_id"]: h for h in out}
    assert by_id["t_score"]["score"] == 2.5 and by_id["t_score"]["table_boosted"] is True
    assert by_id["t_rrf"]["rrf"] == 0.5 and by_id["t_rrf"]["table_boosted"] is True
    assert "table_boosted" not in by_id["text"] and by_id["text"]["score"] == 9.9
    assert [h["chunk_id"] for h in out] == ["text", "t_score", "t_rrf"]

    kind_hits = [
        {"chunk_id": "fig", "kind": "figure", "score": 1.0},
        {"chunk_id": "formula", "kind": "detail", "has_formula": True, "rrf": 0.3},
        {"chunk_id": "plain", "kind": "detail", "score": 0.2},
    ]
    out2 = hybrid._boost_kind_hits(kind_hits, kind="figure", factor=2.0)
    by2 = {h["chunk_id"]: h for h in out2}
    assert by2["fig"]["score"] == 2.0 and by2["fig"]["figure_boosted"] is True
    assert "formula_boosted" not in by2["formula"]
    out3 = hybrid._boost_kind_hits(kind_hits, has_formula=True, factor=2.0)
    by3 = {h["chunk_id"]: h for h in out3}
    assert by3["formula"]["rrf"] == 0.6 and by3["formula"]["formula_boosted"] is True


def test_apply_summary_weight_noop_and_downweights_summary_and_toc():
    """_apply_summary_weight：weight=1/空列表直通；summary/toc 按 weight 缩放并重排。"""
    hits = [{"chunk_id": "s", "kind": "summary", "score": 2.0},
            {"chunk_id": "t", "kind": "toc", "rrf": 0.8},
            {"chunk_id": "b", "kind": "detail", "score": 1.5}]
    assert hybrid._apply_summary_weight(hits, 1.0) is hits
    assert hybrid._apply_summary_weight([], 0.5) == []
    out = hybrid._apply_summary_weight(hits, 0.5)
    by = {h["chunk_id"]: h for h in out}
    assert by["s"]["score"] == 1.0 and by["t"]["rrf"] == 0.4
    assert by["b"]["score"] == 1.5
    assert [h["chunk_id"] for h in out] == ["b", "s", "t"]
    assert hits[0]["score"] == 2.0, "不修改输入列表元素"


def test_rescue_into_top5_inserts_new_tags_and_skips_existing():
    """_rescue_into_top5：补入块带 tag 与略高于第 5 名的 rrf；已存在 chunk 不重复插。"""
    hits = [{"chunk_id": f"h{i}", "rrf": 1.0 - i * 0.1} for i in range(6)]
    rescued = [{"chunk_id": "h2", "rrf": 0.0}, {"chunk_id": "new1", "rrf": 0.0, "score": 3},
               {"chunk_id": "new2", "rrf": 0.0}]
    out = hybrid._rescue_into_top5(list(hits), rescued, "figure_rescued", top_k=10)
    ids = [h["chunk_id"] for h in out]
    assert ids.count("h2") == 1 and "new1" in ids and "new2" in ids
    new1 = next(h for h in out if h["chunk_id"] == "new1")
    new2 = next(h for h in out if h["chunk_id"] == "new2")
    assert new1["figure_rescued"] is True and new2["figure_rescued"] is True
    assert new1["rrf"] == round(0.6 + 0.002, 6) and new2["rrf"] == round(0.6 + 0.001, 6)
    assert len(out) <= 10
    # 少于 5 条时第五名基准为 0.0
    short = hybrid._rescue_into_top5([{"chunk_id": "a", "rrf": 0.1}],
                                     [{"chunk_id": "b", "rrf": 0.0}], "tag", top_k=5)
    assert next(h for h in short if h["chunk_id"] == "b")["rrf"] == 0.001


def test_kind_only_search_figure_number_bonus_formula_readings_and_page_fallback(fresh_db):
    """_kind_only_search：图号命中加分、公式读法并入 hay、零词面回退页序。"""
    pid = "p_kind"
    with db.tx() as c:
        c.execute("INSERT INTO papers(id,title,file_path,file_hash,created_at) "
                  "VALUES(?,?,?,?,?)", (pid, "kind", "x.pdf", "h_kind", 0.0))
        c.execute("INSERT INTO formula_reads(block_key,paper_id,block_id,model,prompt_version,"
                  "reading,created_at) VALUES(?,?,?,?,?,?,?)",
                  ("bk1", pid, "b1", "", "v1", "式 (1) 给出概率公式", 0.0))
    _insert_chunk(pid, "c_fig1", kind="figure", text="Figure 1: architecture overview", page=0)
    _insert_chunk(pid, "c_fig2", kind="figure", text="Figure 2: training curve", page=1)
    _insert_chunk(pid, "c_fignum", kind="figure", text="[图 1 架构] overview", page=2)
    _insert_chunk(pid, "c_formula", kind="detail", text="energy equation E=mc^2", page=3,
                  has_formula=1, block_ids='["b1"]')

    # 图号 "[图 1 " 结构化命中 +5，排到最前
    hits = hybrid._kind_only_search([pid], q="图 1", kind="figure", top_k=2)
    assert [h["chunk_id"] for h in hits] == ["c_fignum", "c_fig1"]
    assert hits[0]["score"] > hits[1]["score"] >= 0.5

    # 公式路径：formula_reads 的 reading 并入 hay → 读法词面命中
    f_hits = hybrid._kind_only_search([pid], q="概率公式", has_formula=True, top_k=2)
    assert [h["chunk_id"] for h in f_hits] == ["c_formula"]
    assert f_hits[0]["score"] > 0.5

    # 无查询词 → 零分回退页序（score=0.5）
    page_hits = hybrid._kind_only_search([pid], q="", kind="figure", top_k=2)
    assert [h["chunk_id"] for h in page_hits] == ["c_fig1", "c_fig2"]
    assert all(h["score"] == 0.5 for h in page_hits)


def _stub_search(monkeypatch, hits: list[dict]):
    """把 indexing.fts_search/dense_search 打成固定返回。"""
    monkeypatch.setattr(indexing, "fts_search", lambda pids, q, top_k: [dict(h) for h in hits])
    monkeypatch.setattr(indexing, "dense_search", lambda pids, q, top_k: [])


def test_hybrid_search_extra_channels_dense_weight_and_table_rescue(fresh_db, monkeypatch):
    """hybrid_search：多通道+权重、表提示词触发保位注入（空/满 top_k 两种替换）。"""
    pid = "p_hyb"
    with db.tx() as c:
        c.execute("INSERT INTO papers(id,title,file_path,file_hash,created_at) "
                  "VALUES(?,?,?,?,?)", (pid, "hyb", "x.pdf", "h_hyb", 0.0))
    _insert_chunk(pid, "c_table", kind="table", text="d_model 层数 512 参数量", page=0)
    _insert_chunk(pid, "c_table2", kind="table", text="d_model 层数 1024", page=1)
    monkeypatch.setattr(settings, "embedding_backend", "api")
    monkeypatch.setattr(settings, "embedding_api_key", "k")
    monkeypatch.setattr(settings, "kg_search_enabled", True)
    monkeypatch.setattr(settings, "kg_channel_weight", 0.5)
    monkeypatch.setattr(settings, "visual_channel_enabled", True)
    monkeypatch.setattr(settings, "visual_channel_weight", 0.7)
    monkeypatch.setattr(indexing, "fts_search", lambda pids, q, top_k: [
        {"chunk_id": "c_text", "paper_id": pid, "score": 2.0, "kind": "detail", "text": "s"}])
    monkeypatch.setattr(indexing, "dense_search", lambda pids, q, top_k: [
        {"chunk_id": "c_dense", "paper_id": pid, "score": 1.0, "kind": "detail", "text": "d"}])
    kg_calls: list = []
    vis_calls: list = []
    monkeypatch.setattr(indexing, "kg_search", lambda pids, q, k: (
        kg_calls.append((pids, q, k)) or
        [{"chunk_id": "c_kg", "paper_id": pid, "score": 0.9, "kind": "detail", "text": "k"}]))
    monkeypatch.setattr(indexing, "visual_search", lambda pids, q, k: (
        vis_calls.append((pids, q, k)) or
        [{"chunk_id": "c_vis", "paper_id": pid, "score": 0.8, "kind": "detail", "text": "v"}]))

    out = hybrid.hybrid_search([pid], "层数 d_model", top_k=5, dense_weight=2.5)
    assert kg_calls and vis_calls
    assert {"bm25", "dense", "kg", "visual", "table_rescue"} <= set(out["channels"])
    assert out["kg_count"] == 1 and out["visual_count"] == 1
    table_hits = [h for h in out["hits"] if h.get("table_rescued")]
    assert table_hits and table_hits[0]["chunk_id"] in {"c_table", "c_table2"}
    assert len(out["hits"]) == 5, "hits 不足 top_k 时追加表块"

    # hits 达到 top_k：保位注入替换最低分位，长度不变
    out2 = hybrid.hybrid_search([pid], "层数 d_model", top_k=4, dense_weight=1.0)
    assert len(out2["hits"]) == 4
    assert any(h.get("table_rescued") for h in out2["hits"])


def test_hybrid_search_figure_and_formula_hint_rescue_paths(fresh_db, monkeypatch):
    """图/公式提示词分支：已命中块加权 + 从库里保位注入图块/含公式块并记通道。"""
    pid = "p_hint"
    with db.tx() as c:
        c.execute("INSERT INTO papers(id,title,file_path,file_hash,created_at) "
                  "VALUES(?,?,?,?,?)", (pid, "hint", "x.pdf", "h_hint", 0.0))
    _insert_chunk(pid, "c_fig", kind="figure", text="[图 1 架构] model overview", page=0)
    _insert_chunk(pid, "c_formula", kind="detail", text="energy formula definition",
                  page=1, has_formula=1, block_ids='["b1"]')
    monkeypatch.setattr(settings, "figure_index_enabled", True)
    _stub_search(monkeypatch, [{"chunk_id": "c_other", "paper_id": pid, "score": 1.0,
                                "kind": "detail", "text": "x"}])
    out = hybrid.hybrid_search([pid], "图 1 架构", top_k=5)
    assert "figure_rescue" in out["channels"]
    assert any(h.get("figure_rescued") for h in out["hits"])
    assert any(h["chunk_id"] == "c_fig" for h in out["hits"])

    monkeypatch.setattr(settings, "figure_index_enabled", False)
    monkeypatch.setattr(settings, "formula_read_enabled", True)
    out2 = hybrid.hybrid_search([pid], "公式 表达式", top_k=5)
    assert "formula_rescue" in out2["channels"]
    assert any(h.get("formula_rescued") for h in out2["hits"])
    assert any(h["chunk_id"] == "c_formula" for h in out2["hits"])

    # 无提示词时两个分支都不进（开关开但查询无 hint）
    monkeypatch.setattr(settings, "figure_index_enabled", True)
    out3 = hybrid.hybrid_search([pid], "ordinary query", top_k=5)
    assert "figure_rescue" not in out3["channels"] and "formula_rescue" not in out3["channels"]


# =====================================================================
# visual.py
# =====================================================================

def test_inside_data_and_relocate_image_paths(tmp_path):
    """_inside_data：数据目录内 True / 外 False；_relocate_image 按 figures/parsing 重定位。"""
    inside = tmp_path / "figures" / "a.png"
    inside.parent.mkdir(parents=True, exist_ok=True)
    inside.write_bytes(b"PNG-A")
    assert visual._inside_data(inside) is True
    assert visual._inside_data(tmp_path.parent / "outside.png") is False

    assert visual._relocate_image("", "p1") is None
    assert visual._relocate_image(str(inside), "p1") == inside
    # 库外绝对路径（搬到别处）→ 按文件名在 DATA_DIR/figures 下找
    relocated = visual._relocate_image("/old/absolute/dir/a.png", "p1")
    assert relocated == inside
    # figures 里没有 → 去 parsing/{paper_id}_* 找
    parse_img = tmp_path / "parsing" / "p1_123" / "nested" / "b.png"
    parse_img.parent.mkdir(parents=True, exist_ok=True)
    parse_img.write_bytes(b"PNG-B")
    assert visual._relocate_image("/old/dir/b.png", "p1") == parse_img
    assert visual._relocate_image("/old/dir/missing.png", "p1") is None


def test_image_for_figure_prefers_docir_crop_and_falls_back_to_pdf(tmp_path, monkeypatch):
    """_image_for：figure 优先解析期裁图；裁图缺失/读失败回落 PDF bbox 裁图；无 bbox/pdf → None。"""
    img = tmp_path / "figures" / "f1.png"
    img.parent.mkdir(parents=True, exist_ok=True)
    img.write_bytes(b"PNG-IMAGE-BYTES")
    pdf = _make_pdf(tmp_path / "doc.pdf")

    row = {"figure_id": "f1", "bbox_json": "[0.1, 0.1, 0.5, 0.5]", "page": 0}
    docir = {"figures": [{"id": "f1", "image_path": str(img)}]}
    assert visual._image_for(row, docir, pdf, "p1", "figure") == b"PNG-IMAGE-BYTES"

    # docir 无该 figure_id → 回落 PDF 裁图
    cropped = visual._image_for(row, {"figures": []}, pdf, "p1", "figure")
    assert cropped is not None and cropped[:8] == b"\x89PNG\r\n\x1a\n"

    # read_bytes 抛 OSError → pass 后回落 PDF 裁图（不抛）
    real_read_bytes = Path.read_bytes

    def flaky_read_bytes(self):
        if self == img:
            raise OSError("disk read failed")
        return real_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", flaky_read_bytes)
    assert visual._image_for(row, docir, pdf, "p1", "figure")[:8] == b"\x89PNG\r\n\x1a\n"

    # 无 pdf / bbox 不足 4 维 / page=None → None
    assert visual._image_for(row, docir, None, "p1", "table") is None
    assert visual._image_for({**row, "bbox_json": "[]"}, docir, pdf, "p1", "table") is None
    assert visual._image_for({**row, "page": None}, docir, pdf, "p1", "table") is None


def test_index_visual_guards_failures_and_success_skip(fresh_db, tmp_path, monkeypatch):
    """index_visual：无范围/无引擎/no_source_files 守卫；图缺失与嵌入失败计 failed；成功落库与签名跳过。"""
    pid = "p_vis"
    monkeypatch.setattr(indexing, "vision_available", lambda: True)
    monkeypatch.setattr(indexing, "embedding_engine",
                        lambda kind="text": ("https://vis.example/v1", "k", "vis-model"))
    monkeypatch.setattr(visual, "time", types.SimpleNamespace(time=lambda: 1000.0,
                                                              sleep=lambda *_: None))
    monkeypatch.setattr(visual, "_vision_model", lambda: "vis-model")

    # 守卫：scope 为空 / 引擎不可用 / 无 source files
    monkeypatch.setattr(settings, "visual_scope", "")
    r0 = visual.index_visual(pid)
    assert r0["reason"] == "visual_scope_empty" and r0["indexed"] == 0
    monkeypatch.setattr(settings, "visual_scope", "figure,table,formula")
    monkeypatch.setattr(indexing, "vision_available", lambda: False)
    r1 = visual.index_visual(pid)
    assert r1["reason"] == "vision_engine_unavailable"
    monkeypatch.setattr(indexing, "vision_available", lambda: True)
    monkeypatch.setattr("app.docir.load_docir", lambda *a, **k: None)
    r2 = visual.index_visual(pid)
    assert r2["reason"] == "no_source_files"

    # 造 docir + 文件：figure 有裁图；table 走 PDF 裁图；formula 无图会失败
    fig = tmp_path / "figures" / "f1.png"
    fig.parent.mkdir(parents=True, exist_ok=True)
    fig.write_bytes(b"PNG-FIG")
    uploads = tmp_path / "uploads"
    uploads.mkdir(parents=True, exist_ok=True)
    _make_pdf(uploads / f"{pid}.pdf")
    docir = {"figures": [{"id": "f1", "image_path": str(fig)}]}
    monkeypatch.setattr("app.docir.load_docir", lambda *a, **k: docir)
    _insert_chunk(pid, "c_fig", kind="figure", figure_id="f1", page=0,
                  bbox_json="[0.1,0.1,0.5,0.5]")
    _insert_chunk(pid, "c_table", kind="table", page=0, bbox_json="[0.1,0.1,0.5,0.5]")
    _insert_chunk(pid, "c_formula", kind="detail", has_formula=1, page=0, bbox_json="[0.1,0.1]")
    _insert_chunk(pid, "c_plain", kind="detail", page=0, bbox_json="[0.1,0.1,0.5,0.5]")
    _insert_chunk(pid, "c_badbbox", kind="table", page=0, bbox_json="[]")

    embed_calls: list[bytes] = []

    def fail_embed(png):
        embed_calls.append(png)
        if png == b"PNG-FIG":
            return None                 # figure 嵌入失败 → failed+1 并告警
        return [0.5, 0.5]               # table 成功

    monkeypatch.setattr(indexing, "embed_image", fail_embed)
    warnings: list[str] = []
    monkeypatch.setattr(visual, "logger",
                        types.SimpleNamespace(warning=lambda msg, **kw: warnings.append(msg)))
    out = visual.index_visual(pid)
    assert out["indexed"] == 1 and out["failed"] >= 2
    assert any("视觉向量失败" in w for w in warnings)
    rows = db.query("SELECT chunk_id, modality, model FROM media_vecs WHERE paper_id=?", (pid,))
    assert [(r["chunk_id"], r["modality"], r["model"]) for r in rows] == [
        ("c_table", "table", "vis-model")]

    # 重跑不 force：图片字节签名未变 → skipped；force=True 重嵌
    monkeypatch.setattr(indexing, "embed_image", lambda png: [0.6, 0.6])
    out2 = visual.index_visual(pid)
    assert out2["indexed"] == 1 and out2["skipped"] == 1
    out3 = visual.index_visual(pid, force=True)
    assert out3["indexed"] == 2 and out3["skipped"] == 0


def test_backfill_visual_default_active_papers_and_progress(fresh_db, monkeypatch):
    """backfill_visual：paper_ids=None 取活跃论文；汇总计数与进度回调。"""
    with db.tx() as c:
        for pid, status in (("p_a", "active"), ("p_b", "active"), ("p_c", "archived")):
            c.execute("INSERT INTO papers(id,title,file_path,file_hash,status,created_at) "
                      "VALUES(?,?,?,?,?,?)", (pid, pid, "x.pdf", f"h_{pid}", status, 0.0))
    calls: list[tuple[str, bool]] = []

    def fake_index(pid, force=False):
        calls.append((pid, force))
        return {"indexed": 1 if pid == "p_a" else 0, "skipped": 0, "failed": 0,
                "stale_removed": 0}

    monkeypatch.setattr(visual, "index_visual", fake_index)
    progress: list[str] = []
    total = visual.backfill_visual(None, force=True, progress=progress.append)
    assert sorted(calls) == [("p_a", True), ("p_b", True)], "只处理 active 论文"
    assert total == {"papers": 2, "indexed": 1, "skipped": 0, "failed": 0,
                     "stale_removed": 0}
    assert progress and "视觉向量 2/2" in progress[-1], "最后一条必出进度"
    # 显式 paper_ids 路径
    calls.clear()
    visual.backfill_visual(["p_c"], progress=None)
    assert calls == [("p_c", False)]


def test_schedule_backfill_single_flight_and_run_failure_resets_flag(monkeypatch):
    """schedule_backfill：单飞（在跑返回 False）；后台 _run 异常被吞且复位运行标志。"""
    created: list = []

    class FakeThread:
        def __init__(self, target=None, daemon=None):
            self.target = target
            self.daemon = daemon
            created.append(self)

        def start(self):
            pass

    monkeypatch.setattr(visual, "threading", types.SimpleNamespace(Thread=FakeThread,
                                                                   Timer=FakeThread))
    monkeypatch.setattr(visual, "backfill_visual",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("bf boom")))
    warnings: list[str] = []
    monkeypatch.setattr(visual, "logger",
                        types.SimpleNamespace(warning=lambda msg, **kw: warnings.append(msg),
                                              info=lambda *a, **k: None))

    assert _ORIG_SCHEDULE_BACKFILL(["p1"], delay=0) is True
    assert len(created) == 1 and created[0].daemon is True
    assert visual._backfill_running["flag"] is True
    assert _ORIG_SCHEDULE_BACKFILL(["p1"], delay=0) is False, "已有回填在跑 → 不再起线程"
    assert len(created) == 1

    created[0].target()          # 执行 _run：异常被吞、finally 复位标志
    assert visual._backfill_running["flag"] is False
    assert any("后台回填失败" in w and "bf boom" in w for w in warnings)

    # 正常路径：backfill_visual 被调用并复位
    seen: list = []
    monkeypatch.setattr(visual, "backfill_visual",
                        lambda ids=None, force=False: seen.append((ids, force)))
    assert _ORIG_SCHEDULE_BACKFILL(["p2"], force=True) is True
    created[-1].target()
    assert seen == [(["p2"], True)] and visual._backfill_running["flag"] is False


def test_query_vector_cache_hit_and_oldest_eviction(monkeypatch):
    """_query_vector：命中缓存 move_to_end；超过上限淘汰最旧；None 不写缓存。"""
    monkeypatch.setattr(visual, "_QUERY_VEC_MAX", 1)
    monkeypatch.setattr(visual, "_vision_model", lambda: "vis-model")
    embeds: list[str] = []

    def fake_embed(texts, kind="text"):
        embeds.append(texts[0])
        return [[float(len(texts[0]))]]

    monkeypatch.setattr(indexing, "_embed_texts", fake_embed)
    v1 = visual._query_vector("q1")
    assert v1 == [2.0] and len(visual._query_vec_cache) == 1
    v2 = visual._query_vector("q2")
    assert v2 == [2.0] and list(visual._query_vec_cache) == ["vis-model::q2"], "淘汰最旧"
    v2_again = visual._query_vector("q2")
    assert v2_again == [2.0] and embeds == ["q1", "q2"], "命中缓存不再调嵌入"

    monkeypatch.setattr(indexing, "_embed_texts", lambda texts, kind="text": [None])
    assert visual._query_vector("q3") is None
    assert "vis-model::q3" not in visual._query_vec_cache


def test_paper_visual_block_skips_dim_mismatch_and_empty_keep(fresh_db, monkeypatch):
    """_paper_visual_block：忽略维度不一致行；全被过滤 → None；结果走缓存。"""
    pid = "p_pvb"
    monkeypatch.setattr(visual, "_vision_model", lambda: "vis-model")
    _insert_chunk(pid, "c1", kind="figure", text="图一")
    _insert_chunk(pid, "c2", kind="table", text="表一")
    _insert_vec("c1", pid, "figure", "vis-model", [1.0, 1.0])
    _insert_vec("c2", pid, "table", "vis-model", [0.5, 0.5, 0.5])
    rows, mat = visual._paper_visual_block(pid)
    assert [r["chunk_id"] for r in rows] == ["c1"]
    assert mat.shape == (1, 2), "3 维行被维度一致性过滤"
    assert "vec" not in rows[0], "返回行去掉 vec 列"
    # 缓存命中
    rows2, mat2 = visual._paper_visual_block(pid)
    assert rows2 == rows and mat2.shape == mat.shape
    # 无行 → None
    assert visual._paper_visual_block("p_none") is None
    # 全部行维度不一致 → None（unpack 对首行反悔式返回不同长度：覆盖 keep 为空的防御分支）
    calls = {"n": 0}

    def flaky_unpack(blob):
        calls["n"] += 1
        return np.zeros(2 if calls["n"] == 1 else 1, dtype="float32")

    monkeypatch.setattr(visual, "_unpack", flaky_unpack)
    cache.clear_all()
    assert visual._paper_visual_block(pid) is None


def test_visual_search_dim_mismatch_warns_once_and_normal_hits(fresh_db, monkeypatch):
    """visual_search：查询向量缺失→[]；维度不符跳过并只告警一次；正常打分带 visual 元数据。"""
    pid = "p_vs"
    monkeypatch.setattr(indexing, "vision_available", lambda: True)
    monkeypatch.setattr(visual, "_vision_model", lambda: "vis-model")
    _insert_chunk(pid, "c1", kind="figure", text="图一")
    _insert_chunk(pid, "c2", kind="table", text="表一")
    _insert_vec("c1", pid, "figure", "vis-model", [1.0, 0.0])
    _insert_vec("c2", pid, "table", "vis-model", [1.0, 1.0])

    # 空查询 / 无向量论文 / 查询向量取不到 → []
    assert visual.visual_search([], "q") == []
    assert visual.visual_search([pid], "  ") == []
    assert visual.visual_search(["p_none"], "q") == []
    monkeypatch.setattr(visual, "_query_vector", lambda q: None)
    assert visual.visual_search([pid], "q") == []

    warnings: list[str] = []
    monkeypatch.setattr(visual, "logger",
                        types.SimpleNamespace(warning=lambda msg, **kw: warnings.append(msg),
                                              info=lambda *a, **k: None))
    monkeypatch.setattr(visual, "_query_vector", lambda q: [0.1, 0.2, 0.3])
    cache.clear_all()
    assert visual.visual_search([pid], "q") == []
    assert len(warnings) == 1 and "维度不符" in warnings[0]
    visual.visual_search([pid], "q")
    assert len(warnings) == 1, "同一 (pid, 维度) 只告警一次"

    # 正常维度：返回按相似度排序的命中，带 visual={modality, sim}
    monkeypatch.setattr(visual, "_query_vector", lambda q: [1.0, 0.0])
    hits = visual.visual_search([pid], "q", top_k=5)
    assert len(hits) == 2
    assert hits[0]["chunk_id"] == "c1", "与 [1,0] 完全同向的 figure 排第一"
    assert hits[0]["visual"]["modality"] == "figure"
    assert hits[1]["visual"]["modality"] == "table"
    assert hits[0]["visual"]["sim"] >= hits[1]["visual"]["sim"] > 0


# =====================================================================
# media_desc.py
# =====================================================================

def test_png_bytes_passthrough_converts_jpeg_and_invalid_bytes():
    """_png_bytes：PNG 原样；JPEG 转 PNG；坏字节返回原输入（不抛）。"""
    from PIL import Image

    png = b"\x89PNG\r\n\x1a\nfake"
    assert media_desc._png_bytes(png, "") is png
    buf = io.BytesIO()
    Image.new("RGB", (2, 2), (255, 0, 0)).save(buf, format="JPEG")
    jpeg = buf.getvalue()
    out = media_desc._png_bytes(jpeg, "")
    assert out != jpeg and out[:8] == b"\x89PNG\r\n\x1a\n"
    assert media_desc._png_bytes(b"not an image", "") == b"not an image"


def test_ensure_figure_descs_no_figures_or_llm_unavailable(fresh_db, monkeypatch):
    """ensure_figure_descs：无图/LLM 不可用 → 0 新增，nocrop 如实计数。"""
    from app.llm import client as llm

    monkeypatch.setattr(llm, "available", lambda: False)
    assert media_desc.ensure_figure_descs("p_fd0", {"figures": [{"id": "f1"}]}) == (0, 0, 1)
    monkeypatch.setattr(llm, "available", lambda: True)
    assert media_desc.ensure_figure_descs("p_fd0", {"figures": []}) == (0, 0, 0)


def test_ensure_figure_descs_handles_vlm_exception_and_converts_non_png(fresh_db, tmp_path,
                                                                         monkeypatch):
    """ensure_figure_descs：VLM 抛异常跳过该图不拖垮；非 PNG 图片转 PNG 后传给 VLM。"""
    from PIL import Image

    from app.llm import client as llm
    from app.llm import vision

    monkeypatch.setattr(llm, "available", lambda: True)
    img_path = tmp_path / "fig.jpg"
    Image.new("RGB", (4, 4), (0, 255, 0)).save(img_path, format="JPEG")
    docir = {"figures": [{"id": "f1", "caption": "图 1 架构", "image_path": str(img_path)}]}
    pid = "p_fd1"

    def boom(*a, **k):
        raise RuntimeError("vlm down")

    monkeypatch.setattr(vision, "vlm_chat", boom)
    assert media_desc.ensure_figure_descs(pid, docir) == (0, 0, 0), "异常图跳过，不新增不崩溃"
    assert db.query("SELECT 1 FROM figure_descs WHERE paper_id=?", (pid,)) == []

    captured: dict = {}

    def fake_vlm(prompt, images, **kw):
        captured.update(prompt=prompt, images=images, kw=kw)
        return '{"desc": "架构示意图", "type": "图"}'

    monkeypatch.setattr(vision, "vlm_chat", fake_vlm)
    added, skipped, nocrop = media_desc.ensure_figure_descs(pid, docir)
    assert (added, skipped, nocrop) == (1, 0, 0)
    assert captured["images"][0][:8] == b"\x89PNG\r\n\x1a\n", "JPEG 已转 PNG 才送 VLM"
    assert "图 1 架构" in captured["prompt"]
    row = db.query("SELECT descr, has_readout FROM figure_descs WHERE paper_id=?", (pid,))[0]
    assert row["descr"] == "[图] 架构示意图" and row["has_readout"] == 0
    # 幂等：同图同键 → skipped
    assert media_desc.ensure_figure_descs(pid, docir) == (0, 1, 0)


def test_ensure_formula_reads_no_blocks_or_llm_unavailable_and_none_result(fresh_db,
                                                                          monkeypatch):
    """ensure_formula_reads：无公式块/LLM 不可用返回计数；校验返回 None 计 dropped。"""
    from app.llm import client as llm

    monkeypatch.setattr(llm, "available", lambda: True)
    assert media_desc.ensure_formula_reads("p_fr0", {"blocks": []}) == (0, 0, 0)
    assert media_desc.ensure_formula_reads(
        "p_fr0", {"blocks": [{"id": "b1", "latex": "none", "text": "x"}]}) == (0, 0, 0)

    docir = {"blocks": [{"id": "b1", "latex": "E = mc^2", "text": "mass energy"}]}
    monkeypatch.setattr(llm, "available", lambda: False)
    assert media_desc.ensure_formula_reads("p_fr1", docir) == (0, 0, 1)

    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "chat_json_validated", lambda *a, **k: None)
    assert media_desc.ensure_formula_reads("p_fr2", docir) == (0, 0, 1)


def test_formula_block_key_and_parse_json_helpers():
    """formula_block_key 随 latex/prompt_version 变化；_parse_json 透传 parse_json。"""
    assert media_desc.formula_block_key("x^2", "v1") != media_desc.formula_block_key("x^3", "v1")
    assert media_desc.formula_block_key("x^2", "v1") != media_desc.formula_block_key("x^2", "v2")
    assert media_desc.formula_block_key("x^2", "v1") == media_desc.formula_block_key("x^2", "v1")
    assert media_desc._parse_json('{"a": 1}') == {"a": 1}
    assert media_desc._parse_json("") is None


def test_paper_pdf_prefers_inside_data_then_uploads_fallback(fresh_db, tmp_path):
    """_paper_pdf：DB file_path 在数据目录且存在则用；否则回退 uploads/<id>.pdf。"""
    inside = tmp_path / "uploads" / "p_pdf.pdf"
    inside.parent.mkdir(parents=True, exist_ok=True)
    _make_pdf(inside)
    assert visual._paper_pdf("p_pdf") == inside, "无 DB 行时回退 uploads/<paper_id>.pdf"
    with db.tx() as c:
        c.execute("INSERT INTO papers(id,title,file_path,file_hash,created_at) "
                  "VALUES(?,?,?,?,?)", ("p_pdf", "pdf", str(inside), "h_pdf", 0.0))
    assert visual._paper_pdf("p_pdf") == inside
    assert visual._paper_pdf("p_missing_pdf") is None


def test_crop_image_guards_degenerate_bbox_and_exception_logs(monkeypatch, tmp_path):
    """crop_image：页码越界 / 退化框 → None；坏 bbox 捕获异常并记 warning。"""
    pdf = _make_pdf(tmp_path / "crop.pdf")
    assert visual.crop_image(pdf, -1, [0.0, 0.0, 1.0, 1.0]) is None
    assert visual.crop_image(pdf, 5, [0.0, 0.0, 1.0, 1.0]) is None
    assert visual.crop_image(pdf, 0, [0.0, 0.0, 0.001, 0.001]) is None, "裁图宽高 <2pt"
    ok = visual.crop_image(pdf, 0, [0.1, 0.1, 0.8, 0.8])
    assert ok and ok[:8] == bytes([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A])

    warnings: list[str] = []
    monkeypatch.setattr(visual, "logger",
                        types.SimpleNamespace(warning=lambda msg, **kw: warnings.append(msg)))
    assert visual.crop_image(pdf, 0, ["x", "y", "z", "w"]) is None
    assert warnings and "视觉通道裁图失败" in warnings[0]


def test_modality_of_and_visual_status_counts(fresh_db, monkeypatch):
    """_modality_of 范围判定；visual_status 汇总按模态/模型计数与当前引擎覆盖。"""
    scope = {"figure", "table", "formula"}
    assert visual._modality_of("figure", False, scope) == "figure"
    assert visual._modality_of("table", False, scope) == "table"
    assert visual._modality_of("detail", True, scope) == "formula"
    assert visual._modality_of("detail", False, scope) is None
    assert visual._modality_of("figure", False, {"table"}) is None

    monkeypatch.setattr(indexing, "vision_available", lambda: True)
    monkeypatch.setattr(visual, "_vision_model", lambda: "vis-model")
    _insert_vec("c1", "p_vst", "figure", "vis-model", [1.0, 0.0])
    _insert_vec("c2", "p_vst", "table", "old-model", [1.0, 0.0])
    st = visual.visual_status()
    assert st["model"] == "vis-model" and st["available"] is True
    assert st["scope"] == ["figure", "formula", "table"]
    assert st["current"] == 1, "只统计当前视觉引擎型号的行"
    assert {(r["modality"], r["model"], r["n"]) for r in st["rows"]} == {
        ("figure", "vis-model", 1), ("table", "old-model", 1)}


def test_ensure_figure_descs_missing_or_empty_path_counts_nocrop(fresh_db, monkeypatch):
    """ensure_figure_descs：图片文件缺失/路径为空 → data 为空计 nocrop（不调 VLM）。"""
    from app.llm import client as llm

    monkeypatch.setattr(llm, "available", lambda: True)
    docir = {"figures": [{"id": "f_missing", "image_path": "/no/such/file.png"},
                         {"id": "f_empty", "image_path": ""}]}
    assert media_desc.ensure_figure_descs("p_fd2", docir) == (0, 0, 2)


def test_ensure_formula_reads_skips_existing_and_persists_valid_reading(fresh_db, monkeypatch):
    """ensure_formula_reads：已有读法 skipped；护栏通过的读法落库 added。"""
    from app.llm import client as llm

    pid = "p_fr3"
    with db.tx() as c:
        c.execute("INSERT INTO formula_reads(block_key,paper_id,block_id,model,prompt_version,"
                  "reading,created_at) VALUES(?,?,?,?,?,?,?)",
                  ("old_key", pid, "b_exist", "", "v1", "已有读法", 0.0))
    monkeypatch.setattr(llm, "available", lambda: True)
    captured: list[dict] = []

    def fake_validated(messages, model_cls, **kw):
        captured.append(kw)
        user = messages[-1]["content"]
        return {"reading": ("保留已有" if "b_exist" in user else "勾股定理的表达式")}

    monkeypatch.setattr(llm, "chat_json_validated", fake_validated)
    docir = {"blocks": [{"id": "b_exist", "latex": "x^2", "text": "square"},
                        {"id": "b_new", "latex": "a^2 + b^2 = c^2", "text": "right triangle"}]}
    added, skipped, dropped = media_desc.ensure_formula_reads(pid, docir)
    assert (added, skipped, dropped) == (1, 1, 0)
    assert captured and captured[0]["module"] == "formula_read"
    row = db.query("SELECT reading FROM formula_reads WHERE paper_id=? AND block_id='b_new'",
                   (pid,))[0]
    assert row["reading"] == "勾股定理的表达式"
    assert db.query("SELECT reading FROM formula_reads WHERE paper_id=? AND block_id='b_exist'",
                    (pid,))[0]["reading"] == "已有读法", "已有读法不重写"
