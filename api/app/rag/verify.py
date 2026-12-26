"""Claim-Citation 校验器（四层防御④，方案 §5.4 L1-L4）——「编了会被抓住」的核心。

分级流水（在 responder 的 ClaimTrace 之后执行）：
- L1 存在性：[E#] ∈ 证据包 —— rag/answering.validate_citations 已做（无效剔除 + guardrail）
- L2 引文子串：claim.quote 归一化后须与被引证据原文高度重合（覆盖率 ≥0.85）；
  先做本地程序性对齐（零 API，就地修转述型失配），残余才逐 support LLM 重抽×2 轮，
  仍失败标 quote_status=unverified（不占全局重写预算）
- L3 数值/实体：claim 中的数字/型号 token 必须逐字出现在被引证据文本中
  （纯规则、零 LLM 成本）；未命中 → status=needs_check（前端「需核对」黄标）
- L4 语义支持：批量一次 LLM 调用判每条 claim 能否被证据推出（yes/partial/no）；
  no → unsupported；调用/解析失败 → 规则兜底跳过（不误杀），guardrail=semantic_judge_skipped

P3（性能优化方针 12-23）：verify_claims 重排为「L2 本地对齐 → L3 →（L2 残余重抽 ∥ L4）」，
把便宜的本地动作前置、无依赖的两次 LLM 调用并行，压缩回答结束到 final 的尾部间隔。

claim 最终三态：supported（绿）/ needs_check（黄，数值或引文待人工核对）/ unsupported（未验证）。
"""
from __future__ import annotations

import difflib
import itertools
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import NamedTuple

from ..config import settings
from ..llm import client as llm
from ..llm.prompts import resolve as _resolve
from ..llm.schemas import QuoteMap, VerdictList
from ..log import logger

QUOTE_COVERAGE_MIN = 0.85

# 数值：整数/小数/百分号（千分位逗号先归一）；实体：全大写或含连字符的型号 token（P100/GPT-4/BLEU）
_NUM_RE = re.compile(r"\d+(?:\.\d+)?%?")
_ENTITY_RE = re.compile(r"\b[A-Z][A-Z0-9]*(?:-[A-Za-z0-9.]+)+\b|\b[A-Z]{2,}\d*\b")


def _norm(text: str) -> str:
    """归一化：全角数字→半角、去千分位逗号、去所有空白、小写。"""
    t = str(text or "")
    t = t.translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    t = t.replace(",", "")
    return re.sub(r"\s+", "", t).lower()


def quote_coverage(quote: str, evidence_text: str) -> float:
    """quote 在证据文本中的覆盖率（归一化后最长匹配块覆盖 quote 的比例）。"""
    q, t = _norm(quote), _norm(evidence_text)
    if not q or not t:
        return 0.0
    sm = difflib.SequenceMatcher(None, q, t, autojunk=False)
    matched = sum(b.size for b in sm.get_matching_blocks())
    return matched / len(q)


def trim_quote_to_evidence(quote: str, evidence_text: str) -> str | None:
    """程序性引文修剪（Round6）：LLM 引文常见「转述/微调/跨句拼接」——L2 覆盖率
    <0.85 时，在证据原文里按**句子粒度**找与 quote 匹配率最高的原句组合（1~3 句），
    双向约束通过则返回该句组原文（逐字，不改写）：
    - 句组→quote 匹配率 ≥0.55（引文主体确实来自这些句子）；
    - quote→句组覆盖率 ≥0.75（句组基本被引文覆盖，不是随手抓的远句）。

    诚实性：修剪后的引文仍是证据原文的逐字子串——把「转述引文」矫正回「原文引文」，
    而非放宽校验。找不到高置信句组返回 None（保持 unverified，不硬凑）。"""
    ev_text = str(evidence_text or "")
    qn = _norm(quote)
    if not qn or not ev_text or len(qn) < 12:
        return None
    sents = [s.strip() for s in re.split(r"(?<=[.!?。！？])\s+|\n+", ev_text) if s.strip()]
    if not sents:
        return None
    best_span, best_ratio = None, 0.0
    n = len(sents)
    for span in (1, 2, 3):        # 1~3 连续句
        for i in range(n - span + 1):
            group = " ".join(sents[i:i + span])
            sm = difflib.SequenceMatcher(None, qn, _norm(group), autojunk=False)
            ratio = sum(b.size for b in sm.get_matching_blocks()) / len(qn)
            if ratio > best_ratio:
                best_ratio, best_span = ratio, group
    if not best_span or best_ratio < 0.55:
        return None
    cov = quote_coverage(quote, best_span)
    return best_span if cov >= 0.75 else None


def extract_claims_numbers(claim_text: str) -> list[str]:
    """抽取 claim 中须逐字对回证据的数值/实体 token（归一化形式）。"""
    t = str(claim_text or "").translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    t = t.replace(",", "")
    found = _NUM_RE.findall(t) + _ENTITY_RE.findall(t)
    return list(dict.fromkeys(_norm(f) for f in found if _norm(f)))


