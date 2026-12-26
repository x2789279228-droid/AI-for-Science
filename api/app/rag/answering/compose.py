"""上下文组装与引用校验（R7 自 answering.py 逐字迁出）。"""
from __future__ import annotations

import json
import re

from ...llm.prompts import resolve as _resolve
from .. import answering as _pkg
from .prompts import (
    CIT,
    CIT_M,
    SYSTEM_QA_COMPARE,
    SYSTEM_QA_COMPARE_GENERAL,
    SYSTEM_QA_GRAPH,
    SYSTEM_QA_WRITER,
)


def build_writer_messages(question: str, outline: dict, hits: list[dict],
                          language: str = "") -> list[dict]:
    """Writer Agent 专属消息：大纲 + 证据池。"""
    context, _ = _pkg.format_context(hits)
    outline_txt = json.dumps(outline, ensure_ascii=False)
    system, _ = _resolve("writer", "system_writer", SYSTEM_QA_WRITER)
    return [{"role": "system", "content": _with_language(system, language)},
            {"role": "user", "content":
                f"<outline>\n{outline_txt}\n</outline>\n\n<context>\n{context}\n</context>"
                f"\n\n写作请求：{question}"}]


def build_graph_messages(metrics: dict, question: str, hits: list[dict],
                         language: str = "", dynamics_text: str = "") -> list[dict]:
    """Graph Agent 专属消息：真实计算的图谱指标 + 证据池。

    dynamics_text（图谱动态化）：社区演化 / 研究谱系 / 主题爆发的中文数据块，由调用方
    （agents 层）渲染后传入——rag 不反向依赖 agents.insights；为空时消息与旧版逐字节一致。"""
    context, _ = _pkg.format_context(hits) if hits else ("（无补充证据片段）", {})
    metrics_txt = json.dumps(metrics, ensure_ascii=False)
    block = f"\n\n<graph_dynamics>\n{dynamics_text}\n</graph_dynamics>" if dynamics_text else ""
    system, _ = _resolve("graph", "system_graph", SYSTEM_QA_GRAPH)
    return [{"role": "system", "content": _with_language(system, language)},
            {"role": "user", "content":
                f"<graph_metrics>\n{metrics_txt}\n</graph_metrics>{block}\n\n"
                f"<context>\n{context}\n</context>"
                f"\n\n问题：{question}"}]


def build_compare_messages(question: str, table: dict | None, hits: list[dict],
                           language: str = "", doc_mode: str = "paper",
                           time_window: dict | None = None) -> list[dict]:
    """Compare Agent 专属消息：上下文 + 维度对齐表。doc_mode=general 时选用普通模式槽位。
    time_window（时序生态第 2 步）：多篇范围题证据标签带年份（_pkg.format_context 共用）。"""
    context, _ = _pkg.format_context(hits, time_window=time_window)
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


# 送进「复核类」调用（检索面可答性判定 / 论断拆分）的证据包字符上限。生成回答时用的是
# 完整证据包，复核却曾截到 6000 字符——每条证据最多 1200 字符，第五条起就被整条切掉：
# 可答性判定看不见后面的证据，把有据可答的检索面判成「未获得直接证据」；论断拆分看不到
# 答案里引用的 [E7]、[E8]。上限只防极端情况，常规证据包（十几条）远在限内。
CONTEXT_CAP = 24000


def format_context(hits: list[dict], time_window: dict | None = None) -> tuple[str, dict[int, dict]]:
    """hits → 显式编号 Evidence Pack（E1..En）；返回 (文本, eid→hit 映射用于后验与溯源)。

    time_window（时序生态第 2 步，三层防线第③层的前置）：仅在**有窗**时证据标签
    加发表年份，窗外证据加「（发表年份超出所问时间窗）」；无窗调用标签与旧版
    逐字节一致（默认参数 None，无窗零影响约束）。"""
    labels = _pkg.build_paper_labels(hits)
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


