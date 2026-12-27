"""MinerU 原生解析引擎（方案 docs/01 §4.2：middle.json 直接映射 DocIR）。

- 子进程调隔离 venv 的 mineru 2.x CLI（-p pdf -o out -m auto），权重经 modelscope
- middle.json → DocIR：title/text/equation/table/image 块映射，bbox 由 page_size 归一化
- bbox 标定自检：抽文本层页与 PyMuPDF 文本块算 IoU，<0.5 自动尝试 y 翻转（ADR-001）
- 公式：interline_equation → type=formula（latex 进 text，KaTeX/RAG 两用）
- 表格：html → markdown + headers/rows（viz 直接可用）；图片块 → figures（img_path 留痕）
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import fitz  # PyMuPDF

from ..config import DOCIR_DIR, settings
from ._types import CancelCheck, ParseCancelled, ProgressCb
from .pipeline import (
    _extract_meta,
    _mark_appendix,
    _merge_cross_page_tables,
    _parse_references,
    _pymupdf_page_blocks,
    backfill_sections,
)
from .tables import html_table_to_rows, table_to_md


def available() -> bool:
    """MINERU_ENABLED=on 强制启用；off 关闭；auto=检测到 CLI 才启用。"""
    if settings.mineru_enabled == "off":
        return False
    if settings.mineru_enabled == "on":
        return True
    return Path(settings.mineru_cmd).exists()


def parse(pdf_path: str | Path, progress: ProgressCb | None = None,
          page_offset: int = 0, out_dir: str | Path | None = None,
          timeout_s: int | None = None,
          cancel_check: CancelCheck | None = None) -> dict:
    """MinerU CLI 解析 → DocIR。page_offset：子 PDF 批次解析时块页码换算。

    timeout_s：覆盖默认超时（长文档批切页按段页数收窄，见 longdoc.parse_long_pdf）。
    cancel_check：协作式取消——每秒轮询，命中即 terminate/kill 子进程并抛 ParseCancelled。
    失败路径（超时/非零退出/异常/取消）清理本次调用自建的时间戳输出目录，
    防 data/parsing 孤儿目录累积；调用方显式传入的 out_dir 归调用方管理，不动。
    """
    pdf_path = Path(pdf_path)
    own_out_dir = out_dir is None
    out_dir = Path(out_dir) if out_dir else DOCIR_DIR.parent / "parsing" / \
        f"{pdf_path.stem}_{int(time.time())}"
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        if progress:
            progress(0.05, f"MinerU 解析中（{pdf_path.name}）…")
        env = dict(os.environ)
        env["MINERU_MODEL_SOURCE"] = env.get("MINERU_MODEL_SOURCE", "modelscope")
        deadline = time.monotonic() + (timeout_s or settings.mineru_timeout_s)
        # stderr 落临时文件而非 PIPE：避免长时运行撑满管道缓冲把子进程卡死
        import tempfile

        with tempfile.TemporaryFile() as err_f:
            try:
                proc = subprocess.Popen(
                    [settings.mineru_cmd, "-p", str(pdf_path), "-o", str(out_dir), "-m", "auto"],
                    stdout=subprocess.DEVNULL, stderr=err_f, env=env)
            except FileNotFoundError as e:
                raise RuntimeError(f"mineru CLI 不存在：{settings.mineru_cmd}") from e
            while True:
                code = proc.poll()
                if code is not None:
                    break
                if cancel_check is not None and cancel_check():
                    _kill(proc)
                    raise ParseCancelled(f"MinerU 解析已取消（{pdf_path.name}）")
                if time.monotonic() > deadline:
                    _kill(proc)
                    raise RuntimeError(f"MinerU 超时（>{timeout_s or settings.mineru_timeout_s}s）")
                time.sleep(1.0)
            if code != 0:
                err_f.seek(max(0, err_f.seek(0, 2) - 2000))
                err_tail = err_f.read().decode("utf-8", "ignore")[-400:]
                raise RuntimeError(f"MinerU 失败 rc={code}: {err_tail or '无 stderr 输出'}")

        middle_path = _find_middle(out_dir)
        if middle_path is None:
            raise RuntimeError(f"MinerU 未产出 middle.json（输出目录 {out_dir}）")
        if progress:
            progress(0.6, "MinerU 完成 → middle.json 映射 DocIR")
        middle = json.loads(middle_path.read_text(encoding="utf-8"))
        docir = middle_to_docir(middle, pdf_path, page_offset=page_offset,
                                base_dir=middle_path.parent)
        docir["meta"]["mineru_output"] = str(middle_path.parent)
        if progress:
            progress(0.75, f"middle.json → {len(docir['blocks'])} blocks / "
                           f"{len(docir['tables'])} tables / {len(docir['figures'])} figures")
        return docir
    except BaseException:
        if own_out_dir:   # 只清本次自建目录；成功时保留（mineru_output/cleanup 删除级联用）
            shutil.rmtree(out_dir, ignore_errors=True)
        raise


def _kill(proc: subprocess.Popen) -> None:
    """先 terminate 给 MinerU 落盘机会，2s 不退再 kill。"""
    proc.terminate()
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def _find_middle(out_dir: Path) -> Path | None:
    """MinerU 输出结构 {out}/{stem}/auto/{stem}_middle.json → rglob 兜底。"""
    hits = sorted(out_dir.rglob("*_middle.json"))
    return hits[0] if hits else None


# ---------- middle.json → DocIR 映射（纯函数，可单测） ----------

def middle_to_docir(middle: dict, pdf_path: str | Path, *,
                    page_offset: int = 0, use_pymupdf_toc: bool = True,
                    base_dir: str | Path | None = None) -> dict:
    """middle.json → DocIR。base_dir：MinerU 输出 auto 目录（image_path 相对它转绝对）。"""
    pdf_path = Path(pdf_path)
    pages = middle.get("pdf_info") or []
    base = Path(base_dir) if base_dir else None

    transform = "none"
    try:
        transform = _calibrate(pages, pdf_path, page_offset)
    except Exception:  # noqa: BLE001 —— 标定失败按无变换处理
        transform = "none"

    blocks: list[dict] = []
    tables: list[dict] = []
    figures: list[dict] = []
    pages_with_text: set[int] = set()
    for page in pages:
        page_idx = int(page.get("page_idx", 0)) + page_offset
        pw, ph = page.get("page_size") or (1.0, 1.0)
        pw, ph = float(pw) or 1.0, float(ph) or 1.0
        for blk in page.get("preproc_blocks") or []:
            btype = blk.get("type", "text")
            bbox = _norm_bbox(blk.get("bbox") or [0, 0, 0, 0], pw, ph, transform)
            if btype == "title":
                text = _block_text(blk)
                if not text:
                    continue
                blocks.append({"type": "heading", "text": text, "latex": None,
                               "page": page_idx, "bbox": bbox, "section_path": ""})
                pages_with_text.add(page_idx)
            elif btype in ("equation", "interline_equation"):
                latex = _block_latex(blk)
                latex = latex.strip().strip("$").strip()
                if not latex:
                    continue
                blocks.append({"type": "formula", "text": latex, "latex": latex,
                               "page": page_idx, "bbox": bbox, "section_path": ""})
                pages_with_text.add(page_idx)
            elif btype == "table":
                entry = _table_entry(blk, page_idx, bbox, len(tables))
                if entry:
                    tables.append(entry)
                    pages_with_text.add(page_idx)
            elif btype == "image":
                entry = _figure_entry(blk, page_idx, bbox, len(figures), base)
                if entry:
                    figures.append(entry)
            else:  # text 及其他 → 正文段落
                text = _block_text(blk)
                if not text:
                    continue
                blocks.append({"type": "paragraph", "text": text, "latex": None,
                               "page": page_idx, "bbox": bbox, "section_path": ""})
                pages_with_text.add(page_idx)

    _merge_cross_page_tables(tables)

    for i, b in enumerate(blocks, 1):
        b["id"] = f"b{i}"
    for i, t in enumerate(tables, 1):
        t["id"] = f"t{i}"
    for i, f in enumerate(figures, 1):
        f["id"] = f"f{i}"

    # toc/章节回填：文本层存在时用 PyMuPDF 字号层级（层级准）；
    # 扫描件（无文本层）退化为标题块平铺 level=1
    toc: list[dict] = []
    arxiv_id = ""
    meta0: dict = {}
    doc = fitz.open(pdf_path)
    try:
        has_text = sum(len(p.get_text("text").strip()) for p in doc) > 50 * doc.page_count
        # 首页启发式（细粒度 P0）：标题/作者/arXiv id 的文本层兜底来源
        if doc.page_count:
            try:
                meta0 = _extract_meta(doc, [], _pymupdf_page_blocks(doc[0]))
            except Exception:  # noqa: BLE001 —— 启发式失败仅少兜底字段
                meta0 = {}
        if has_text:
            # arXiv id 从 PDF 首页文本层直接取（MinerU 把侧边横幅归入 discarded_blocks）
            from .pipeline import _ARXIV_ID
            m_arxiv = _ARXIV_ID.search(doc[0].get_text("text"))
            arxiv_id = (m_arxiv.group(1) + (m_arxiv.group(2) or "")) if m_arxiv else ""
            if use_pymupdf_toc:
                if page_offset:
                    # 子 PDF 批次：书签页码为相对值，手动 +offset；无书签回退字号层级
                    toc = []
                    try:
                        for lvl, title_b, page_b in doc.get_toc():
                            toc.append({"level": min(int(lvl), 3), "title": title_b.strip(),
                                        "page": max(int(page_b), 1) - 1 + page_offset})
                    except Exception:  # noqa: BLE001 —— 书签损坏则换字号树重建
                        toc = []
                if not toc:
                    pm_blocks: dict[int, list[dict]] = {}
                    for pageno in range(doc.page_count):
                        page = doc[pageno]
                        pw, ph = page.rect.width, page.rect.height
                        pb = []
                        for blk in page.get_text("dict").get("blocks", []):
                            if blk.get("type") != 0:
                                continue
                            lines = blk.get("lines", [])
                            text = "\n".join("".join(s["text"] for s in ln["spans"])
                                             for ln in lines).strip()
                            if not text:
                                continue
                            pb.append({"bbox": [blk["bbox"][0] / pw, blk["bbox"][1] / ph,
                                                blk["bbox"][2] / pw, blk["bbox"][3] / ph],
                                       "lines": lines, "text": text, "size": 10.0})
                        # 子 PDF 批次解析：toc 页码与块一致换算为文档绝对页码
                        pm_blocks[pageno + page_offset] = pb
                    toc = _build_toc_safe(doc, pm_blocks)
    finally:
        doc.close()
    if not toc:
        seen: set[str] = set()
        for b in blocks:
            if b["type"] == "heading" and b["text"] not in seen:
                seen.add(b["text"])
                toc.append({"level": 1, "title": b["text"], "page": b["page"]})

    blocks_by_page: dict[int, list[dict]] = {}
    for b in blocks:
        blocks_by_page.setdefault(b["page"], []).append(b)
    backfill_sections(blocks, toc, blocks_by_page)

    # References：_find_refs_start 定位（GPT-3 实证：MinerU 会把标题与首条目粘成单块
    # "References\n[ABC+16]Author…"，heading 精确匹配永远不中）→ _ref_block_texts 收集
    # （Appendix 边界截断 + 空行拼接：author-year 风格块边界=条目边界）
    from .pipeline import _find_refs_start, _ref_block_texts
    ri = _find_refs_start(blocks)
    ref_parts: list[str] = _ref_block_texts(blocks, ri) if ri >= 0 else []

    title = next((b["text"] for b in blocks if b["type"] == "heading"), "") \
        or meta0.get("title", "") or pdf_path.stem
    docir: dict[str, Any] = {
        "paper_id": pdf_path.stem,
        "meta": {"title": title,
                 "authors": meta0.get("authors", []),
                 "arxiv_id": arxiv_id or (meta0.get("arxiv_id") or ""),
                 "pub_date": "", "venue": "", "page_count": len(pages),
                 "file": pdf_path.name, "bbox_transform": transform},
        "toc": toc,
        "blocks": blocks,
        "tables": tables,
        "figures": figures,
        "references": _parse_references("\n\n".join(ref_parts)) if ref_parts else [],
    }
    _mark_appendix(toc, docir["meta"], blocks=blocks)
    return docir


def _build_toc_safe(doc: fitz.Document, blocks_by_page: dict[int, list[dict]]) -> list[dict]:
    from .pipeline import _build_toc
    return _build_toc(doc, blocks_by_page)


def _norm_bbox(bbox: list[float], pw: float, ph: float, transform: str) -> list[float]:
    x0, y0, x1, y1 = bbox
    if transform == "flip":
        y0, y1 = ph - y1, ph - y0
    return [round(max(0.0, min(1.0, x0 / pw)), 4), round(max(0.0, min(1.0, y0 / ph)), 4),
            round(max(0.0, min(1.0, x1 / pw)), 4), round(max(0.0, min(1.0, y1 / ph)), 4)]


def _is_ascii_alnum(ch: str) -> bool:
    return bool(ch) and ch.isascii() and ch.isalnum()


def _join_line_spans(pieces: list[str]) -> str:
    """拼接一行 span：仅在行内公式边界按需补空格（避免 video$x$from 粘连与 $a$$b$ 定界符撞车），
    普通文本 span 之间保持原样拼接（不破坏粗斜体拆开的单词）。"""
    out: list[str] = []
    for piece in pieces:
        if not piece:
            continue
        if out:
            prev_piece = out[-1]
            prev_ch, cur_ch = prev_piece[-1], piece[0]
            if not prev_ch.isspace() and not cur_ch.isspace():
                prev_math = prev_piece.endswith("$")
                cur_math = cur_ch == "$"
                if ((prev_math and (cur_math or _is_ascii_alnum(cur_ch)))
                        or (cur_math and _is_ascii_alnum(prev_ch))):
                    out.append(" ")
        out.append(piece)
    line = "".join(out).strip()
    # 标点前的多余空格只在非公式片段里清理（不动 $...$ 内部 LaTeX 排版空格）
    cleaned: list[str] = []
    for seg in re.split(r"(\$[^$]+\$)", line):
        if len(seg) > 2 and seg.startswith("$") and seg.endswith("$"):
            cleaned.append(seg)
        else:
            cleaned.append(re.sub(r"[ \t]+([,:;.!?)\]}])", r"\1", seg))
    return "".join(cleaned).strip()


def _block_text(blk: dict) -> str:
    """块内文本：行按 \n 连接，行内公式 span 用 $...$ 内嵌。

    MinerU 2.x 行内公式常放在 content（无 latex 字段，与 interline_equation 一致），
    因此 latex 优先、content 兜底，并压成单行非空 TeX 后再包 $...$。
    """
    lines: list[str] = []
    for ln in blk.get("lines") or []:
        pieces: list[str] = []
        for sp in ln.get("spans") or []:
            if sp.get("type") == "inline_equation":
                tex = str(sp.get("latex") or sp.get("content") or "").strip()
                tex = re.sub(r"\s+", " ", tex.strip("$").strip()).strip()
                if tex:
                    pieces.append(f"${tex}$")
            else:
                pieces.append(str(sp.get("content") or ""))
        line = _join_line_spans(pieces)
        if line:
            lines.append(line)
    return "\n".join(lines)


def _block_latex(blk: dict) -> str:
    for ln in blk.get("lines") or []:
        for sp in ln.get("spans") or []:
            if sp.get("latex"):
                return str(sp["latex"])
            if sp.get("type") == "interline_equation" and sp.get("content"):
                return str(sp["content"])
    return ""


def _subblock_texts(blk: dict, kind: str) -> list[str]:
    """MinerU 表格/图片块的 caption 子块文本。"""
    out: list[str] = []
    for sub in blk.get("blocks") or []:
        if sub.get("type") == kind:
            t = _block_text(sub)
            if t:
                out.append(t)
    return out


def _cap_caption(text: str, limit: int = 200) -> str:
    """图注/表题截断：若截点落在 $...$ 内部则退到该公式开 $ 前，避免留下半个未闭合 $。"""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    last_dollar = cut.rfind("$")
    if last_dollar >= 0 and cut.count("$") % 2 == 1:
        cut = cut[:last_dollar]
    return cut.rstrip()


def _table_entry(blk: dict, page_idx: int, bbox: list[float], seq: int) -> dict | None:
    """表格块 → tables[]：html → markdown + headers/rows。"""
    html = ""
    for ln in blk.get("lines") or []:
        for sp in ln.get("spans") or []:
            if sp.get("html"):
                html = sp["html"]
                break
        if html:
            break
    if not html:
        for sub in blk.get("blocks") or []:
            for ln in sub.get("lines") or []:
                for sp in ln.get("spans") or []:
                    if sp.get("html"):
                        html = sp["html"]
                        break
                if html:
                    break
            if html:
                break
    if not html:
        return None
    headers, rows = html_table_to_rows(html)
    md = table_to_md([headers] + rows) if headers else ""
    if not md:
        return None
    caption = _cap_caption("；".join(_subblock_texts(blk, "table_caption")), 200)
    mnum = re.search(r"(?:table|表)\s*(\d+)", caption, re.IGNORECASE)
    return {"page": page_idx, "bbox": bbox, "markdown": md, "html": html[:8000],
            **({"headers": headers, "rows": rows} if headers else {}),
            **({"title": caption} if caption else {}),
            **({"number": int(mnum.group(1))} if mnum else {})}


def _figure_entry(blk: dict, page_idx: int, bbox: list[float], seq: int,
                  base_dir: Path | None = None) -> dict | None:
    """图片块 → figures[]：caption 关联 + img_path（相对 auto 目录 → 绝对，供端点与 reader）。"""
    img_path = ""
    for sub in blk.get("blocks") or []:
        for ln in sub.get("lines") or []:
            for sp in ln.get("spans") or []:
                if sp.get("type") == "image" and sp.get("image_path"):
                    img_path = sp["image_path"]
                    break
    caption = _cap_caption("；".join(_subblock_texts(blk, "image_caption")), 200)
    if not caption and not img_path:
        return None
    entry = {"page": page_idx, "bbox": bbox, "caption": caption}
    if img_path:
        p = Path(img_path)
        if base_dir and not p.is_absolute():
            # 2.5.4 实测：middle.json 里是裸文件名，裁图实际在 auto/images/ 下
            p = base_dir / p if (base_dir / p).exists() else base_dir / "images" / p
        entry["image_path"] = str(p)
    return entry


# ---------- bbox 标定（ADR-001：docs/05 D0 卡点2「地脚螺栓」） ----------

def _calibrate(pages: list[dict], pdf_path: Path, page_offset: int) -> str:
    """抽一个文本层页，比较 MinerU 文本块与 PyMuPDF 文本块的平均 IoU。

    返回应使用的坐标变换："none" 或 "flip"（y 轴翻转）。无文本层页 → "none"。
    page_offset 参数仅为调用方签名兼容保留：标定一律按段内页号（pdf_path 即本次
    middle.json 对应的段 PDF），不参与页定位。
    """
    doc = fitz.open(pdf_path)
    try:
        for page in pages[:3]:
            page_idx = int(page.get("page_idx", 0))
            if page_idx >= doc.page_count:
                continue
            # pdf_path 即本次 middle.json 对应的（段）PDF：标定按段内页号取页——
            # 旧实现 doc[page_idx + page_offset] 在批切页第 2 段起越界（IndexError
            # 被调用方 except 吞掉 → 标定恒 none，需 y 翻转的环境高亮框全错位）
            pym = doc[page_idx]
            pw, ph = page.get("page_size") or (pym.rect.width, pym.rect.height)
            pw, ph = float(pw) or 1.0, float(ph) or 1.0
            pm_rects = []
            for blk in pym.get_text("dict").get("blocks", []):
                if blk.get("type") != 0 or not blk.get("lines"):
                    continue
                pm_rects.append(blk["bbox"])
            if not pm_rects:
                continue
            mu_rects = [b.get("bbox") for p in pages if int(p.get("page_idx", 0)) == page_idx
                        for b in (p.get("preproc_blocks") or [])
                        if b.get("type") in ("text", "title") and b.get("bbox")]
            if not mu_rects:
                continue
            iou_none = _mean_iou(mu_rects, pm_rects)
            flipped = [[b[0], ph - b[3], b[2], ph - b[1]] for b in mu_rects]
            iou_flip = _mean_iou(flipped, pm_rects)
            return "flip" if iou_flip > iou_none and iou_flip > 0.5 else "none"
        return "none"
    finally:
        doc.close()


def _mean_iou(rects_a: list[list[float]], rects_b: list[float]) -> float:
    """A 中每块取与 B 的最大 IoU 再平均（抽样 ≤40 块控制耗时）。"""
    ious = []
    for a in rects_a[:40]:
        best = 0.0
        for b in rects_b[:80]:
            best = max(best, _iou(a, b))
        ious.append(best)
    return sum(ious) / len(ious) if ious else 0.0


def _iou(a: list[float], b: list[float]) -> float:
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    area_a = (a[2] - a[0]) * (a[3] - a[1])
    area_b = (b[2] - b[0]) * (b[3] - b[1])
    return inter / max(area_a + area_b - inter, 1e-9)