# ---------- P3 本地对齐 2.0（性能优化方针 · 修复四轮） ----------
# 探针归因（docs/acceptance/vfix-round4-20261225/p3_probe_v1/align_probe.jsonl，59 条残余）：按句
# 窗口一条都修不了；93% 的残余出自「一条论断挂多个出处」——模型把几处原文（常跨证据）用省略号
# 拼成一句引文，或一句引文只来自其中一个出处，其余出处必然对不上。配套改动：论断拆解改成按
# 出处各要一句引文（prompts/claims.yaml 2.2.0 的 quotes[E#]）。这里补三条零 API 的本地修复，
# 产物一律是**本证据原文的逐字片段**（是把拼接/近似引文矫正回原文引文，不是放宽校验）：
#   a. 拼接拆分（stitch）：按省略号拆片段，各片段在本证据里逐字定位（≥85%），按原文顺序以「 … 」相连；
#   b. 主体片段（core）：引文在本证据里最长的一段连续公共片段（容忍断词、连字符、引号变体这类小间隙）。
#      多出处论断的每个出处只需承载引文的一部分（≥1/3 且 ≥30 字，其余部分在别的出处）；
#      单出处论断须 ≥75%（与 v1 按句窗口同口径）且保留引文的全部数字/实体；
#   c. 跨证据重指向（repoint）：引文逐字来自同篇**另一条**证据、且它不是本论断已有的出处（编号写错）。
_CORE_MIN_MULTI = 0.34     # 多出处：主体片段至少占引文的比例
_CORE_MIN_SINGLE = 0.75    # 单出处：主体片段至少占引文的比例
_CORE_MIN_CHARS = 30       # 主体片段最短长度（归一化字符）
_CORE_FILL_MIN = 0.90      # 主体片段 ↔ 引文：片段至少 90% 被引文覆盖（没顺手多带原文）
_MIN_BLOCK = 3             # 并簇只认 ≥3 字符的公共块（1~2 字符的偶然相同是噪声，不能拿来越过无关文本）
_PIECE_MIN = 0.85          # 拼接拆分：单个片段在本证据里的最低占比
_GAP_Q, _GAP_T = 12, 24    # 同簇相邻公共块在引文 / 证据里的最大间隙（归一化字符）
_ALIGN_REPOINT_MIN = 0.85  # 跨证据重指向：另一条证据的最低覆盖率
_ALIGN_REPOINT_MARGIN = 0.05   # 最佳与次佳的最低差（唯一命中才改指向）
_FW_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_ASCII_WORD = re.compile(r"[A-Za-z0-9]")
_ELLIPSIS_SPLIT = re.compile(r"\s*(?:…+|\.{3,}|\[\s*(?:…+|\.{3,}|……)\s*\])\s*")


def _norm_map(text: str) -> tuple[str, list[int]]:
    """与 _norm 等价的归一化，同时给出每个归一化字符在原文里的下标（定位→原文切片用）。"""
    chars: list[str] = []
    idx: list[int] = []
    for i, ch in enumerate(str(text or "")):
        ch2 = ch.translate(_FW_DIGITS)
        if ch2 == "," or ch2.isspace():
            continue
        low = ch2.lower()
        chars.append(low if len(low) == 1 else ch2)   # 个别字符小写会展开成多个，保持原样防错位
        idx.append(i)
    return "".join(chars), idx


def _numbers_kept(quote: str, replacement: str) -> bool:
    """替换后的引文必须保留原引文的全部数字/实体——数值不一致不能被「对齐掉」。"""
    return set(extract_claims_numbers(quote)) <= set(extract_claims_numbers(replacement))


class _Span(NamedTuple):
    """主体片段：text=证据原文逐字切片；matched/n=簇覆盖的归一化字符数 / 引文归一化长度；
    t0/t1=簇在证据归一化文本里的起止；q0/q1=簇在引文归一化文本里的起止；qn=引文归一化文本。"""
    text: str
    matched: int
    n: int
    t0: int
    t1: int
    q0: int
    q1: int
    qn: str

    @property
    def share(self) -> float:
        return self.matched / self.n


def _core_span(quote: str, ev_text: str) -> _Span | None:
    """引文在本证据里的主体片段：归一化后把「双向间隙都小」的公共块并成一簇，取最大簇。

    没有公共块返回 None。切片只在「切在 ASCII 词中间」时外扩到词边界（中日文没有词间空白，
    不按空白外扩——否则会把整段顺带进来）。"""
    qn, _ = _norm_map(quote)
    tn, tmap = _norm_map(ev_text)
    if len(qn) < 8 or len(tn) < 8:
        return None
    best: list[int] | None = None     # [matched, q_start, q_end, t_start, t_end]
    cur: list[int] | None = None
    for b in difflib.SequenceMatcher(None, qn, tn, autojunk=False).get_matching_blocks():
        if b.size < _MIN_BLOCK:
            continue
        if cur is not None and b.a - cur[2] <= _GAP_Q and b.b - cur[4] <= _GAP_T:
            cur[0] += b.size
            cur[2] = b.a + b.size
            cur[4] = b.b + b.size
        else:
            cur = [b.size, b.a, b.a + b.size, b.b, b.b + b.size]
        if best is None or cur[0] > best[0]:
            best = list(cur)
    if best is None:
        return None
    matched, q0, q1, t0, t1 = best
    s0, e0 = tmap[t0], tmap[t1 - 1] + 1
    while s0 > 0 and _ASCII_WORD.match(ev_text[s0]) and _ASCII_WORD.match(ev_text[s0 - 1]):
        s0 -= 1
    while e0 < len(ev_text) and _ASCII_WORD.match(ev_text[e0 - 1]) and _ASCII_WORD.match(ev_text[e0]):
        e0 += 1
    return _Span(ev_text[s0:e0], matched, len(qn), t0, t1, q0, q1, qn)


