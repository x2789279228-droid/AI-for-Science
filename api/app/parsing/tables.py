"""表格解析共享工具（pipeline / tools / vlm_engine / mineru_engine 共用）。

- parse_md_table：GFM 管道表格 → (headers, rows)（原 tools._parse_md_table）
- table_to_md：单元格矩阵 → GFM（原 pipeline._table_to_md）
- html_table_to_rows：MinerU 表格 HTML → (headers, rows)（std lib HTMLParser，零依赖）
"""
from __future__ import annotations

import itertools
import re
from html.parser import HTMLParser

_MD_SEP_RE = re.compile(r"^:?-{2,}:?$")


def parse_md_table(md: str) -> tuple[list[str], list[list[str]]]:
    """解析 Markdown 管道表格 → (headers, rows)；跳过分隔行；不足两行视为无效。"""
    lines = [l.strip() for l in (md or "").splitlines() if l.strip().startswith("|")]
    rows: list[list[str]] = []
    for l in lines:
        cells = [c.strip() for c in l.strip("|").split("|")]
        if cells and all(_MD_SEP_RE.match(c) for c in cells if c):
            continue  # |---|---| 分隔行
        rows.append(cells)
    if len(rows) < 2:
        return [], []
    return rows[0], rows[1:]


def table_to_md(rows: list[list[str | None]]) -> str:
    rows = [[("" if c is None else str(c).replace("\n", " ").strip()) for c in r] for r in rows]
    rows = [r for r in rows if any(r)]
    if not rows:
        return ""
    md = "| " + " | ".join(rows[0]) + " |\n"
    md += "|" + "---|" * len(rows[0]) + "\n"
    for r in rows[1:]:
        md += "| " + " | ".join(r + [""] * (len(rows[0]) - len(r))) + " |\n"
    return md


class _HtmlTableParser(HTMLParser):
    """HTML 表格收集器：矩阵填充式（细粒度 P2）——处理 colspan/rowspan。

    rowspan 在后续行的对应列补占位值（重复原值，矩阵保持矩形）；
    colspan 向右扩展（值重复）。占位追踪用 _taken 集合，与真实空单元格区分。
    """

    def __init__(self) -> None:
        super().__init__()
        self.grid: list[list[str]] = []
        self._taken: set[tuple[int, int]] = set()
        self._row_idx = -1
        self._cell: list[str] = []
        self._span: tuple[int, int] = (1, 1)

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag == "tr":
            self._row_idx += 1
        elif tag in ("td", "th") and self._row_idx >= 0:
            self._cell = []
            ad = dict(attrs or [])
            self._span = (_int_clamp(ad.get("colspan")), _int_clamp(ad.get("rowspan")))

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self._row_idx >= 0:
            value = re.sub(r"\s+", " ", "".join(self._cell)).strip()
            c = 0
            while (self._row_idx, c) in self._taken:
                c += 1
            cs, rs = self._span
            for rr in range(self._row_idx, self._row_idx + rs):
                for cc in range(c, c + cs):
                    while len(self.grid) <= rr:
                        self.grid.append([])
                    while len(self.grid[rr]) <= cc:
                        self.grid[rr].append("")
                    self.grid[rr][cc] = value
                    self._taken.add((rr, cc))
            self._cell = []

    def handle_data(self, data: str) -> None:
        if self._row_idx >= 0:
            self._cell.append(data)


def _int_clamp(v: str | None) -> int:
    try:
        return max(1, min(50, int(str(v or 1))))
    except (TypeError, ValueError):
        return 1


def html_table_to_rows(html: str) -> tuple[list[str], list[list[str]]]:
    """HTML <table> → (headers, rows)（colspan/rowspan 已展开为矩形矩阵）；
    无表结构返回 ([], [])。"""
    if "<table" not in (html or "").lower():
        return [], []
    p = _HtmlTableParser()
    try:
        p.feed(html)
        p.close()
    except Exception:  # noqa: BLE001 —— 非法 HTML 退回 markdown 管道解析
        return [], []
    if len(p.grid) < 2:
        return [], []
    width = max(len(r) for r in p.grid)
    grid = [r + [""] * (width - len(r)) for r in p.grid]
    return grid[0], grid[1:]


