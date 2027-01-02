"""文献库路由（R4 自 routes.py 拆分）：HTTP 适配层——编排见 services/library.py。

端点顺序即注册顺序（路由契约快照钉住，tests/contract/test_routes_contract.py）：
families → POST papers → POST papers/batch → GET papers → GET papers/{id} →
PATCH → DELETE → restore → reparse → dedup-decision → POST version-diff →
GET version-diff → pdf → figure → docir → search。
"""
from __future__ import annotations

from email.utils import formatdate, parsedate_to_datetime
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from .. import cache, db, jobs
from ..config import DOCIR_DIR, settings
from ..http import etag_json as _etag_json
from ..services import library as svc

router = APIRouter()   # 前缀由 routes 门面统一携带（防双 /api）

_MAX_UPLOAD = 200 * 1024 * 1024
_MAX_TITLE = 300


class PaperRename(BaseModel):
    title: str


class DedupDecisionBody(BaseModel):
    decision: str            # cover | keep | coexist
    target_id: str           # 既有论文 id（预警的 existing 侧）


class VersionDiffBody(BaseModel):
    base_id: str             # 旧版本 paper_id


@router.get("/families")
def list_families(request: Request):
    """族视图（L8/L9）：family 分组 + 版本链排序。canonical=族内最新 active；
    versions 按 _ver_int 升序；pending_alerts 为该族关联的双向待决策预警数。
    archived 成员包含在内（版本链完整性），前端自行折叠。
    缓存：15s TTL，键含 data_revision（写路径 bump 即失效）。"""
    data, age, hit = svc.families_cache.get_or_build(cache.rev_key("families"), svc.build_families)
    return _etag_json({**data, "cached": hit, "cache_age": round(age, 2)}, request)


@router.post("/papers")
async def upload_paper(file: UploadFile = File(...),                       # noqa: B008 —— FastAPI 惯用法
                       doc_type: str = Form("paper")):
    """上传 PDF。doc_type=paper（学术文献，默认）| general（普通文档）——由前端
    按当前模式（专业/普通）决定，同一文件允许以两种类型各存一份。"""
    if doc_type not in svc.DOC_TYPES:
        raise HTTPException(400, f"doc_type 仅支持 {'|'.join(svc.DOC_TYPES)}")
    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(400, "仅支持 PDF")
    content = await _read_upload(file)
    if len(content) > _MAX_UPLOAD:
        raise HTTPException(413, "文件超过 200MB")
    try:
        result = await run_in_threadpool(jobs.upload_pdf, file.filename, content, doc_type=doc_type)
    except ValueError as e:   # Round4 安全体检：魔数/大小护栏 → 400（而非 500）
        raise HTTPException(400, str(e)) from e
    return result


async def _read_upload(file: UploadFile) -> bytes:
    """读取上传内容；已知大小（multipart 解析时记下的字节数）已超限就不再读进内存。"""
    if file.size is not None and file.size > _MAX_UPLOAD:
        raise HTTPException(413, "文件超过 200MB")
    return await file.read()


@router.post("/papers/batch")
async def upload_papers_batch(files: list[UploadFile] = File(...),         # noqa: B008
                              doc_type: str = Form("paper")):
    """批量上传（P0）：逐文件独立处理，单个失败不影响其他；每文件返回独立结果。"""
    if doc_type not in svc.DOC_TYPES:
        raise HTTPException(400, f"doc_type 仅支持 {'|'.join(svc.DOC_TYPES)}")
    if not files:
        raise HTTPException(400, "未提供文件")
    if len(files) > settings.batch_upload_max:
        raise HTTPException(413, f"单次批量最多 {settings.batch_upload_max} 个文件")
    results: list[dict] = []
    for f in files:
        name = f.filename or "unnamed.pdf"
        item: dict = {"filename": name}
        try:
            if not name.lower().endswith(".pdf"):
                raise HTTPException(400, "仅支持 PDF")
            content = await _read_upload(f)
            if len(content) > _MAX_UPLOAD:
                raise HTTPException(413, "文件超过 200MB")
            item.update(await run_in_threadpool(jobs.upload_pdf, name, content, doc_type=doc_type))
        except HTTPException as e:
            item["error"] = e.detail
        except Exception as e:  # noqa: BLE001 —— 单文件失败隔离（批量要求）
            item["error"] = f"{type(e).__name__}: {e}"
        results.append(item)
    return {"results": results, "ok_count": sum(1 for r in results if not r.get("error"))}


