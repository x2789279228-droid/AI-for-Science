"""轮末记忆抽取（模块七 R2，清单 §三#4 / §2.8）：Q&A → 记忆事件，问答主链路延迟零增加。

双路设计：
- LLM 路：memory_extract.yaml（版本化）+ json_mode 结构化抽取，source=llm；
- 规则路：LLM 离线/失败/解析失败时句式规则兜底，source=rule 如实标注（与 DocIR 的
  诚实降级同口径）。
抽取总入口 extract_turn() 永不抛异常——runner 的 daemon 钩子在 done 之后跑，
失败只落 qa_logs(guardrail=memory_extract_error) 审计，绝不影响问答闭环。

来源纪律（meta.origin：这句话是谁说的，定义见 store.OWN_ONLY_KINDS）：
- **本人陈述（user）只从用户提问里抽**。假设 / 决定 / 偏好只能来自用户原话；实验结果 /
  结论出现在提问里才算本人的。助手回答里的「我假设…」不算——那是回答对旧记忆的复述
  或对论文的转述。
- **文献摘录（literature）只从回答里抽 finding / experiment_result**，且仅当本轮回答
  引用了证据（e_refs 非空）；每条带它依据的被引用 E#。它只作假设复核的外部证据，
  不进「本人历史记忆」注入块，不进记忆问答时间线，不充当假设。
此前把提问与回答一锅端地抽：论文结论被记成「用户提出研究假设」，记忆问答的回答
（本身就是旧记忆的复述）轮末再被抽一遍，二阶记忆滚雪球。抽取器自报的 origin 不直接
采信，由 _apply_origin_rules 做确定性复核。
"""
from __future__ import annotations

import json
import logging
import re
from contextvars import ContextVar

from ..db import log_qa
from ..llm import client as llm
from ..llm import prompts
from . import store
from .retrieve import _bigrams

log = logging.getLogger("meridian.memory")

# 当前问答轮次上下文（runner 线程置值；memory_save 工具读取以落会话/轮次溯源）
# 形如 (conversation_id, turn, thread_id)
turn_ctx: ContextVar[tuple[str, int, str]] = ContextVar("memory_turn_ctx",
                                                        default=("", 0, ""))
# 本轮用户原话（runner 线程置值；memory_save 工具据此复核「本人陈述」是否落在用户的话里）
question_ctx: ContextVar[str] = ContextVar("memory_question_ctx", default="")

_MAX_EVENTS_PER_TURN = 6        # 本人陈述上限
_MAX_NOTES_PER_TURN = 4         # 文献摘录上限
# 本人陈述的最小落地度：事件 bigram 被提问包含的比例。抽取器改写、补全会丢 bigram，
# 阈值拦的是「内容大半不在用户话里」的编造——论文结论被写成用户假设时通常只有 0.1~0.2
_OWN_GROUNDING_MIN = 0.30
_NOTE_DUP_JACCARD = 0.60        # 文献摘录近似重复（同一结论换个说法再抽一次）
# 假设的陈述线索：问「假设」不等于提假设，提问里得有「假设 / 认为 / 猜想」这类词
_HYP_CUE = re.compile(
    r"假设|猜想|推测|认为|相信|猜测|预期|预计|断言|hypothes|assum"
    r"|\b(?:I|we)\s+(?:think|believe|suspect|expect)\b", re.IGNORECASE)
_QUESTION_MARK = re.compile(r"[？?]\s*$")
_EID = re.compile(r"^E\d+$")
_INLINE_CIT = re.compile(r"\s*\[[EM]\d+\]")

# 内置兜底 prompt（yaml 缺失/非法时 resolve 回退，version='builtin'）
_BUILTIN_EXTRACT = (
    "从用户本轮提问中抽取其本人陈述的、值得跨会话记住的事实（假设/实验结果/结论/决定/"
    "偏好/主题），输出 JSON："
    '{"events":[{"origin":"user","kind":"hypothesis|experiment_result|finding|decision|'
    'preference|topic","content":"...","subject":"...","entities":["..."],"importance":1-10}]}。'
    "只抽用户本人的陈述，无则输出 {\"events\": []}。")

