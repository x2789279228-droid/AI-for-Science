"""入库解析管线（R3 自 jobs.py 逐字迁出）：解析 → 元数据 → 签名 → 切块索引 → 去重。

可 patch 缝合点：`parse_document` / `post_parse_dedup` / `submit_figure_desc` 经
jobs facade 运行时解析（test_p0_regressions 等在 jobs 名上打桩，语义不变）；
其余叶子（write_docir/chunk_docir/index_chunks/fingerprint）模块级直连。
"""
from __future__ import annotations

import hashlib
import json
import threading
import time

import psutil

from .. import cache, db
from ..config import DOCIR_DIR, settings
from ..log import logger
from ..parsing._types import ParseCancelled
from ..parsing.router import write_docir
from ..rag import fingerprint, indexing
from ..rag.chunking import chunk_docir
from ..rag.metadata import extract_and_store_metadata
from ..textutil import split_arxiv as _split_arxiv
from .versions import _hit_cancel, _version_from_name


def _run_figure_desc(job_id: str, paper_id: str) -> None:
    try:
        from ..rag.chunking import chunk_docir
        from ..rag.indexing import index_chunks
        from ..rag.media_desc import ensure_figure_descs, ensure_formula_reads
        db.update_job(job_id, status="running", progress=0.1, message="图描述/公式读法生成中")
        path = DOCIR_DIR / f"{paper_id}.json"
        docir = json.loads(path.read_text(encoding="utf-8"))
        a, s, n = ensure_figure_descs(paper_id, docir)
        ra, rs, rd = ensure_formula_reads(paper_id, docir)
        view = _index_view(docir, settings.long_doc_index_pages)             if (docir.get("meta") or {}).get("long_doc") else docir
        descs = {x["figure_id"]: x["descr"] for x in db.query(
            "SELECT figure_id, descr FROM figure_descs WHERE paper_id=?", (paper_id,))}
        reads = {x["block_id"]: x["reading"] for x in db.query(
            "SELECT block_id, reading FROM formula_reads WHERE paper_id=?", (paper_id,))}
        chunks = chunk_docir(view, figure_descs=descs, formula_reads=reads)
        index_chunks(paper_id, chunks)
        cache.bump_revision()
        db.update_job(job_id, status="done", progress=1.0,
                      message=f"图描述 +{a}/跳 {s}/无裁图 {n} · 读法 +{ra}/跳 {rs}/弃 {rd}"
                              f" · 重建 {len(chunks)} chunks")
    except Exception as e:  # noqa: BLE001 —— 3.2：失败不影响论文入库，如实标注
        db.update_job(job_id, status="error", message=f"{type(e).__name__}: {e}")