# ---------- V7（纵向拓展方针）· cell 级溯源 ----------


def strip_table_prefix(text: str) -> str:
    r"""剥除表格 chunk 的合成前缀（`[表格 t…]` 头与「上文：…」块）→ 纯表格 markdown。

    F2 修复一轮：真实表头从 PDF 抽出常带换行（`[表格 …\n…]` 跨多行），旧的逐行
    `^\[表格 [^\]]*\]\s*$` 一行都匹配不上，前缀原样留在 quote 里。新口径：
    - 正文从第一行以 `|` 或 `上文：` 开头的行开始；此前为头部区域；
    - 首行以 `[表格` 开头时，在头部区域里找**最后一个含 `]` 的行**，删到该行为止；
      没有任何一行含 `]` 就删掉全部头部行；
    - 再删掉所有以 `上文：` 开头的行。
    没有 `[表格` 头的文本不是「头 + 表」的合成形态：逐行只删「上文：」行，其余原样保留
    （同旧实现）——这个函数也服务证据文本，不能把无 `|` 行的文本剥成空串，表前的
    说明文字也不能丢。单行表头行为与旧实现一致；`[表格` 前的空白行由首个非空行判断。"""
    lines = str(text or "").splitlines()
    start = len(lines)
    for i, ln in enumerate(lines):
        if ln.lstrip().startswith(("|", "上文：")):
            start = i
            break
    header = lines[:start]
    body = lines[start:]
    first = next((ln for ln in header if ln.strip()), "")
    if first.lstrip().startswith("[表格"):
        last_close = None
        for i, ln in enumerate(header):
            if "]" in ln:
                last_close = i
        body = header[(last_close + 1 if last_close is not None else len(header)):] + body
    else:
        body = header + body
    out = [l for l in body
           if l.strip() and not l.lstrip().startswith("上文：")]
    return "\n".join(out)


_CELL_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_+\-./]*")
_CELL_NORM_RE = re.compile(r"[^0-9a-z]+")
_NUMERIC_CELL_RE = re.compile(r"[\d\s.,±+×·\-−–—:;()%/\\^eE]*")
_NUMERIC_STEM_RE = re.compile(r"^\d+(?:\.\d+)?")
_PLACEHOLDER_CELL_RE = re.compile(r"^(?:[-−–—_/\\]+|n/?a)$", re.IGNORECASE)
_ASCII_LETTER_RE = re.compile(r"[A-Za-z]")
# 维度里的英文虚词：拿去给行打分只会制造噪声
_SUBJECT_STOPWORDS = frozenset(
    ("the", "of", "and", "or", "for", "with", "on", "in", "at", "to", "by", "a", "an", "et", "al",
     "our", "per", "from", "between", "versus", "vs", "is", "are", "was", "were"))


def _norm_cell(text: str) -> str:
    """比对用归一：小写，只留字母数字。空格 / 连字符 / 斜杠 / 点都去掉——PDF 抽出的
    「BERT-Large」「BERTLARGE」「ViT-H/14」要能认成同一个写法。"""
    return _CELL_NORM_RE.sub("", str(text or "").lower())


def _cell_tokens(text: str) -> list[str]:
    """单元格 / 维度里的拉丁与数字 token（连字符、斜杠、点留在 token 内部）。"""
    return [t for t in (tok.rstrip(".") for tok in _CELL_TOKEN_RE.findall(str(text or ""))) if t]


def _is_numeric_cell(cell: str) -> bool:
    """纯数值格：含数字，其余只有标点与科学计数法的 e（'96M'、'19x' 这类带字母的不算）。"""
    c = str(cell or "").strip()
    return bool(c) and any(ch.isdigit() for ch in c) and bool(_NUMERIC_CELL_RE.fullmatch(c))


def _is_label_cell(cell: str) -> bool:
    """标签格：含 ASCII 字母、不是量值格（'EM'、'R1'、'MCQ' 这类指标缩写也算）。"""
    c = str(cell or "").strip()
    return bool(_ASCII_LETTER_RE.search(c)) and not _is_quantity_cell(c)


