"""翻译端点（4.7）：block 级 SSE 翻译 + 缓存拉取 + 划词翻译 + 术语表管理。"""
from __future__ import annotations

import queue as queue_mod
import threading

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from .. import db, translate
from .. import sse as sse_mod
from ..http import etag_json as _etag_json

router = APIRouter(prefix="/api")

_MAX_IMPORT_CHARS = 256 * 1024   # 术语表导入上限：文本长度 / 条数（约数千条术语，远超正常用量）
_MAX_IMPORT_ROWS = 5000
_MAX_SELECTION_CHARS = 8000     # 划词翻译上限：前端选区 3–2000 字；不限长则数 MB 文本直拼进 LLM prompt


class TranslateBody(BaseModel):
    lang: str = "zh"               # 兼容旧客户端（等价 target_lang）
    target_lang: str | None = None  # zh | en（zh→en = 中→英学术翻译，模块六同源）
    source_lang: str = "auto"       # auto | zh | en（auto 按 CJK 占比检测）
    mode: str = "academic"          # academic | literal
    page: int | None = None        # DocIR 0 基页码（与 docir 端点一致）
    section: str | None = None     # 章节前缀（section_path startswith）
    block_ids: list[str] | None = None
    include_extras: bool = False   # P1：纳入表格 markdown 与图注（伪块 id t#/f#）


class SelectionBody(BaseModel):
    text: str
    context: str = ""
    target_lang: str = "zh"
    mode: str = "academic"


def _validated_dir(paper_id: str, body: TranslateBody) -> str:
    """方向校验：target ∈ {zh,en}；source 显式或检测后不得与 target 同语。
    auto 检测取选中块的前几块拼样本文本（CJK 占比判 zh/en）。"""
    target = (body.target_lang or body.lang or "zh").lower()
    if target not in ("zh", "en"):
        raise HTTPException(400, "target_lang 只支持 zh | en")
    if body.mode not in ("academic", "literal"):
        raise HTTPException(400, "mode 只支持 academic | literal")
    src = (body.source_lang or "auto").lower()
    if src not in ("auto", "zh", "en"):
        raise HTTPException(400, "source_lang 只支持 auto | zh | en")
    if src == "auto":
        docir = translate.load_blocks(paper_id)
        ids = translate.select_block_ids(docir, page=body.page, section=body.section,
                                         block_ids=body.block_ids)
        by_id = {b["id"]: b.get("text") or "" for b in docir.get("blocks", [])}
        sample = "".join(by_id.get(bid, "") for bid in ids[:3])
        src = translate.detect_lang(sample)
    if src == target:
        raise HTTPException(400, f"检测到源语言({src})与目标语言({target})相同，无需翻译")
    return target


class TermBody(BaseModel):
    term: str
    translation: str


@router.post("/papers/{paper_id}/translate")
def translate_paper_sse(paper_id: str, body: TranslateBody):
    """SSE 流式翻译：t_delta（块级增量）→ final（统计）→ done。

    客户端断开 → stop 事件置位，worker 提前停；已完成块已落缓存，重试即续译。
    """

    from ..rag.version_diff import load_docir_for

    if load_docir_for(paper_id) is None:   # 与 docir 端点同源判据（DB 路径 + 目录回退）
        raise HTTPException(404, "论文未解析或不存在")
    target = _validated_dir(paper_id, body)

    q: queue_mod.Queue = sse_mod.new_queue()   # EventQueue：客户端断开后不再堆积事件
    stop = threading.Event()

    def worker() -> None:
        try:
            ids = translate.select_block_ids(
                translate.load_blocks(paper_id), page=body.page,
                section=body.section, block_ids=body.block_ids,
                include_extras=body.include_extras)

            def progress(done: int, total: int, block_id: str, text: str, ok: bool) -> None:
                fid = fidelity_by_block.pop(block_id, None)
                ev = {"block_id": block_id, "text": text, "format_ok": ok,
                      "done": done, "total": total}
                if fid is not None:
                    ev["fidelity_ok"] = fid.get("fidelity_ok")
                    ev["fidelity_warnings"] = fid.get("warnings") or []
                al = alignment_by_block.pop(block_id, None)
                if al is not None:
                    ev["alignment"] = al      # V9 句级对齐（pairs 带字符区间）
                q.put(("t_delta", ev))

            def on_fidelity(block_id: str, fid: dict | None) -> None:
                # 保真在 progress 之前算好（缓存命中同样走这里）；无结果 = 旧行/开关关，字段不下发
                if fid is not None:
                    fidelity_by_block[block_id] = fid

            def on_alignment(block_id: str, al: dict | None) -> None:
                if al is not None:
                    alignment_by_block[block_id] = al

            fidelity_by_block: dict[str, dict] = {}
            alignment_by_block: dict[str, dict] = {}
            stats = translate.translate_blocks(paper_id, ids, lang=target, mode=body.mode,
                                               progress=progress, on_fidelity=on_fidelity,
                                               on_alignment=on_alignment,
                                               should_stop=stop.is_set)
            q.put(("final", {"done": stats["done"], "total": len(ids),
                             "cached": stats["cached"], "failed": stats["failed"],
                             "format_bad": stats["format_bad"], "stopped": False}))
        except FileNotFoundError as e:
            q.put(("error", {"message": str(e)}))
        except Exception as e:  # noqa: BLE001 —— 翻译失败必须可观测而非 500
            q.put(("error", {"message": f"{type(e).__name__}: {e}"}))
        finally:
            q.put(("done", {}))

    sse_mod.spawn(worker)
    return sse_mod.sse_response(q, timeout_s=1800, on_timeout="error",
                                timeout_message="translate timeout", stop=stop)


