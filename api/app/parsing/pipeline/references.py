"""References 三通道切分与条目解析（R8 自 pipeline.py 逐字迁出）。"""

from __future__ import annotations

import re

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

def _authoryear_cuts(seg: str) -> list[int]:
    """段内"作者-年份头"位置（author-year 风格新条目候选起点）。

    用于字母键被 MinerU LaTeX 化后整节粘连的形态（Scaling Laws 实证）：
    字面 `[ABC+18]` 键 + "Name Name… 2018." 作者头 + LaTeX 化键闭合 `]` 后跟
    人名 三通道定位；venue 词开头/超长人名串一律不切；作者头前置必须为句点/`]`
    （上一条目结束符）或段首——人名串跨行断开（"Jakob\nUszkoreit"）经空白折叠后
    与句中无异，空格前置放行会把单条目从人名中间劈开（BERT 实证 73>58 过切根因）。
    LaTeX 化键形态（ACM 风格，年份在键内，正文无 author-year 头）：键被 MinerU
    转成 `\\mathrm{HCC^{+}}1 8`，仅 `]` 后跟大写人名可定位条目起点。"""
    cuts = {m.start() for m in _REF_ALPHA_KEY.finditer(seg)}
    literal_ends = {m.end() for m in _REF_ALPHA_KEY.finditer(seg)}
    for m in _AUTHOR_YEAR_HEAD.finditer(seg):
        name = m.group("name").strip()
        first = re.split(r"[\s,]+", name)[0].lower()
        if first in _VENUE_OPENERS or len(name) > 90:
            continue
        if m.start() > 0 and seg[m.start() - 1] not in ".]":
            continue
        cuts.add(m.start())
    for m in re.finditer(r"\](?=[A-Z][a-z])", seg):
        j = m.end()
        if j in literal_ends:      # 字面键自己的 `]`：交给键起点切分，避免键被劈成孤儿段
            continue
        if ", " in seg[j:j + 70] and "." in seg[j:j + 120]:
            cuts.add(j)
    # Round5 第四通道：**年份在尾**的 author-year 形态（ICLR/CoRR 列表式，Reformer
    # 实证）——条目以 "标题. venue, (19|20)xx. URL http…." 结束，下一条以
    # "First Last, First Last, …" 大写人名串开头。上一通道要求人名后跟年份，此形态
    # 年份在条目尾必漏切（Reformer 24/≈50）。
    # 形态签名门：段内含 "URL http"/"CoRR, abs/" 才启用（该样式每条 arXiv 条目带
    # URL 行）——教材/会议风格（UDL 短条目、数字编号论文的无编号残段）不含此签名，
    # 首轮无门实测 UDL 245→111、Attention/PreLN 副本 +25~+54 过切。
    # 其余守卫：头两词均首字母大写（人名串形态）；首词非 venue/句首停用词；60 字符内
    # 有作者逗号；与上一保留切点间距 ≥120（条目长度下限）。
    if (re.search(r"URL\s*https?://|CoRR,\s*abs/", seg)
            or re.search(r"\(\s*(?:19|20)\d{2}[a-z]?\s*\)\.\s+[A-Z][a-z]+,\s*[A-Z]\.", seg)
            # Round6 第三门：链式年份密度（ACL 风格 "…In ACL, 4171-4186.（URL 少量或缺席）"
            # Authors (year). 链——BART 实证 4 URL 只开 4 个 seg，34/49 欠切）
            or len(re.findall(r"\(\s*(?:19|20)\d{2}[a-z]?\s*\)\.", seg)) >= 2):
        # 形态签名门（满足其一）：URL/CoRR 列表式（Reformer），或 APA 书目式
        # "(2016b). Surname, I." —— UDL 教材书目（Round5：旧存储的 245 条实为
        # 序言散文假阳性，真 Bibliography 区域切分后仅 59 条即缺此头型）
        _HEAD_WORDS = {"the", "a", "an", "we", "our", "this", "these", "it", "for", "as",
                       "at", "to", "of", "on", "in", "see", "note", "table", "figure"}
        cand: list[int] = []
        # 尾锚两种：年份句点（ICLR/CoRR）或页码段句点（ACL："... In ACL, 4171-4186.（URL…）"）
        _TAIL = (r"(?:(?:19|20)\d{2}[a-z]?[\).]?\.|(?:pp?\.)?\s*\d{1,4}[-–]\d{1,4}\)?\.)\s*"
                 r"(?:(?:URL|https?://|doi:|arxiv)[:\s]?\S+\s*)?\s*")
        for m in re.finditer(_TAIL, seg):
            j = m.end()
            head = seg[j:j + 60]
            # 头型二选一：Given Family, Given …（Cap cap）或 Surname, I.（APA）
            if not (re.match(r"[A-Z][a-z][\w\-'’]*\s+[A-Z][a-z][\w\-'’]*", head)
                    or re.match(r"[A-Z][a-z][\w\-'’]+,\s*[A-Z]\.\s", head)):
                continue
            first = re.split(r"[\s,]+", head)[0].lower()
            if first in _VENUE_OPENERS or first in _HEAD_WORDS:
                continue
            if ", " not in head:
                continue
            cand.append(j)
        last_kept = -10_000
        for j in sorted(cand):
            if j - last_kept < 120:
                continue
            cuts.add(j)
            last_kept = j
    return sorted(c for c in cuts if c > 0)