def _span_numbers_kept(span: _Span) -> bool:
    """簇对应的那段引文里的数字/实体必须都出现在主体片段里——被小间隙「桥」过去的数值差异
    （如 300,000 对 100,000）不能被对齐掉；簇外的数字可能在别的出处，不要求。"""
    return set(extract_claims_numbers(span.qn[span.q0:span.q1])) <= set(
        extract_claims_numbers(span.text))


def _stitch_spans(quote: str, ev_text: str) -> str | None:
    """省略号拼接的引文（A…B…C）：各片段分别在本证据里逐字定位，按原文顺序以「 … 」拼回。
    任一片段对不上、或两个片段落到同一段原文（近似句误配，如 encoder / decoder 句式相同）
    就整体放弃（不硬凑）。"""
    parts = [p for p in _ELLIPSIS_SPLIT.split(quote) if p and p.strip()]
    if not 2 <= len(parts) <= 4:
        return None
    hits: list[_Span] = []
    for p in parts:
        hit = _core_span(p, ev_text)
        if not hit or hit.matched < 8 or hit.share < _PIECE_MIN or not _numbers_kept(p, hit.text):
            return None
        hits.append(hit)
    hits.sort(key=lambda h: h.t0)
    if any(later.t0 < earlier.t1 for earlier, later in itertools.pairwise(hits)):
        return None
    return " … ".join(h.text.strip() for h in hits)


def _repoint_target(s: dict, claim: dict, eid_map: dict[int, dict]) -> int | None:
    """跨证据重指向：引文在同一篇论文的另一条证据里唯一最佳地逐字命中，且那条证据不是本论断
    已有的出处（已是出处 = 一句引文被复制到多个出处，归主体片段处理）→ 返回其编号。"""
    quote = str(s.get("quote") or "")
    eid = str(s.get("eid", ""))
    idx = int(eid[1:]) if eid[1:].isdigit() else None
    if idx is None or len(quote) < 8:
        return None
    cited = {int(str(x.get("eid", ""))[1:]) for x in claim.get("support", [])
             if str(x.get("eid", ""))[1:].isdigit()}
    paper = (eid_map.get(idx) or {}).get("paper_id")
    scored = sorted(
        [(quote_coverage(quote, _effective_text(h)), i) for i, h in eid_map.items()
         if i not in cited and (paper is None or h.get("paper_id") == paper)],
        reverse=True)
    if not scored or scored[0][0] < _ALIGN_REPOINT_MIN:
        return None
    if len(scored) > 1 and scored[0][0] - scored[1][0] < _ALIGN_REPOINT_MARGIN:
        return None
    return scored[0][1]


def _bump(stats: dict | None, key: str) -> None:
    if stats is not None:
        stats[key] = stats.get(key, 0) + 1


# 探针（仅评测用）：设了 SCHOLAR_QUOTE_ALIGN_DEBUG=<jsonl 路径> 才写——逐条记录初始没过线的
# 引文及其在各步的去向，用来归因「本地修不了、只能交给模型重抽」的残余长什么样。
_ALIGN_DEBUG = os.environ.get("SCHOLAR_QUOTE_ALIGN_DEBUG", "")


