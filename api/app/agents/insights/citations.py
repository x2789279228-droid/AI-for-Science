"""引用含金量与出向意图（R6 自 insights.py 逐字迁出）：规则意图 → 三样式引用解析 → LLM 批量分类 → reference_quality。"""
from __future__ import annotations

import json
import re
import threading
import time
from contextvars import ContextVar

from ... import cache, db
from ...cache import TTLCache
from ...config import settings
from ...llm import client as llm
from ...llm.prompts import resolve as _resolve
from ...llm.schemas import CitationIntentList
from ...log import logger
from ..tools import _citation_graph
from . import common
from .common import (
    _AY_MULTI_RE,
    _AY_NARR_RE,
    _AY_PAREN_RE,
    _AY_SINGLE_RE,
    _CITE_BRACKET_RE,
    _CITE_GROUP_NUM_RE,
    _CITE_KEY_RE,
    _CITE_LLM_BATCH,
    _CITE_LLM_TOTAL_CAP,
    _INTENT_WEIGHT,
    _KEY_PREFIX_RE,
    _SENT_SPLIT_RE,
    INTENT_TO_CLASS,
)


def _rule_intent(sentence: str, section: str) -> str:
    """规则兜底（1b.1 升级为五档意图）：句子线索词优先——we compare / outperforms /
    following / adopt / limitation of / unlike 等；无线索走章节启发
    （Methods/Results → uses；Introduction/Related → background；其余 → perfunctory）。"""
    s = (sentence or "").lower()
    if any(k in s for k in ("we compare", "we contrast", "compared with", "compared to",
                            "in comparison", "unlike ")):
        return "compares"
    if any(k in s for k in ("outperform", "limitation of", "limitations of", "shortcoming",
                            "fails to", "fall short", "critique", "improve upon", "instead of")):
        return "critiques"
    if any(k in s for k in ("we use", "we adopt", "adopt", "following", "built on",
                            "based on", "we extend", "leverage", "utiliz", "apply")):
        return "uses"
    sec = (section or "").lower()
    if any(k in sec for k in ("method", "experiment", "result", "model", "approach")):
        return "uses"
    if any(k in sec for k in ("introduction", "related", "background")):
        return "background"
    return "perfunctory"


def _rule_class(sentence: str, section: str) -> str:
    """旧三档口径（兼容）：由五档意图映射（uses/compares/critiques → substantive）。"""
    return INTENT_TO_CLASS[_rule_intent(sentence, section)]


# ---- 引用标记 → references 表 idx 的三种样式解析 ----

def _name_norm(name: str) -> str:
    """姓/名归一：只留字母数字并小写（Al-Rfou / Llu’is 等两侧一致比对）。"""
    return re.sub(r"[^0-9A-Za-z]", "", name or "").lower()


def _first_surname(authors: str, raw: str = "") -> str:
    """references.authors → 首作者姓。

    真实语料两种作者格式都要吃：given-first（"Alan Akbik, Duncan Blythe, and
    Roland Vollgraf" → Akbik）与 surname-first（"Devlin, Jacob, Chang, ..." →
    Devlin）。规则：去掉开头的 [KEY] 前缀 → 取第一个作者段（切 and / & / 逗号）→
    多于一个词取末词（given-first），单词本身即姓（surname-first）。"""
    a = re.sub(r"^\s*\[[^\]]+\]\s*", "", authors or "").strip()
    if not a and raw:
        a = re.sub(r"^\s*\[[^\]]+\]\s*", "", raw).strip()
    if not a:
        return ""
    first = re.split(r"\s+and\s+|&", a, maxsplit=1)[0]
    first = first.split(",", 1)[0].strip(" .;:")
    toks = [t for t in re.split(r"\s+", first) if t and t.lower() not in ("et", "al.", "al")]
    if not toks:
        return ""
    return _name_norm(toks[-1])


def _year_in_raw(raw: str) -> int:
    m = re.search(r"\b(19|20)\d{2}\b", raw or "")
    return int(m.group(0)) if m else 0


