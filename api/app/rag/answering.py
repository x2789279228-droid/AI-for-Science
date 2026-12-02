"""应答原子能力（供 responder 节点复用）。

四层防御在生成侧的落地：Evidence Pack 显式编号（E1..En）→ 强制 [E#] 引用生成 →
引用后验校验（L1 存在性）→ ClaimTrace 逐论断（L2/L3/L4 校验见 rag/verify.py）→
查无依据拒答（附最接近证据）→ 无 LLM 抽取式降级。

引用标记：[E3] —— 编号对应 format_context 打包的证据片段，校验/溯源精确到块级
（page/bbox/section_path 随 eid_map 可回查）。SSE 对外页码统一 1 基（人读页码）。
"""
from __future__ import annotations

import json
import re
from itertools import pairwise
from typing import Any

from ..llm import client as llm
from ..llm.prompts import resolve as _resolve
from ..llm.schemas import ClaimList

CIT = re.compile(r"\[E(\d+)\]")
CIT_M = re.compile(r"\[M(\d+)\]")   # 模块七：记忆引用独立编号空间（与 E# 互不干扰）

SYSTEM_QA = (
    "你是一名严谨的科研文献问答助手。回答规则：\n"
    "1. 只允许使用 <context> 中提供的证据片段作答，禁止使用任何外部知识。\n"
    "2. 每个事实性论断后必须紧跟引用标记，格式：[E编号]，编号取自证据片段的方括号标签"
    "（如 [E1]、[E3]），禁止引用 <context> 中不存在的编号。\n"
    "3. 分级作答：问题是复合问题时先看哪些子问题有据可答。能答的子问题照常作答（带引用）；"
    "答不了的子问题不得脑补，在回答末尾单列一节「未能回答的部分」，逐条写明"
    "「文档未明确说明：<子问题>」。证据中与子问题直接相关的表述（操作步骤、用量约束、参数等）"
    "即使零散，也要如实转述并紧跟引用，再注明「文档仅提及该表述，未进一步说明」；"
    "不得因表述零散而把相关子问题整体拒答。仅当所有子问题都无据可答时，才整体回答："
    "「【未找到依据】检索到的片段无法回答该问题。」并给出建议（换关键词/指定论文）。"
    "「未能回答的部分」一节只允许用「未明确说明/未能回答」措辞，禁止出现「未找到依据」字样。\n"
    "4. 不确定的内容宁可不写；禁止编造数字、结论与引用；数值必须逐字来自证据原文。"
)

SYSTEM_CLAIMS = (
    "你是论断拆解器。将答案拆成原子论断数组，每个论断标注其支撑证据与原文引句。\n"
    "输出 JSON：{\"claims\":[{\"text\":\"论断原文\",\"evidence_ids\":[支撑证据编号数组],"
    "\"quote\":\"论断依据的原文片段，**必须从对应证据文本中逐字复制**（可截取连续片段，"
    "禁止改写时态、合并多句、省略或替换任何词——宁可只引短的一个分句，也不要转述）\"}]}。"
    "仅依据答案与证据标签判断；证据编号必须来自 <context> 标签，"
    "论断在证据中无出处时 evidence_ids 给空数组。"
)

REFUSAL_CHITCHAT = (
    "我是 Meridian 文献问答助手，只回答与库内论文相关的问题。"
    "请先在文献库上传 PDF，然后就该论文内容向我提问。"
)

NO_EVIDENCE = "【未找到依据】检索到的片段无法回答该问题。建议：换关键词重问，或确认已选中相关论文。"

COMPARE_REFUSAL = (
    "【Compare Agent · 范围校验】跨文对比需要选中 **2 篇及以上** 论文，当前只有 {n} 篇。\n\n"
    "建议：\n"
    "- 在文献库中再勾选一篇论文后重新提问；\n"
    "- 或改用 **Reader Agent（单篇精读）** 就当前论文提问。\n"
    "> 我不会用单篇内容冒充对比结论。"
)