def _debug_align(row: dict) -> None:
    if not _ALIGN_DEBUG:
        return
    try:
        with open(_ALIGN_DEBUG, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _probe_fixed(probe: dict | None, new_quote: str, cov: float, **extra) -> None:
    """探针：记录一条「本地就地修好」的行。probe 为 None（未开探针）时零开销——
    展开必须在守卫之后，`{**None}` 会把整条回答链路炸成 graph_error。"""
    if probe is None:
        return
    _debug_align({**probe, **extra, "new_quote": new_quote[:600], "fixed_cov": cov})

# ---------- L2 引文子串 ----------

def _effective_text(h: dict) -> str:
    """证据块参与 L2 比对的文本：表格 chunk 剥掉合成前缀（[表格 t…]/上文：行）——
    quote 若来自表体，覆盖率会被前缀稀释。"""
    text = str(h.get("text") or "")
    if text.lstrip().startswith("[表格"):
        from ..parsing.tables import strip_table_prefix
        return strip_table_prefix(text)
    return text


def _support_evidence_text(s: dict, eid_map: dict[int, dict]) -> str:
    """单个 support 引用的证据文本（按 s.eid 精确对位——quote 必须来自它引用的那条）。
    support 自带 cell_text（compare 格级）时优先按 cell 文本校验（cell 级 L2）。"""
    eid = str(s.get("eid", ""))
    idx = int(eid[1:]) if eid[1:].isdigit() else None
    if idx is None or idx not in eid_map:
        return ""
    cell_text = str(s.get("cell_text") or "")
    if cell_text:
        return cell_text
    return _effective_text(eid_map[idx])


def _rescore_claim_quotes(c: dict, eid_map: dict[int, dict]) -> None:
    """按 support 当前 quote 重算覆盖率与 quote_status（min 覆盖率 ≥0.85 才 verified）。"""
    covs = c.get("quote_coverages")
    if covs is None:
        covs = [round(quote_coverage(s.get("quote", ""), _support_evidence_text(s, eid_map)), 3)
                for s in c["support"]]
        c["quote_coverages"] = covs
    min_cov = min(covs) if covs else 0.0
    c["quote_status"] = "verified" if covs and min_cov >= QUOTE_COVERAGE_MIN else "unverified"
    c["quote_coverage"] = round(min_cov, 3)


def _cjk_ratio(text: str) -> float:
    """CJK 字符占比（探针用：判断引文是不是被译成了中文）。"""
    t = str(text or "")
    return round(len(_CJK_RE.findall(t)) / max(len(t), 1), 3) if t else 0.0


def _fix_support(claim: dict, s: dict, old: float, ev_text: str, eid_map: dict[int, dict],
                 v2: bool, allow_repoint: bool = True) -> tuple[str, str, float, int | None] | None:
    """就地修一条没过线的 support：返回 (去向, 修后引文, 修后覆盖率, 重指向的证据编号)。

    顺序：① 按句窗口（v1）→ ② 拼接拆分 → ③ 主体片段 → ④ 跨证据重指向（后三步是 v2）。
    修后引文一律是证据原文的逐字片段，覆盖率由 quote_coverage 如实重算；修不了返回 None。
    v1 沿用旧口径「覆盖率变好即采用」；v2 三步只在修后达到过线覆盖率时采用（不产半成品）。"""
    quote = s.get("quote", "") or ""
    multi = len(claim.get("support", [])) > 1

    def _better(how: str, new_quote: str, cov: float, tgt: int | None = None
                ) -> tuple[str, str, float, int | None] | None:
        cov = round(cov, 3)
        ok = cov > old if how == "trim" else cov >= QUOTE_COVERAGE_MIN
        return (how, new_quote, cov, tgt) if new_quote and ok else None

    trimmed = trim_quote_to_evidence(quote, ev_text)
    if trimmed:
        fixed = _better("trim", trimmed, quote_coverage(trimmed, ev_text))
        if fixed:
            return fixed
    if not v2:
        return None
    stitched = _stitch_spans(quote, ev_text)
    if stitched:
        fixed = _better("stitch", stitched, quote_coverage(stitched, ev_text))
        if fixed:
            return fixed
    hit = _core_span(quote, ev_text)
    if hit:
        # 多出处：每个出处只需承载引文的一部分（≥1/3 且 ≥30 字）；单出处：≥75% 且保留全部数字/实体
        ok = (hit.share >= (_CORE_MIN_MULTI if multi else _CORE_MIN_SINGLE)
              and hit.matched >= _CORE_MIN_CHARS and _span_numbers_kept(hit)
              and quote_coverage(hit.text, quote) >= _CORE_FILL_MIN
              and (multi or _numbers_kept(quote, hit.text)))
        fixed = _better("core", hit.text, quote_coverage(hit.text, ev_text)) if ok else None
        if fixed:
            return fixed
    tgt = _repoint_target(s, claim, eid_map) if allow_repoint else None
    if tgt is not None:
        fixed = _better("repoint", quote, quote_coverage(quote, _effective_text(eid_map[tgt])), tgt)
        if fixed:
            return fixed
    return None


def _local_align_pass(claims: list[dict], eid_map: dict[int, dict],
                      stats: dict | None = None) -> None:
    """L2 本地对齐（零 API 成本，P3 提前到最前）：逐 support 初算覆盖率后，对未达标者
    在证据原文里就地矫正（_fix_support），引文仍为逐字片段。

    P3（性能优化方针 12-23）核心顺序修正：旧实现「先跑 2 轮 LLM 重抽、最后才 trim」，
    把便宜的本地对齐放在昂贵调用之后 → 重抽触发率 89%。改成本地对齐先行，能就地修的
    根本不进重抽，残余才交模型。stats 逐 support 记各步去向（进 verify 计时卡）。"""
    v2 = settings.quote_local_align_v2
    for c in claims:
        if not c.get("support"):
            continue  # 无出处论断（unsupported）不做 L2 quote 校验
        covs = [round(quote_coverage(s.get("quote", ""), _support_evidence_text(s, eid_map)), 3)
                for s in c["support"]]
        c["quote_coverages"] = covs
        _rescore_claim_quotes(c, eid_map)
        if c["quote_status"] == "verified":
            continue
        for k, s in enumerate(c["support"]):
            if covs and k < len(covs) and covs[k] >= QUOTE_COVERAGE_MIN:
                continue
            ev_text = _support_evidence_text(s, eid_map)
            quote = s.get("quote", "") or ""
            old = covs[k] if k < len(covs) else 0.0
            old_eid = s.get("eid")
            probe = None
            if _ALIGN_DEBUG:
                oi = int(str(old_eid or "")[1:]) if str(old_eid or "")[1:].isdigit() else None
                probe = {"quote": quote, "eid": old_eid, "initial_cov": old,
                         "kind": (eid_map.get(oi) or {}).get("kind"), "n_support": len(c["support"]),
                         "ev_len": len(ev_text), "ev_lang": _cjk_ratio(ev_text),
                         "quote_lang": _cjk_ratio(quote), "claim": str(c.get("text") or "")[:300],
                         "ev_text": ev_text[:3000]}
            fixed = _fix_support(c, s, old, ev_text, eid_map, v2)
            if fixed:
                how, new_quote, cov, tgt = fixed
                s["quote"] = new_quote
                if tgt is not None:          # 跨证据重指向：出处信息跟着换到真正含引文的那条
                    h = eid_map[tgt]
                    s["eid"] = f"E{tgt}"
                    s["page"] = h.get("page", 0) + 1
                    s["section_path"] = h.get("section_path")
                    s["chunk_id"] = h.get("chunk_id")
                if k < len(covs):
                    covs[k] = cov
                _bump(stats, f"align_{how}")
                _probe_fixed(probe, new_quote, cov, fixed_by=how,
                             **({"to_eid": f"E{tgt}"} if tgt is not None else {}))
                continue
            # 本地修不了 → 留给模型重抽
            _bump(stats, "align_residual")
            if probe is not None:
                others = [(quote_coverage(quote, _effective_text(h)), i)
                          for i, h in eid_map.items() if f"E{i}" != old_eid]
                best_other = max(others) if others else None
                _debug_align({**probe, "fixed_by": "residual", "n_ev": len(eid_map),
                              "best_other_cov": round(best_other[0], 3) if best_other else None,
                              "best_other_eid": f"E{best_other[1]}" if best_other else None})
        _rescore_claim_quotes(c, eid_map)


def _reextract_pass(claims: list[dict], eid_map: dict[int, dict]) -> bool:
    """L2 残余重抽：本地对齐仍未过的 claim 才走此段（逐 support 重抽键=论断|E#，≤2 轮，
    替换仅在变好时生效），重抽输出再补一次本地 trim。返回是否真正触发过 LLM 重抽。"""
    triggered = False
    for _ in range(2):
        failed = [c for c in claims
                  if c.get("support") and c.get("quote_status") == "unverified"]
        if not failed or not llm.available():
            break
        triggered = True
        re_quotes = _re_extract_quotes(failed, eid_map)
        applied = False
        for c in failed:
            covs = c.get("quote_coverages") or []
            for k, s in enumerate(c["support"]):
                key = f"{c['text']}|{s.get('eid', '')}"
                new_q = re_quotes.get(key) or re_quotes.get(c["text"])   # 兼容旧单键
                if not new_q:
                    continue
                ev_text = _support_evidence_text(s, eid_map)
                cov = round(quote_coverage(new_q, ev_text), 3)
                if cov > (covs[k] if k < len(covs) else 0.0):   # 只在变好时替换
                    s["quote"] = new_q
                    if k < len(covs):
                        covs[k] = cov
                    applied = True
            _rescore_claim_quotes(c, eid_map)
        if not applied:
            break
    # 重抽产物若仍非逐字子串，最后再本地矫正一轮（v1 按句窗口 + v2 拼接/主体片段；
    # 不做跨证据重指向——重抽本来就是冲着这个 E# 要的）
    for c in claims:
        if not c.get("support") or c.get("quote_status") == "verified":
            continue
        covs = c.get("quote_coverages") or []
        changed = False
        for k, s in enumerate(c["support"]):
            old = covs[k] if k < len(covs) else 0.0
            if old >= QUOTE_COVERAGE_MIN:
                continue
            fixed = _fix_support(c, s, old, _support_evidence_text(s, eid_map), eid_map,
                                 v2=True, allow_repoint=False)
            if not fixed:
                continue
            _how, new_quote, cov, _tgt = fixed
            s["quote"] = new_quote
            if k < len(covs):
                covs[k] = cov
            changed = True
        if changed:
            _rescore_claim_quotes(c, eid_map)
    return triggered


def check_quotes(claims: list[dict], eid_map: dict[int, dict]) -> tuple[list[dict], list[str]]:
    """L2（P0 修订 + Round5 加强 + P3 本地优先）：逐 support 校验——每个 support 的 quote
    对**它自己引用的证据**算覆盖率，全部 ≥0.85 才 verified。

    顺序（P3）：本地覆盖率+程序性对齐（零 API）先行 → 残余才进 LLM 逐 support 重抽×2 轮
    → 重抽产物再补一次本地 trim。旧的「先重抽、最后 trim」把便宜动作放在昂贵调用之后，
    重抽触发率 89%；本序让多数转述型失配就地修好，触发率目标 ≤15%。
    """
    _local_align_pass(claims, eid_map)
    _reextract_pass(claims, eid_map)
    guardrails: list[str] = []
    n_bad = sum(1 for c in claims if c.get("quote_status") == "unverified")
    if n_bad:
        guardrails.append(f"quote_unverified:{n_bad}")
    return claims, guardrails


def _evidence_texts(claim: dict, eid_map: dict[int, dict]) -> list[str]:
    idxs = [int(s["eid"][1:]) for s in claim.get("support", [])
            if str(s.get("eid", ""))[1:].isdigit() and int(str(s["eid"])[1:]) in eid_map]
    return [eid_map[i]["text"] for i in idxs]


_BUILTIN_REEXTRACT = (
    "你是引文抽取器。为每条「论断|引用」组合从其引用的证据片段中逐字摘录支撑该论断的原文片段"
    "（空白与原文完全一致，禁止改写、概括或拼凑）。"
    '输出 JSON：{"quotes":{"论断原文|E编号":"摘录的原文片段",...}}，键必须与输入论断一一对应。'
)


def _re_extract_quotes(failed: list[dict], eid_map: dict[int, dict]) -> dict[str, str]:
    """L2 重抽：一次批量调用为未通过 quote 校验的论断重新逐字摘录原文片段。"""
    context, _eid_map = _pack_evidence(eid_map)
    lines: list[str] = []
    for c in failed:
        covs = c.get("quote_coverages") or []
        for k, s in enumerate(c["support"]):
            if k < len(covs) and covs[k] >= QUOTE_COVERAGE_MIN:
                continue   # 已合格的 support 不重抽（省 token，也避免把好的换坏）
            lines.append(f"- 论断：{c['text']}\n  引用：{s.get('eid', '')}")
    system, pv = _resolve("claims", "quote_reextract", _BUILTIN_REEXTRACT)
    data = llm.chat_json_validated(
        [{"role": "system", "content": system},
         {"role": "user", "content": f"<claims>\n{chr(10).join(lines)}\n</claims>\n\n<evidence>\n{context[:6000]}\n</evidence>"}],
        QuoteMap, retries=1, module="quote_reextract",
        audit_prompt=failed[0]["text"][:200] if failed else "",
        prompt_version=pv, temperature=0.0,
    )
    return (data or {}).get("quotes") or {}


def _pack_evidence(eid_map: dict[int, dict]) -> tuple[str, dict[int, dict]]:
    parts = [f"[E{i}] (p{h['page'] + 1}, §{h.get('section_path') or '前言'})\n{h['text'][:1200]}"
             for i, h in sorted(eid_map.items())]
    return "\n\n".join(parts), eid_map


# ---------- L3 数值/实体 ----------

def check_numbers(claims: list[dict], eid_map: dict[int, dict]) -> tuple[list[dict], list[str]]:
    """claim 中的数值/型号必须逐字出现在被引证据文本中；未命中 → needs_check 黄标。"""
    guardrails: list[str] = []
    n_bad = 0
    for c in claims:
        if c.get("status") != "supported" or not c.get("support"):
            continue
        tokens = extract_claims_numbers(c["text"])
        if not tokens:
            continue
        haystack = _norm(" ".join(_evidence_texts(c, eid_map)))
        missing = [t for t in tokens if t not in haystack]
        if missing:
            c["status"] = "needs_check"
            c["unverified_numbers"] = missing
            n_bad += 1
    if n_bad:
        guardrails.append(f"number_not_in_evidence:{n_bad}")
    return claims, guardrails


# ---------- 诚实缺失声明识别 ----------

# 「未检索到/未涉及」类声明是系统的诚实负向发现（对比场景的对侧无证据时的正确
# 输出——missing_honest 门禁验证的正是它），judge 判 no 逻辑上没错（负向声明无
# 正向证据可推），但把它计入幻觉率是口径错误：编造内容才是幻觉，如实说"没找到"
# 不是。Round7：L4 判 no 后，命中缺失声明的 claim 改标 absent（不计 unsupported）。
_ABSENCE_CLAIM = re.compile(
    r"未检索到|未涉及|未提及|未找到|未提供|未报告|没有报告|未给出|not report|"
    r"no reported|not mention|did not|doesn't report|未明确给出|无法找到|暂未")
# 缺失声明的展开句（修复四轮收口）：对侧没有这一维度的证据时，模型在「未涉及〈X〉」后面会接一句
# 「给定的证据片段仅围绕 A、B、C 展开」——这是对证据范围的如实说明，judge 判 no 只是因为排他性
# 陈述没法由证据文本本身证明；它不是编造的论文内容。只认「证据 / 片段 / 文档 … 仅（只）围绕 /
# 说明 / 涉及 …」这一种句式。真跑对照：compare 三题 52 条论断里 8 条 unsupported，全是这一句式。
_ABSENCE_SCOPE = re.compile(
    r"(?:证据|片段|文档|材料|资料)[^。；;]{0,20}(?:仅|只)(?:围绕|说明|涉及|讨论|包含|给出|介绍|描述|提及)")


def _mark_absence_claims(claims: list[dict]) -> int:
    """judge 判 no 且声明文本是缺失声明（或其对证据范围的展开句）→ status=absent（诚实负向发现）。"""
    n = 0
    for c in claims:
        text = c.get("text", "")
        if c.get("status") == "unsupported" and (_ABSENCE_CLAIM.search(text)
                                                 or _ABSENCE_SCOPE.search(text)):
            c["status"] = "absent"
            n += 1
    return n


# ---------- L4 语义支持 ----------

_SYSTEM_JUDGE = (
    "你是语义支持判定器。对每条论断判断它能否由其引用的证据文本推出，逐条独立判断：\n"
    "1. 数值/单位/型号/专有名词必须与证据一致（千分位、小数位、单位换算等价表示算一致）；"
    "证据支持该论断的主张但数值或实体对不上 → 判 no（语义相似≠可推出）。\n"
    "2. 证据能完整推出论断 → yes；只能推出一部分或论断含证据未支持的限定 → partial；"
    "证据不能推出或相矛盾 → no。\n"
    '输出 JSON：{"verdicts":[{"id":1,"verdict":"yes|partial|no"}]}，id 与输入编号一一对应，'
    "不要输出其他字段。"
)


def _mark_unchecked(claims: list[dict], cand: list[tuple[int, dict]]) -> None:
    """L4 缺席的诚实标注：绿色「已验证」仅代表 L2/L3 通过，语义判定未执行。"""
    for _i, c in cand:
        c["semantic_status"] = "unchecked"


def judge_claims(claims: list[dict], eid_map: dict[int, dict]) -> tuple[list[dict], list[str]]:
    """L4：批量一次调用判定每条 claim 的语义支持性。verdict=no → unsupported。
    开关关闭 / LLM 不可用 / 判定失败 → 候选 claim 一律标 semantic_status=unchecked
    （P0 修订：旧实现静默返回，claims 伪装绿色「已验证」且无任何 guardrail）。"""
    guardrails: list[str] = []
    cand = [(i, c) for i, c in enumerate(claims)
            if c.get("status") in ("supported", "needs_check") and c.get("support")]
    if not cand:
        return claims, guardrails
    if not settings.semantic_judge:
        _mark_unchecked(claims, cand)
        guardrails.append("semantic_judge_off")
        return claims, guardrails
    if not llm.available():
        _mark_unchecked(claims, cand)
        guardrails.append("semantic_judge_skipped")
        return claims, guardrails

    context, _ = _pack_evidence(eid_map)
    lines = []
    for i, c in cand:
        ev = "；".join(f"[{s.get('eid', '')}]" for s in c["support"])
        lines.append(f'{{"id":{i},"claim":{json.dumps(c["text"], ensure_ascii=False)},"cited":{ev}}}')
    try:
        system, pv = _resolve("judge", "system_judge", _SYSTEM_JUDGE)
        data = llm.chat_json_validated(
            [{"role": "system", "content": system},
             {"role": "user", "content":
                 f"<claims>\n[{', '.join(lines)}]\n</claims>\n\n<evidence>\n{context[:6000]}\n</evidence>"}],
            VerdictList, retries=1, module="judge",
            audit_prompt=claims[cand[0][0]]["text"][:200],
            prompt_version=pv, temperature=0.0,
        )
        verdicts = data.get("verdicts") if isinstance(data, dict) else None
        if not isinstance(verdicts, list):
            raise ValueError("judge payload malformed")  # noqa: TRY004
        vmap = {v.get("id"): str(v.get("verdict", "")).lower()
                for v in verdicts if isinstance(v, dict)}
    except Exception as e:  # noqa: BLE001 —— L4 属增强校验，失败规则兜底跳过（不误杀）
        logger.warning(f"semantic judge 跳过（规则兜底）: {type(e).__name__}: {e}", module="verify")
        _mark_unchecked(claims, cand)
        guardrails.append("semantic_judge_skipped")
        return claims, guardrails

    for i, c in cand:
        verdict = vmap.get(i, "")
        # P1 修订：verdict 全量落 semantic_status（观测口径）——eval_kappa 的
        # judge-only κ 读它隔离测 L4 判别力，不再依赖「status 恰好被改写」推断
        if verdict in ("yes", "partial", "no"):
            c["semantic_status"] = verdict
        if verdict == "no":
            c["status"] = "unsupported"
            c.pop("unverified_numbers", None)  # 已判无支撑，数值黄标被覆盖
        elif verdict == "partial" and c.get("status") == "supported":
            pass  # 保留 supported，semantic_status=partial 供前端提示部分支撑
        # verdict=yes 且 status=needs_check（L2/L3 机械疑点）→ 黄标保留：
        # 语义可推出不能洗掉「数值不在证据里」的机械事实（状态机不越级）
    n_absent = _mark_absence_claims(claims)
    if n_absent:
        guardrails.append(f"absence_claims:{n_absent}")
    return claims, guardrails


# ---------- 总入口 ----------

def verify_claims(claims: list[dict], eid_map: dict[int, dict],
                  timings: dict | None = None) -> tuple[list[dict], list[str]]:
    """分级流水（P3 重排）：L2 本地对齐 → L3 数值 →（L2 残余重抽 ∥ L4 语义判定）→ 合并。
    claims 三态见模块 docstring。

    P3（性能优化方针 12-23）：L2 拆「本地对齐」（零 API，先跑，就地修多数转述型失配）
    与「模型重抽」（仅残余）；重抽与 L4 judge 互不依赖（各写 quote_* 与 status/semantic_*
    两组不相交字段），用 2 线程并行压缩 answer→final 的尾部间隔。guardrail 顺序固定为
    quote → number → judge，与线程完成先后无关（审计不乱）。
    timings（可选 dict）填 l2_local / l2_llm / l3 / l4 各段毫秒，供 responder 分阶段计时。
    """
    if not claims:
        return claims, []
    _clock = time.monotonic
    g2: list[str] = []
    g3: list[str] = []
    g4: list[str] = []

    # L2 本地对齐（便宜、零成本，先行）
    t_local = _clock()
    align_stats: dict[str, int] = {}
    _local_align_pass(claims, eid_map, align_stats)
    if timings is not None:
        timings["l2_local"] = int((_clock() - t_local) * 1000)
        # 本地对齐去向（逐 support）：trim 按句窗口 / window 字符窗口 / repoint 跨证据
        # 重指向 / residual 本地修不了（= 进模型重抽的候选）
        timings.update({f"align_{k}": v for k, v in align_stats.items()})

    # L3 数值/实体（纯规则，无 LLM）——须在 L4 之前跑（judge 读 status）
    t_num = _clock()
    _claims, g3 = check_numbers(claims, eid_map)
    if timings is not None:
        timings["l3"] = int((_clock() - t_num) * 1000)

    # 残余（本地对齐后仍 unverified）才需 LLM 重抽；有残余 → 与 L4 并行（各不相交字段）
    has_residual = (llm.available() and any(
        c.get("support") and c.get("quote_status") == "unverified" for c in claims))
    t_par = _clock()
    if has_residual:
        # 信号量即 max_workers=2：重抽与 judge 各一，瞬时并发翻倍但不失控
        with ThreadPoolExecutor(max_workers=2) as ex:
            f_re = ex.submit(_reextract_pass, claims, eid_map)
            f_j = ex.submit(judge_claims, claims, eid_map)
            f_re.result()   # 重抽只改 quote_*，结果不额外取；异常在此原样抛出（与旧串行同语义）
            _claims, g4 = f_j.result()
    else:
        _claims, g4 = judge_claims(claims, eid_map)
    if timings is not None:
        timings["l2_llm"] = int((_clock() - t_par) * 1000) if has_residual else 0
        timings["l4"] = int((_clock() - t_par) * 1000)

    # guardrail 定序合并（quote 计数须在重抽之后统计，反映残余重抽的最终效果）
    n_bad = sum(1 for c in claims if c.get("quote_status") == "unverified")
    if n_bad:
        g2.append(f"quote_unverified:{n_bad}")
    return claims, g2 + g3 + g4


# ---------- V7 · 读数护栏（程序化，零 LLM） ----------

_READOUT_MARK = "图说明（模型生成）："


def figure_readout_guard(answer: str, claims: list[dict],
                         eid_map: dict[int, dict]) -> tuple[list[dict], list[str]]:
    """VLM 读数防洗白（深挖 3.1(3) 的程序化补强）：figure 块的「图说明（模型生成）」
    是模型读数、未经人工核对——读数里的数字**不得经引用进入答案**，除非图注/正文
    或其他被引证据里有同样的数。

    判定：答案数字 ∩ 被引图块读数数字 − （被引图块图注/正文部分 ∪ 其他被引块文本）
    → 未佐证读数；命中则 guardrail=readout_guardrail:n 并把含该数的 claim 降为
    needs_check（黄标，状态机不越级）。命中 0 → 无 guardrail（无冲突路径零开销）。"""
    guardrails: list[str] = []
    readout_nums: set[str] = set()
    corpus_nums: set[str] = set()
    for h in (eid_map or {}).values():
        text = str(h.get("text") or "")
        idx = text.find(_READOUT_MARK)
        if idx < 0:
            corpus_nums |= set(_NUM_RE.findall(text.replace(",", "")))
            continue
        head, readout = text[:idx], text[idx + len(_READOUT_MARK):]
        corpus_nums |= set(_NUM_RE.findall(head.replace(",", "")))
        readout_nums |= set(_NUM_RE.findall(readout.replace(",", "")))
    if not readout_nums:
        return claims, guardrails
    answer_nums = set(_NUM_RE.findall(str(answer or "").replace(",", "")))
    suspicious = (answer_nums & readout_nums) - corpus_nums
    if not suspicious:
        return claims, guardrails
    n = 0
    for c in claims:
        nums = set(_NUM_RE.findall(str(c.get("text") or "").replace(",", "")))
        if nums & suspicious and c.get("status") == "supported":
            c["status"] = "needs_check"
            c["unverified_readout"] = sorted(nums & suspicious)
            n += 1
    if n:
        guardrails.append(f"readout_guardrail:{n}")
    return claims, guardrails