def _run_parse(job_id: str, paper_id: str) -> None:
    db.update_job(job_id, status="running", progress=0.02, message="开始解析")
    papers = db.query("SELECT * FROM papers WHERE id=?", (paper_id,))
    if not papers:
        db.update_job(job_id, status="error", message="paper not found")
        return
    paper = papers[0]
    # 双模式：general（普通文档）跳过学术专属的签名/版本推导/语义去重三段
    is_general = (paper["doc_type"] or "paper") == "general"
    proc = psutil.Process()
    mem_curve: list[list[float]] = []
    stop_sampler = threading.Event()

    def _sample_mem() -> None:
        t0 = time.time()
        while True:
            try:   # 先采一次（快解析也要有曲线起点），之后每 2s 一次
                mem_curve.append([round(time.time() - t0, 1),
                                  round(proc.memory_info().rss / 1048576, 1)])
            except Exception:  # noqa: BLE001, S110 —— 采样失败跳过
                pass
            if stop_sampler.wait(2.0):
                break

    def progress(frac: float, msg: str) -> None:
        db.update_job(job_id, progress=round(min(frac, 0.99), 3), message=msg)

    sampler = threading.Thread(target=_sample_mem, daemon=True)
    sampler.start()
    try:
        from .. import jobs as _jobs  # 缝合点：经 facade 供测试 patch（R3）
        docir = _jobs.parse_document(paper["file_path"], progress=progress, paper_id=paper_id,
                               cancel_check=lambda: db.job_cancel_requested(job_id))
        if _hit_cancel(job_id, "解析"):
            return
        peak_mb = max((m[1] for m in mem_curve), default=0.0)
        docir["meta"]["parse_memory"] = {"peak_mb": peak_mb, "samples": len(mem_curve)}
        write_docir(paper_id, docir)

        # 结构化元数据（分层：arXiv API → LLM → 启发式）：写回 docir.meta + papers 行。
        # 失败不阻断解析（闭环不中断），meta_source 如实标注来源。
        db.update_job(job_id, progress=0.86, message="抽取元数据（作者/摘要）")
        try:
            extract_and_store_metadata(paper_id, docir)
        except Exception as e:  # noqa: BLE001 —— 元数据失败不阻断
            logger.warning(f"extract_and_store_metadata 失败: {type(e).__name__}: {e}",
                           module="meta")
        write_docir(paper_id, docir)
        if _hit_cancel(job_id, "元数据抽取"):
            return

        # 论文级签名：title+abstract 向量（语义去重）+ 正文 MinHash（内容重合）+ family_id
        # 普通文档跳过：无版本族概念，语义去重会把主题相近的教材/报告误报为重复
        if not is_general:
            db.update_job(job_id, progress=0.90, message="计算论文指纹")
            _store_paper_signature(paper_id, docir)

        db.update_job(job_id, progress=0.92, message="切块与索引")
        index_docir = docir
        long_note = ""
        if docir["meta"].get("long_doc"):
            # 降级矩阵：长文档只对前 N 页做全文 chunk/索引，全书标题树已在 DocIR
            cap = settings.long_doc_index_pages
            index_docir = _index_view(docir, cap)
            long_note = f"（长文档：前 {cap} 页全文索引）"
        chunks = chunk_docir(index_docir)
        n = indexing.index_chunks(paper_id, chunks)
        vec_rows = db.query("SELECT COUNT(*) c FROM chunks WHERE paper_id=? AND vec IS NOT NULL",
                            (paper_id,))
        if indexing._backend_mode() != "off":
            vec_note = (f"，向量 {vec_rows[0]['c']}/{n}"
                        if vec_rows[0]["c"] else f"，向量 0/{n}（{indexing._EMBED_LAST_ERROR or '未知原因'}）")
        else:
            vec_note = ""
        if _hit_cancel(job_id, "切块索引"):
            return

        # references 落库（Phase 0：补写 authors/year/venue/title_norm 四列）
        with db.tx() as c:
            c.execute('DELETE FROM "references" WHERE paper_id=?', (paper_id,))
            for r in docir.get("references", []):
                c.execute('INSERT INTO "references"'
                          '(id,paper_id,idx,raw,title,arxiv_id,doi,authors,year,venue,title_norm)'
                          " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                          (db.new_id("r_"), paper_id, r["index"], r["raw"],
                           r.get("title", ""), r.get("arxiv_id", ""), r.get("doi", ""),
                           r.get("authors", ""), r.get("year", 0),
                           r.get("venue", ""), r.get("title_norm", "")))

        with db.tx() as c:
            if is_general:
                # 普通文档：无 arXiv/版本治理——只写标题/页数/DocIR 路径，
                # 显式清空 arxiv_id（首页正则误抓的编号不落入学术字段）
                c.execute("UPDATE papers SET title=?, arxiv_id='', version='',"
                          " page_count=?, docir_path=? WHERE id=?",
                          (docir["meta"].get("title", ""),
                           docir["meta"].get("page_count", 0),
                           str(DOCIR_DIR / f"{paper_id}.json"), paper_id))
            else:
                # arxiv_id 存基础 id（剥离 vN）；版本号单独入 version 列（去重文案/版本演进用）
                base_arxiv, ver_int = _split_arxiv(docir["meta"].get("arxiv_id", ""))
                ver = f"v{ver_int}" if ver_int else \
                    _version_from_name(paper["meta_json"] and json.loads(paper["meta_json"] or "{}")
                                       .get("orig_filename", ""))
                c.execute("UPDATE papers SET title=?, arxiv_id=?, version=?, page_count=?, docir_path=?"
                          " WHERE id=?",
                          (docir["meta"].get("title", ""), base_arxiv, ver,
                           docir["meta"].get("page_count", 0),
                           str(DOCIR_DIR / f"{paper_id}.json"), paper_id))

        # 内容级去重先于置 done（官方用例 3.1：done 的瞬间 dedup_alert 必须已在；
        # P0-2 根因之二——旧顺序先 done 后去重，前端拿到 done 时预警尚不存在）
        # 普通文档不做语义去重（见上方签名段注释）
        if not is_general:
            try:
                _jobs.post_parse_dedup(paper_id)
            except Exception as e:  # noqa: BLE001 —— 去重失败不影响 parse 成功，job message 如实标注
                logger.warning(f"post_parse_dedup 失败（不阻塞 parse）: {type(e).__name__}: {e}",
                               module="dedup")

        empty_note = ""
        if docir["meta"].get("parse_empty"):
            empty_note = " · ⚠ 解析产出为空（扫描页识别全部失败，内容缺失已如实标注）"
        cache.bump_revision()   # 解析落库（title/page_count/索引）→ 列表/图谱缓存失效
        db.update_job(job_id, status="done", progress=1.0,
                      message=f"完成：{len(chunks)} chunks{vec_note} / refs {len(docir.get('references', []))}"
                              f" · {docir['meta'].get('parse_engine', '')}{long_note}{empty_note}")
        # 深挖工程 3.2：入库完成后异步生成图描述/公式读法（不阻塞上传；失败不影响入库）
        _has_media = bool(docir.get("figures")) or any(
            (b.get("latex") or "").strip().lower() not in ("", "none")
            for b in docir.get("blocks") or [])
        if _has_media and settings.figure_index_enabled:
            try:
                _jobs.submit_figure_desc(paper_id)
            except Exception as e:  # noqa: BLE001 —— 提交失败不翻转 parse 结果
                logger.warning(f"figure_desc 作业提交失败（不阻塞 parse）: {e}", module="jobs")
    except ParseCancelled:
        db.update_job(job_id, status="cancelled", message="解析已取消")
    except Exception as e:  # noqa: BLE001
        db.update_job(job_id, status="error", message=f"{type(e).__name__}: {e}")
    finally:
        stop_sampler.set()