# ---- 普通模式（doc_mode=general）专用文案：与学术版并存、互不覆盖 ----
# 规则约束与学术版逐条同构，仅角色框架/措辞去论文语境（两套提示词并存，专业零回归）
SYSTEM_QA_GENERAL = (
    "你是一名严谨的文档问答助手，服务对象是库内的任意 PDF 文档（教材/讲义/报告/手册/合同等）。回答规则：\n"
    "1. 只允许使用 <context> 中提供的证据片段作答，禁止使用任何外部知识。\n"
    "2. 每个事实性论断后必须紧跟引用标记，格式：[E编号]，编号取自证据片段的方括号标签"
    "（如 [E1]、[E3]），禁止引用 <context> 中不存在的编号。\n"
    "3. 分级作答：问题是复合问题时先看哪些子问题有据可答。能答的子问题照常作答（带引用）；"
    "答不了的子问题不得脑补，在回答末尾单列一节「未能回答的部分」，逐条写明"
    "「文档未明确说明：<子问题>」。证据中与子问题直接相关的表述（操作步骤、用量约束、参数等）"
    "即使零散，也要如实转述并紧跟引用，再注明「文档仅提及该表述，未进一步说明」；"
    "不得因表述零散而把相关子问题整体拒答。仅当所有子问题都无据可答时，才整体回答："
    "「【未找到依据】检索到的片段无法回答该问题。」并给出建议（换关键词/指定文档）。"
    "「未能回答的部分」一节只允许用「未明确说明/未能回答」措辞，禁止出现「未找到依据」字样。\n"
    "4. 不确定的内容宁可不写；禁止编造数字、结论与引用；数值必须逐字来自证据原文。"
)

REFUSAL_CHITCHAT_GENERAL = (
    "我是 Meridian 文档问答助手，只回答与库内文档相关的问题。"
    "请先在文档库上传 PDF，然后就该文档内容向我提问。"
)

NO_EVIDENCE_GENERAL = "【未找到依据】检索到的片段无法回答该问题。建议：换关键词重问，或确认已选中相关文档。"

COMPARE_REFUSAL_GENERAL = (
    "【Compare Agent · 范围校验】多文档对比需要选中 **2 份及以上** 文档，当前只有 {n} 份。\n\n"
    "建议：\n"
    "- 在文档库中再勾选一份文档后重新提问；\n"
    "- 或改用 **Reader Agent（单篇精读）** 就当前文档提问。\n"
    "> 我不会用单份内容冒充对比结论。"
)

SYSTEM_QA_COMPARE = (
    "你是一名严谨的跨论文对比分析助手。回答规则：\n"
    "1. 只允许使用 <context> 中的证据片段与 <compare_table> 对齐表作答，禁止使用任何外部知识。\n"
    "2. 按维度组织回答：每个维度一行/一段，行内明确标注结论来自哪篇论文"
    "（用证据标签中的论文代号 P1/P2 或标题）。\n"
    "3. 每个事实性论断后必须紧跟引用标记 [E编号]，编号取自证据片段标签，"
    "禁止引用 <context> 中不存在的编号。\n"
    "4. 两个论文在同一维度结论冲突时，必须双侧并列呈现，禁止擅自合并或替用户裁决。\n"
    "5. 对齐表中某篇某维度标记「未找到」时，如实写明该篇未检索到相关内容，禁止脑补。\n"
    "6. 不确定的内容宁可不写；禁止编造数字、结论与引用；数值必须逐字来自证据原文。"
)

# 普通模式 Compare：同为文档对比（教材/报告等），规则同构、措辞去论文语境
SYSTEM_QA_COMPARE_GENERAL = (
    "你是一名严谨的多文档对比分析助手（面向教材/报告/手册等任意 PDF 文档）。回答规则：\n"
    "1. 只允许使用 <context> 中的证据片段与 <compare_table> 对齐表作答，禁止使用任何外部知识。\n"
    "2. 按维度组织回答：每个维度一行/一段，行内明确标注结论来自哪份文档"
    "（用证据标签中的文档代号 P1/P2 或标题）。\n"
    "3. 每个事实性论断后必须紧跟引用标记 [E编号]，编号取自证据片段标签，"
    "禁止引用 <context> 中不存在的编号。\n"
    "4. 两份文档在同一维度结论冲突时，必须双侧并列呈现，禁止擅自合并或替用户裁决。\n"
    "5. 对齐表中某份文档某维度标记「未找到」时，如实写明该份未检索到相关内容，禁止脑补。\n"
    "6. 不确定的内容宁可不写；禁止编造数字、结论与引用；数值必须逐字来自证据原文。"
)