def _tok_eq(cell_tok: str, subj: str) -> bool:
    """格内 token 与主体词归一后算相等：完全相同；单复数同形（'Ensembles' 对 'ensemble'）；
    或格内 token 以主体词开头（'JFT' 对 'JFT-300M'、'RoBERTa' 对 PDF 粘连的 'RoBERTalarge'）。
    只认「格内 token 更长」这一个方向，主体词至少 3 个字符——'albert' 不算 'bert'。"""
    if cell_tok == subj:
        return True
    if len(subj) < 3:
        return False
    if cell_tok.rstrip("s") == subj.rstrip("s"):
        return True
    return len(cell_tok) > len(subj) and cell_tok.startswith(subj)


def _is_placeholder_cell(cell: str) -> bool:
    """占位符：'-'、'—'、'N/A'、'/'——表里表示「没报」，不算有值。"""
    return bool(_PLACEHOLDER_CELL_RE.fullmatch(str(cell or "").strip()))


def _has_value(cell: str) -> bool:
    c = str(cell or "").strip()
    return bool(c) and not _is_placeholder_cell(c)


def _is_quantity_cell(cell: str) -> bool:
    """量值格：纯数值，或以数字开头、至多带 2 个字母的量级后缀（'100k'、'96M'、'335M'）。
    'F1'、'T5' 这类字母打头的名字不是量值。"""
    c = str(cell or "").strip()
    return (bool(c) and c[0].isdigit() and any(ch.isdigit() for ch in c)
            and len(_ASCII_LETTER_RE.findall(c)) <= 2)


def _is_group_header_row(row: list[str]) -> bool:
    """不是数据的标题行：跨列分组标题（≥3 个非空格、归一后全同——PDF 把跨列标题重复铺满一行），
    或节标题（≥4 列的表里只有第一格有值）。"""
    cells = [str(c or "").strip() for c in row]
    nonempty = [i for i, c in enumerate(cells) if c]
    if len(nonempty) >= 3:
        vals = [_norm_cell(cells[i]) for i in nonempty]
        return len(vals[0]) >= 4 and len(set(vals)) == 1
    return len(nonempty) == 1 and nonempty[0] == 0 and len(cells) >= 4


def _is_top_sub_header(row: list[str], header_norms: set[str], below: list[list[str]]) -> bool:
    """数据区顶部的二级表头行（PDF 两级表头：md 表头是第一级，这一行是第二级列名）。

    两个独立信号，任一成立即判：
    - 同文：这一行 ≥ 半数（且 ≥2 个）非空格在上一级表头里出现过；
    - 标签压数字：这一行从第 1 列起没有任何量值格，而「标签格列」里 ≥2/3（且 ≥2 列）
      下方同列的非空格至少一半是量值。正常的第一个数据行要么自带数值，要么同列下面
      还是标签（模型名列），两个条件都不满足。"""
    cells = [str(c or "").strip() for c in row]
    nonempty = [c for c in cells if c]
    if len(nonempty) < 2:
        return False
    same = sum(1 for c in nonempty if _norm_cell(c) in header_norms)
    if same >= 2 and same * 2 >= len(nonempty):
        return True
    if any(_is_quantity_cell(c) for c in cells[1:]):
        return False
    votes = total = 0
    for ci in range(1, len(cells)):
        if not cells[ci] or not _is_label_cell(cells[ci]):
            continue
        col = [str(r[ci]).strip() if ci < len(r) else "" for r in below]
        col = [c for c in col if c]
        if not col:
            continue
        total += 1
        if sum(1 for c in col if _is_quantity_cell(c)) * 2 >= len(col):
            votes += 1
    return votes >= 2 and votes * 3 >= total * 2