def _ref_row_fields(r) -> tuple[str, str, int]:
    """references 行 → (raw 文本, authors, year)。

    兼容旧库脏数据：真实库里 BART/UDL 两篇的 raw 列存的是整条 docir 参考条目
    JSON 字符串（authors/year/title 列为空）——解包后才能做 author-year 映射。
    正常行不受影响（仅当 authors 为空且 raw 以 "{" 开头才尝试解析）。"""
    raw = r["raw"] or ""
    authors = r["authors"] or ""
    try:
        year = int(r["year"] or 0)
    except (TypeError, ValueError):
        year = 0
    stripped = raw.lstrip()
    if not authors and stripped.startswith("{"):
        try:
            blob = json.loads(raw)
        except ValueError:
            blob = None
        if isinstance(blob, dict):
            raw = str(blob.get("raw") or raw)
            authors = str(blob.get("authors") or "")
            try:
                year = int(blob.get("year") or year)
            except (TypeError, ValueError):
                pass
    return raw, authors, year or _year_in_raw(raw)


def _ref_context(rows: list) -> dict:
    """单篇 references 行 → 三种样式的查找表。

    - keys: raw 开头的 `[KEY]` → idx（字母键样式，如 GPT-3 的 [DGM06]/[RWC+19]）
    - ay:   (首作者姓归一, year) → idx（同姓同年取 idx 最小的一条，歧义不硬猜其他）
    - ay_suffix: (姓, year, 年份字母后缀 a/b) → idx（Peters et al. 2018a/2018b 消歧）
    """
    ctx: dict = {"by_idx": {}, "keys": {}, "ay": {}, "ay_suffix": {}}
    for r in sorted(rows, key=lambda x: int(x["idx"] or 0)):
        idx = int(r["idx"] or 0)
        if idx <= 0:
            continue
        raw, authors, year = _ref_row_fields(r)
        ctx["by_idx"][idx] = r
        km = _KEY_PREFIX_RE.match(raw)
        if km:
            ctx["keys"].setdefault(km.group(1), idx)
        surname = _first_surname(authors, raw)
        if surname and year:
            ctx["ay"].setdefault((surname, year), idx)
            suf = re.search(rf"\b{year}([a-z])\b", raw)
            if suf:
                ctx["ay_suffix"].setdefault((surname, year, suf.group(1)), idx)
    return ctx


def _lookup_ay(surname: str, year: int, suffix: str, ctx: dict) -> int | None:
    key = _name_norm(surname)
    if not key or not year:
        return None
    if suffix:
        hit = ctx["ay_suffix"].get((key, year, suffix))
        if hit:
            return hit
    return ctx["ay"].get((key, year))


def _resolve_ay_chunk(chunk: str, ctx: dict) -> int | None:
    """括号内一段 author-year 文本 → ref idx（未命中返回 None，保持中性不硬猜）。"""
    s = chunk.strip()
    s = re.sub(r"^(?:e\.g\.,?|see also|see|cf\.)\s+", "", s, flags=re.IGNORECASE)
    s = re.sub(r",?\s*(?:p{1,2}\.|pp\.)\s*\d+\s*$", "", s)
    m = _AY_MULTI_RE.match(s) or _AY_SINGLE_RE.match(s)
    if not m:
        return None
    return _lookup_ay(m.group("surname"), int(m.group("year")),
                      m.group("suffix") or "", ctx)


def _scan_citation_refs(text: str, ctx: dict) -> list[int]:
    """一句文本 → 命中 ref idx 列表（数字/分组数字/字母键/author-year 四通道）。"""
    refs: list[int] = []
    for m in _CITE_BRACKET_RE.finditer(text):
        content = m.group(1).strip()
        if _CITE_GROUP_NUM_RE.match(content):
            for part in re.split(r"[,;]", content):
                part = part.strip()
                if part.isdigit():
                    refs.append(int(part))
        elif _CITE_KEY_RE.match(content):
            idx = ctx["keys"].get(content)
            if idx is None:
                idx = ctx["keys"].get(content.upper())
            if idx is not None:
                refs.append(idx)
    for m in _AY_PAREN_RE.finditer(text):
        for chunk in m.group(1).split(";"):
            if not chunk.strip():
                continue
            idx = _resolve_ay_chunk(chunk, ctx)
            if idx is not None:
                refs.append(idx)
    for m in _AY_NARR_RE.finditer(text):
        idx = _lookup_ay(m.group("surname"), int(m.group("year")),
                         m.group("suffix") or "", ctx)
        if idx is not None:
            refs.append(idx)
    return refs


# 引用含金量缓存（LLM 分类昂贵）：键 = sorted(paper_ids)+data_revision，10min TTL。
# 上传/解析完成 bump revision → 批次内容变化自然失效。
_cite_cls_cache: TTLCache | None = None