WRITER_MIN_EVIDENCE = 3

WRITER_REFUSAL = (
    "【Writer Agent · 证据池校验】当前证据池只有 {n} 块（要求 ≥{m} 块），不足支撑一篇有据可查的写作。\n\n"
    "我不会在无证据的情况下凭空生成文稿。建议：\n"
    "- 换更具体的问题让检索命中更多相关段落；\n"
    "- 或先用 **Reader Agent（单篇精读）** 确认文献里有相关内容。\n"
    "> Evidence-First：没有证据就没有写作。"
)

SYSTEM_QA_WRITER = (
    "你是一名严谨的学术写作助手。根据给定的证据池写一篇带引用的短文（≤600字）。规则：\n"
    "1. 只允许使用 <context> 中的证据片段作答，禁止使用任何外部知识。\n"
    "2. 严格按 <outline> 的大纲结构分节输出（小节标题加粗），不要增删小节。\n"
    "3. 每个事实性论断后必须紧跟引用标记 [E编号]，编号取自证据片段标签，"
    "禁止引用 <context> 中不存在的编号。\n"
    "4. 证据不足以支撑的小节，如实写「（本节证据不足，仅列出待补要点）」，禁止脑补。\n"
    "5. 语言学术、克制，不使用感叹号；禁止编造数字、结论与引用；数值必须逐字来自证据原文。"
)

SYSTEM_QA_GRAPH = (
    "你是引用关系分析助手。依据 <graph_metrics>（由 references 元数据真实计算，含 PageRank/度）"
    "与 <context> 中的证据片段，写一段引用关系综述（≤300字）。规则：\n"
    "1. 指标数字只允许来自 <graph_metrics>，禁止编造或四舍五入夸大。\n"
    "2. 原文内容性论断必须带 [E编号] 引用标记（编号取自证据片段标签）。\n"
    "3. 图中边很少时如实说明（如「库内仅 X 篇论文，引用边 Y 条，指标仅供参考」），禁止夸大图谱结论。\n"
    "4. external_count>0 时说明存在未能匹配到库内论文的外部引用。"
)

# ---- Prompt 版本化（app/prompts/*.yaml 优先，缺失/非法回退上方内置常量；4.5）----
# system_* 在 build_*_messages 内运行时 resolve（支持 PROMPT_VARIANT 运行时 A/B）；
# 拒答文案为静态拷贝，模块加载时 resolve 一次。
REFUSAL_CHITCHAT, _ = _resolve("qa", "refusal_chitchat", REFUSAL_CHITCHAT)
NO_EVIDENCE, _ = _resolve("qa", "no_evidence", NO_EVIDENCE)
COMPARE_REFUSAL, _ = _resolve("compare", "compare_refusal", COMPARE_REFUSAL)
WRITER_REFUSAL, _ = _resolve("writer", "writer_refusal", WRITER_REFUSAL)
REFUSAL_CHITCHAT_GENERAL, _ = _resolve("qa", "refusal_chitchat_general", REFUSAL_CHITCHAT_GENERAL)
NO_EVIDENCE_GENERAL, _ = _resolve("qa", "no_evidence_general", NO_EVIDENCE_GENERAL)
COMPARE_REFUSAL_GENERAL, _ = _resolve("compare", "compare_refusal_general", COMPARE_REFUSAL_GENERAL)

# 时序生态（第 2 步）：时间窗说明槽位（qa.yaml 版本化，缺失回退内置）
_TIME_WINDOW_NOTE = (
    "用户所问带发表时间窗：{window}。规则：优先依据窗内证据作答；"
    "证据标签中的「XXXX年发表」是该证据所在论文的发表年份；"
    "标注「发表年份超出所问时间窗」的证据与所问时段不符，禁止引用它们支持时间性结论，"
    "确需引用时必须如实说明其年份超出所问时间窗；未标注年份的证据发表年份未知，不作时间判断。")

# 深挖工程 3.1(3)：图证据的模型读数防洗白约束（图块含「图说明（模型生成）」时注入）
_FIGURE_READOUT_NOTE = (
    "证据中的图块带「图说明（模型生成）」——其中的数值是模型从图上读出的读数，"
    "未经人工核对。回答时：标注为模型读数的数值不得写入答案，除非图注或正文里有同样的数；"
    "需要给出图上数值时，只引用图注原文或正文报告的数，或如实说明「图上读数未经核对」。")


