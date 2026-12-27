"""入库解析管线（R3 自 jobs.py 逐字迁出）：解析 → 元数据 → 签名 → 切块索引 → 去重。

可 patch 缝合点：`parse_document` / `post_parse_dedup` / `submit_figure_desc` 经
jobs facade 运行时解析（test_p0_regressions 等在 jobs 名上打桩，语义不变）；
其余叶子（write_docir/chunk_docir/index_chunks/fingerprint）模块级直连。
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time

import psutil

from .. import cache, db
from ..config import DOCIR_DIR, settings
from ..log import logger
from ..parsing._types import ParseCancelled
from ..parsing.router import write_docir
from ..rag import fingerprint, indexing
from ..rag.chunking import build_index_chunks
from ..rag.kg import build as kg_build
from ..rag.metadata import extract_and_store_metadata
from ..textutil import split_arxiv as _split_arxiv
from .cleanup import purge_derived_rows, remove_paper_files
from .upload import title_from_filename
from .versions import _hit_cancel, _version_from_name


def _paper_gone(paper_id: str) -> bool:
    return not db.query("SELECT 1 FROM papers WHERE id=?", (paper_id,))


def _abandon_if_deleted(job_id: str, paper_id: str, docir: dict | None = None) -> bool:
    """解析进行中论文被删：放弃后续阶段，并回收已写回的派生物。

    delete_paper 的级联跑在解析线程写回之前，之后写入的 chunks / 引用 / DocIR /
    裁图就成了无主孤儿——由解析线程自己在阶段边界再清一遍（表 + 本次产出的文件）。
    任务行已随删除清掉，这里不再写任务状态（update 对不存在的行是空操作）。
    """
    if not _paper_gone(paper_id):
        return False
    try:
        purge_derived_rows(paper_id)
        remove_paper_files(paper_id, docir)
    except Exception as e:  # noqa: BLE001 —— 收尾失败只记日志；孤儿行无害，不影响其他论文
        logger.warning(f"论文删除后的解析收尾失败 {paper_id}: {type(e).__name__}: {e}",
                       module="jobs")
    logger.info(f"job {job_id} abandoned：论文 {paper_id} 在解析期间被删除", module="job")
    return True


def _purge_stale_derived(paper_id: str, docir: dict) -> None:
    """DocIR 被重写（重解析）后，按块 id 缓存的派生物只留下仍对得上原文的那些。

    - translations：块已消失、或原文（src_hash）已变的旧译文清除——否则阅读器会把上一版
      的译文挂在已改动的原文下面；原文未变的保留（重解析不必重译）。
    - formula_reads / figure_descs：块 / 图已消失，或公式已变的清除（内容变了由各自的
      content key 触发重算，读侧在重算前不会拿到旧行）。
    - version_diffs：以本篇为一端的差异缓存全部失效（diff 基于旧 DocIR）。
    """
    from .. import translate as _translate
    from ..rag.media_desc import formula_block_key

    texts: dict[str, str] = {}
    latex: dict[str, str] = {}
    for b in docir.get("blocks") or []:
        texts[b["id"]] = b.get("text") or ""
        if (b.get("latex") or "").strip():
            latex[b["id"]] = b["latex"].strip()
    for t in docir.get("tables") or []:
        texts[t["id"]] = t.get("markdown") or ""
    for f in docir.get("figures") or []:
        texts[f["id"]] = (f.get("caption") or "").strip()
    fig_ids = {f["id"] for f in docir.get("figures") or []}

    stale_trans, stale_reads, stale_figs = [], [], []
    for r in db.query("SELECT block_id, src_hash FROM translations WHERE paper_id=?", (paper_id,)):
        txt = texts.get(r["block_id"])
        if txt is None or _translate.src_hash(txt) != r["src_hash"]:
            stale_trans.append(r["block_id"])
    for r in db.query("SELECT block_id, block_key, prompt_version FROM formula_reads "
                      "WHERE paper_id=?", (paper_id,)):
        lx = latex.get(r["block_id"])
        if lx is None or formula_block_key(lx, r["prompt_version"]) != r["block_key"]:
            stale_reads.append(r["block_id"])
    for r in db.query("SELECT figure_id FROM figure_descs WHERE paper_id=?", (paper_id,)):
        if r["figure_id"] not in fig_ids:
            stale_figs.append(r["figure_id"])

    with db.tx() as c:
        c.execute("DELETE FROM version_diffs WHERE base_id=? OR target_id=?", (paper_id, paper_id))
        for bid in stale_trans:
            c.execute("DELETE FROM translations WHERE paper_id=? AND block_id=?", (paper_id, bid))
        for bid in stale_reads:
            c.execute("DELETE FROM formula_reads WHERE paper_id=? AND block_id=?", (paper_id, bid))
        for fid in stale_figs:
            c.execute("DELETE FROM figure_descs WHERE paper_id=? AND figure_id=?", (paper_id, fid))
    if stale_trans or stale_reads or stale_figs:
        logger.info(f"重解析清理派生缓存 {paper_id}：译文 {len(stale_trans)} · 公式读法 "
                    f"{len(stale_reads)} · 图描述 {len(stale_figs)}", module="jobs")


def _run_figure_desc(job_id: str, paper_id: str) -> None:
    # 开工前先看取消：排队期间已请求取消的任务直接落 cancelled（下方 running 会覆盖 cancel_requested）
    if _hit_cancel(job_id, "排队"):
        return
    try:
        from ..rag.media_desc import ensure_figure_descs, ensure_formula_reads
        db.update_job(job_id, status="running", progress=0.1, message="图描述/公式读法生成中")
        path = DOCIR_DIR / f"{paper_id}.json"
        docir = json.loads(path.read_text(encoding="utf-8"))
        a, s, n = ensure_figure_descs(paper_id, docir)
        ra, rs, rd = ensure_formula_reads(paper_id, docir)
        # S2：不再全量重建索引——parse 与本作业各建一遍 = 每篇 6 趟嵌入 pass
        # （UDL 基线 75min 实证）。改为定向刷新图/公式相关块行（文本有变才重嵌）。
        refreshed = indexing.refresh_media_chunks(paper_id, docir)
        cache.bump_revision()
        db.update_job(job_id, status="done", progress=1.0,
                      message=f"图描述 +{a}/跳 {s}/无裁图 {n} · 读法 +{ra}/跳 {rs}/弃 {rd}"
                              f" · 定向刷新 {refreshed} 块")
        _schedule_visual_index(paper_id)
    except Exception as e:  # noqa: BLE001 —— 3.2：失败不影响论文入库，如实标注
        db.update_job(job_id, status="error", message=f"{type(e).__name__}: {e}")


def _schedule_visual_index(paper_id: str) -> None:
    """视觉通道（四通道检索）打开时，图描述作业完成后给本篇建图 / 表 / 公式块的视觉向量。
    开关默认关：不排任何多模态调用。失败不影响 figure_desc 作业结果。"""
    if not settings.visual_channel_enabled:
        return
    try:
        indexing.schedule_backfill([paper_id])
    except Exception as e:  # noqa: BLE001 —— 视觉通道按缺席降级
        logger.warning(f"视觉向量回填排队失败（不阻塞 figure_desc）: {e}", module="visual")


def _renamed_title(c, paper: dict, paper_id: str) -> str:
    """解析期间用户改过名 → 返回用户标题，否则空串（收尾据此决定写哪个标题）。

    基线取开工时读到的行（不随解析期间 meta_json 的改写而变）：
    - 首次解析（尚无 docir_path）：入库时的文件名标题——排队期间的改名同样算数
      （批量上传后逐个改名是常见操作，排队却可长达数十分钟）；
    - 重新解析：开工时的标题——上一次的抽取结果允许被新结果替换。
    须在写事务内调用并紧跟标题 UPDATE：读—判—写之间容不下另一次改名。
    """
    row = c.execute("SELECT title FROM papers WHERE id=?", (paper_id,)).fetchone()
    if row is None:
        return ""
    cur = (row["title"] or "").strip()
    if paper["docir_path"]:
        base = (paper["title"] or "").strip()
    else:
        try:
            meta = json.loads(paper["meta_json"] or "{}")
        except ValueError:
            meta = {}
        if not isinstance(meta, dict):
            meta = {}
        base = title_from_filename(str((meta or {}).get("orig_filename", "")))
    return cur if cur and cur != base else ""


def _run_parse(job_id: str, paper_id: str) -> None:
    # 开工前先看取消：排队期间已请求取消的任务直接落 cancelled（下一行 running 会覆盖 cancel_requested）
    if _hit_cancel(job_id, "排队"):
        return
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
    docir: dict = {}

    def _stop(stage: str) -> bool:
        """阶段边界：已取消、或论文在解析期间被删 → 不再往下写，直接收尾。"""
        return _hit_cancel(job_id, stage) or _abandon_if_deleted(job_id, paper_id, docir)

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
        if _stop("解析"):
            return
        peak_mb = max((m[1] for m in mem_curve), default=0.0)
        docir["meta"]["parse_memory"] = {"peak_mb": peak_mb, "samples": len(mem_curve)}
        write_docir(paper_id, docir)
        if _abandon_if_deleted(job_id, paper_id, docir):
            return   # 写盘与上一行检查之间被删：DocIR 文件一并回收
        # 重解析：上一版按块 id 缓存的译文 / 公式读法 / 图描述 / 版本差异只留下仍对得上的
        try:
            _purge_stale_derived(paper_id, docir)
        except Exception as e:  # noqa: BLE001 —— 清理失败不阻断解析（旧行最坏是被新行覆盖）
            logger.warning(f"重解析派生缓存清理失败 {paper_id}: {type(e).__name__}: {e}",
                           module="jobs")

        # 结构化元数据（分层：arXiv API → LLM → 启发式）：写回 docir.meta + papers 行。
        # 失败不阻断解析（闭环不中断），meta_source 如实标注来源。
        db.update_job(job_id, progress=0.86, message="抽取元数据（作者/摘要）")
        try:
            extract_and_store_metadata(paper_id, docir)
        except Exception as e:  # noqa: BLE001 —— 元数据失败不阻断
            logger.warning(f"extract_and_store_metadata 失败: {type(e).__name__}: {e}",
                           module="meta")
        write_docir(paper_id, docir)
        if _stop("元数据抽取"):
            return

        # 论文级签名：title+abstract 向量（语义去重）+ 正文 MinHash（内容重合）+ family_id
        # 普通文档跳过：无版本族概念，语义去重会把主题相近的教材/报告误报为重复
        if not is_general:
            db.update_job(job_id, progress=0.90, message="计算论文指纹")
            try:
                _store_paper_signature(paper_id, docir)
            except Exception as e:  # noqa: BLE001 —— 签名失败不阻断入库（语义去重旁路降级）
                logger.warning(f"_store_paper_signature 失败（不阻塞 parse）: "
                               f"{type(e).__name__}: {e}", module="dedup")

        db.update_job(job_id, progress=0.92, message="切块与索引")
        sync_cap = None
        long_note = ""
        if docir["meta"].get("long_doc"):
            # 分级索引（S2）：正文只对前 N 页同步建索引（嵌入限流 ~6.2 批/min，
            # 后段由 index_tail 后台续建）；全书目录层（toc）随同步段一并入索引
            sync_cap = max(int(settings.long_doc_sync_pages or 0), 1)
            long_note = f"（长文档：前 {sync_cap} 页同步索引 + 全书目录层）"
        chunks = build_index_chunks(docir, cap=sync_cap)
        # 修复五轮（P1-2 条件项）：同步段嵌入进度可见——每 24 条更新作业进度 0.92→0.97，
        # 长书受嵌入限流时前端进度条/文案不再长时间停在「切块与索引」不动。
        _last_bucket = [-1]

        def _index_progress(done: int, total: int) -> None:
            total = max(int(total or 0), 1)
            done = max(0, min(int(done or 0), total))
            n_batches = max(1, (total + 23) // 24)
            k = min(n_batches, max(1, (done + 23) // 24))
            if k == _last_bucket[0]:
                return
            _last_bucket[0] = k
            try:
                db.update_job(job_id, progress=round(0.92 + 0.05 * done / total, 4),
                              message=f"建索引 第 {k}/{n_batches} 批（{done}/{total} 条）")
            except Exception as e:  # noqa: BLE001 —— 进度更新是旁路，失败不影响索引
                logger.debug(f"建索引进度更新失败（不影响索引）: {type(e).__name__}: {e}",
                             module="jobs")

        n = indexing.index_chunks(paper_id, chunks, progress=_index_progress)
        vec_rows = db.query("SELECT COUNT(*) c FROM chunks WHERE paper_id=? AND vec IS NOT NULL",
                            (paper_id,))
        if indexing._backend_mode() != "off":
            vec_note = (f"，向量 {vec_rows[0]['c']}/{n}"
                        if vec_rows[0]["c"] else f"，向量 0/{n}（{indexing.last_embed_error() or '未知原因'}）")
        else:
            vec_note = ""
        if _stop("切块索引"):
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
            # 用户在解析期间改过名 → 标题以用户为准，抽取标题不覆盖
            # （20261224 实证：上传后立刻改名，这里无条件 UPDATE 把它冲回抽取标题）
            user_title = _renamed_title(c, paper, paper_id)
            title = user_title or docir["meta"].get("title", "")
            if is_general:
                # 普通文档：无 arXiv/版本治理——只写标题/页数/DocIR 路径，
                # 显式清空 arxiv_id（首页正则误抓的编号不落入学术字段）
                c.execute("UPDATE papers SET title=?, arxiv_id='', version='',"
                          " page_count=?, docir_path=? WHERE id=?",
                          (title, docir["meta"].get("page_count", 0),
                           str(DOCIR_DIR / f"{paper_id}.json"), paper_id))
            else:
                # arxiv_id 存基础 id（剥离 vN）；版本号单独入 version 列（去重文案/版本演进用）
                base_arxiv, ver_int = _split_arxiv(docir["meta"].get("arxiv_id", ""))
                ver = f"v{ver_int}" if ver_int else \
                    _version_from_name(paper["meta_json"] and json.loads(paper["meta_json"] or "{}")
                                       .get("orig_filename", ""))
                c.execute("UPDATE papers SET title=?, arxiv_id=?, version=?, page_count=?, docir_path=?"
                          " WHERE id=?",
                          (title, base_arxiv, ver,
                           docir["meta"].get("page_count", 0),
                           str(DOCIR_DIR / f"{paper_id}.json"), paper_id))
                if user_title:
                    # 无 arXiv 号的论文族键取自标题：与改名路由同口径对齐
                    c.execute("UPDATE papers SET family_id=? WHERE id=?",
                              (fingerprint.family_id(base_arxiv, user_title), paper_id))
        if user_title:
            # 改名当时同步进 DocIR 的标题已被上面两次 write_docir 冲回抽取标题 → 回填；
            # 其余同族成员的键按本篇标题算出来的，随族重建对齐（同 services.rename_paper）
            docir["meta"]["title"] = user_title
            write_docir(paper_id, docir)
            if not is_general:
                _jobs.rebuild_families()
            logger.info(f"job {job_id}：解析期间已改名，收尾保留用户标题「{user_title[:40]}」",
                        module="job")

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
        # P7#2：新论文入库是简报证据面的变化源——事件驱动预热（flag 默认关，自判 no-op）
        try:
            from ..memory.worker import schedule_warm
            schedule_warm("")
        except Exception:  # noqa: BLE001, S110 —— 预热触发失败不影响解析收尾
            pass
        db.update_job(job_id, status="done", progress=1.0,
                      message=f"完成：{len(chunks)} chunks{vec_note} / refs {len(docir.get('references', []))}"
                              f" · {docir['meta'].get('parse_engine', '')}{long_note}{empty_note}")
        if _abandon_if_deleted(job_id, paper_id, docir):
            return   # 收尾阶段被删：不再派生图描述作业
        # 深挖工程 3.2：入库完成后异步生成图描述/公式读法（不阻塞上传；失败不影响入库）
        _has_media = bool(docir.get("figures")) or any(
            (b.get("latex") or "").strip().lower() not in ("", "none")
            for b in docir.get("blocks") or [])
        if _has_media and settings.figure_index_enabled:
            try:
                _jobs.submit_figure_desc(paper_id)
            except Exception as e:  # noqa: BLE001 —— 提交失败不翻转 parse 结果
                logger.warning(f"figure_desc 作业提交失败（不阻塞 parse）: {e}", module="jobs")
        # 分级索引 S3：后段正文后台续建（嵌入限流 ~6.2 批/min，同步做会把上传卡
        # 一个多小时）。目标页数 env 可调（long_doc_index_pages，≤0=不限）。
        if docir["meta"].get("long_doc") and not _index_tail_disabled():
            try:
                _jobs.submit_index_tail(paper_id, sync_cap or 0, _tail_hi(docir))
            except Exception as e:  # noqa: BLE001 —— 提交失败不影响 parse 结果
                logger.warning(f"index_tail 作业提交失败（不阻塞 parse）: {e}", module="jobs")
        _schedule_kg_build()
    except ParseCancelled:
        db.update_job(job_id, status="cancelled", message="解析已取消")
    except Exception as e:  # noqa: BLE001
        db.update_job(job_id, status="error", message=f"{type(e).__name__}: {e}")
    finally:
        stop_sampler.set()


def _tail_hi(docir: dict) -> int:
    """后段窗口上限：min(long_doc_index_pages, page_count)，≤0 视为全书。"""
    target = int(settings.long_doc_index_pages or 0)
    n_total = int(docir["meta"].get("page_count", 0) or 0)
    if target <= 0 or (n_total and target > n_total):
        return n_total
    return target


def _index_tail_disabled() -> bool:
    """SCHOLAR_DISABLE_INDEX_TAIL=1 关闭自动续建（官方用例脚本 / 测试密闭环境）。"""
    return os.environ.get("SCHOLAR_DISABLE_INDEX_TAIL", "").strip().lower() in ("1", "true", "yes", "on")


def _run_index_tail(job_id: str, paper_id: str, page_lo: int, page_hi: int) -> None:
    """后台续建作业（分级索引 S3）：把 [page_lo, page_hi) 的正文补进索引。

    同步段只有前 sync_pages 页，目录层已随同步段覆盖全书章节；本作业补后段
    正文/表/图块。幂等：页窗删旧插新（index_chunks_range，含 FTS 影子行），重复
    提交/重跑安全；页窗边界以块级页码切齐。取消：嵌入分段循环里逐段协作式查。
    注意：重解析期间已 running 的旧续建作业不互斥（窗口极小，且行为幂等）——
    提交侧已清掉 queued 旧作业。"""
    if _hit_cancel(job_id, "排队"):
        return
    try:
        from ..rag.chunking import chunk_docir
        path = DOCIR_DIR / f"{paper_id}.json"
        docir = json.loads(path.read_text(encoding="utf-8"))
        if not docir.get("meta", {}).get("long_doc"):
            db.update_job(job_id, status="done", progress=1.0, message="非长文档，无需续建")
            return
        n_total = int(docir["meta"].get("page_count", 0) or 0)
        hi = min(page_hi, n_total) if (page_hi and page_hi > 0 and n_total) else page_hi
        lo = max(int(page_lo or 0), 0)
        if hi and hi <= lo:
            db.update_job(job_id, status="done", progress=1.0,
                          message=f"目标覆盖 ≤ 同步段（p{lo}），无需续建")
            return
        descs = {x["figure_id"]: x["descr"] for x in db.query(
            "SELECT figure_id, descr FROM figure_descs WHERE paper_id=?", (paper_id,))}
        reads = {x["block_id"]: x["reading"] for x in db.query(
            "SELECT block_id, reading FROM formula_reads WHERE paper_id=?", (paper_id,))}
        window = {**docir,
                  "blocks": [b for b in docir.get("blocks", []) if lo <= b.get("page", 0) < (hi or 10 ** 9)],
                  "tables": [t for t in docir.get("tables", []) if lo <= t.get("page", 0) < (hi or 10 ** 9)],
                  "figures": [f for f in docir.get("figures", []) if lo <= f.get("page", 0) < (hi or 10 ** 9)]}
        chunks = chunk_docir(window, figure_descs=descs, formula_reads=reads)
        hi_label = str(hi) if hi else "末页"
        # 嵌入耗时粗估：块数 × 3 列 ÷ 8/批 ÷ 6.2 批/min（S0 基线实测有效吞吐）
        est_min = int(len(chunks) * 3 / 8 / 6.2) if chunks else 0
        db.update_job(job_id, status="running", progress=0.02,
                      message=f"后段索引 p{lo + 1}-{hi_label}：{len(chunks)} 块（嵌入约 {est_min} 分钟）")

        def _progress(frac: float) -> None:
            db.update_job(job_id, progress=round(min(0.02 + 0.96 * frac, 0.99), 3),
                          message=f"后段索引 p{lo + 1}-{hi_label}：嵌入 {int(frac * 100)}%")

        def _cancel() -> None:
            if _hit_cancel(job_id, "后段嵌入"):
                raise ParseCancelled("后段索引已取消")

        n = indexing.index_chunks_range(paper_id, chunks, page_lo=lo, page_hi=hi or 0,
                                        progress=_progress, cancel_cb=_cancel)
        cache.bump_revision()
        db.update_job(job_id, status="done", progress=1.0,
                      message=f"后段索引完成：p{lo + 1}-{hi_label} 落库 {n} 块（全书检索覆盖）")
        _schedule_kg_build()   # 长文档的后段正文入库：实体图按全文重算
    except ParseCancelled:
        db.update_job(job_id, status="cancelled", message="后段索引已取消")
    except Exception as e:  # noqa: BLE001
        db.update_job(job_id, status="error", message=f"{type(e).__name__}: {e}")


def _schedule_kg_build() -> None:
    """入库 / 续建完成后后台重建实体图（GraphRAG）。全量重算、当前规模秒级；LLM 二档按
    论文卡片签名缓存，重算不重调。排队失败不影响入库结果。"""
    try:
        kg_build.schedule()
    except Exception as e:  # noqa: BLE001 —— 图是检索的增强资产，缺了按空图降级
        logger.warning(f"实体图重建排队失败（不阻塞入库）: {e}", module="kg")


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
            if not isinstance(cached, dict):
                cached = {}
        blob_hex = cached.get(cache_key)
        if blob_hex:
            try:
                vec_blob = bytes.fromhex(blob_hex)
            except ValueError:
                vec_blob = None
        if vec_blob is None:
            vecs = indexing._embed_texts([vec_text])
            if vecs and vecs[0]:   # 逐批降级后失败位为 None（S1-1）
                vec_blob = indexing._pack(vecs[0])
                # 缓存只保留最近 4 个键（防 meta_json 无界增长）。读-改-写放在同一个写事务
                # 里：embedding 调用期间元数据抽取 / S2 缓存等其他写入方可能已改过 meta_json，
                # 按事务外读到的旧值整体写回会把它们的键覆盖掉。
                with db.tx() as c:
                    row = c.execute("SELECT meta_json FROM papers WHERE id=?", (paper_id,)).fetchone()
                    try:
                        fresh = json.loads((row["meta_json"] if row else "") or "{}")
                    except ValueError:
                        fresh = {}
                    if not isinstance(fresh, dict):
                        fresh = {}
                    for k in [k for k in fresh if k.startswith("sig_vec_cache:")][:-3]:
                        fresh.pop(k, None)
                    fresh[cache_key] = vec_blob.hex()
                    c.execute("UPDATE papers SET meta_json=? WHERE id=?",
                              (json.dumps(fresh, ensure_ascii=False), paper_id))
    sig = fingerprint.minhash_sig(full_text)
    base_arxiv, _ = _split_arxiv(meta.get("arxiv_id", ""))
    fam = fingerprint.family_id(base_arxiv, title)
    with db.tx() as c:
        c.execute("UPDATE papers SET paper_vec=?, content_sig=?, family_id=? WHERE id=?",
                  (vec_blob, sig, fam, paper_id))
    indexing.record_ledger(paper_id, cols=("paper_vec",))   # 去重向量的引擎型号入账本


def _index_view(docir: dict, cap: int) -> dict:
    """长文档索引视图（S2 语义）：blocks/tables/figures 截到前 cap 页，**toc 不再截**。

    旧口径截 toc 是为压制「概览块用 toc 页码」的 cap 外溢出（P0-3）；S2 起概览块
    由正文视图派生（cap 外章节无正文 → 无概览），cap 外章节改由目录层块兜底
    （build_index_chunks → toc_layer_chunks），全书目录不再缺席。保留函数名：
    scripts/reindex_chunks、backfill_figure_desc 与导入面契约仍引用。
    """
    # 深挖工程 3.1：figures 一并截断——否则长文档（UDL 541 页）后段的图
    # 在索引视图里整批丢失（图块永远进不了索引）
    return {**docir,
            "blocks": [b for b in docir["blocks"] if b.get("page", 0) < cap],
            "tables": [t for t in docir["tables"] if t.get("page", 0) < cap],
            "figures": [f for f in docir.get("figures", []) if f.get("page", 0) < cap]}