# ---------- 论文级签名（语义去重输入） ----------

def _store_paper_signature(paper_id: str, docir: dict) -> None:
    """title+abstract 论文级向量 + 正文 MinHash + family_id 落库。

    去重必须用「摘要+标题」而非整篇 embedding——整篇向量被正文稀释，
    同族不同版本反而相似度下降（方案 §1.7 明确踩坑）。
    正文指纹前先 boilerplate 滤除（页眉页脚/水印/References 是跨文档共噪声，
    会系统性抬高 MinHash——夹具跨 tag 误配 0.86~1.0 的实证根因之一）。
    向量带 (model, text_hash) 缓存：reparse 不重复调 embedding API。
    """
    meta = docir.get("meta", {})
    title = meta.get("title", "")
    abstract = meta.get("abstract", "")
    full_text = fingerprint.strip_boilerplate(
        [(b.get("text") or "") for b in docir.get("blocks", [])])
    if not abstract:  # 无摘要退化：首页文本头 1000 字（含作者行，仍优于整篇）
        head = " ".join((b.get("text") or "") for b in docir.get("blocks", [])
                        if b.get("page", 0) == 0)
        abstract = head[:1000]
    vec_blob = None
    if (title or abstract).strip() and indexing._backend_mode() != "off":
        vec_text = f"{title}\n{abstract}"
        cache_key = f"sig_vec_cache:{settings.embedding_model}:" \
                    f"{hashlib.sha1(vec_text.encode('utf-8')).hexdigest()[:16]}"
        old_meta = db.query("SELECT meta_json FROM papers WHERE id=?", (paper_id,))
        cached = {}
        if old_meta:
            try:
                cached = json.loads(old_meta[0]["meta_json"] or "{}")
            except ValueError:
                cached = {}
        blob_hex = cached.get(cache_key)
        if blob_hex:
            try:
                vec_blob = bytes.fromhex(blob_hex)
            except ValueError:
                vec_blob = None
        if vec_blob is None:
            vecs = indexing._embed_texts([vec_text])
            if vecs:
                vec_blob = indexing._pack(vecs[0])
                # 缓存只保留最近 4 个键（防 meta_json 无界增长）
                keys = [k for k in cached if k.startswith("sig_vec_cache:")]
                for k in keys[:-3]:
                    cached.pop(k, None)
                cached[cache_key] = vec_blob.hex()
                with db.tx() as c:
                    c.execute("UPDATE papers SET meta_json=? WHERE id=?",
                              (json.dumps(cached, ensure_ascii=False), paper_id))
    sig = fingerprint.minhash_sig(full_text)
    base_arxiv, _ = _split_arxiv(meta.get("arxiv_id", ""))
    fam = fingerprint.family_id(base_arxiv, title)
    with db.tx() as c:
        c.execute("UPDATE papers SET paper_vec=?, content_sig=?, family_id=? WHERE id=?",
                  (vec_blob, sig, fam, paper_id))


def _index_view(docir: dict, cap: int) -> dict:
    """长文档索引视图：blocks/tables/**toc** 全部截断到前 cap 页（P0-3）。

    旧实现只过滤 blocks/tables——chunking 的章节概览块（summary）直接用 docir["toc"] 页码，
    后段章节会产生 page≥cap 的 summary chunk，官方用例 3.2b 的 max(chunk.page)<120 断言失败。
    """
    # 深挖工程 3.1：figures 一并截断——否则长文档（UDL 541 页）后段的图
    # 在索引视图里整批丢失（图块永远进不了索引）
    return {**docir,
            "blocks": [b for b in docir["blocks"] if b["page"] < cap],
            "tables": [t for t in docir["tables"] if t["page"] < cap],
            "figures": [f for f in docir.get("figures", []) if f.get("page", 0) < cap],
            "toc": [t for t in docir.get("toc", []) if t.get("page", 0) < cap]}