def _cite_cache() -> TTLCache:
    global _cite_cls_cache
    if _cite_cls_cache is None:
        _cite_cls_cache = TTLCache(maxsize=16, ttl=600.0)
    return _cite_cls_cache


# 请求路径标记：services.graph 在调 classify_citations 前置位。直接调用方（脚本、测试）
# 不置位 → 仍是同步 LLM 的原行为。
REQUEST_PATH: ContextVar[bool] = ContextVar("cite_request_path", default=False)
# 后台补判线程自身的标记： exempt 于「请求路径不调 LLM」的抑制
_DRAINING: ContextVar[bool] = ContextVar("cite_draining", default=False)
_drain_lock = threading.Lock()
_drain_keys: set[tuple] = set()        # 正在后台补判的论文集合（sorted ids）
_last_pending: dict[tuple, int] = {}   # 最近一次调用后仍是规则版的条目数（按论文集合）
_DRAIN_MAX_ROUNDS = 12                 # 每轮最多判 _CITE_LLM_TOTAL_CAP 条；防 LLM 持续失败时打转


def _schedule_drain(paper_ids: list[str]) -> None:
    """后台线程补判引用意图（同一论文集合只跑一个线程）。"""
    key = tuple(sorted(paper_ids))
    with _drain_lock:
        if key in _drain_keys:
            return
        _drain_keys.add(key)
    threading.Thread(target=_drain_loop, args=(list(paper_ids), key),
                     daemon=True, name="cite-intent-drain").start()


def _drain_loop(paper_ids: list[str], key: tuple) -> None:
    """逐轮把「仍是规则版」的引用条目交给 LLM 判定并落库。

    此前这段工作跑在 GET /api/graph 的请求线程里：每轮 6 批 LLM、约 45 秒，缓存一冷
    首访就卡住（库里有上千条待判时每次冷构建都如此）。挪到后台后请求立即返回
    「已落库 + 规则兜底」的结果；每判完一轮 bump revision，下一次加载即用上新判定。
    一轮下来待判数没有下降（LLM 不可用 / 持续失败 / prompt 缺失）就停，避免打转。
    """
    token = _DRAINING.set(True)
    try:
        graph = _citation_graph(paper_ids)
        prev = None
        for _ in range(_DRAIN_MAX_ROUNDS):
            if not llm.available():
                break
            classify_citations(paper_ids, graph=graph)
            pending = _last_pending.get(key, 0)
            cache.bump_revision()   # 新判定已落库：让图谱/含金量缓存按新数据重算
            if pending <= 0 or (prev is not None and pending >= prev):
                break
            prev = pending
            time.sleep(2.0)   # 轮间隔：给在线请求让路，也避开模型限流
    except Exception as e:  # noqa: BLE001 —— 后台任务失败不影响图谱（请求路径有规则兜底）
        logger.warning(f"引用意图后台补判中断（规则结果照常可用）: {type(e).__name__}: {e}",
                       module="insights")
    finally:
        with _drain_lock:
            _drain_keys.discard(key)
        _DRAINING.reset(token)


def schedule_startup_drain(delay_s: float = 15.0) -> None:
    """应用启动后延迟在后台补判全库引用意图：第一个打开图谱的人不必撞上冷构建里的 LLM 批次。"""
    def _run() -> None:
        try:
            if not llm.available():
                return
            ids = [r["id"] for r in db.query(
                "SELECT id FROM papers WHERE status='active' ORDER BY created_at")]
            if ids:
                _schedule_drain(ids)
        except Exception as e:  # noqa: BLE001 —— 启动期后台任务，失败只记日志
            logger.warning(f"引用意图启动补判未触发: {type(e).__name__}: {e}", module="insights")

    timer = threading.Timer(delay_s, _run)
    timer.daemon = True
    timer.start()


