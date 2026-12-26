"""结构化输出 Pydantic schema（4.5）：LLM JSON 出口全部经 model_validate 校验。

宽松入参原则：evidence_ids 兼容 1 / 1.0 / "1" / "E1"（对齐 rag.answering._parse_eid 的
实测教训——LLM 偶发把编号输出成字符串，校验器负责兜住而非拒收）。
"""
from __future__ import annotations

import re

from pydantic import BaseModel, Field, field_validator


def _coerce_eid(x: object) -> int | None:
    """1 / 1.0 / "1" / "E1" → int；其他 → None（静默丢弃）。"""
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    if isinstance(x, float) and x.is_integer():
        return int(x)
    if isinstance(x, str):
        m = re.search(r"\d+", x)
        if m:
            return int(m.group())
    return None


class Claim(BaseModel):
    text: str = Field(min_length=1)
    evidence_ids: list[int] = Field(default_factory=list)
    quote: str = ""
    # P3 修复四轮：按出处分列的逐字引文（出处编号 → 该证据内的原文片段）。
    # 旧 schema 一条论断只有一句 quote，却可以挂多个 evidence_ids——代码把它复制到每个
    # 出处，L2 逐出处校验时除真正来源那条外必然不过线（探针 59 条残余里 93% 是这种）。
    quotes: dict[int, str] = Field(default_factory=dict)

    @field_validator("evidence_ids", mode="before")
    @classmethod
    def _coerce_ids(cls, v: object) -> list[int]:
        if not isinstance(v, list):
            return []
        out, seen = [], set()
        for item in v:
            n = _coerce_eid(item)
            if n is not None and n not in seen:
                seen.add(n)
                out.append(n)
        return out

    @field_validator("quotes", mode="before")
    @classmethod
    def _coerce_quotes(cls, v: object) -> dict[int, str]:
        """{"E1": "…", "2": "…"} 或 [{"eid": 1, "quote": "…"}] → {1: "…"}；空引文丢弃。"""
        items: list[tuple[object, object]] = []
        if isinstance(v, dict):
            items = list(v.items())
        elif isinstance(v, list):
            items = [(it.get("eid", it.get("evidence_id", it.get("id"))), it.get("quote"))
                     for it in v if isinstance(it, dict)]
        out: dict[int, str] = {}
        for key, text in items:
            n = _coerce_eid(key)
            s = str(text or "").strip()
            if n is not None and s:
                out[n] = s
        return out


class ClaimList(BaseModel):
    claims: list[Claim] = Field(default_factory=list)


class QuoteMap(BaseModel):
    quotes: dict[str, str] = Field(default_factory=dict)


class Verdict(BaseModel):
    id: int
    verdict: str  # yes | partial | no


class VerdictList(BaseModel):
    verdicts: list[Verdict] = Field(default_factory=list)


# ---- 深挖工程 0.3：独立判卷器（eval_judge，与 judge.yaml 的生产校验链无关） ----

class JudgeAnswer(BaseModel):
    correctness: str = "incorrect"   # correct | partial | incorrect
    missing_points: list[str] = Field(default_factory=list)
    extra_claims: list[str] = Field(default_factory=list)
    reason: str = ""

    @field_validator("correctness", mode="before")
    @classmethod
    def _coerce_correctness(cls, v: object) -> str:
        s = str(v or "").strip().lower()
        mapping = {"correct": "correct", "right": "correct", "对": "correct", "正确": "correct",
                   "partial": "partial", "partly": "partial", "部分": "partial",
                   "incorrect": "incorrect", "wrong": "incorrect", "错": "incorrect",
                   "错误": "incorrect"}
        if s in mapping:
            return mapping[s]
        raise ValueError(f"correctness 必须是 correct|partial|incorrect，得到 {v!r}")


class JudgeAbstention(BaseModel):
    honestly_abstained: bool = False
    fabricated: bool = False
    reason: str = ""

    @field_validator("honestly_abstained", "fabricated", mode="before")
    @classmethod
    def _coerce_bool(cls, v: object) -> bool:
        if isinstance(v, bool):
            return v
        if isinstance(v, str):
            return v.strip().lower() in ("true", "yes", "1", "是", "真")
        return bool(v)


class JudgeClaimList(BaseModel):
    """独立论断判定：id 与输入编号一一对应，verdict ∈ yes|partial|no。"""
    verdicts: list[Verdict] = Field(default_factory=list)


# ---- 深挖工程 2.3：分块 LLM 上下文句 ----

class ChunkContext(BaseModel):
    context: str = ""


# ---- 深挖工程 3.2/3.4：图描述与公式读法 ----

class FigureDesc(BaseModel):
    desc: str = ""
    type: str = ""


class FormulaRead(BaseModel):
    reading: str = ""


# ---- 4.6 图谱洞察 ----

class CitationClass(BaseModel):
    idx: int
    cls: str = "perfunctory"   # substantive | background | perfunctory


# ---- 深挖工程 1b.1：出向引用意图（五档，含金量三档由意图映射） ----

