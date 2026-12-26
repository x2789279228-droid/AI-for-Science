"""抽取式应答与 LLM 论断（R7 自 answering.py 逐字迁出）。"""
from __future__ import annotations

import re
from typing import Any

from ...llm import client as llm
from ...llm.prompts import resolve as _resolve
from ...llm.schemas import ClaimList
from .. import answering as _pkg
from ..cjk import cjk_bigram
from .compose import (
    _EXTRACTIVE_STOP,
    CONTEXT_CAP,
    _with_language,
)
from .prompts import (
    _FIGURE_READOUT_NOTE,
    _TIME_WINDOW_NOTE,
    NO_EVIDENCE,
    SYSTEM_CLAIMS,
    SYSTEM_QA,
    SYSTEM_QA_GENERAL,
)

_CJK = re.compile(r"[\u4e00-\u9fff]")
# 二元词里出现这些纯语法字就不是实义词（「这篇」「的和」「是什么」）：留着只会稀释重合比例
_CJK_STOP_CHARS = frozenset("的了吗呢吧啊这那是和与或及")
_SENT_SPLIT = re.compile(r"(?<=[。！？])\s*|(?<=[.!?])\s+")


def _query_terms(question: str) -> list[str]:
    """问题 → 摘句用的匹配词（≤12）：拉丁词整词，汉字串切二元。

    此前只按「非单词字符」切分，而单词字符类含汉字：一整句中文成了一个「词」，等于要求
    证据句包含整句问题才算命中——LLM 不可用时的降级问答对中文问题必然「未找到依据」。
    汉字串改用与入库检索同一套二元切法（cjk_bigram），「核心方法」→ 核心 / 心方 / 方法。"""
    terms: list[str] = []
    for tok in re.split(r"[^\w]+", question):
        if len(tok) < 2:
            continue
        if _CJK.search(tok):
            terms += [g for g in cjk_bigram(tok).split() if len(g) == 2 and _CJK.search(g)]
        else:
            terms.append(tok.lower())
    terms = [t for t in terms if t not in _EXTRACTIVE_STOP and not (set(t) & _CJK_STOP_CHARS)]
    return list(dict.fromkeys(terms))[:12]


def _split_sentences(text: str) -> list[str]:
    """句级切分。拉丁终止符后仍要求空白（保留原口径）；中文终止符后不必有空白——
    中文段落句号后通常紧跟下一句，原口径整段算一句、因超长被整段跳过，一句也摘不出。"""
    return [s.strip() for s in _SENT_SPLIT.split(text) if s and s.strip()]


def extractive_answer(question: str, hits: list[dict]) -> tuple[str, list[dict]]:
    """无 LLM 降级：句子级关键词匹配摘句，逐句挂 [E#] 原文锚点。诚实标注模式。"""
    q_terms = _query_terms(question)
    if not q_terms:
        q_terms = [question.lower()[:20]]

    scored: list[tuple[float, str, dict, int]] = []
    for n, h in enumerate(hits, 1):
        for sent in _split_sentences(h["text"]):
            # 汉字信息密度高：25 个字符的中文是一句长话，最短句长按是否含汉字分别取
            min_len = 8 if _CJK.search(sent) else 25
            if len(sent) < min_len or len(sent) > 400:
                continue
            s_low = sent.lower()
            overlap = sum(1 for t in set(q_terms) if t in s_low)
            if overlap:
                scored.append((overlap / len(set(q_terms)), sent, h, n))
    scored.sort(key=lambda x: -x[0])

    claims: list[dict] = []
    answer_parts: list[str] = []
    used: set[str] = set()
    for score, sent, h, n in scored[:5]:
        key = sent[:80]
        if key in used:
            continue
        used.add(key)
        answer_parts.append(f"{sent} [E{n}]")
        claims.append({"text": sent, "status": "supported",
                       "support": [{"eid": f"E{n}", "page": h["page"] + 1,
                                    "section_path": h["section_path"],
                                    "chunk_id": h["chunk_id"], "quote": sent[:160],
                                    "match_score": round(score, 3)}]})
    if not answer_parts:
        return NO_EVIDENCE, []
    note = ("\n\n> ⚠️ 当前处于**抽取式证据模式**（未配置 LLM 或调用失败）：以上句子为检索原文摘录，"
            "非模型生成综述。配置 LLM key 后自动升级为生成式溯源问答。")
    return "\n\n".join(answer_parts) + note, claims


def _parse_eid(e: Any) -> int | None:
    """LLM 返回的 evidence_ids 兼容解析：1 / 1.0 / "1" / "E1" 都收。"""
    if isinstance(e, bool):
        return None
    if isinstance(e, int):
        return e
    if isinstance(e, float) and e.is_integer():
        return int(e)
    if isinstance(e, str):
        m = re.match(r"^E?(\d+)$", e.strip(), re.IGNORECASE)
        if m:
            return int(m.group(1))
    return None


# 论断句之后、同一句之内的第一个引用标记组（句末引用 [E1][E3] 算一组；跨句的不算）
_CIT_TAIL = re.compile(r"(?:[^。！？\n.]|\.(?=\S))*?((?:\[E\d+\])+)")