def classify_citations(paper_ids: list[str], graph: dict | None = None) -> dict:
    """扫描正文引用标记 → 句子级分类 → 边含金量加权。

    支持四种真实语料样式并统一解析成 references 表 idx：数字 [n]、分组数字
    [13, 14]、字母键 [DGM06]/[RWC+19]、author-year (Devlin et al., 2019) /
    (Dolan and Brockett, 2005) / Devlin et al. (2019)。mention key 仍为
    "pid|idx"，下游 ref_target/edge_weights 逻辑不变。

    产出：edge_weights{"src|dst": Σw}、class_stat 计数、mention_count、guardrails。
    LLM 可用时分批增强（每批 40、总量上限 240；任一批失败该批规则兜底并记
    guardrail，不影响整体）。graph 可传入外部已建引用图；缺省自建。
    结果按 (sorted ids, data_revision) 缓存 10min——重复导航不再触发 LLM 分类。
    """
    ids_key = tuple(sorted(paper_ids))
    cached = _cite_cache().get(cache.rev_key("cite_cls", ids_key))
    if cached is not None and not _DRAINING.get():   # 后台补判要的是 LLM 落库，不吃结果缓存
        return cached[0]
    graph = graph if graph is not None else _citation_graph(paper_ids)
    # ref idx → 库内目标（与 _citation_graph 相同的匹配规则）
    papers = {r["id"]: dict(r) for r in db.query("SELECT id,title,arxiv_id FROM papers WHERE status='active'")}
    by_arxiv = {p["arxiv_id"]: pid for pid, p in papers.items() if p.get("arxiv_id")}
    by_title = {p["title"].strip().lower(): pid for pid, p in papers.items() if p.get("title")}

    mentions: list[dict] = []       # [{key:"pid|idx", sentence, section}]
    refs_by_pid: dict[str, list] = {}
    for pid in paper_ids:
        docir = common._load_docir(pid)
        rows = db.query('SELECT idx,title,arxiv_id,raw,authors,year FROM "references" '
                        "WHERE paper_id=?", (pid,))
        refs_by_pid[pid] = rows
        ctx = _ref_context(rows)
        for b in docir.get("blocks", []):
            if b.get("type") not in ("paragraph", "heading"):
                continue
            text = b.get("text") or ""
            # 快速预筛：无方括号/圆括号/叙述式作者 → 必无引用标记
            if "[" not in text and "(" not in text and "et al" not in text.lower():
                continue
            section = b.get("section_path") or ""
            for sent in _SENT_SPLIT_RE.split(text):
                sent = sent.strip()
                if not sent:
                    continue
                for idx in _scan_citation_refs(sent, ctx):
                    mentions.append({"key": f"{pid}|{idx}",
                                     "sentence": sent[:200],
                                     "section": section})

    # LLM 分批增强（1b.1 升级：同一次调用输出五档意图，**不增加调用次数**；
    # 按 (paper_id, idx, prompt_version) 落库——同版本重复打开图谱零 LLM 调用，
    # 废除「600s 进程内缓存过期即重算」）。分类粒度仍是逐提及（同一引用的多处
    # 提及可有不同意图）；落库取条目级（首条提及），复用时条目内提及共享该意图。
    cls_by_idx: dict[int, str] = {}      # 提及下标 → 意图（五档）
    guardrails: list[str] = []
    system, pv = None, ""
    if mentions:
        try:
            system, pv = _resolve("insights", "system_intent",
                                  "你是引用意图分析器。输出 JSON 分类。")
        except Exception as e:  # noqa: BLE001 —— prompt 缺失不阻塞规则分类
            system = pv = None
            guardrails.append("cite_llm_prompt_unavailable")
            logger.warning(f"引用意图 LLM prompt 解析失败 → 全量规则兜底: {e}", module="insights")
    # 已落库意图：{key: (intent, prompt_version)}——本版本已判的条目跳过 LLM
    persisted: dict[str, tuple[str, str]] = {}
    if mentions:
        ph = ",".join("?" * len(paper_ids))
        for r in db.query(f'SELECT paper_id, idx, prompt_version, intent '
                          f'FROM citation_intents WHERE paper_id IN ({ph})',
                          tuple(paper_ids)):
            persisted[f"{r['paper_id']}|{r['idx']}"] = (r["intent"], r["prompt_version"])
    for i, m in enumerate(mentions):
        prior = persisted.get(m["key"])
        if prior and prior[1] == pv:
            cls_by_idx[i] = prior[0]
    llm_on = bool(system) and llm.available() and settings.semantic_judge
    to_classify = [i for i in range(len(mentions)) if i not in cls_by_idx]
    if REQUEST_PATH.get() and not _DRAINING.get() and llm_on and to_classify:
        # 请求路径不等 LLM：待判条目交后台线程（去重），本次用「已落库 + 规则兜底」立即返回
        guardrails.append("cite_llm_deferred")
        _schedule_drain(paper_ids)
    if REQUEST_PATH.get() and not _DRAINING.get():
        llm_on = False
    llm_intent_by_key: dict[str, str] = {}
    if llm_on:
        cap = min(len(to_classify), _CITE_LLM_TOTAL_CAP)
        for start in range(0, cap, _CITE_LLM_BATCH):
            batch = to_classify[start:start + _CITE_LLM_BATCH]
            if not batch:
                break
            try:
                lines = [
                    f'{{"id":{i},"sentence":{json.dumps(mentions[i]["sentence"], ensure_ascii=False)},'
                    f'"section":{json.dumps(mentions[i]["section"], ensure_ascii=False)}}}'
                    for i in batch]
                data = llm.chat_json_validated(
                    [{"role": "system", "content": system},
                     {"role": "user", "content": f"<mentions>\n[{', '.join(lines)}]\n</mentions>"}],
                    CitationIntentList, retries=1, module="cite_classify",
                    audit_prompt=mentions[batch[0]]["sentence"][:200], prompt_version=pv,
                    temperature=0.0)
                for c in (data or {}).get("intents", []):
                    try:
                        ci = int(c.get("idx"))
                    except (TypeError, ValueError):
                        continue
                    if ci in batch and c.get("intent") in _INTENT_WEIGHT:
                        cls_by_idx[ci] = c["intent"]
                        llm_intent_by_key.setdefault(mentions[ci]["key"], c["intent"])
            except Exception as e:  # noqa: BLE001 —— 该批失败规则兜底，不影响整体
                guardrails.append(
                    f"cite_llm_batch_{start // _CITE_LLM_BATCH + 1}_rule_fallback")
                logger.warning(
                    f"引用意图 LLM 批次 {start // _CITE_LLM_BATCH + 1} 失败 → 该批规则兜底: {e}",
                    module="insights")
    # 规则兜底（逐提及）→ 条目级落库（首条提及的意图；LLM 判定记 pv，规则记 'rule'）
    for i, m in enumerate(mentions):
        if i not in cls_by_idx:
            cls_by_idx[i] = _rule_intent(m["sentence"], m["section"])
    to_store: list[tuple[str, str, str, str]] = []
    seen_keys: set[str] = set()
    for i, m in enumerate(mentions):
        key = m["key"]
        if key in seen_keys:
            continue
        seen_keys.add(key)
        prior = persisted.get(key)
        version = pv if key in llm_intent_by_key else "rule"
        # 落库取条目级意图：LLM 判过的用 LLM 结果，否则用首条提及的规则结果
        intent = llm_intent_by_key.get(key, cls_by_idx[i])
        if prior != (intent, version):
            to_store.append((key.rsplit("|", 1)[0], key.rsplit("|", 1)[1], version, intent))
    if to_store:
        try:
            with db.tx() as c:
                for pid_, idx_, ver_, intent_ in to_store:
                    c.execute(
                        "INSERT INTO citation_intents(paper_id, idx, prompt_version, intent,"
                        " created_at) VALUES(?,?,?,?,?)"
                        " ON CONFLICT(paper_id, idx, prompt_version)"
                        " DO UPDATE SET intent=excluded.intent",
                        (pid_, int(idx_) if str(idx_).isdigit() else 0, ver_, intent_, db.now()))
        except Exception as e:  # noqa: BLE001 —— 落库失败不阻塞图谱产出（下次重算）
            guardrails.append("cite_intent_store_failed")
            logger.warning(f"citation_intents 落库失败（本次结果不缓存持久层）: {e}",
                           module="insights")

    # ref idx → target
    ref_target: dict[str, str | None] = {}
    for pid in paper_ids:
        for ref in refs_by_pid.get(pid, []):
            target = None
            if ref["arxiv_id"] and ref["arxiv_id"] in by_arxiv:
                target = by_arxiv[ref["arxiv_id"]]
            elif ref["title"]:
                m = re.search(r"arXiv:(\d{4}\.\d{4,5})", ref["title"], re.IGNORECASE)
                if m and m.group(1) in by_arxiv:
                    target = by_arxiv[m.group(1)]
                elif ref["title"].strip().lower() in by_title:
                    target = by_title[ref["title"].strip().lower()]
            ref_target[f"{pid}|{ref['idx']}"] = target

    enriched: dict[str, dict] = {}
    edge_weights: dict[str, float] = {}
    class_stat = {"substantive": 0, "background": 0, "perfunctory": 0}
    intent_stat = {"background": 0, "uses": 0, "compares": 0, "critiques": 0, "perfunctory": 0}
    for i, m in enumerate(mentions):
        # 1b.1：意图为主口径（五档），旧三档由映射得出；边权按意图取
        intent = cls_by_idx.get(i) or _rule_intent(m["sentence"], m["section"])
        cls = INTENT_TO_CLASS[intent]
        w = _INTENT_WEIGHT[intent]
        class_stat[cls] += 1
        intent_stat[intent] += 1
        target = ref_target.get(m["key"])
        enriched.setdefault(m["key"], {"target": target, "mentions": []})["mentions"].append(
            {"sentence": m["sentence"], "section": m["section"], "cls": cls,
             "intent": intent, "w": w})
        if target:
            src = m["key"].rsplit("|", 1)[0]
            ek = f"{src}|{target}"
            edge_weights[ek] = round(edge_weights.get(ek, 0.0) + w, 2)

    weighted_edges = []
    for e in graph.get("edges", []):
        ek = f"{e['source']}|{e['target']}"
        weight = edge_weights.get(ek, 0.0)
        # 悬停明细：该边上的实质性引用句（最多 2 条）
        examples = []
        for m in mentions:
            if m["key"].rsplit("|", 1)[0] != e["source"]:
                continue
            slot = enriched.get(m["key"])
            if slot and slot.get("target") == e["target"] and slot["mentions"]:
                best = max(slot["mentions"], key=lambda x: x["w"])
                if best["cls"] == "substantive":
                    examples.append(best)
        weighted_edges.append({**e, "weight": weight, "examples": examples[:2]})

    # 仍是规则版的条目数（按条目 key 去重）：后台补判线程据此判断还有没有待判、本轮是否有进展
    done_keys = set(llm_intent_by_key)
    done_keys.update(k for k, (_i, v) in persisted.items() if v == pv)
    _last_pending[ids_key] = len({m["key"] for m in mentions} - done_keys)

    result = {"edges": weighted_edges, "edge_weights": edge_weights,
              "class_stat": class_stat, "intent_stat": intent_stat,
              "mention_count": len(mentions),
              "guardrails": guardrails, "enriched": enriched}
    _cite_cache().set(cache.rev_key("cite_cls", ids_key), result)
    return result


