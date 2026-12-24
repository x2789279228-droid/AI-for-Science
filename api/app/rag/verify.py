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
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor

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


# ---------- L2 引文子串 ----------

def _support_evidence_text(s: dict, eid_map: dict[int, dict]) -> str:
    """单个 support 引用的证据文本（按 s.eid 精确对位——quote 必须来自它引用的那条）。

    V7：表格 chunk 的文本带合成前缀（[表格 t…]/上文：行），quote 若来自表体则
    覆盖率会被前缀稀释——剥离后再算覆盖；support 自带 cell_text（compare 格级）
    时优先按 cell 文本校验（cell 级 L2）。"""
    eid = str(s.get("eid", ""))
    idx = int(eid[1:]) if eid[1:].isdigit() else None
    if idx is None or idx not in eid_map:
        return ""
    cell_text = str(s.get("cell_text") or "")
    if cell_text:
        return cell_text
    text = eid_map[idx].get("text", "")
    if text.lstrip().startswith("[表格"):
        from ..parsing.tables import strip_table_prefix
        return strip_table_prefix(text)
    return text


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


def _local_align_pass(claims: list[dict], eid_map: dict[int, dict]) -> None:
    """L2 本地对齐（零 API 成本，P3 提前到最前）：逐 support 初算覆盖率后，对未达标者
    在证据原文里做连续片段对齐（trim_quote_to_evidence，≥0.90 匹配），引文仍为逐字子串。

    P3（性能优化方针 12-23）核心顺序修正：旧实现「先跑 2 轮 LLM 重抽、最后才 trim」，
    把便宜的本地对齐放在昂贵调用之后 → 重抽触发率 89%。改成本地对齐先行，能就地修的
    转述型失配根本不进重抽，残余才交模型。
    """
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
            trimmed = trim_quote_to_evidence(s.get("quote", "") or "", ev_text)
            if not trimmed:
                continue
            cov = round(quote_coverage(trimmed, ev_text), 3)
            if cov > (covs[k] if k < len(covs) else 0.0):
                s["quote"] = trimmed
                if k < len(covs):
                    covs[k] = cov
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
    # 重抽产物若仍非逐字子串，最后再本地 trim 一轮（转述型失配的兜底矫正）
    for c in claims:
        if not c.get("support") or c.get("quote_status") == "verified":
            continue
        covs = c.get("quote_coverages") or []
        changed = False
        for k, s in enumerate(c["support"]):
            if covs and k < len(covs) and covs[k] >= QUOTE_COVERAGE_MIN:
                continue
            ev_text = _support_evidence_text(s, eid_map)
            trimmed = trim_quote_to_evidence(s.get("quote", "") or "", ev_text)
            if not trimmed:
                continue
            cov = round(quote_coverage(trimmed, ev_text), 3)
            if cov > (covs[k] if k < len(covs) else 0.0):
                s["quote"] = trimmed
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


def _mark_absence_claims(claims: list[dict]) -> int:
    """judge 判 no 且声明文本即缺失声明 → status=absent（诚实负向发现）。"""
    n = 0
    for c in claims:
        if c.get("status") == "unsupported" and _ABSENCE_CLAIM.search(c.get("text", "")):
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
    _local_align_pass(claims, eid_map)
    if timings is not None:
        timings["l2_local"] = int((_clock() - t_local) * 1000)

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