def _split_table_rows(headers: list[str], rows: list[list[str]]
                      ) -> tuple[list[str], list[int], dict[int, str]]:
    """把伪数据行从数据区摘出来 → (表头文本, 数据行的原始下标, 每个数据行所在的节标题)。

    返回的下标仍指向传入的 rows，调用方对外的 cell_row 口径不变。
    - 跨列分组标题行（重复铺满一行）在哪都跳过，它下面各行的节标题就是它（分节表：单模型结果
      一节、集成结果一节——选行时「集成」要能对上节标题）；
    - 数据区顶部的二级表头行并入对应列的表头文本（列特征词要能在两级表头里找）；
    - 表头比数据行宽、去掉空表头格后恰好等宽：空格是合并单元格留的占位，去掉后列下标才对得齐
      数据行（超参数表常见）。"""
    header_texts = [str(h or "") for h in headers]
    data: list[int] = []
    sections: dict[int, str] = {}
    section = ""
    for ri, row in enumerate(rows):
        if _is_group_header_row(row):
            section = " ".join(dict.fromkeys(str(c or "").strip() for c in row if str(c or "").strip()))
            continue
        sections[ri] = section
        data.append(ri)
    for _ in range(3):      # 最多连剥三级表头
        if len(data) < 2:
            break
        first = rows[data[0]]
        norms = {_norm_cell(h) for h in header_texts if _norm_cell(h)}
        if not _is_top_sub_header(first, norms, [rows[ri] for ri in data[1:]]):
            break
        for ci, cell in enumerate(first):
            while len(header_texts) <= ci:
                header_texts.append("")
            if str(cell or "").strip():
                header_texts[ci] = f"{header_texts[ci]} {cell}".strip()
        data = data[1:]
    width = max((len(rows[ri]) for ri in data), default=0)
    if width and len(header_texts) > width and sum(1 for h in header_texts if h.strip()) == width:
        header_texts = [h for h in header_texts if h.strip()]
    return header_texts, data, sections


def _hit_strength(term: str, hl: str, hn: str, htoks: set[str]) -> int:
    """一个特征词命中一列的分量：整列名恰是这个特征词 3；特征词的各部分（连字符拆开）
    都在列名 token 里 2；只是子串 1。单个数字只认整个 token，不做子串。"""
    tn = _norm_cell(term)
    if tn == hn and len(tn) >= 1:
        return 3
    if len(tn) == 1:
        return 2 if (tn.isdigit() and tn in htoks) else 0
    parts = [_norm_cell(x) for x in term.split("-") if len(_norm_cell(x)) >= 1]
    cover = len(parts) > 1 and all(p in htoks for p in parts)
    if cover:
        return 2
    if (len(term) >= 2 and term in hl) or (len(tn) >= 3 and tn in hn):
        return 1
    return 0


def _same_word(x: str, y: str) -> bool:
    """两个命中词是不是同一个词的形态变化（'param' 对 'parameters'、'data' 对 'dataset'）：
    短的一方去掉复数 s 后是长的一方的前缀，且长的一方多出来的部分不是数字（'mnli' 对
    'mnli392k' 是复合词不是形态变化）。'race' 对 'accuracy' 只是碰巧含同样的字母，不算。"""
    a, b = x.rstrip("s"), y.rstrip("s")
    if a == b:
        return x != y
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    rest = long_[len(short):]
    return len(short) >= 3 and bool(rest) and long_.startswith(short) and not rest[:1].isdigit()


def _col_data_share(rows: list[list[str]], data: list[int], ci: int) -> int:
    """这一列的数据格里量值（数字为主）占几成（0-9）——同样的命中分量时，问指标该取装着
    数字的那一列（「XLNet 的 RACE 总准确率」里 RACE 列是模型名、Accuracy 列才是数值）。"""
    vals = [str(rows[ri][ci]).strip() for ri in data if ri < len(rows) and ci < len(rows[ri])
            and str(rows[ri][ci] or "").strip()]
    if not vals:
        return 0
    return sum(1 for v in vals if _is_quantity_cell(v) or _is_numeric_cell(v)) * 9 // len(vals)