def reference_quality(paper_id: str) -> dict:
    """单篇参考文献含金量（模块四 P0-2）：ref idx → {cls, weight, mentions, examples}。

    供文献下钻/References 面板展示与可逆过滤：无引用句的条目不出现（前端显式
    「无引用句」中性态，不假装判断）。cls 取该条所有引用句中权重最高者的分类。
    另返回 mention_count（全文命中引用句条数）、coverage（有引用句条目/总 refs）
    与 class_stat/guardrails——覆盖多少如实标注，不把「没扫到」冒充「没有引用」。"""
    r = classify_citations([paper_id])
    out: dict[int, dict] = {}
    for key, slot in (r.get("enriched") or {}).items():
        pid, _, n = key.rpartition("|")
        if pid != paper_id or not slot.get("mentions"):
            continue
        ms = slot["mentions"]
        best = max(ms, key=lambda x: x["w"])
        out[int(n)] = {
            "cls": best["cls"],
            "intent": best.get("intent", ""),
            "weight": round(sum(m["w"] for m in ms), 2),
            "mention_count": len(ms),
            "examples": [m["sentence"] for m in sorted(ms, key=lambda x: -x["w"])[:2]],
            "target_in_library": bool(slot.get("target")),
        }
    ref_rows = db.query('SELECT idx FROM "references" WHERE paper_id=?', (paper_id,))
    total_refs = len(ref_rows)
    ref_idxs: set[int] = set()
    for ref in ref_rows:
        try:
            ref_idxs.add(int(ref["idx"]))
        except (TypeError, ValueError):
            continue
    covered = len(set(out) & ref_idxs)     # 只算真实存在的 ref idx，coverage 恒 ≤1
    return {"paper_id": paper_id, "qualities": out,
            "class_stat": r.get("class_stat", {}),
            "mention_count": int(r.get("mention_count", 0)),
            "coverage": round(covered / total_refs, 3) if total_refs else 0.0,
            "covered_refs": covered,
            "total_refs": total_refs,
            "guardrails": r.get("guardrails", []),
            "note": "无引用句的条目不在 qualities 中（中性态，不做判断）；"
                    "coverage = 有引用句条目 / 总参考文献数",
            }