@router.get("/papers")
def list_papers(request: Request, include_archived: bool = False, doc_type: str | None = None):
    """文献列表：默认只回 active（软归档过滤）；include_archived=1 时全量并带 status。
    doc_type=paper|general 按模式过滤（缺省不过滤，返回全部并带 doc_type 字段）。
    缓存：5s TTL，键含 data_revision（AppShell 6s 轮询/多页面共享由此收敛）。"""
    if doc_type is not None and doc_type not in svc.DOC_TYPES:
        raise HTTPException(400, f"doc_type 仅支持 {'|'.join(svc.DOC_TYPES)}")
    data, age, hit = svc.papers_cache.get_or_build(
        cache.rev_key("papers", include_archived, doc_type),
        lambda: svc.build_papers(include_archived, doc_type))
    return _etag_json({**data, "cached": hit, "cache_age": round(age, 2)}, request)


@router.get("/papers/{paper_id}")
def get_paper(paper_id: str, request: Request):
    data, age, hit = svc.paper_detail_cache.get_or_build(
        cache.rev_key("paper", paper_id), lambda: svc.build_paper_detail(paper_id))
    if data is None:
        raise HTTPException(404, "not found")
    return _etag_json({**data, "cached": hit, "cache_age": round(age, 2)}, request)


@router.patch("/papers/{paper_id}")
def rename_paper(paper_id: str, body: PaperRename):
    """改名（CRUD）：papers.title 同步 DocIR meta.title；family 归一重算。标题长度设上限
    （原样落库并写进 DocIR，不限长则可把任意长的串塞进列表 / 图谱 / 简报）。"""
    title = body.title.strip()
    if len(title) > _MAX_TITLE:
        raise HTTPException(400, f"标题过长（最多 {_MAX_TITLE} 字符）")
    return svc.rename_paper(paper_id, title)


@router.delete("/papers/{paper_id}")
def delete_paper(paper_id: str):
    """硬删除（CRUD 级联）：文件/DocIR/chunks/FTS/refs/alerts/diffs/jobs/translations。"""
    try:
        return jobs.delete_paper(paper_id)
    except LookupError:
        raise HTTPException(404, "not found") from None


@router.post("/papers/{paper_id}/restore")
def restore_paper(paper_id: str):
    """归档恢复：archived → active（保留 supersedes/superseded_by 供版本链展示）。"""
    return svc.restore_paper(paper_id)


@router.post("/papers/{paper_id}/reparse")
def reparse_paper(paper_id: str):
    """重新解析（CRUD）：同篇已有排队/运行中任务则 409；旧 chunks/references 由解析流程自清。"""
    return svc.reparse_paper(paper_id)


@router.post("/papers/{paper_id}/dedup-decision")
def dedup_decision(paper_id: str, body: DedupDecisionBody):
    """去重三态决策（覆盖/保留/并存，软归档语义）。

    cover=旧 archived+superseded_by→新；keep=新 archived（「仅归档 v1」）；
    coexist=双方 active+family 关联。幂等；决策后双向 pending alert 落终态。
    """
    return svc.dedup_decision(paper_id, body.target_id, body.decision)


@router.post("/papers/{paper_id}/version-diff")
def start_version_diff(paper_id: str, body: VersionDiffBody):
    """DiffLens：对 target（本文）与 base（旧版）跑差异总结任务（job 轮询取进度）。"""
    return svc.start_version_diff(paper_id, body.base_id)


@router.get("/papers/{paper_id}/version-diff")
def get_version_diff(paper_id: str, base_id: str):
    return svc.get_version_diff(paper_id, base_id)


def _pdf_etag(st) -> str:
    """PDF 强 ETag：paper_id 对应的原文文件一经上传不再改写（重解析不换 PDF）。"""
    return f'"{st.st_size:x}-{st.st_mtime_ns:x}"'


def _etag_matches(header: str, etag: str) -> bool:
    """If-None-Match 容忍多值/空格/弱 ETag 前缀。"""
    for raw in header.split(","):
        token = raw.strip()
        if token == "*" or token == etag or token == f"W/{etag}":
            return True
    return False


@router.get("/papers/{paper_id}/pdf")
def get_paper_pdf(paper_id: str, request: Request):
    """原文 PDF（前端 PdfAnchored 画布渲染 + bbox 高亮框的取件源）。

    缓存与流式读取：
    - paper_id 对应一份不可变 PDF，响应带强 ETag + 一年 immutable 缓存，浏览器重复打开零下载；
    - If-None-Match / If-Modified-Since 命中返回 304；
    - 保留 FileResponse 的 Range（206）支持，pdf.js 可按块只取当前页所需字节。
    """
    rows = db.query("SELECT id FROM papers WHERE id=?", (paper_id,))
    if not rows:
        raise HTTPException(404, "not found")
    path = svc.paper_pdf_path(paper_id)
    if path is None:
        raise HTTPException(404, "PDF 文件不存在")
    st = path.stat()
    etag = _pdf_etag(st)
    last_modified = formatdate(st.st_mtime, usegmt=True)
    headers = {
        "Cache-Control": "public, max-age=31536000, immutable",
        "ETag": etag,
        "Last-Modified": last_modified,
        "X-Content-Type-Options": "nosniff",
    }
    inm = request.headers.get("if-none-match")
    if inm:
        if _etag_matches(inm, etag):
            return Response(status_code=304, headers=headers)
    else:
        ims = request.headers.get("if-modified-since")
        if ims:
            try:
                if int(st.st_mtime) <= int(parsedate_to_datetime(ims).timestamp()):
                    return Response(status_code=304, headers=headers)
            except (TypeError, ValueError, OverflowError):
                pass
    return FileResponse(path, media_type="application/pdf", filename=path.name,
                        content_disposition_type="inline", headers=headers, stat_result=st)