def _match_columns(header_texts: list[str], terms: list[str], pos: dict[str, int],
                   rows: list[list[str]] | None = None,
                   data: list[int] | None = None) -> list[tuple[int, list[str]]]:
    """表头列匹配 → [(列号, 命中的特征词)]（并列最优的按原顺序都返回）。

    最优 = 命中分量之和最大（整列名 3 / 词根全覆盖 2 / 子串 1），其次命中的特征词个数，
    再次这一列的数据更像量值（「XLNet 的 RACE 总准确率」里 RACE 列是模型名、Accuracy 列才是
    数字——问指标要的是数字那列），再次特征词与列名/列名 token 逐字相同（'5D-' 对 '5D-'——归一化会把
    '5D+'/'5D-' 都写成 '5d'；'# Trainable' 的 token 是 'Trainable'，对得上「可训练」的 trainable），
    再次命中词在维度里出现得最靠后——「bsZ=8K 模型 MNLI-m 准确率」
    里 bsZ 与 MNLI-m 都是表头，指标词在后，该取 MNLI-m。同一列里同词的形态变化只算强的那个
    （'param' 是 'parameters' 的一部分）——同一组同义词不该重复计数。命中词是别的候选的真子集、
    且列名被那一列的列名包住的不参加评选（两级表头 ['ELI5','ELI5 R1','ELI5 RL'] 问 RL 取最后）。"""
    scored: list[tuple[int, int, int, int, int, int, list[str]]] = []
    drop: list[set[str]] = []
    names: list[str] = []
    rows = rows or []
    data = data if data is not None else list(range(len(rows)))
    for ci, h in enumerate(header_texts):
        hl, hn = h.lower(), _norm_cell(h)
        htoks = {_norm_cell(x) for x in _cell_tokens(h)}
        lit = {hl.strip(), *(x.lower() for x in _cell_tokens(h))}
        hits: dict[str, int] = {}
        for t in terms:
            w = _hit_strength(t, hl, hn, htoks)
            if w:
                tn = _norm_cell(t)
                hits[tn] = max(hits.get(tn, 0), w)
        if not hits:
            continue
        keep = [x for x in hits if not any(y != x and len(y) >= len(x) and _same_word(x, y) for y in hits)]
        strength = sum(hits[x] for x in keep)
        drop.append(set(keep))
        names.append(hn)
        scored.append((strength, len(keep),
                       _col_data_share(rows, data, ci) if rows else 0,
                       int(any(t.strip().lower() in lit for t in terms)),
                       max((pos.get(t, -1) for t in terms if _norm_cell(t) in keep), default=-1),
                       -ci, [t for t in terms if _norm_cell(t) in keep]))
    if not scored:
        return []
    keep_idx = [i for i in range(len(scored))
                if not any(j != i and drop[i] < drop[j] and names[i] and names[i] in names[j]
                           for j in range(len(scored)))]
    scored = [scored[i] for i in keep_idx]
    scored.sort(key=lambda s: s[:6], reverse=True)
    best = scored[0]
    return [(-s[5], s[6]) for s in scored if s[:5] == best[:5]]


def _leaf_column(ci: int, hits: list[str], header_texts: list[str],
                 terms: list[str], pos: dict[str, int]) -> int:
    """表头是「跨列格 + 叶子格」（['SQuAD2.0','EM','F1',…]）时，命中跨列格还不算到位：
    紧跟的下一格整格恰是维度里位置更靠后的 token（「…SQuAD2.0的EM」的 EM）→ 取那一列。"""
    nxt = ci + 1
    if nxt >= len(header_texts):
        return ci
    hn = _norm_cell(header_texts[nxt])
    last = max((pos.get(t, -1) for t in hits), default=-1)
    if hn and any(pos.get(t, -1) > last and _norm_cell(t) == hn for t in terms):
        return nxt
    return ci


def _subject_terms(aspect: str, chosen_headers: list[str],
                   row_terms: list[str]) -> list[tuple[str, str]]:
    """行选择用的主体词 → [(归一词, 数字词干)]。

    来源：维度里的拉丁 / 数字 token，加上调用方给的行标签同义词。被选中列的表头已经用掉的
    词不算（「ELECTRA-Base 的 GLUE 分数」里 GLUE 是列，ELECTRA-Base 才是行）。"""
    out: dict[str, str] = {}
    used_norm = [_norm_cell(h) for h in chosen_headers]
    used_low = [h.lower() for h in chosen_headers]
    for tok in _cell_tokens(aspect):
        n = _norm_cell(tok)
        # 单个数字留着（「Rank r=4」的行标签就是 '4'）；其它短 token 丢
        if (len(n) < 2 and not n.isdigit()) or n in _SUBJECT_STOPWORDS:
            continue
        if any(n in un for un in used_norm) or any(tok.lower() in u for u in used_low):
            continue
        m = _NUMERIC_STEM_RE.match(tok)
        out[n] = m.group(0) if m else ""
    for t in row_terms or ():
        n = _norm_cell(t)
        if len(n) >= 2 and n not in out and not any(n in un for un in used_norm):
            out[n] = ""
    return list(out.items())