# 句式规则（踩坑 #3：规则版是降级路径不是主路径，source 如实标 rule）
_RULES: list[tuple[str, re.Pattern]] = [
    ("hypothesis", re.compile(r"(我(们)?(假设|猜想|推测|预计)|我的假设是|hypothes[ise]z)", re.IGNORECASE)),
    ("preference", re.compile(r"(我(比较)?(喜欢|偏好|倾向)|请(一直)?用|以后都用|回答用(中文|英文))", re.IGNORECASE)),
    ("decision", re.compile(r"(我(们)?决定|决定采用|决定改用|选择用|就用)")),
    ("experiment_result", re.compile(r"(实验(结果|表明|显示)|结果表明|数据显示|评测(结果|显示)|benchmark)", re.IGNORECASE)),
    ("finding", re.compile(r"(我们发现|可以得出|结论是|研究表明|说明)")),
]
# 回答里只认结论 / 结果句式（→ 文献摘录）；假设 / 决定 / 偏好句式只在提问里找
_NOTE_RULES = _RULES[3:]
_RULE_IMPORTANCE = {"hypothesis": 7, "decision": 7, "preference": 8,
                    "experiment_result": 6, "finding": 6, "topic": 4}
_TERM = "。！？!?；;\n"
_SENT_SPLIT = re.compile(f"([{_TERM}]+)")


def _sentences(text: str) -> list[str]:
    """按句切分，保留句末标点（区分陈述 / 疑问要用）。"""
    parts = _SENT_SPLIT.split(text or "")
    out = []
    for i in range(0, len(parts) - 1, 2):
        if 4 <= len(parts[i].strip()) <= 160:
            out.append((parts[i] + parts[i + 1]).strip())
    if len(parts) % 2 == 1 and 4 <= len(parts[-1].strip()) <= 160:
        out.append(parts[-1].strip())         # 末句无标点
    return out


def _grounding(content: str, question: str) -> float:
    """事件内容落在提问里的程度：事件 bigram 被提问包含的比例（0~1）。"""
    c = _bigrams(content or "")               # retrieve._bigrams 已返回 bigram 集合
    if not c:
        return 0.0
    return len(c & _bigrams(question or "")) / len(c)


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _stated_by_user(content: str, question: str, kind: str) -> bool:
    """用户本人是否真的这样陈述过：内容落在提问里（≥ 落地度阈值）；假设另需陈述线索
    （「稀疏注意力能降显存吗？」是在提问，不是在提假设）。"""
    q = question or ""
    if _grounding(content, q) < _OWN_GROUNDING_MIN:
        return False
    return kind != "hypothesis" or bool(_HYP_CUE.search(q))


def _cand(kind: str, content: str, origin: str) -> dict:
    return {"kind": kind, "content": content, "subject": "", "entities": [],
            "importance": _RULE_IMPORTANCE[kind], "origin": origin, "e_refs": []}


def _rule_extract(question: str, answer: str, cited: list[str]) -> list[dict]:
    """句式规则兜底。提问里的陈述句 → 本人陈述；回答里的结论 / 结果句式 → 文献摘录
    （仅当本轮引用了证据）。importance 走先验表。"""
    out: list[dict] = []
    seen: set[str] = set()

    def take(sent: str, rules: list[tuple[str, re.Pattern]], origin: str) -> bool:
        for kind, pat in rules:
            if not pat.search(sent):
                continue
            content = sent.rstrip(_TERM)[:120]
            if content not in seen:
                seen.add(content)
                out.append(_cand(kind, content, origin))
            return True
        return False

    n_own = 0
    for sent in _sentences(question):
        if n_own >= _MAX_EVENTS_PER_TURN:
            break
        if _QUESTION_MARK.search(sent):
            continue                           # 疑问句是提问，不是陈述
        n_own += take(sent, _RULES, "user")
    if cited:
        n_note = 0
        for sent in _sentences(answer):
            if n_note >= _MAX_NOTES_PER_TURN:
                break
            n_note += take(sent, _NOTE_RULES, "literature")
    return out


