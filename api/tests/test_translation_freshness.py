"""译文缓存新鲜度回归（A1）：导出与 Agent 工具读缓存时带 current_src_hashes 过滤。

背景：translations 表按 (paper_id, block_id, lang) 唯一，源文本被重解析 / 回填改过后
旧译文行的 src_hash 与当前 DocIR 不一致。GET /papers/{id}/translation 早已过滤；
本文件钉住 export_pdf / export_doc / _translate_block 三个调用方同样不交付过期译文。
全部离线：DocIR 写进 conftest 隔离的会话数据目录，LLM 打桩失败，不碰真实模型。
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

import fitz
import pytest

from app import db, translate
from app.agents.tools import impls
from app.config import DATA_DIR, DOCIR_DIR, settings
from app.export import pdf_export

W, H = 612.0, 792.0


def _norm(x0: float, y0: float, x1: float, y1: float) -> list[float]:
    return [round(x0 / W, 4), round(y0 / H, 4), round(x1 / W, 4), round(y1 / H, 4)]


def _write_docir(pid: str, docir: dict) -> None:
    DOCIR_DIR.mkdir(parents=True, exist_ok=True)
    (DOCIR_DIR / f"{pid}.json").write_text(json.dumps(docir, ensure_ascii=False),
                                            encoding="utf-8")


def _insert_tr(pid: str, bid: str, tr_text: str, src_hash: str,
               lang: str = "zh|academic") -> None:
    with db.tx() as c:
        c.execute(
            "INSERT INTO translations(paper_id,block_id,lang,text,src_hash,format_ok,"
            "created_at) VALUES(?,?,?,?,?,?,?) "
            "ON CONFLICT(paper_id,block_id,lang) DO UPDATE SET text=excluded.text, "
            "src_hash=excluded.src_hash, format_ok=excluded.format_ok",
            (pid, bid, lang, tr_text, src_hash, 1, time.time()))


@pytest.fixture()
def paper_id():
    """唯一论文 id；结束后清掉译文 / 论文行 / DocIR 与导出产物。"""
    pid = f"p_fresh_{uuid.uuid4().hex[:8]}"
    yield pid
    docir_file = DOCIR_DIR / f"{pid}.json"
    docir_file.unlink(missing_ok=True)
    for f in (DATA_DIR / "exports").glob(f"{pid}.*"):
        f.unlink(missing_ok=True)
    with db.tx() as c:
        c.execute("DELETE FROM translations WHERE paper_id=?", (pid,))
        c.execute("DELETE FROM translation_exports WHERE paper_id=?", (pid,))
        c.execute("DELETE FROM papers WHERE id=?", (pid,))


# ---------- export_doc（MD / HTML 服务端导出） ----------

def test_export_doc_fresh_used_stale_falls_back_to_source(paper_id):
    """混合场景：新鲜行用译文、过期行回落原文，两者并存。"""
    fresh_text = "Fresh source sentence."
    stale_text = "Stale source sentence."
    docir = {"meta": {"title": "Freshness Doc"},
             "blocks": [{"id": "b_fresh", "type": "paragraph", "text": fresh_text},
                        {"id": "b_stale", "type": "paragraph", "text": stale_text}],
             "tables": [], "figures": []}
    _write_docir(paper_id, docir)
    _insert_tr(paper_id, "b_fresh", "新鲜译文。", translate.src_hash(fresh_text))
    _insert_tr(paper_id, "b_stale", "过期译文。", translate.src_hash("Old stale source."))

    out = pdf_export.export_doc(paper_id, fmt="md", target_lang="zh", mode="academic")
    md = Path(out["path"]).read_text(encoding="utf-8")
    assert "新鲜译文。" in md, "src_hash 一致的行必须使用译文"
    assert stale_text in md, "过期行必须回落当前原文"
    assert "过期译文。" not in md, "过期译文不得配到新原文上"
    assert out["translated"] == 1, "translated 计数只算新鲜行"


def test_export_doc_bilingual_view_marks_stale_as_untranslated(paper_id):
    """双语视图：过期行按未翻译渲染（以原文配对），不混入旧译文。"""
    stale_text = "Current source after reparse."
    docir = {"meta": {"title": "Freshness Bi"},
             "blocks": [{"id": "b1", "type": "paragraph", "text": stale_text}],
             "tables": [], "figures": []}
    _write_docir(paper_id, docir)
    _insert_tr(paper_id, "b1", "旧译文。", translate.src_hash("Old source before reparse."))

    out = pdf_export.export_doc(paper_id, fmt="md", target_lang="zh", mode="academic",
                                bilingual_view=True)
    md = Path(out["path"]).read_text(encoding="utf-8")
    assert stale_text in md
    assert "（未翻译）" in md and "旧译文。" not in md


# ---------- export_pdf ----------

def test_export_pdf_fresh_translations_produce_pdf(paper_id, tmp_path):
    """全新鲜：正常产出 PDF，替换块数 > 0 且译文可检索。"""
    src_text = "The encoder uses attention."
    pdf_path = tmp_path / f"{paper_id}.pdf"
    doc = fitz.open()
    page = doc.new_page(width=W, height=H)
    page.insert_text(fitz.Point(72, 88), src_text, fontsize=11)
    doc.save(str(pdf_path))
    doc.close()

    docir = {"meta": {"title": "PDF Fresh", "page_count": 1},
             "blocks": [{"id": "b1", "type": "paragraph", "text": src_text, "page": 0,
                         "bbox": _norm(70, 74, 320, 96), "section_path": "1"}],
             "tables": [], "figures": []}
    _write_docir(paper_id, docir)
    with db.tx() as c:
        c.execute("INSERT INTO papers(id,title,file_path,docir_path,file_hash,created_at) "
                  "VALUES(?,?,?,?,?,?)",
                  (paper_id, "PDF Fresh", str(pdf_path), str(DOCIR_DIR / f"{paper_id}.json"),
                   f"hash_{paper_id}", 0.0))
    _insert_tr(paper_id, "b1", "编码器使用注意力机制。", translate.src_hash(src_text))

    out = pdf_export.export_pdf(paper_id, target_lang="zh", mode="academic", layout="overlay")
    out_doc = fitz.open(out["path"])
    try:
        assert out["replaced"] == 1
        assert "编码器使用注意力机制" in out_doc[0].get_text()
    finally:
        out_doc.close()


def test_export_pdf_all_stale_raises_lookup_error(paper_id, tmp_path):
    """全过期：过滤后无可用译文 → 走既有 LookupError("no_translations…")。"""
    src_text = "The decoder uses attention."
    pdf_path = tmp_path / f"{paper_id}.pdf"
    doc = fitz.open()
    page = doc.new_page(width=W, height=H)
    page.insert_text(fitz.Point(72, 88), src_text, fontsize=11)
    doc.save(str(pdf_path))
    doc.close()

    docir = {"meta": {"title": "PDF Stale", "page_count": 1},
             "blocks": [{"id": "b1", "type": "paragraph", "text": src_text, "page": 0,
                         "bbox": _norm(70, 74, 320, 96), "section_path": "1"}],
             "tables": [], "figures": []}
    _write_docir(paper_id, docir)
    with db.tx() as c:
        c.execute("INSERT INTO papers(id,title,file_path,docir_path,file_hash,created_at) "
                  "VALUES(?,?,?,?,?,?)",
                  (paper_id, "PDF Stale", str(pdf_path), str(DOCIR_DIR / f"{paper_id}.json"),
                   f"hash_{paper_id}", 0.0))
    _insert_tr(paper_id, "b1", "过期译文。", translate.src_hash("Old source text."))

    with pytest.raises(LookupError, match="no_translations"):
        pdf_export.export_pdf(paper_id, target_lang="zh", mode="academic", layout="overlay")


# ---------- Agent 工具 _translate_block ----------

def test_translate_block_returns_fresh_cached_translation(paper_id, monkeypatch):
    """新鲜行：直接回放缓存，不调 LLM；ok=True 且 translation 为缓存视图。"""
    src_text = "Fresh block source."
    docir = {"meta": {"title": "TB Fresh"},
             "blocks": [{"id": "b1", "type": "paragraph", "text": src_text}],
             "tables": [], "figures": []}
    _write_docir(paper_id, docir)
    _insert_tr(paper_id, "b1", "新鲜缓存译文。", translate.src_hash(src_text))

    def no_llm(*a, **k):
        raise AssertionError("新鲜缓存命中不应调用 LLM")

    monkeypatch.setattr(settings, "translation_fidelity_check", True)
    monkeypatch.setattr(translate.llm, "chat", no_llm)
    out = impls._translate_block(paper_id, "b1")
    assert out["ok"] is True
    assert out["translation"]["text"] == "新鲜缓存译文。"
    assert out["stats"]["cached"] == 1 and out["stats"]["failed"] == 0


def test_translate_block_stale_row_with_llm_failure_returns_none(paper_id, monkeypatch):
    """只有过期行且 LLM 失败：translation 为 None、ok=False（不得回放旧译文）。"""
    src_text = "Current block source after parse fix."
    docir = {"meta": {"title": "TB Stale"},
             "blocks": [{"id": "b1", "type": "paragraph", "text": src_text}],
             "tables": [], "figures": []}
    _write_docir(paper_id, docir)
    _insert_tr(paper_id, "b1", "过期译文。", translate.src_hash("Old block source."))

    monkeypatch.setattr(settings, "translation_fidelity_check", False)
    monkeypatch.setattr(translate.llm, "chat",
                        lambda *a, **k: {"text": "", "error": "stub_down"})
    monkeypatch.setattr(translate.time, "sleep", lambda *_: None)
    out = impls._translate_block(paper_id, "b1")
    assert out["translation"] is None
    assert out["ok"] is False
    assert out["stats"]["failed"] == 1


def test_translate_block_missing_docir_returns_none_not_raises(monkeypatch):
    """DocIR 不存在（load_blocks 抛 FileNotFoundError）：translation=None，不抛给调用方。"""
    monkeypatch.setattr(settings, "translation_fidelity_check", True)
    pid = f"p_fresh_missing_{uuid.uuid4().hex[:8]}"
    out = impls._translate_block(pid, "b1")
    assert out["translation"] is None
    assert out["ok"] is False
    assert out["paper_id"] == pid and out["block_id"] == "b1"


def test_translate_block_success_with_fidelity_check_false(paper_id, monkeypatch):
    """新译成功且关闭保真检查：正常落缓存并返回译文（钉死 fidelity_check=False 分支）。"""
    src_text = "Fresh untranslated block."
    docir = {"meta": {"title": "TB New"},
             "blocks": [{"id": "b1", "type": "paragraph", "text": src_text}],
             "tables": [], "figures": []}
    _write_docir(paper_id, docir)
    monkeypatch.setattr(settings, "translation_fidelity_check", False)
    monkeypatch.setattr(settings, "verification_manifest", False)
    monkeypatch.setattr(translate.llm, "chat",
                        lambda *a, **k: {"text": "新译文。", "model": "stub"})
    out = impls._translate_block(paper_id, "b1")
    assert out["ok"] is True
    assert out["translation"]["text"] == "新译文。"
    assert out["stats"]["done"] == 1 and out["stats"]["failed"] == 0