@router.get("/papers/{paper_id}/figure/{figure_id}")
def get_paper_figure(paper_id: str, figure_id: str):
    """MinerU 裁图（figures[].image_path，校验路径必须落在解析输出目录内）。"""
    data = svc.resolve_paper_data(paper_id)
    if data is None:
        raise HTTPException(404, "未解析或不存在")
    fig = next((f for f in data.get("figures", []) if f.get("id") == figure_id), None)
    img = fig.get("image_path") if fig else None
    if not img:
        raise HTTPException(404, "figure 无裁图")
    path = Path(img)
    if not path.exists() or DOCIR_DIR.parent not in path.resolve().parents:
        raise HTTPException(404, "裁图文件不存在")
    return FileResponse(path)


@router.get("/papers/{paper_id}/docir")
def get_docir(paper_id: str, request: Request, page: int | None = None, outline: bool = False):
    """DocIR 按需读取（outline 大纲级 / page 按页）。底层文件缓存见 resolve_paper_data；
    注意不得 mutate 缓存返回的 dict（页过滤走浅拷贝）。"""
    data = svc.resolve_paper_data(paper_id)
    if data is None:
        raise HTTPException(404, "未解析或不存在（数据目录回退未命中）")
    if outline:
        # 按需加载（4.3）：超长文档首屏只回大纲级载荷（几 KB），正文按页拉取
        payload = {"meta": data.get("meta", {}),
                   "toc": data.get("toc", []),
                   "references": data.get("references", []),
                   "figures": data.get("figures", []),
                   "pages": sorted({b.get("page", 0) for b in data.get("blocks", [])}),
                   "block_count": len(data.get("blocks", [])),
                   "tables_count": len(data.get("tables", []))}
    elif page is not None:
        # 浅拷贝 + 过滤字段：不触碰缓存对象（此前原地赋值会污染后续 outline 请求）
        payload = {**data,
                   "blocks": [b for b in data.get("blocks", []) if b["page"] == page],
                   "tables": [t for t in data.get("tables", []) if t["page"] == page],
                   "figures": [f for f in data.get("figures", []) if f["page"] == page]}
    else:
        payload = data
    return _etag_json(payload, request)


@router.get("/papers/{paper_id}/search")
def search_paper(paper_id: str, q: str, top_k: int = 10):
    """模块三 D：全文检索（FTS5 chunk 级，CJK bigram 可命中中文）。

    - q 过滤后 <2 字符 → 400；无命中 → 空列表（不 404）；
    - 服务端截 snippet（首个命中词 ±60 字符窗口，纯文本不嵌 HTML——前端 <mark> 自渲染，
      天然防注入）；
    - block_ids 供前端跨页块级跳转（data-bid scrollIntoView）。
    """
    from ..rag import indexing

    if svc.resolve_paper_data(paper_id) is None:
        raise HTTPException(404, "未解析或不存在")
    query = (q or "").strip()
    if len(query) < 2:
        raise HTTPException(400, "查询过短（≥2 字符）")
    hits = indexing.fts_search([paper_id], query, top_k=max(1, min(top_k, 50)))
    terms = [t for t in "".join(ch if ch.isalnum() else " "
             for ch in indexing.cjk_bigram(query)).split() if t]
    results = []
    for h in hits:
        text = h["text"] or ""
        low = text.lower()
        pos = min((p for p in (low.find(t.lower()) for t in terms) if p >= 0),
                  default=-1)
        start = max(0, pos - 60) if pos >= 0 else 0
        snippet = text[start:start + 140]
        results.append({
            "chunk_id": h["chunk_id"], "page": h["page"],
            "section_path": h["section_path"] or "",
            "snippet": ("…" if start > 0 else "") + snippet
                       + ("…" if start + 140 < len(text) else ""),
            "score": h["score"], "block_ids": h["block_ids"],
        })
    return {"results": results, "total": len(results)}