def _split_ref_items(ref_text: str) -> list[tuple[int, str]]:
    """条目切分：`[n]` 标记（行首或行内皆可）即新条目起点，编号须递增。
    编号回退（如 "[5] A cited [3] B" 中的 `[3]`）视为条目内引用文本并入当前条目。
    无 `[n]` 编号（author-year/字母键风格）走块边界 + 作者-年份头切分兜底。"""
    parts = _REF_MARKER.split(ref_text)
    items: list[tuple[int, str]] = []
    for i in range(1, len(parts) - 1, 2):
        idx, seg = int(parts[i]), re.sub(r"\s+", " ", parts[i + 1]).strip()
        if not seg:
            continue
        if items and idx <= items[-1][0]:
            prev_idx, prev = items[-1]
            items[-1] = (prev_idx, f"{prev} [{idx}] {seg}".strip())
            continue
        items.append((idx, seg))
    if not items:
        # author-year 风格：块边界（空行）切段 → ① 续段（小写/"and"/短块）并回
        # 上一条——先合并再过滤，否则 <30 字符的尾段碎片会整段丢失（UDL 实证）；
        # ② 段内作者-年份头再切分（LaTeX 化字母键粘连形态）
        segs: list[str] = []
        for s in (re.sub(r"\s+", " ", seg.strip())
                  for seg in re.split(r"\n\s*\n", ref_text)):
            if not s:
                continue
            if segs and (s[:1].islower() or s[:4].lower() == "and " or len(s) < 25):
                segs[-1] += " " + s
            else:
                segs.append(s)
        pieces: list[str] = []
        for s in segs:
            cuts = [0] + _authoryear_cuts(s)
            for a, b in zip(cuts, cuts[1:] + [len(s)]):
                piece = s[a:b].strip(" ,;")
                if len(piece) >= 25:
                    pieces.append(piece)
        items = list(enumerate(pieces, 1))
    return items


def _strip_meta_tail(text: str) -> str:
    """条目尾段清洗：去 arXiv 标识/DOI/年份等元数据残片，剩载体名。"""
    text = re.sub(r"arxiv[:\s]*[\dxv\.\-]+", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"10\.\d{4,9}/[\w.\-/:]+", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"\(?((19|20)\d{2})\)?", " ", text)
    return re.sub(r"\s+", " ", text).strip(" ,.;:")