def _parse_llm_payload(text: str) -> list[dict]:
    """宽容解析 LLM JSON（剥围栏/取首个大括号块）；字段非法的条目丢弃。
    origin 缺失 / 非法时按 kind 推断（假设 / 决定 / 偏好 / 主题 → user，其余 → literature），
    真伪交给 _apply_origin_rules 复核。"""
    m = re.search(r"\{.*\}", text or "", re.DOTALL)
    if not m:
        return []
    data = json.loads(m.group(0))
    events = data.get("events")
    if not isinstance(events, list):
        return []
    out = []
    for e in events[:_MAX_EVENTS_PER_TURN + _MAX_NOTES_PER_TURN]:
        if not isinstance(e, dict) or not isinstance(e.get("content"), str) \
                or not e["content"].strip() or e.get("kind") not in store.EVENT_KINDS:
            continue
        imp = e.get("importance")
        kind = e["kind"]
        origin = e.get("origin")
        if origin not in store.ORIGINS:
            origin = "user" if kind in store.OWN_ONLY_KINDS or kind == "topic" else "literature"
        refs = e.get("e_refs")
        out.append({"kind": kind, "content": e["content"].strip()[:120],
                    "subject": str(e.get("subject") or "")[:60],
                    "entities": [str(x) for x in (e.get("entities") or [])[:5]],
                    "importance": int(imp) if isinstance(imp, (int, float))
                    and 1 <= imp <= 10 else 5,
                    "origin": origin,
                    "e_refs": [str(x) for x in refs[:8]] if isinstance(refs, list) else []})
    return out


def _apply_origin_rules(cands: list[dict], question: str, cited: list[str]) -> list[dict]:
    """来源纪律的确定性复核（不信任抽取器自报的 origin）：
    - 本人陈述必须是用户说过的话（_stated_by_user）。假设 / 决定 / 偏好不满足 → 丢弃——
      论文的论点不是「用户假设」，改标文献也不对（假设只属于人）；实验 / 结论不满足 →
      降为文献摘录；
    - 文献摘录只认本轮被引用过的 E#：e_refs 为空或全不在其中 → 回落为本轮全部被引用 E#；
      本轮没有任何引用 → 不产生文献摘录。"""
    valid = set(cited)
    out: list[dict] = []
    for c in cands:
        kind = c["kind"]
        if kind == "topic":
            c["origin"] = "user"                  # 主题记的是「用户问了什么」，天然来自提问
        elif _stated_by_user(c["content"], question, kind):
            c["origin"] = "user"
        elif kind in store.OWN_ONLY_KINDS:
            continue
        else:
            c["origin"] = "literature"
        if c["origin"] == "literature":
            if not valid:
                continue
            # E# 是轮内编号，离开那一轮就指向不了任何东西——摘录正文里不留引用标记
            content = _INLINE_CIT.sub("", c["content"]).strip()
            if not content:
                continue
            c["content"] = content
            refs = [r for r in c["e_refs"] if r in valid]
            c["e_refs"] = refs or list(cited)
        out.append(c)
    return out


def _dedupe(cands: list[dict], *, user_id: str) -> list[dict]:
    """入库前去重：同 kind 同内容且原事件仍在活跃集 → 跳过（跨会话复述同一句话不重复入库；
    原事件已被推翻 / 取代后再次提出算新事件）；文献摘录另做近似重复（bigram Jaccard）。
    本人陈述只做精确去重——改了数字的修正假设正是要保留的新事件。"""
    existing = store.list_events(user_id=user_id, limit=500)
    live = {(e["kind"], e["content"]) for e in existing
            if e["status"] not in store.CLOSED_STATUSES}
    note_grams: dict[str, list[set[str]]] = {}
    for e in existing:
        if store.origin_of(e) == "literature":
            note_grams.setdefault(e["kind"], []).append(_bigrams(e["content"]))
    out: list[dict] = []
    for c in cands:
        key = (c["kind"], c["content"])
        if key in live or any((o["kind"], o["content"]) == key for o in out):
            continue
        if c["origin"] == "literature":
            g = _bigrams(c["content"])
            if any(_jaccard(g, old) >= _NOTE_DUP_JACCARD for old in note_grams.get(c["kind"], [])):
                continue
            note_grams.setdefault(c["kind"], []).append(g)
        out.append(c)
    return out