def time_window_note(window: dict | None) -> str:
    """PubWindow.to_dict() → 注入用户消息的「时间窗 …」短语（槽位 {window} 占位）。"""
    if not window:
        return ""
    return f"时间窗 {window.get('label', '')}"


def build_writer_messages(question: str, outline: dict, hits: list[dict],
                          language: str = "") -> list[dict]:
    """Writer Agent 专属消息：大纲 + 证据池。"""
    context, _ = format_context(hits)
    outline_txt = json.dumps(outline, ensure_ascii=False)
    system, _ = _resolve("writer", "system_writer", SYSTEM_QA_WRITER)
    return [{"role": "system", "content": _with_language(system, language)},
            {"role": "user", "content":
                f"<outline>\n{outline_txt}\n</outline>\n\n<context>\n{context}\n</context>"
                f"\n\n写作请求：{question}"}]


def build_graph_messages(metrics: dict, question: str, hits: list[dict],
                         language: str = "") -> list[dict]:
    """Graph Agent 专属消息：真实计算的图谱指标 + 证据池。"""
    context, _ = format_context(hits) if hits else ("（无补充证据片段）", {})
    metrics_txt = json.dumps(metrics, ensure_ascii=False)
    system, _ = _resolve("graph", "system_graph", SYSTEM_QA_GRAPH)
    return [{"role": "system", "content": _with_language(system, language)},
            {"role": "user", "content":
                f"<graph_metrics>\n{metrics_txt}\n</graph_metrics>\n\n<context>\n{context}\n</context>"
                f"\n\n问题：{question}"}]


def build_compare_messages(question: str, table: dict | None, hits: list[dict],
                           language: str = "", doc_mode: str = "paper",
                           time_window: dict | None = None) -> list[dict]:
    """Compare Agent 专属消息：上下文 + 维度对齐表。doc_mode=general 时选用普通模式槽位。
    time_window（时序生态第 2 步）：多篇范围题证据标签带年份（format_context 共用）。"""
    context, _ = format_context(hits, time_window=time_window)
    table_txt = json.dumps(table, ensure_ascii=False) if table else "（无对齐表）"
    if doc_mode == "general":
        system, _ = _resolve("compare", "system_compare_general", SYSTEM_QA_COMPARE_GENERAL)
    else:
        system, _ = _resolve("compare", "system_compare", SYSTEM_QA_COMPARE)
    return [{"role": "system", "content": _with_language(system, language)},
            {"role": "user", "content":
                f"<context>\n{context}\n</context>\n\n<compare_table>\n{table_txt}\n</compare_table>"
                f"\n\n对比问题：{question}"}]


def _with_language(system: str, language: str) -> str:
    """语言边界 guardrail：intent.language 指示用户语言 → 中文问中文答。"""
    return f"{system}\n语言边界：使用 {language or 'zh'} 回答。" if language else system


def build_paper_labels(hits: list[dict]) -> dict[str, str]:
    """多论文时给 paper_id 分配 P1/P2 代号（按首次出现顺序），单篇返回空映射。"""
    papers = list(dict.fromkeys(h.get("paper_id", "") for h in hits))
    if len(papers) <= 1:
        return {}
    return {pid: f"P{i + 1}" for i, pid in enumerate(papers)}


def format_context(hits: list[dict], time_window: dict | None = None) -> tuple[str, dict[int, dict]]:
    """hits → 显式编号 Evidence Pack（E1..En）；返回 (文本, eid→hit 映射用于后验与溯源)。

    time_window（时序生态第 2 步，三层防线第③层的前置）：仅在**有窗**时证据标签
    加发表年份，窗外证据加「（发表年份超出所问时间窗）」；无窗调用标签与旧版
    逐字节一致（默认参数 None，无窗零影响约束）。"""
    labels = build_paper_labels(hits)
    parts: list[str] = []
    eid_map: dict[int, dict] = {}
    for i, h in enumerate(hits, 1):
        sec = h.get("section_path") or "前言"
        where = f"p{h['page'] + 1}"  # 对外 1 基人读页码
        meta = ""
        if time_window and h.get("year"):
            meta = f" · {h['year']}年发表"
            if h.get("in_window") is False:
                meta += "（发表年份超出所问时间窗）"
        tag = (f"[E{i}] ({labels[h['paper_id']] + ' · ' if h.get('paper_id') in labels else ''}"
               f"{where}, §{sec}{meta}) ")
        parts.append(f"{tag}\n{h['text'][:1200]}")
        eid_map[i] = h
    return "\n\n".join(parts), eid_map