def _ref_block_texts(blocks: list[dict], start: int) -> list[str]:
    """References 标题后的正文块文本序列（三引擎共享）。

    Phase 0 关键点：① 块间由调用方以空行拼接——author-year 风格（BERT/ACL 系）
    条目无 `[n]` 编号，一个段落块即一条条目，块边界=条目边界，旧 `"\n"` 拼接
    使空行兜底失效是"整节 1 条巨块"的另一半根因；② 到 Appendix 边界截断，
    防附录正文混入条目；③ 跳过空块（页眉脚残片）。"""
    out: list[str] = []
    for b in blocks[start + 1:]:
        t = (b.get("text") or "").strip()
        if b.get("type") == "heading" and (_APPENDIX_HEAD.match(t) or _BACKMATTER_HEAD.match(t)):
            break
        if t:
            out.append(t)
    return out


def _ref_year(raw: str, arxiv_match: re.Match | None) -> int:
    """参考文献年份（时序生态第 1 步，修复「arXiv 编号被当年份」误解析）。

    - 有 arXiv 编号（`arxiv[:…]` 前缀形态，_ARXIV_ID）：新制编号 YYMM.NNNNN 的
      前两位即年份后两位——`1907.11692` 是 2019 年的 RoBERTa，旧正则会把编号
      首段 "1907" 记成 1907 年；
    - 无编号：剔除**全部编号形态**（评审 E1：带/不带前缀、arxiv.org/abs|pdf、
      "ArXiv, abs/2004.04012"；老式 "cs/0703100" 无点号不匹配、不误伤）与 DOI
      片段后，取**最后一个**落在 1900…明年 的年份（下界 1900：1953 年 Taylor
      Cloze 等经典文献是真实年份，此前 1990 下界把它们丢了；学术引用条目年份
      惯例在尾部，取最后避免条目内提及的旧文献年份抢先）；
    - 都不满足记 0（未知；时序语义里未知按未知处理，绝不猜入库年）。
    """
    if arxiv_match:
        return 2000 + int(arxiv_match.group(1)[:2])
    import datetime
    max_year = datetime.date.today().year + 1
    cleaned = _DOI.sub(" ", _ARXIV_ANY.sub(" ", raw))
    cleaned = _PAGE_RANGE.sub(" ", cleaned)
    years = [int(m.group(0)) for m in re.finditer(r"(?<!\d)(?:19|20)\d{2}(?!\d)", cleaned)]
    years = [y for y in years if 1900 <= y <= max_year]
    return years[-1] if years else 0


_HYPHEN_BREAK = re.compile(r"(?<=[A-Za-z])-\s+(?=[a-z])")


def normalize_reference(entry: dict) -> dict:
    """参考文献字段断词归一（深挖工程 1a.1，纯函数）。

    `im- age` / `ap- proach` 类断词残留合并（`字母- 空格或换行 小写` → 直接拼接）；
    `raw` 保持原样只归一空白。合并留下的硬连字符问题（`self-supervised` 被写成
    `selfsupervised`）由 1a.4 外部回填纠正——匹配不受影响（1a.3 归一键去掉所有
    非字母数字字符）。返回新 dict，不改入参；title_norm 按合并后标题重算。"""
    def _merge(t: str) -> str:
        t = re.sub(r"\s+", " ", (t or "").strip())
        prev = None
        while prev != t:
            prev = t
            t = _HYPHEN_BREAK.sub("", t)
        return t
    out = dict(entry)
    for k in ("title", "authors", "venue"):
        out[k] = _merge(entry.get(k) or "")
    out["raw"] = re.sub(r"\s+", " ", (entry.get("raw") or "").strip())
    out["title_norm"] = re.sub(r"\s+", " ",
                               re.sub(r"[^\w\s]", "", out["title"].lower())).strip()
    return out