def _llm_extract(question: str, answer: str, cited: list[str]) -> list[dict] | None:
    """LLM 路；不可用/失败/空结果返回 None（调用方转规则路）。
    本轮没有引用任何证据时不把回答送进模型——回答里没有可归属到证据的文献结论。"""
    if not llm.available():
        return None
    text, version = prompts.resolve("memory_extract", "system_extract", _BUILTIN_EXTRACT)
    user = f"<question>{question[:500]}</question>"
    if cited:
        user += (f"\n<cited_eids>{' '.join(cited)}</cited_eids>"
                 f"\n<answer>{answer[:4000]}</answer>")
    try:
        res = llm.chat(
            [{"role": "system", "content": text},
             {"role": "user", "content": user}],
            json_mode=True, max_tokens=800, module="memory_extract",
            audit_prompt=question[:200], prompt_version=version)
    except Exception as e:  # noqa: BLE001 —— LLM 路任何异常都转规则路
        log.warning("memory extract llm 失败 → 规则兜底: %s", e)
        return None
    if not res.ok:                       # LLMResult 是 dict：.ok = bool(text)
        return None
    try:
        return _parse_llm_payload(res.get("text") or "")
    except (ValueError, TypeError):
        return None


def extract_turn(question: str, answer: str, *, conversation_id: str = "", turn: int = 0,
                 thread_id: str = "", user_id: str = "local",
                 e_refs: list[str] | None = None,
                 e_papers: list[dict] | None = None) -> dict:
    """抽取总入口（永不抛异常）。返回 {"created": [...], "engine": llm|rule, "error": ""}。

    e_refs：本轮**被引用**的 E#（claims[].support[].eid，runner 传入）。此前记的是整个
    Evidence Pack——看过 ≠ 引用了，记忆问答轮次没碰论文却挂着 E1–E8；现只记被引用的。
    它同时是文献摘录的开关：为空（拒答 / 记忆问答 / 抽取式无引用）→ 不从回答里抽。
    e_papers（时序生态第 5 步）：本轮被引用 E# 对应的论文清单（[{paper_id, year}]），
    记入事件 meta 供简报时效行（evidence_freshness）跨会话陈述——只记事实不参与判定。"""
    created: list[dict] = []
    engine, error = "rule", ""
    cited = [r for r in (e_refs or []) if _EID.match(str(r))]
    try:
        cands = _llm_extract(question, answer, cited)
        if cands is not None:
            engine = "llm"
        else:
            cands = _rule_extract(question, answer, cited)
        cands = _dedupe(_apply_origin_rules(cands, question, cited), user_id=user_id)
        n_own = n_note = 0
        for c in cands:
            is_note = c["origin"] == "literature"
            if is_note:
                if n_note >= _MAX_NOTES_PER_TURN:
                    continue
                n_note += 1
            else:
                if n_own >= _MAX_EVENTS_PER_TURN:
                    continue
                n_own += 1
            ev = store.add_event(
                c["kind"], c["content"], conversation_id=conversation_id, turn=turn,
                thread_id=thread_id, user_id=user_id, subject=c["subject"],
                entities=c["entities"], importance=c["importance"],
                source="llm" if engine == "llm" else "rule",
                meta={"origin": c["origin"],
                      "e_refs": c["e_refs"] if is_note else list(cited),
                      **({"e_papers": e_papers} if e_papers else {})})
            created.append(ev)
    except Exception as e:  # noqa: BLE001 —— 记忆抽取失败绝不影响问答闭环
        error = f"{type(e).__name__}: {e}"
        log.warning("memory extract 失败（已审计）: %s", error)
        try:
            log_qa(module="memory", question=question[:200],
                   guardrail=f"memory_extract_error:{error[:120]}")
        except Exception:  # noqa: BLE001, S110 —— 审计失败也不抛
            pass
    return {"created": created, "engine": engine, "error": error}