def build_anchors(eid_map: dict[int, dict]) -> dict[str, dict]:
    """eid_map → final.anchors：E# → 块级溯源锚点（页码 1 基，bbox 归一化）。

    时序生态：命中带 year/in_window（检索层打标）、freshness（responder 注入）
    时顺带下发——字段缺省即不出现在锚点上（旧会话/无窗回放零影响）。"""
    labels = build_paper_labels(list(eid_map.values()))
    out: dict[str, dict] = {}
    for eid, h in eid_map.items():
        a: dict = {
            "page": h["page"] + 1,  # 1 基
            "section_path": h.get("section_path") or "前言",
            "paper_id": h.get("paper_id", ""),
            "paper_label": labels.get(h.get("paper_id", ""), ""),
            "bbox": h.get("bbox") or [],
            "chunk_id": h.get("chunk_id", ""),
            "block_ids": h.get("block_ids") or [],
        }
        # 深挖工程 3.5：图块锚点带 kind/figure_id（前端证据卡出缩略图与标签）
        if h.get("kind"):
            a["kind"] = h["kind"]
        if h.get("figure_id"):
            a["figure_id"] = h["figure_id"]
        if h.get("year"):
            a["year"] = h["year"]
            a["in_window"] = h.get("in_window")
        fresh = h.get("freshness") or {}
        if fresh:
            a["version"] = fresh.get("version") or ""
            a["superseded_by"] = fresh.get("superseded_by") or ""
            a["cited_by_newer"] = fresh.get("cited_by_newer") or 0
        out[f"E{eid}"] = a
    return out


def validate_citations(answer: str, eid_map: dict[int, dict]) -> tuple[str, list[str]]:
    """引用后验校验（L1 存在性）：每个 [E#] 的编号必须在本次证据包内，无效锚点剔除。"""
    guardrails: list[str] = []
    valid = set(eid_map)

    def check(m: re.Match) -> str:
        n = int(m.group(1))
        if n in valid:
            return m.group(0)
        guardrails.append(f"invalid_citation:E{n}")
        return ""

    cleaned = CIT.sub(check, answer)
    if not CIT.search(answer):
        guardrails.append("no_citation_found")
    return cleaned, sorted(set(guardrails))


def validate_memory_citations(answer: str, n_memory: int) -> tuple[str, list[str]]:
    """[M#] 独立编号校验（模块七，清单 §2.9）：只做 L1 存在性——编号必须落在本次注入的
    M1..Mn 内，无效剔除 + guardrail。与 E# 校验互不干扰；M# 是可选回指，不参与
    no_citation_found / L2 覆盖率 / 定向重生成（记忆不是论文证据）。"""
    guardrails: list[str] = []

    def check(m: re.Match) -> str:
        n = int(m.group(1))
        if 1 <= n <= n_memory:
            return m.group(0)
        guardrails.append(f"invalid_memory_citation:M{n}")
        return ""

    if n_memory <= 0:
        # 未注入任何记忆时出现 [M#] 一律视为幻觉引用，剔除
        def strip_all(mm: re.Match) -> str:
            guardrails.append(f"invalid_memory_citation:M{mm.group(1)}")
            return ""
        cleaned = CIT_M.sub(strip_all, answer)
    else:
        cleaned = CIT_M.sub(check, answer)
    return cleaned, sorted(set(guardrails))