_TOKEN_PART_RE = re.compile(r"[-_+/.\s]+")


def _cell_forms(cell: str) -> list[str]:
    """一格里可以拿来和主体词比的归一串：每个 token、token 内部按 - _ / + . 拆开的部分
    （'BIGBIRD-ETC' 的 ETC）、相邻两词拼接（'Peak Learning Rate' 的 learningrate）。"""
    toks = _cell_tokens(cell)
    forms = [_norm_cell(t) for t in toks]
    forms += [_norm_cell(p) for t in toks for p in _TOKEN_PART_RE.split(t) if p]
    forms += [_norm_cell(a + b) for a, b in itertools.pairwise(toks)]
    return [f for f in forms if len(f) >= 2]


def _cell_subject_score(cell: str, subject: list[tuple[str, str]], aspect_norm: str) -> dict[str, int]:
    """这一格与主体词的匹配分 → {主体词: 分}：token 归一后算相等（见 _tok_eq）记 2 分；
    数字对得上（「8.3B」对格内「8.3」）记 1 分；整格文本是维度的一部分（'R + W'）另记 1 分。"""
    per_q: dict[str, int] = {}
    cn = _norm_cell(cell)
    if len(aspect_norm) >= 3 and len(cn) >= 2 and cn in aspect_norm:
        per_q["_whole_"] = 1
    if not subject:
        return per_q
    forms = [cn] + _cell_forms(cell)
    for q, q_stem in subject:
        if any(_tok_eq(f, q) for f in forms):      # 'Learning Rates' 对 'learning rate'
            per_q[q] = 2
    for tok in _cell_tokens(cell):
        m = _NUMERIC_STEM_RE.match(tok)
        if not m:
            continue
        for q, q_stem in subject:
            if q_stem and float(m.group(0)) == float(q_stem):
                per_q[q] = max(per_q.get(q, 0), 1)
    return per_q


def _row_subject_score(row: list[str], subject: list[tuple[str, str]], aspect_norm: str,
                       section: str = "") -> tuple[int, int]:
    """这一行像不像维度所说的主体 → (匹配分, 命中主体词总长)。

    匹配分：每格的主体词匹配分按主体词取最大再求和（含并列命中的列——主体词可能就落在其中一列
    的数据里，「8.3B 参数模型的层数」的参数量列）；所在的节标题也算这一行的文本（不给整格加分）。
    第二路破平用：'Learning Rate' 对 'LR Schedule' 都含维度说的「学习率」的同义词，整词更长、
    覆盖更全的那一行才是说的同一件事。"""
    per_q: dict[str, int] = {}
    for cell in row:
        for q, v in _cell_subject_score(cell, subject, aspect_norm).items():
            per_q[q] = max(per_q.get(q, 0), v)
    if section:
        for q, v in _cell_subject_score(section, subject, "").items():
            per_q[q] = max(per_q.get(q, 0), v)
    return sum(per_q.values()), sum(len(q) for q, v in per_q.items() if v and q != "_whole_")


