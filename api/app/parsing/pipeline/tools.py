"""DocIR 工具件（R8 自 pipeline.py 逐字迁出）：标题归一/附录标记/哈希/文本层探测。"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

import fitz  # PyMuPDF

# ---------- 工具 ----------

_REF_HEAD = re.compile(r"^\s*(references|bibliography|参考文献)\s*$", re.IGNORECASE)
_REF_ITEM_LINE = re.compile(r"^\[\d{1,3}\]")
# Phase 0 修复：`[n]` 标记在条目内任意位置出现也应切分——MinerU/PDF 引擎常把
# References 整节并成单个段落块，行内 `[2]`、`[3]` 不在行首，旧行首状态机把全部
# 内容折进第 1 条（BERT/PreLN/GPT-2 references=1 脏巨块实证根因）。
_REF_MARKER = re.compile(r"\[(\d{1,3})\]")
# 字母键引用风格：[ACDE12]/[HCC+18]（Scaling Laws 等采用；MinerU 常把含 ^{+} 的键
# 误转成 LaTeX 公式，字面形态只余一部分——字面键 + 作者-年份头双通道切分兜底）
_REF_ALPHA_KEY = re.compile(r"\[[A-Za-z][A-Za-z+&]{1,9}\d{2,4}\]")
_AUTHOR_YEAR_HEAD = re.compile(
    r"(?P<name>[A-Z][\w\-'’]*(?:[,\s]+(?:and\s+)?[A-Z][\w\-'’]*){0,9})[.,]?\s*"
    r"\(?((19|20)\d{2}[a-z]?)\)?\.")
# 作者-年份头守卫：载体短语开头（"In Proceedings…, 2018."）不是作者头，误切会
# 把上一条的 venue 尾巴切成新条目
_VENUE_OPENERS = {"in", "proceedings", "advances", "journal", "conference", "international",
                  "annual", "ieee", "acm", "nature", "science", "arxiv", "transactions",
                  "computational", "physical", "review", "reviews", "neurips", "icml",
                  "iclr", "cvpr", "acl", "emnlp", "naacl", "foundations", "trends"}
_REF_ANOMALY_RATIO = 4.0  # 单条长度 > max(4×中位, 400字) → anomaly（脏块暴露，降噪声）
_ARXIV_ID = re.compile(r"arxiv[:\s]*(\d{4}\.\d{4,5})(v\d+)?", re.IGNORECASE)
# 评审 E1：年份扫描前剔除**全部** arXiv 编号形态——带或不带前缀（"arXiv:1907.11692"
# / "ArXiv, abs/2004.04012"）、arxiv.org/abs|pdf/…、带 vN；裸编号也剥（无前缀形态
# 同样会被当成年份）。老式 cs/0703100 无点号不匹配，不影响年份扫描。
# 第一种形态容许编号点号后断行/空格（"…/abs/1905. 11946" URL 换行残片——
# 不剥则 "1905" 落在真实年份之后被当「最后一个年份」误选）。
_ARXIV_ANY = re.compile(
    r"(?:arxiv\.org/(?:abs|pdf)/|abs/)\s*\d{4}\.\s?\d{4,5}(?:v\d+)?\b"
    r"|(?:arxiv\s*[:\s,]*\s*(?:abs/)?|eprint\s*:?\s*)?\b\d{4}\.\d{4,5}(?:v\d+)?\b",
    re.IGNORECASE)
# 页码区间剔除（评审 E2 门禁 1901–1912=0 的根因修复）：起点非年份形态的
# "1877– 1901" 型页码范围——起点是 1–3 位数字或 18xx；起点本身是年份形态
# （如 2019–2021）的年份区间不动。
_PAGE_RANGE = re.compile(r"\b(?:\d{1,3}|1[0-8]\d{2})\s*[–—-]\s*(?:19|20)\d{2}\b")
_DOI = re.compile(r"10\.\d{4,9}/[\w.\-/:]+", re.IGNORECASE)
_APPENDIX_HEAD = re.compile(r"^(?:[a-zA-Z]\s+)?(appendices|appendix|附录|附錄)\b", re.IGNORECASE)
_BACKMATTER_HEAD = re.compile(r"^(index|notation|glossary|acknowledg|author index|subject index)", re.IGNORECASE)
_TABLE_CAPTION = re.compile(r"(?:table|表)\s*(\d+)", re.IGNORECASE)


def _norm_title(t: str) -> str:
    """标题归一（空白折叠 + casefold）：跨引擎 toc 标题与块文本比较的统一口径。"""
    return re.sub(r"\s+", " ", (t or "")).strip().casefold()


_LEAD_NUM = re.compile(r"^(?:\d+(?:\.\d+)*|[ivxlcdm]+\.)\s+", re.IGNORECASE)


def _title_match(block_text: str, toc_title: str) -> bool:
    """标题匹配降级链：归一化全等 → 剥前导节编号相等。
    v7 实证：字号树 toc 标题常无节编号（"Introduction"），块文本带编号
    （"1 Introduction"）——剥编号兜底后 heading 命中率从 0.09 回升。"""
    na, nb = _norm_title(block_text), _norm_title(toc_title)
    if na == nb:
        return True
    return bool(na) and _LEAD_NUM.sub("", na, count=1) == _LEAD_NUM.sub("", nb, count=1)


def _mark_appendix(toc: list[dict], meta: dict,
                   blocks: list[dict] | None = None) -> None:
    """附录结构化：Appendix/附录（含 "A Appendix"/"Appendix A" 前缀编号形态）起的
    toc 条目打标 + meta.appendix 汇总；blocks 提供时给起始页之后的块打标。"""
    idx = next((i for i, t in enumerate(toc)
                if _APPENDIX_HEAD.match(_norm_title((t.get("title") or "").strip()))), None)
    if idx is None:
        return
    appendix_toc = toc[idx:]
    for t in appendix_toc:
        t["appendix"] = True
    start = appendix_toc[0].get("page")
    meta["appendix"] = {"start_page": start,
                        "sections": [t.get("title", "") for t in appendix_toc]}
    if blocks is not None and start is not None:
        for b in blocks:
            if b.get("page", 0) >= start:
                b["appendix"] = True


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _has_text_layer(doc: fitz.Document) -> bool:
    """文本层检测：前 5 页平均字符密度过低 → 视为扫描件（走困难路径，MVP 先标记）。"""
    if doc.page_count == 0:
        return False
    sample = min(5, doc.page_count)
    chars = sum(len(doc[i].get_text("text").strip()) for i in range(sample))
    return chars / sample >= 80  # 每页至少 ~80 字符