def near_evidence_block(hits: list[dict], k: int = 3, missing: list[str] | None = None) -> str:
    """拒答时附「最接近的 k 条证据」（设计文档拒答策略：供人工判断，而非硬编）。
    missing（v2.3.0）：证据缺失的检索面清单——先如实列出「文档未明确说明」的方面，
    用户不再看到「明明有相关内容却说没有」的整题拒答。"""
    if not hits:
        return ""
    head = "、".join(missing[:4]) if missing else ""
    title = (f"未在文档中找到明确表述的方面：{head}。" if head else "未找到明确表述。")
    lines = ["", "", f"> **{title}**最接近的证据（供人工判断）："]
    for i, h in enumerate(hits[:k], 1):
        sec = h.get("section_path") or "前言"
        lines.append(f"> {i}. [E{i}] p{h['page'] + 1} · §{sec} · {h['text'][:140].strip()}…")
    return "\n".join(lines)


_EXTRACTIVE_STOP = {
    # 中英功能词：剔除后关键词重合才反映实义命中（否则无关英文问题也会"摘出"句子）
    "how", "what", "which", "who", "when", "where", "why", "do", "does", "did",
    "is", "are", "was", "were", "the", "an", "of", "on", "in", "at", "to",
    "for", "and", "or", "you", "your", "we", "it", "its", "this", "that",
    "with", "by", "from", "as", "be", "been", "can", "will", "would",
    "请", "一下", "什么", "怎么", "怎样", "哪些", "还是", "以及", "关于",
}


def extractive_answer(question: str, hits: list[dict]) -> tuple[str, list[dict]]:
    """无 LLM 降级：句子级关键词匹配摘句，逐句挂 [E#] 原文锚点。诚实标注模式。"""
    q_terms = [t.lower() for t in re.split(r"[^\w]+", question) if len(t) > 1][:20]
    q_terms = [t for t in q_terms if t not in _EXTRACTIVE_STOP][:12]
    if not q_terms:
        q_terms = [question.lower()[:20]]

    scored: list[tuple[float, str, dict, int]] = []
    for n, h in enumerate(hits, 1):
        for sent in re.split(r"(?<=[.!?。！？])\s+", h["text"]):
            sent = sent.strip()
            if len(sent) < 25 or len(sent) > 400:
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