@router.get("/papers/{paper_id}/translation")
def get_translation(paper_id: str, request: Request, lang: str = "zh", mode: str = "academic"):
    """已缓存译文拉取：ETag 重验证；只下发 src_hash 与当前 DocIR 源块一致的译文/对齐。"""
    try:
        hashes = translate.current_src_hashes(translate.load_blocks(paper_id))
    except FileNotFoundError:
        hashes = {}
    data = {"lang": lang, "mode": mode,
            "blocks": translate.cached_translations(paper_id, lang, mode,
                                                  current_src_hashes=hashes)}
    return _etag_json(data, request)


@router.post("/translate/selection")
def translate_selection(body: SelectionBody):
    if not body.text.strip():
        raise HTTPException(400, "text 为空")
    if body.target_lang not in ("zh", "en") or body.mode not in ("academic", "literal"):
        raise HTTPException(400, "target_lang/mode 参数不合法")
    if len(body.text) > _MAX_SELECTION_CHARS or len(body.context) > _MAX_SELECTION_CHARS:
        raise HTTPException(413, f"text/context 过长（最多 {_MAX_SELECTION_CHARS} 字符）")
    out = translate.translate_selection(body.text.strip(), body.context.strip(),
                                        target_lang=body.target_lang, mode=body.mode)
    if not out.get("ok") and not out.get("translation"):
        return out | {"translation": "（翻译不可用：LLM 未配置或调用失败）", "term_hit": None}
    return out


@router.get("/terminology")
def get_terminology():
    return {"terms": db.list_terminology()}


@router.post("/terminology")
def add_terminology(body: TermBody):
    if not body.term.strip() or not body.translation.strip():
        raise HTTPException(400, "term/translation 均不能为空")
    db.upsert_terminology(body.term, body.translation, source="manual")
    return {"ok": True, "terms": db.list_terminology()}


@router.delete("/terminology/{term}")
def remove_terminology(term: str):
    db.delete_terminology(term)
    return {"ok": True, "terms": db.list_terminology()}


@router.get("/terminology/export")
def export_terminology():
    """术语表导出（CSV 文本，UTF-8；term,translation,source 三列）。"""
    import csv as _csv
    import io as _io

    buf = _io.StringIO()
    w = _csv.writer(buf)
    w.writerow(["term", "translation", "source"])
    from ..agents.csv_viz import neutralize_formula

    for t in db.list_terminology():
        # 术语与译法都是用户录入的：不加转义的话，一条「=WEBSERVICE(...)」术语会在有人
        # 用 Excel 打开导出文件时被执行（数据集上传那条路径早已做了同样的清洗）
        w.writerow([neutralize_formula(str(t.get(k, "") or ""))
                    for k in ("term", "translation", "source")])
    from fastapi.responses import Response
    return Response(buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=terminology.csv"})


@router.post("/terminology/import")
def import_terminology(body: dict):
    """术语表批量导入：body.csv（CSV 文本，term,translation 列；兼容制表符/分号分隔）。
    跳过空行/表头/非法行并如实计数，非法输入不静默。

    护栏：文本长度与条数都设上限，且整批在**一个**写事务里落库——此前每行各开一个
    写事务，实测 11 万行要跑 233 秒，期间反复抢占全局写锁。"""
    import csv as _csv
    import io as _io

    csv_text = (body.get("csv") or "").strip()
    if not csv_text:
        raise HTTPException(400, "csv 为空")
    if len(csv_text) > _MAX_IMPORT_CHARS:
        raise HTTPException(413, f"csv 过大（最多 {_MAX_IMPORT_CHARS // 1024}K 字符）")
    first = csv_text.splitlines()[0]
    delim = "\t" if "\t" in first else (";" if first.count(";") > first.count(",") else ",")
    skipped = 0
    rows: list[tuple] = []
    for row in _csv.reader(_io.StringIO(csv_text), delimiter=delim):
        if not row or not (row[0] or "").strip():
            skipped += 1
            continue
        term, trans = row[0].strip(), (row[1] or "").strip() if len(row) > 1 else ""
        if not trans or term.lower() in ("term", "术语"):
            skipped += 1
            continue
        if len(rows) >= _MAX_IMPORT_ROWS:
            raise HTTPException(413, f"术语条数超过上限（最多 {_MAX_IMPORT_ROWS} 条）")
        rows.append((term, trans, "import", db.now()))
    if rows:   # 与 db.upsert_terminology 同一条 upsert 语句，只是合成一批
        with db.tx() as c:
            c.executemany(
                "INSERT INTO terminology(term, translation, source, created_at) VALUES(?,?,?,?) "
                "ON CONFLICT(term) DO UPDATE SET translation=excluded.translation, "
                "source=excluded.source", rows)
    return {"ok": True, "imported": len(rows), "skipped": skipped,
            "terms": db.list_terminology()}