_SQUASH = str.maketrans("", "", "$ \t\r")


def _citations_after(answer: str, claim_text: str) -> list[int]:
    """论断句在答案里的出处（P3 修复四轮兜底）：模型没给 evidence_ids 时，用答案自己标的 [E#]。

    2.2.0 起论断拆解按出处各要一句逐字引文，模型偶尔因为「摘不出逐字原文」把整条论断的出处
    留空（实测集中在公式符号释义这类转述句）——而答案里那句话其实带着 [E#]。这里把论断原文
    在答案里定位（忽略 $ 与空白；整句找不到再找句尾 10 字），只取**同一句之内**、其后第一个
    引用标记组的编号；跨句的不算。"""
    text = str(claim_text or "").strip().rstrip("。.!！?？;；,，")   # 句尾标点不入定位（引用标在标点前）
    if len(text) < 6:
        return []
    pos = answer.find(text)
    if pos >= 0:
        end = pos + len(text)
    else:
        keep = [i for i, ch in enumerate(answer) if ch not in "$ \t\r"]
        squashed, t_sq = answer.translate(_SQUASH), text.translate(_SQUASH)
        at, n = squashed.find(t_sq), len(t_sq)      # 整句找不到再找句尾 10 字
        if at < 0 and n >= 10:
            at, n = squashed.find(t_sq[-10:]), 10
        if at < 0:
            return []
        end = keep[at + n - 1] + 1
    m = _CIT_TAIL.match(answer, end)
    return [int(n) for n in re.findall(r"\[E(\d+)\]", m.group(1))] if m else []


def llm_claims(answer: str, hits: list[dict]) -> tuple[list[dict], dict[int, dict]]:
    """ClaimTrace：一次结构化调用把答案拆成原子论断（经 Pydantic 校验 + 修复重试）。

    返回 (claims, eid_map)：claim.support 携带 eid + 块级锚点（页码 1 基），
    quote 交由 rag/verify.py 做 L2 子串校验（此处只透传 LLM 输出）。
    """
    context, eid_map = _pkg.format_context(hits)
    system, pv = _resolve("claims", "system_claims", SYSTEM_CLAIMS)
    data = llm.chat_json_validated(
        [{"role": "system", "content": system},
         {"role": "user", "content": f"<answer>\n{answer}\n</answer>\n<context>\n{context[:CONTEXT_CAP]}\n</context>"}],
        ClaimList, retries=1, module="claims", audit_prompt=answer[:200], prompt_version=pv,
    )
    if not data:
        return [], eid_map
    out: list[dict] = []
    for c in data.get("claims", []):
        if not isinstance(c, dict) or not c.get("text"):
            continue
        # schema 已把 evidence_ids 宽松矫正为 int 列表；此处只按证据包过滤
        eids = [n for n in c.get("evidence_ids") or [] if n in eid_map]
        backfilled = False
        if not eids:      # 模型没给（或全给了无效编号）：答案里这句话自带的 [E#] 就是他标的出处
            eids = [n for n in _citations_after(answer, c["text"]) if n in eid_map]
            backfilled = bool(eids)
        # P3 修复四轮：每个出处取**它自己**的逐字引文（quotes[E#]）。模型只给了单条
        # quote 时沿用旧行为（复制到每个出处），交给 L2 本地对齐与残余重抽兜底。
        # 键按 evidence_ids 同一套宽容解析收（1 / "2" / "E2"）——不依赖上游是否已过 schema。
        qmap: dict[int, str] = {}
        for key, val in (c.get("quotes") or {}).items():
            n = _parse_eid(key)
            if n is not None and str(val or "").strip():
                qmap[n] = str(val).strip()
        base_quote = str(c.get("quote") or "")
        support = []
        for e in dict.fromkeys(eids):
            h = eid_map[e]
            support.append({"eid": f"E{e}", "page": h["page"] + 1,
                            "section_path": h["section_path"], "chunk_id": h["chunk_id"],
                            "quote": qmap.get(e) or base_quote})
        claim = {"text": c["text"], "status": "supported" if support else "unsupported",
                 "support": support}
        if backfilled:
            claim["evidence_backfilled"] = True   # 引文为空，L2 必然走残余重抽取句
        out.append(claim)
    return out, eid_map