def find_cell(headers: list[str], rows: list[list[str]], terms: list[str],
              aspect: str = "", row_terms: list[str] | None = None
              ) -> tuple[int, int, str, str] | None:
    """表头列定位（V7 cell 级溯源）→ (row_idx, col_idx, cell_text, row_text)。

    - 列：特征词匹配**表头**列（两级表头合并后找）；多列都命中时取命中词最多、命中词在维度里
      位置最靠后的一列；「跨列格 + 叶子格」的表头取叶子格。
    - 行：`aspect`（维度原文）里没被列用掉的词，加上 `row_terms`（行标签同义词），拿来给每一行
      打分，取最像主体的那一行（「ELECTRA-Base 的 GLUE 分数」取 ELECTRA-Base 那行）；都不像才
      退回第一个有值的行。占位符（'-'、'N/A'）不算有值。转置表（行是参数、列是模型）里中文概念
      的同义词改去选行；行所在的节标题（分节表）也算这一行的文本。
    - 跨列分组标题行与数据区顶部的二级表头行不是数据，不参与。
    - row_idx 是传入 rows 里的原始下标（0 基，不含表头）；row_text 为原行「a | b」文本
      （quote 用：逐字子串，覆盖口径稳）。
    - 表头无命中时退数据行任意 cell 匹配；仍无命中返回 None（调用方回退表体 quote 并标
      cell_anchor_fallback，不假装精确）。"""
    low_terms = [t.lower() for t in (terms or []) if t]
    if not headers or not rows:
        return None
    caller = list(low_terms)
    # 调用方给的特征词之外，再补维度原文里的 token（≥2 字符；_aspect_terms 只取 ≥3 的字母 token，
    # 'F1'、'LM'、'Bc' 会丢），带连字符的再补连字符前的主体（'MNLI-m' 对表头 'MNLI'）
    extra: list[str] = []
    for tok in _cell_tokens(aspect or ""):
        tl = tok.lower()
        if len(tl) < 2 or tl in _SUBJECT_STOPWORDS:
            continue
        for cand in (tl, tl.split("-")[0]):
            if ("-" in tl or cand == tl) and len(cand) >= 2 and cand not in low_terms and cand not in extra:
                extra.append(cand)
    low_terms = low_terms + extra
    if not low_terms:
        return None
    header_texts, data, sections = _split_table_rows(headers, rows)
    low_aspect = str(aspect or "").lower()
    pos = {t: low_aspect.find(t) for t in low_terms}
    matched = _match_columns(header_texts, low_terms, pos, rows, data)
    if matched:
        cols = [ci for ci, _ in matched]
        if len(cols) == 1:
            cols = [_leaf_column(cols[0], matched[0][1], header_texts, low_terms, pos)]
        chosen_headers = [header_texts[c] for c in cols]
        subject = _subject_terms(aspect or "", chosen_headers, list(row_terms or []))
        # 转置表（超参数表：行是参数、列是模型）：命中列的全是维度里的 token，中文概念的同义词
        # 一个表头都没碰到——那些同义词说的是行标签（「HotpotQA 学习率」的 LR 行）
        if (not any(pos.get(t, -1) < 0 for _, hits in matched for t in hits)
                and any(pos.get(t, -1) < 0 for t in caller)):
            used_norm = [_norm_cell(h) for h in chosen_headers]
            have = {q for q, _ in subject}
            subject += [(n, "") for t in caller if pos[t] < 0 and len(n := _norm_cell(t)) >= 2
                        and n not in have and not any(n in un for un in used_norm)]
        order = list(data)
        if (aspect or row_terms) and data:
            aspect_norm = _norm_cell(aspect or "")
            scored = [(_row_subject_score(rows[ri], subject, aspect_norm, sections.get(ri, "")), -ri)
                      for ri in data]
            top = max(scored)
            if top[0][0] > 0:
                first = data[scored.index(top)]
                order = [first] + [ri for ri in data if ri != first]
        for ri in order:
            row = rows[ri]
            cands = [ci for ci in cols if ci < len(row) and _has_value(row[ci])]
            if not cands:
                continue
            # 并列列里，这一格本身就是主体词（数字对得上）的列是在「选行」，不是要取的值——
            # 让给别的列；全是就让回第一个
            loose = [ci for ci in cands
                     if not any(v >= 1 and q != "_whole_"
                                for q, v in _cell_subject_score(row[ci], subject, "").items())]
            ci = (loose or cands)[0]
            return ri, ci, str(row[ci]), " | ".join(str(c) for c in row)
    for ri in data:
        row = rows[ri]
        for ci, cell in enumerate(row):
            cl = str(cell or "").lower()
            if cl and any(t in cl for t in low_terms):
                return ri, ci, str(cell), " | ".join(str(c) for c in row)
    return None
