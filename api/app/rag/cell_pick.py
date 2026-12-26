"""V7（纵向拓展方针 · 修复四轮 D2 决策）· LLM 选格层：规则选格不确定时补一次 LLM 挑选。

背景（round-3 HANDOFF 缺口 1）：G2 表格格子定位的规则法（parsing/tables.find_cell）在
留出集上的无偏数字 23/32=0.719，方针线 ≥0.90——「规则法到顶，过线要换方法（语义层
选格）」。本轮加一层 LLM 选格，纪律与方针一致：

- **不确定才调**（纯规则信号判定，零 LLM）：信号取自规则层自身的打分中间量，与
  eval_cell_anchor 的规则口径同源——
  a) col_tie：表头列匹配并列最优的列 >1（find_cell 只取下标在前的那个，属真平票）；
  b) row_fallback：行主体词最高分为 0——find_cell 走「都不像才退回第一个有值的行」；
  c) row_tie：最高分 >0 且多行同分（max() 只按行序破平，属真平票；最高分 0 记
     row_fallback，不再另记 row_tie）；
  d) no_match：表头无命中——find_cell 退到数据行逐格匹配（或无命中返回 None），
     即 impls 标 cell_anchor_fallback 的那批。
  确定路径（信号全无）零新增调用。

- **一次调用**：chat_json_validated（temperature=0，module=cell_pick），输入问题（维度）+
  表头 + 候选格（行列号 / 格文本 / 所在行原文 / 列头），输出 {row, col} 或 {-1,-1}=none。

- **越界即回退**：输出 (row, col) 不在候选清单里（或 none）→ 回退规则结果；LLM 不可用 /
  调用失败 → 原样返回规则结果。本层的任何失败都不改变「关开关时」的旧行为。

- **签名缓存**：按「提示词版本 + 问题 + 表头 + 候选格内容」的 sha256 缓存（进程内，
  ≤512 条 LRU 淘汰）——同一张表同一维度重复问不重复扣费。

- **开关**：settings.cell_pick_llm（默认关）。关 = pick_from_table 直接返回规则结果，
  行为与裸 find_cell 一致。运行时挂接点是 agents/tools/impls._align_dimension 的
  find_cell 调用处（本轮 agents/* 冻结未接线，接线见验收 SUMMARY）；本模块先随
  scripts/eval_cell_pick.py（96 条留出评测）与单测落地。
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import OrderedDict

from pydantic import BaseModel

from ..config import settings
from ..llm import client as llm

# 选格只依赖 tables.py 的公开入口 + 打分内部量（跨模块引私有符号有先例：
# agents/tools/impls.py 引 citation_graph._reference_rows_by_paper）。不确定信号必须与
# find_cell 用同一套函数算，信号才算「规则层的自我认知」而不是另一把尺子。
from ..parsing.tables import (
    _SUBJECT_STOPWORDS,
    _cell_tokens,
    _has_value,
    _match_columns,
    _norm_cell,
    _row_subject_score,
    _split_table_rows,
    _subject_terms,
    find_cell,
)

PROMPT_VERSION = "cell_pick@v1"
_MAX_CANDIDATES = 12          # 候选格上限（超出按行分截断，提示词体积可控）
_MAX_ROWS_IN_CANDS = 4        # 参选行数上限：并列最高分行 + 次高分 + 规则取的行
_CACHE_MAX = 512

_PROMPT_SYSTEM = (
    "你是论文表格问答的选格助手。给定一个提问维度、表头和若干候选单元格，"
    "选出该维度指向的那个单元格。只输出 JSON，不要解释。")

_PROMPT_USER = (
    "<question>{question}</question>\n"
    "<headers>{headers}</headers>\n"
    "<candidates>\n{candidates}\n</candidates>\n"
    "候选格式：row=行号 col=列号 cell=格文本 row_text=所在行原文（0 基，行号不含表头）。"
    "输出 JSON：{{\"row\": 行号, \"col\": 列号}}；若没有一个候选符合该维度，"
    "输出 {{\"row\": -1, \"col\": -1}}。")


class CellPick(BaseModel):
    """LLM 选格输出 schema：row/col 为候选里给出的 0 基行列号（不含表头）；-1 = none。"""
    row: int = -1
    col: int = -1


def _call_llm(messages: list[dict]) -> dict | None:
    """LLM 调用的唯一出口（单测在这里换桩；本模块其余代码不直接碰 llm.client）。"""
    return llm.chat_json_validated(
        messages, CellPick, retries=1, module="cell_pick",
        audit_prompt=str(messages[-1].get("content", ""))[:200],
        prompt_version=PROMPT_VERSION, temperature=0.0)


def _llm_available() -> bool:
    """探测 LLM 可用性（client.available 自带 TTL + 单飞，不算完成调用）。"""
    return llm.available()


# ---------- 进程内签名缓存（内容寻址，重问同一张表同一维度不重复扣费） ----------

_CACHE: OrderedDict[str, dict] = OrderedDict()
_CACHE_LOCK = threading.Lock()


def _signature(question: str, header_texts: list[str], candidates: list[dict]) -> str:
    payload = json.dumps({"pv": PROMPT_VERSION, "q": str(question),
                          "h": [str(h) for h in header_texts],
                          "c": candidates}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _cache_get(sig: str) -> dict | None:
    with _CACHE_LOCK:
        hit = _CACHE.get(sig)
        if hit is not None:
            _CACHE.move_to_end(sig)
        return hit


def _cache_put(sig: str, value: dict) -> None:
    with _CACHE_LOCK:
        _CACHE[sig] = value
        while len(_CACHE) > _CACHE_MAX:
            _CACHE.popitem(last=False)


def cache_clear() -> None:
    """清空签名缓存（评测 / 单测用）。"""
    with _CACHE_LOCK:
        _CACHE.clear()


# ---------- 规则层不确定性分析（零 LLM，信号与 find_cell 同源） ----------

def _feature_terms(aspect: str, cell_terms: list[str] | None,
                   row_terms: list[str] | None) -> tuple[list[str], list[str]]:
    """find_cell 的特征词口径：impls._cell_terms / _row_terms（惰性导入防 rag→agents 环）。"""
    if cell_terms is None or row_terms is None:
        from ..agents.tools.impls import _cell_terms, _row_terms
        cell_terms = cell_terms if cell_terms is not None else _cell_terms(aspect)
        row_terms = row_terms if row_terms is not None else _row_terms(aspect)
    return cell_terms, row_terms


def analyze_rule(headers: list[str], rows: list[list[str]], aspect: str,
                 cell_terms: list[str] | None = None,
                 row_terms: list[str] | None = None) -> dict:
    """规则选格 + 不确定性分析（纯规则，零 LLM）。

    返回 {rule, uncertain, reasons, candidates, header_texts}：
    - rule：find_cell 的原样返回 (ri, ci, cell_text, row_text) | None——本层不改规则结果；
    - uncertain/reasons：上表 a–d 信号，任一命中即 uncertain；
    - candidates：给 LLM 的候选格（并列列 × 参选行，≤12 个）。

    行打分与 find_cell 内部逐句同构（含转置表的主体词增补），保证「规则层觉得确定」
    的判定就是规则层真正的行为，不另造一把尺子。"""
    terms, rterms = _feature_terms(aspect, cell_terms, row_terms)
    rule = find_cell(headers, rows, terms, aspect=aspect, row_terms=rterms)
    header_texts, data, sections = _split_table_rows(headers, rows)

    # 复刻 find_cell 的特征词扩充（维度原文 token + 连字符前主体），pos 表同源
    low_terms = [t.lower() for t in terms if t]
    caller = list(low_terms)
    extra: list[str] = []
    for tok in _cell_tokens(aspect or ""):
        tl = tok.lower()
        if len(tl) < 2 or tl in _SUBJECT_STOPWORDS:
            continue
        for cand in (tl, tl.split("-")[0]):
            if ("-" in tl or cand == tl) and len(cand) >= 2 and cand not in low_terms and cand not in extra:
                extra.append(cand)
    low_terms = low_terms + extra
    low_aspect = str(aspect or "").lower()
    pos = {t: low_aspect.find(t) for t in low_terms}

    reasons: list[str] = []
    matched = _match_columns(header_texts, low_terms, pos, rows, data) if (headers and rows) else []
    if not matched:
        reasons.append("no_match")           # 表头无命中：数据行逐格匹配 / None（fallback 档）
    cols = [ci for ci, _ in matched]
    if len(cols) > 1:
        reasons.append("col_tie")            # 并列最优列 >1：find_cell 只取下标在前的

    # 行打分（与 find_cell 同构：主体词 + 转置表增补 + 节标题计分）
    row_scores: list[tuple[tuple[int, int], int]] = []
    if matched and data and (aspect or rterms):
        chosen_headers = [header_texts[c] for c in cols] if cols else []
        subject = _subject_terms(aspect or "", chosen_headers, list(rterms))
        if cols and (not any(pos.get(t, -1) < 0 for _, hits in matched for t in hits)
                     and any(pos.get(t, -1) < 0 for t in caller)):
            used_norm = [_norm_cell(h) for h in chosen_headers]
            have = {q for q, _ in subject}
            subject += [(n, "") for t in caller if pos.get(t, -1) < 0
                        and len(n := _norm_cell(t)) >= 2
                        and n not in have and not any(n in un for un in used_norm)]
        aspect_norm = _norm_cell(aspect or "")
        row_scores = [(_row_subject_score(rows[ri], subject, aspect_norm, sections.get(ri, "")), ri)
                      for ri in data]
        if row_scores:
            best = max(s[0][0] for s in row_scores)
            if best == 0:
                reasons.append("row_fallback")   # 全行不像主体：退「第一个有值的行」
            elif sum(1 for s in row_scores if s[0][0] == best) > 1:
                reasons.append("row_tie")        # 前两名行同分：行序破平，属真平票

    # 候选格：并列（或命中）列 × 参选行（并列最高分行 + 次高 + 规则取的行），≤12
    candidates = _build_candidates(header_texts, rows, data, cols, row_scores, rule)
    return {"rule": rule, "uncertain": bool(reasons), "reasons": reasons,
            "candidates": candidates, "header_texts": header_texts}


def _build_candidates(header_texts: list[str], rows: list[list[str]], data: list[int],
                      cols: list[int], row_scores: list[tuple[tuple[int, int], int]],
                      rule: tuple[int, int, str, str] | None) -> list[dict]:
    """候选格清单：规则取的格排首位（LLM 至少能「确认」规则答案，不因截断丢失），
    然后并列（或命中）列 × 参选行（并列最高分行 + 次高分 + 规则行），总数 ≤12。"""
    col_cands = cols or ([rule[1]] if rule else [])
    if not col_cands:
        col_cands = list(range(min(len(header_texts), 6)))   # 表头全不命中：前几列兜底参选
    pairs: list[tuple[int, int]] = []
    if rule and rule[1] in col_cands and rule[0] in data:
        pairs.append((rule[0], rule[1]))                     # 规则格必在候选里（不被截断挤掉）
    pick_rows: list[int] = []
    if row_scores:
        by_score = sorted({s[0][0] for s in row_scores}, reverse=True)
        for sc in by_score[:2]:                              # 最高分与次高分两档
            pick_rows += [ri for sc_i, ri in row_scores if sc_i[0] == sc]
    if rule:
        pick_rows.append(rule[0])
    seen: set[tuple[int, int]] = set(pairs)
    for ri in pick_rows:
        for ci in col_cands:
            pair = (ri, ci)
            if pair not in seen and ci < len(rows[ri]) and _has_value(rows[ri][ci]):
                seen.add(pair)
                pairs.append(pair)
    if not pairs:
        for ri in list(data)[:_MAX_ROWS_IN_CANDS]:
            for ci in col_cands:
                if ci < len(rows[ri]) and _has_value(rows[ri][ci]):
                    pairs.append((ri, ci))
    return [{"row": ri, "col": ci, "cell_text": str(rows[ri][ci]),
             "row_text": " | ".join(str(c) for c in rows[ri]),
             "col_header": str(header_texts[ci]) if ci < len(header_texts) else ""}
            for ri, ci in pairs[:_MAX_CANDIDATES]]


# ---------- 对外入口 ----------

def pick_from_table(headers: list[str], rows: list[list[str]], aspect: str,
                    *, cell_terms: list[str] | None = None,
                    row_terms: list[str] | None = None,
                    use_llm: bool | None = None) -> dict:
    """规则选格，不确定（且开关开）时补一次 LLM 挑选。

    use_llm：None=看 settings.cell_pick_llm（产品路径走开关）；True/False=评测显式指定。
    返回契约：
      {rule, uncertain, reasons, candidates,
       final: {row, col, cell_text, row_text, source: rule|llm, cell_anchor_fallback: bool},
       llm: None | {ok, cached, latency_ms, answer, fallback}}
    开关关 / LLM 不可用 / 输出越界时 final 恒等于规则结果（source=rule）——本层失败
    不改变旧行为，这是「默认关、回退保真」的硬承诺。"""
    ana = analyze_rule(headers, rows, aspect, cell_terms=cell_terms, row_terms=row_terms)
    rule = ana["rule"]
    final = {"row": None, "col": None, "cell_text": None, "row_text": None,
             "source": "rule", "cell_anchor_fallback": True}
    if rule:
        ri, ci, cell, row_text = rule
        final = {"row": ri, "col": ci, "cell_text": cell, "row_text": row_text,
                 "source": "rule", "cell_anchor_fallback": False}
    out = {**ana, "final": final, "llm": None}

    enabled = settings.cell_pick_llm if use_llm is None else bool(use_llm)
    if not enabled or not ana["uncertain"] or not ana["candidates"]:
        return out   # 关开关 / 规则确定 / 无候选可挑：零 LLM，原样返回

    llm_info = {"ok": False, "cached": False, "latency_ms": 0, "answer": None, "fallback": ""}
    sig = _signature(aspect, ana["header_texts"], ana["candidates"])
    picked = _cache_get(sig)
    if picked is not None:
        llm_info["cached"] = True
        llm_info["ok"] = True
        llm_info["answer"] = picked
    else:
        if not _llm_available():
            llm_info["fallback"] = "llm_unavailable"
            out["llm"] = llm_info
            return out
        cand_lines = "\n".join(
            f"row={c['row']} col={c['col']} cell={c['cell_text'][:60]} "
            f"row_text={c['row_text'][:160]}" for c in ana["candidates"])
        user = _PROMPT_USER.format(question=aspect,
                                   headers=" | ".join(ana["header_texts"]),
                                   candidates=cand_lines)
        t0 = time.monotonic()
        try:
            data = _call_llm([{"role": "system", "content": _PROMPT_SYSTEM},
                              {"role": "user", "content": user}])
        except Exception:            # noqa: BLE001 —— 本层失败绝不外抛（回退规则结果）
            data = None
        llm_info["latency_ms"] = int((time.monotonic() - t0) * 1000)
        if data is None:
            llm_info["fallback"] = "llm_failed"
            out["llm"] = llm_info
            return out
        picked = {"row": int(data.get("row", -1)), "col": int(data.get("col", -1))}
        llm_info["ok"] = True
        llm_info["answer"] = picked
        _cache_put(sig, picked)

    ri, ci = picked.get("row", -1), picked.get("col", -1)
    hit = next((c for c in ana["candidates"] if c["row"] == ri and c["col"] == ci), None)
    if hit is None:
        # 输出越界（或 none）→ 回退规则结果，如实记原因
        llm_info["fallback"] = "none_picked" if (int(ri) < 0 or int(ci) < 0) else "out_of_range"
        out["llm"] = llm_info
        return out
    out["final"] = {"row": hit["row"], "col": hit["col"], "cell_text": hit["cell_text"],
                    "row_text": hit["row_text"], "source": "llm",
                    "cell_anchor_fallback": False}
    out["llm"] = llm_info
    return out


def pick_cell(table_text: str, aspect: str, *, use_llm: bool | None = None) -> dict:
    """文本入口：剥表格合成前缀 → parse → pick_from_table（产品路径 impls 接线用这个）。"""
    from ..parsing.tables import parse_md_table, strip_table_prefix
    body = strip_table_prefix(table_text)
    headers, rows = parse_md_table(body)
    return pick_from_table(headers, rows, aspect, use_llm=use_llm)