def build_qa_messages(question: str, hits: list[dict], language: str = "",
                      doc_mode: str = "paper", aspects: list[str] | None = None,
                      missing: list[str] | None = None,
                      memory_block: str = "", time_note: str = "",
                      time_window: dict | None = None, tool_block: str = "") -> list[dict]:
    """QA 消息组装。doc_mode=general 时选用普通模式槽位（system_qa_general）——
    两套提示词并存：学术槽位文本与版本不受普通模式影响。
    aspects/missing（v2.3.0 分级作答）：复合问题的子问题清单与证据缺失面，
    供 responder 按「能答的作答 + 缺失面单列」分级输出；均为空时消息与旧版一致。
    memory_block（模块七）：注入记忆时间线 <memory_timeline> 块（[M#] 编号空间独立）。
    time_window/time_note（时序生态第 2 步）：有窗时证据标签带年份（_pkg.format_context）
    并注入 <time_window_note> 说明块（qa.yaml 版本化槽位）；缺省 → 消息与旧版一致。
    tool_block（ReAct 外部工具）：注入 <tool_notes> 块——模型经 Function Calling 调用外部
    API（arXiv / GitHub）的结果。非库内证据：不可标 [E#]，引用时注明来源工具；为空时消息与旧版一致。"""
    context, _ = _pkg.format_context(hits, time_window=time_window)
    if doc_mode == "general":
        system, _ = _resolve("qa", "system_qa_general", SYSTEM_QA_GENERAL)
    else:
        system, _ = _resolve("qa", "system_qa", SYSTEM_QA)
    if memory_block:
        # 记忆时间线合法例外（r9 A/B 评测驱动）：与规则 1 同层级声明，否则
        # 「禁止外部知识」会把用户本人的历史记忆压制成分级拒答（实测复现）
        system += (
            "\n【记忆时间线例外】用户消息中 <memory_timeline> 的 [M#] 记忆，"
            "是本系统为该用户记录的历史研究事实（假设/实验/决定/偏好及其演化），"
            "不属于外部知识。当用户问题涉及其历史研究（如「我之前的假设现在怎么样」）时，"
            "**必须依据时间线内容回答，并在相应论断后紧跟 [M编号] 引用**"
            "（引用格式同 [E#] 规则；M# 不适用于「未找到依据」的判定）——"
            "这优先于本提示词中「仅使用 <context> 证据」的限制。"
            "论文内容相关论断仍只以 [E#] 为准，M# 与 E# 不得互相冒用。")
    if tool_block:
        # 外部工具补充资料例外（ReAct）：<tool_notes> 是模型调用外部 API 带回的结果，
        # 溯源锚点对不上库内 chunk——不能给它标 [E#]，但也不能让「仅使用 <context> 证据」
        # 把它压成拒答（用户问的就是库外内容）。与记忆例外同层级声明，规则才站得住。
        system += (
            "\n【外部工具补充资料】用户消息中 <tool_notes> 的内容来自外部工具（如 arXiv 检索、"
            "GitHub 检索）的结果，不属于库内证据：不能为其标注 [E编号]，也不适用 [M编号]。"
            "仅当问题涉及库外文献、开源实现等 <context> 无法回答的内容时使用；"
            "把这部分内容单独成段（如「相关新论文（来自 arXiv 检索）」），"
            "并在句末注明来源工具。涉及库内论文的论断仍只以 [E#] 为准、照常标注。")
    blocks = [f"<context>\n{context}\n</context>"]
    if time_note:
        note_txt, _v = _resolve("qa", "time_window_note", _TIME_WINDOW_NOTE)
        blocks.append("<time_window_note>\n"
                      + note_txt.replace("{window}", time_note) + "\n</time_window_note>")
    if any((h.get("kind") == "figure") for h in hits):
        # 深挖工程 3.1(3)：图块证据带「图说明（模型生成）」读数时的防洗白约束
        note_txt, _v = _resolve("qa", "figure_readout_note", _FIGURE_READOUT_NOTE)
        blocks.append("<figure_readout_note>\n" + note_txt + "\n</figure_readout_note>")
    if memory_block:
        blocks.append(f"<memory_timeline>\n{memory_block}\n</memory_timeline>")
    if tool_block:
        blocks.append(f"<tool_notes>\n{tool_block}\n</tool_notes>")
    if aspects:
        blocks.append("<sub_questions>\n" + "\n".join(f"- {a}" for a in aspects) + "\n</sub_questions>")
    if missing:
        blocks.append("<coverage_note>\n"
                      "以下子问题在检索阶段未获得直接证据（检索面缺失），"
                      "回答时请在「未能回答的部分」一节如实单列：\n"
                      + "\n".join(f"- {m}" for m in missing) + "\n</coverage_note>")
    blocks.append(f"问题：{question}")
    return [{"role": "system", "content": _with_language(system, language)},
            {"role": "user", "content": "\n\n".join(blocks)}]


def hit_summary(hits: list[dict], limit: int = 8) -> list[dict]:
    """SSE retrieval 事件的 hits 载荷（页码 1 基；协议与前端兼容）。
    year/in_window/time_demoted（时序生态第 2 步）：仅命中带窗打标时出现（键缺省即省略）。"""
    keys = ("chunk_id", "paper_id", "section_path", "score", "rrf", "kind", "aspect",
            "aspects", "rerank")
    out = []
    for h in hits[:limit]:
        item = {k: h.get(k) for k in keys} | {"text": h.get("text", "")[:300]}
        item["page"] = h.get("page", 0) + 1  # 0 基 → 1 基
        if h.get("year"):
            item["year"] = h["year"]
            item["in_window"] = h.get("in_window")
        if h.get("time_demoted"):
            item["time_demoted"] = True
        out.append(item)
    return out


# ---------- support 级原句块锚点（细粒度 P0：chunk 级 → 原句块级） ----------