def _source_label(h: dict) -> tuple[str, bool]:
    """V7 证据卡来源标签：(source_label, has_readout)。

    图块的描述是模型生成的（chunking.structural 在图注后拼「图说明（模型生成）：…」），
    界面必须标来源、不能当真值。figure 块含读数段 → vlm_readout（并置 has_readout）；
    只有图注 → caption；表格 / 公式 / 正文各标其类。"""
    from ..verify import _READOUT_MARK
    kind = str(h.get("kind") or "")
    text = str(h.get("text") or "")
    has_readout = _READOUT_MARK in text
    if kind == "figure":
        return ("vlm_readout" if has_readout else "caption"), has_readout
    if kind == "table":
        return "table", has_readout
    if kind == "formula":
        return "formula", has_readout
    return ("vlm_readout" if has_readout else "text"), has_readout


def build_anchors(eid_map: dict[int, dict]) -> dict[str, dict]:
    """eid_map → final.anchors：E# → 块级溯源锚点（页码 1 基，bbox 归一化）。

    时序生态：命中带 year/in_window（检索层打标）、freshness（responder 注入）
    时顺带下发——字段缺省即不出现在锚点上（旧会话/无窗回放零影响）。"""
    labels = _pkg.build_paper_labels(list(eid_map.values()))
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
        # V7：来源标签（图注 / 模型读数 / 表格 / 公式 / 正文）+ 是否含模型读数
        a["source_label"], has_readout = _source_label(h)
        if has_readout:
            a["has_readout"] = True
        # V7 cell 级溯源：compare 表格格的 cell_row/cell_col/cell_text 随锚点下发
        for k in ("cell_row", "cell_col", "cell_text", "cell_anchor_fallback"):
            if h.get(k) is not None:
                a[k] = h[k]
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


# 合并写法（[E2,E3] / [E2, E3] / [E2、E3] / [E2,3]）与前导零（[E02]）：模型偶尔不按
# 「逐个 [E#]」的格式写。编号段整体捕获，再从中取全部数字
_CIT_MERGED = re.compile(r"\[E(\d+(?:\s*[,，、;；]\s*E?\d+)*)\]", re.IGNORECASE)
_CIT_LEAD = re.compile(r"[ \t]*\[E(\d+)\][ \t]*")
_SPACE_BEFORE_PUNCT = re.compile(r"(\[E\d+\])[ \t]+([,.;:!?，。；：！？)])")


def _normalize_citations(text: str) -> str:
    """合并 / 前导零写法规范化成逐个 [E#]：[E2,E3] → [E2][E3]，[E02] → [E2]。

    此前合并写法不匹配 CIT——既不被校验也不被剔除，原样留在正文里（前端也不认，
    芯片渲染不出来），里面的编号还逃过了存在性校验，可能正是证据包里没有的编号。"""
    def norm(m: re.Match) -> str:
        return "".join(f"[E{int(n)}]" for n in re.findall(r"\d+", m.group(1)))
    return _CIT_MERGED.sub(norm, text)


def validate_citations(answer: str, eid_map: dict[int, dict]) -> tuple[str, list[str]]:
    """引用后验校验（L1 存在性）：每个 [E#] 的编号必须在本次证据包内，无效锚点剔除。"""
    guardrails: list[str] = []
    valid = set(eid_map)
    answer = _normalize_citations(answer)

    def check(m: re.Match) -> str:
        n = int(m.group(1))
        if n in valid:
            return m.group(0)   # 有效引用连同两侧空白原样保留
        guardrails.append(f"invalid_citation:E{n}")
        # 无效引用连同两侧的空格 / 制表一起剔除，否则留下「结论 。」或行首多一个空格；
        # 不吞换行（那是分段）
        return ""

    cleaned = _CIT_LEAD.sub(check, answer)
    if "invalid_citation" in "".join(guardrails) or any(g.startswith("invalid_citation:") for g in guardrails):
        # 剔除后可能剩下「引用 空格 标点」（两个引用之间的空格留在了句号前）
        cleaned = _SPACE_BEFORE_PUNCT.sub(r"\1\2", cleaned)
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