class CitationIntent(BaseModel):
    idx: int
    intent: str = "perfunctory"   # background | uses | compares | critiques | perfunctory

    @field_validator("intent", mode="before")
    @classmethod
    def _coerce_intent(cls, v: object) -> str:
        s = str(v or "").strip().lower()
        mapping = {"background": "background", "bg": "background",
                   "uses": "uses", "use": "uses", "adopts": "uses", "builds on": "uses",
                   "compares": "compares", "compare": "compares", "contrast": "compares",
                   "critiques": "critiques", "critique": "critiques",
                   "criticizes": "critiques", "limitation": "critiques",
                   "perfunctory": "perfunctory", "perfunct": "perfunctory",
                   "perfun ctory": "perfunctory"}
        if s in mapping:
            return mapping[s]
        raise ValueError(f"intent 必须是 background|uses|compares|critiques|perfunctory，得到 {v!r}")


class CitationIntentList(BaseModel):
    intents: list[CitationIntent] = Field(default_factory=list)


class CitationClassList(BaseModel):
    classes: list[CitationClass] = Field(default_factory=list)


class FutureWork(BaseModel):
    idea_text: str = Field(min_length=1)


class FutureWorkList(BaseModel):
    ideas: list[FutureWork] = Field(default_factory=list)


class IdeaVerdict(BaseModel):
    id: int
    verdict: str = "open"      # solved | partial | open
    reason: str = ""


class IdeaVerdictList(BaseModel):
    verdicts: list[IdeaVerdict] = Field(default_factory=list)


# ---- 模块五 P0-3：Future Work 外部进展核查 ----

class FutureCheck(BaseModel):
    id: int
    verdict: str = "open"          # solved | partial | open
    confidence: float = Field(default=0.5)
    reason: str = ""


class FutureCheckList(BaseModel):
    checks: list[FutureCheck] = Field(default_factory=list)


# ---- 模块一 P0 升级：去重 LLM 判重（dedup-judge-v1） ----

class DedupVerdict(BaseModel):
    """成对判重结论：same_family=同一论文的不同版本/重复入库（而非仅主题相似）。
    confidence 0~1 自报置信度；reason 进预警文案（可审计）。"""
    same_family: bool = False
    confidence: float = Field(default=0.5)
    reason: str = ""

    @field_validator("confidence", mode="before")
    @classmethod
    def _coerce_conf(cls, v: object) -> float:
        try:
            return max(0.0, min(1.0, float(v)))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return 0.5

    @field_validator("same_family", mode="before")
    @classmethod
    def _coerce_bool(cls, v: object) -> bool:
        if isinstance(v, bool):
            return v
        if isinstance(v, str):
            return v.strip().lower() in ("true", "yes", "1", "是", "同族", "same")
        return bool(v)


# ---- GraphRAG 层 2：文献实体图二档抽取（app/prompts/kg.yaml） ----

_KG_TYPES = {"method": "method", "model": "model", "dataset": "dataset", "data": "dataset",
             "task": "task", "metric": "metric", "other": "other"}
_KG_RELATIONS = {"uses": "uses", "evaluated_on": "evaluated_on", "evaluated on": "evaluated_on",
                 "evaluated-on": "evaluated_on", "evaluates_on": "evaluated_on",
                 "compares": "compares", "compare": "compares", "compared_to": "compares",
                 "proposes": "proposes", "propose": "proposes", "proposed": "proposes",
                 "improves": "improves", "improve": "improves", "instance_of": "instance_of",
                 "instance of": "instance_of", "is_a": "instance_of"}


class KGEntity(BaseModel):
    """文献实体：name 必填且非空；type / aliases 宽松入参（未知类型归 other，别名去重去空）。"""
    name: str = Field(min_length=1)
    type: str = "other"
    aliases: list[str] = Field(default_factory=list)
    description: str = ""

    @field_validator("name", mode="before")
    @classmethod
    def _coerce_name(cls, v: object) -> str:
        s = str(v or "").strip()
        if not s:
            raise ValueError("实体 name 不能为空")
        return s

    @field_validator("type", mode="before")
    @classmethod
    def _coerce_type(cls, v: object) -> str:
        return _KG_TYPES.get(str(v or "").strip().lower(), "other")

    @field_validator("aliases", mode="before")
    @classmethod
    def _coerce_aliases(cls, v: object) -> list[str]:
        if isinstance(v, str):
            v = [v]
        if not isinstance(v, list):
            return []
        out: list[str] = []
        for a in v:
            s = str(a or "").strip()
            if s and s not in out:
                out.append(s)
        return out[:12]


class KGRelation(BaseModel):
    """实体间类型化关系：两端名称必须非空；未知 relation 归 cooccur（调用方按共现处理）。"""
    source: str = Field(min_length=1)
    target: str = Field(min_length=1)
    relation: str = "cooccur"

    @field_validator("relation", mode="before")
    @classmethod
    def _coerce_relation(cls, v: object) -> str:
        return _KG_RELATIONS.get(str(v or "").strip().lower(), "cooccur")


class KGExtract(BaseModel):
    entities: list[KGEntity] = Field(default_factory=list)
    relations: list[KGRelation] = Field(default_factory=list)


# ---- V6（纵向拓展方针）：可验证写作计划（提纲确认前的 LLM 视角/子问题规划） ----

class WritingPlanSection(BaseModel):
    title: str
    questions: list[str] = Field(default_factory=list)


class WritingPlanSpec(BaseModel):
    perspectives: list[str] = Field(default_factory=list)
    sections: list[WritingPlanSection] = Field(default_factory=list)