def _title_candidates(merged: list[str]) -> list[str]:
    """标题候选段（1a.1 护栏，纯函数）：
    ① 像作者串的段（≥3 个逗号分隔大写开头词且含 and）不取；
    ② 纯年份段不取；In/Proceedings/arXiv/CoRR 开头的载体段不取；
    ③ 优先取年份之后的段（"Authors (2019). Title. In …" 风格），同优先级取更长。"""
    from ...rag.citation_match import looks_like_authors
    cands: list[tuple[int, int, str]] = []
    seen_year = False
    for i, s in enumerate(merged):
        st = s.strip()
        if re.fullmatch(r"\(?\d{4}\)?", st):
            seen_year = True
            continue
        if i == 0 or i == len(merged) - 1:
            continue
        if looks_like_authors(st):
            continue
        if re.match(r"^(?:In|Proceedings|arXiv|CoRR|Advances)\b", st, re.IGNORECASE):
            continue
        cands.append((0 if seen_year else 1, -len(st), st))
    cands.sort()
    return [s for _, _, s in cands]


def _parse_references(ref_text: str) -> list[dict]:
    """References 切分 + 字段抽取。

    Phase 0 升级：① `[n]` 任意位置切分（合并巨块根因修复）；② 单条 > 3×中位长
    打 anomaly 标记（脏块可被质量指标暴露，不再假阳性满分）；③ 抽 authors
    （title 前段作者跨度）/venue（尾段载体名清洗）/title_norm（归一标题，供
    图谱匹配与写作 References 白名单去重）。year 走 `_ref_year`（arXiv 编号
    定年优先，误解析修复见该函数 docstring）。
    """
    items = _split_ref_items(ref_text)
    lengths = sorted(len(s) for _, s in items)
    med = lengths[len(lengths) // 2] if lengths else 0

    out = []
    for idx, raw in items:
        raw = re.sub(r"\s+", " ", raw).strip()
        m = _ARXIV_ID.search(raw)
        doi = _DOI.search(raw)
        # 标题稳健化（P0 + 深挖工程 1a.1 护栏）：". " 切段后长度<4 的碎段（缩写名
        # "Y."/"Le" 类）并回前段；候选段过 _title_candidates 护栏（作者串/纯年份/
        # 载体段不取，优先年份之后的段）；不足 8 字回退 raw 前 120 字
        segs = [s.strip() for s in raw.split(". ") if s.strip()]
        merged: list[str] = []
        for s in segs:
            if len(s) < 4 and merged:
                merged[-1] += ". " + s
            else:
                merged.append(s)
        title = ""
        cands = _title_candidates(merged)
        if cands:
            title = cands[0]
        elif len(merged) == 2:
            title = merged[1]
        if len(title) < 8:
            title = raw[:120]
        # 作者 = title 前段（学术引用惯例作者在首位）；超长截断标注 et al.
        authors = merged[0].strip(" ,;") if len(merged) >= 2 else ""
        if len(authors) > 180:
            authors = authors[:180].rstrip(" ,;") + " et al."
        # 载体 = 尾段去元数据后（期刊/会议名线索）；清洗后仍超长视为未抽出
        venue = _strip_meta_tail(merged[-1]) if len(merged) >= 3 else ""
        if not (8 <= len(venue) <= 120):
            venue = ""
        entry = {"index": idx, "raw": raw[:500],
                 "title": title[:200],
                 "title_norm": "",
                 "authors": authors[:200],
                 "venue": venue,
                 "arxiv_id": (m.group(1) + (m.group(2) or "")) if m else "",
                 "doi": doi.group(0) if doi else "",
                 "year": _ref_year(raw, m),
                 "anomaly": bool(len(raw) > max(_REF_ANOMALY_RATIO * med, 400))}
        # 深挖工程 1a.1：新入库条目统一走断词归一（已入库的由 rebuild_references 套用）
        normed = normalize_reference(entry)
        normed["title_norm"] = normed["title_norm"][:200]
        out.append(normed)
    return out
