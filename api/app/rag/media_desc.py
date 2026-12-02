"""图描述与公式读法生成（深挖工程 3.2/3.4）：LLM 生成 + 表缓存 + 幂等续跑。

- ensure_figure_descs(paper_id, docir)：缺图描述的生成（关思考；figure_key =
  sha1(paper_id, figure_id, 图片字节哈希)——图片变了自动重算）；VLM 通道无裁图
  （image_path 缺失）的图只索引图注、不做描述（3.1 如实注明）。
- ensure_formula_reads(paper_id, docir)：缺公式读法的生成（一句话、禁止引入数字，
  护栏校验不过则不落读法）。
两者都按表缓存幂等（UNIQUE(paper_id, …) upsert），可中断续跑；返回
(新增, 跳过, 护栏丢弃)。figure_descs/formula_reads 只进索引（index_extra/描述行），
展示文本不变。
"""
from __future__ import annotations

import hashlib
import re

from .. import db
from ..llm.prompts import resolve as _resolve
from ..llm.schemas import FormulaRead
from .chunking import chunk_context_guard

_DESC_PROMPT = (
    "请描述这张论文插图（图类型、模块与变量关系；数值清晰可辨时才读数）。\n"
    "<caption>{caption}</caption>\n<figure>（见图）</figure>"
)
_READ_PROMPT = (
    "请给下面的公式写一句中文读法（≤40 字，禁止引入数字）。\n"
    "<latex>{latex}</latex>\n<context>{context}</context>"
)


def figure_key(paper_id: str, figure_id: str, image_bytes: bytes) -> str:
    return hashlib.sha1(
        (paper_id + "|" + figure_id + "|" + hashlib.sha1(image_bytes).hexdigest()
         ).encode("utf-8")).hexdigest()


def formula_block_key(latex: str, prompt_version: str) -> str:
    return hashlib.sha1((latex or "").encode("utf-8") + b"|" + prompt_version.encode()).hexdigest()


def ensure_figure_descs(paper_id: str, docir: dict) -> tuple[int, int, int]:
    """生成缺失的图描述。返回 (新增, 跳过已有, 无图/无裁图跳过)。"""
    from ..llm import client as llm
    from ..llm.vision import vlm_chat

    system, pv = _resolve("media", "system_figure_desc",
                          "你是学术论文插图描述器，输出 JSON：{\"desc\":\"...\",\"type\":\"...\"}。")
    figs = docir.get("figures") or []
    if not figs or not llm.available():
        return 0, 0, len(figs)
    have = {r["figure_id"]: dict(r) for r in db.query(
        "SELECT figure_id, figure_key, descr FROM figure_descs WHERE paper_id=?", (paper_id,))}
    added = skipped = nocrop = 0
    for f in figs:
        fid = f.get("id") or ""
        path = f.get("image_path") or ""
        try:
            with open(path, "rb") as fh:
                data = fh.read() if path else b""
        except OSError:
            data = b""
        if not data:
            nocrop += 1     # VLM 通道无裁图：只索引图注、不做描述（3.1）
            continue
        key = figure_key(paper_id, fid, data)
        old = have.get(fid)
        if old and old.get("figure_key") == key and (old.get("descr") or old.get("desc") or ""):
            skipped += 1
            continue
        try:
            img = _png_bytes(data, path)
            out = vlm_chat(_DESC_PROMPT.format(caption=(f.get("caption") or "")[:300]), [img],
                           module="figure_desc", audit_prompt=fid, system=system,
                           thinking="disabled", max_tokens=600)
        except Exception:  # noqa: BLE001 —— 单图失败不拖垮整批
            out = None
        if not out:
            continue
        parsed = _parse_json(out)
        desc = (parsed or {}).get("desc") or out[:400]
        fig_type = (parsed or {}).get("type") or ""
        text = (f"[{fig_type}] " if fig_type else "") + desc
        has_readout = int(bool(re.search(r"\d", desc)))
        with db.tx() as c:
            c.execute(
                "INSERT INTO figure_descs(figure_key, paper_id, figure_id, model, "
                "prompt_version, descr, has_readout, created_at) VALUES(?,?,?,?,?,?,?,?)"
                " ON CONFLICT(paper_id, figure_id) DO UPDATE SET "
                "figure_key=excluded.figure_key, descr=excluded.descr, "
                "has_readout=excluded.has_readout, prompt_version=excluded.prompt_version",
                (key, paper_id, fid, "", pv, text, has_readout, db.now()))
        added += 1
    return added, skipped, nocrop


def ensure_formula_reads(paper_id: str, docir: dict) -> tuple[int, int, int]:
    """生成缺失的公式读法。返回 (新增, 跳过已有, 护栏丢弃/失败)。"""
    from ..llm import client as llm

    system, pv = _resolve("media", "system_formula_read",
                          "你是公式读法生成器，输出 JSON：{\"reading\":\"一句话\"}。")
    blocks = [b for b in docir.get("blocks") or []
              if (b.get("latex") or "").strip().lower() not in ("", "none")]
    if not blocks or not llm.available():
        return 0, 0, len(blocks)
    have = {r["block_id"] for r in db.query(
        "SELECT block_id FROM formula_reads WHERE paper_id=?", (paper_id,))}
    added = skipped = dropped = 0
    for b in blocks:
        bid = b.get("id") or ""
        if bid in have:
            skipped += 1
            continue
        latex = (b.get("latex") or "").strip()
        user = _READ_PROMPT.format(latex=latex[:1500], context=(b.get("text") or "")[:600])
        data = llm.chat_json_validated(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            FormulaRead, retries=1, module="formula_read", audit_prompt=bid,
            prompt_version=pv, temperature=0.0, thinking="disabled")
        reading = (data or {}).get("reading") or ""
        kept, guard = chunk_context_guard(reading, latex + " " + (b.get("text") or ""))
        if guard or not kept:
            dropped += 1
            continue
        with db.tx() as c:
            c.execute(
                "INSERT INTO formula_reads(block_key, paper_id, block_id, model, "
                "prompt_version, reading, created_at) VALUES(?,?,?,?,?,?,?)"
                " ON CONFLICT(paper_id, block_id) DO UPDATE SET reading=excluded.reading",
                (formula_block_key(latex, pv), paper_id, bid, "", pv, kept, db.now()))
        added += 1
    return added, skipped, dropped


def _png_bytes(data: bytes, path: str) -> bytes:
    """非 PNG 转 PNG（vlm_chat 只收 PNG 字节）；已是 PNG 原样。"""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return data
    try:
        import io

        from PIL import Image
        im = Image.open(io.BytesIO(data))
        buf = io.BytesIO()
        im.convert("RGB").save(buf, format="PNG")
        return buf.getvalue()
    except Exception:  # noqa: BLE001 —— 转换失败按原字节试（探测实测 PNG 需求）
        return data


def _parse_json(text: str) -> dict | None:
    from ..llm.client import parse_json
    return parse_json(text or "")