def llm_claims(answer: str, hits: list[dict]) -> tuple[list[dict], dict[int, dict]]:
    """ClaimTrace：一次结构化调用把答案拆成原子论断（经 Pydantic 校验 + 修复重试）。

    返回 (claims, eid_map)：claim.support 携带 eid + 块级锚点（页码 1 基），
    quote 交由 rag/verify.py 做 L2 子串校验（此处只透传 LLM 输出）。
    """
    context, eid_map = format_context(hits)
    system, pv = _resolve("claims", "system_claims", SYSTEM_CLAIMS)
    data = llm.chat_json_validated(
        [{"role": "system", "content": system},
         {"role": "user", "content": f"<answer>\n{answer}\n</answer>\n<context>\n{context[:6000]}\n</context>"}],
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
        support = []
        for e in dict.fromkeys(eids):
            h = eid_map[e]
            support.append({"eid": f"E{e}", "page": h["page"] + 1,
                            "section_path": h["section_path"], "chunk_id": h["chunk_id"],
                            "quote": str(c.get("quote") or "")})
        out.append({"text": c["text"],
                    "status": "supported" if support else "unsupported",
                    "support": support})
    return out, eid_map


def build_qa_messages(question: str, hits: list[dict], language: str = "",
                      doc_mode: str = "paper", aspects: list[str] | None = None,
                      missing: list[str] | None = None,
                      memory_block: str = "", time_note: str = "",
                      time_window: dict | None = None) -> list[dict]:
    """QA 消息组装。doc_mode=general 时选用普通模式槽位（system_qa_general）——
    两套提示词并存：学术槽位文本与版本不受普通模式影响。
    aspects/missing（v2.3.0 分级作答）：复合问题的子问题清单与证据缺失面，
    供 responder 按「能答的作答 + 缺失面单列」分级输出；均为空时消息与旧版一致。
    memory_block（模块七）：注入记忆时间线 <memory_timeline> 块（[M#] 编号空间独立）。
    time_window/time_note（时序生态第 2 步）：有窗时证据标签带年份（format_context）
    并注入 <time_window_note> 说明块（qa.yaml 版本化槽位）；缺省 → 消息与旧版一致。"""
    context, _ = format_context(hits, time_window=time_window)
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

def _union_bbox(a: list, b: list) -> list:
    """两个 4 元 bbox 的并集矩形（跨块锚点用）。"""
    if len(a) != 4 or len(b) != 4:
        return []
    return [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]


def refine_support_blocks(claims: list[dict], evidence: list[dict]) -> int:
    """把每个 support 的 quote 定位回其引用 chunk 内的具体 DocIR 块（两轮）。

    - 第一轮：quote 归一化后完整包含于候选块文本 → 精确锚点（block_id/block_bbox）；
    - 第二轮：difflib 覆盖率最高块 ≥0.6 → 估算锚点（block_estimated=True，前端同款红框）；
    - claim 的 L2 quote_status=unverified（引文为转述/拼凑）→ **跳过定位**——假引文
      不给块级锚点（诚实回退 chunk 级 E# 锚点）；
    - quote 过短（<12 归一字符）不定位（噪声比信号大）。返回定位数。
    """
    from .verify import _norm as _norm_txt  # 局部导入：避免 rag 内环
    from .verify import quote_coverage
    from .version_diff import load_docir_for

    ev_by_chunk = {h.get("chunk_id"): h for h in evidence if h.get("chunk_id")}
    index_cache: dict[str, tuple[dict, dict[int, list[str]]]] = {}

    def _index(pid: str) -> tuple[dict, dict[int, list[str]]]:
        if pid not in index_cache:
            data = load_docir_for(pid) or {}
            by_id: dict[str, tuple[str, list]] = {}
            by_page: dict[int, list[str]] = {}
            for b in data.get("blocks", []):
                bid = b.get("id", "")
                if not bid:
                    continue
                by_id[bid] = (_norm_txt(b.get("text", "")), b.get("bbox") or [])
                by_page.setdefault(int(b.get("page", 0)), []).append(bid)
            index_cache[pid] = (by_id, by_page)
        return index_cache[pid]

    located = 0
    for c in claims:
        for s in c.get("support", []):
            if s.get("block_id"):
                continue   # 幂等：已定位跳过
            if c.get("quote_status") == "unverified":
                continue   # 假引文不给块锚点（诚实回退 chunk 级）
            qn = _norm_txt(s.get("quote", "") or "")
            chunk = ev_by_chunk.get(s.get("chunk_id"))
            if not chunk or len(qn) < 12:
                continue
            by_id, by_page = _index(chunk.get("paper_id", ""))
            cand_ids = list(chunk.get("block_ids") or []) \
                or by_page.get(int(chunk.get("page", 0) or 0), [])
            exact: tuple[str, list] | None = None
            best_bid, best_cov = None, 0.0
            for bid in cand_ids:
                nt, bbox = by_id.get(bid, ("", []))
                if not nt:
                    continue
                if qn in nt and exact is None:
                    exact = (bid, bbox)
                cov = quote_coverage(s.get("quote", ""), nt)
                if cov > best_cov:
                    best_bid, best_cov = bid, cov
            # 第二轮：相邻块拼接——引用句跨段落/公式边界时单块必失配（round4 实证
            # anchor_precision 损失的主因之一）；拼接命中比模糊覆盖更精确，先于估算轮
            span: tuple[str, list, str, list] | None = None
            if exact is None:
                page_seq = [b for b in by_page.get(int(chunk.get("page", 0) or 0), [])
                            if b in by_id]
                for a_, b_ in pairwise(page_seq):
                    na, ba = by_id[a_]
                    nb, bb = by_id[b_]
                    if not na or not nb:
                        continue
                    if qn in (na + nb):   # 归一文本无空白，直接拼接（跨块引用句是连续串）
                        span = (a_, ba, b_, bb)
                        break
            if exact is not None and len(exact[1]) == 4:
                s["block_id"], s["block_bbox"] = exact
                located += 1
            elif span is not None and len(span[1]) == 4 and len(span[3]) == 4:
                s["block_id"], s["block_bbox"] = span[0], _union_bbox(span[1], span[3])
                s["block_ids"] = [span[0], span[2]]
                s["block_span"] = True      # 跨块锚点：bbox=两块并集，诚实标注
                located += 1
            elif best_bid and best_cov >= 0.6 and len(by_id[best_bid][1]) == 4:
                s["block_id"] = best_bid
                s["block_bbox"] = by_id[best_bid][1]
                s["block_estimated"] = True   # 估算锚点：前端同款红框，口径诚实区分
                located += 1
    return located
