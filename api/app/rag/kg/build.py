"""实体图构建编排（GraphRAG 层 2 / 层 3 的划分）：
卡片 → 二档 LLM（按签名缓存）→ 一档规则候选 → 词表 → 全库接地 → 实体边 → 文献关系 → 实体社区 → 落库。

触发：解析完成 / index_tail 续建完成（schedule）· 启动后延迟构建（schedule_startup_build）·
CLI（scripts/build_kg.py）。不新增 jobs kind——构建在后台守护线程里跑（当前规模秒级，LLM 二档
每篇 1 次调用按签名缓存），进度与状态看 GET /api/kg 的 stats。

构建是全量重算：词表是全库共享的（新论文带来的别名会让旧论文的提及变化），逐篇增量在库 ≥100 篇
时再做（改造清单延后条件）。LLM 结果缓存在 kg_papers，重算不重调。
"""
from __future__ import annotations

import json
import math
import threading
import time
from collections import Counter, defaultdict
from itertools import combinations

from ... import cache, db
from ...citation_graph import citation_graph
from ...config import settings
from ...llm import client as llm
from ...llm.prompts import prompt_version
from ...log import logger
from . import communities as comm_mod
from . import extract, lexicon, litgraph, llm_extract, store

MAX_ENTITIES_PER_CHUNK = 12      # 每块参与共现的实体上限：按 idf 取最稀有的（压 BERT / Transformer 这类 hub）
EDGE_EVIDENCE_MAX = 3

_lock = threading.Lock()
_state = {"queued": False, "running": False}
_post_hooks: list = []          # 构建成功后的回调（社区摘要等），见 register_post_hook
_last_build: dict = {}


def _load_corpus() -> tuple[dict[str, dict], list[dict]]:
    """活跃论文 + 参与建图的块（排除参考文献 / 索引 / 致谢 / 前置页与样板段）。"""
    papers = {r["id"]: dict(r) for r in db.query(
        "SELECT id,title,abstract,pub_year FROM papers WHERE status='active' ORDER BY created_at")}
    body: list[dict] = []
    for r in db.query("SELECT id,paper_id,seq,text,kind,section_path,page FROM chunks "
                      "ORDER BY paper_id,seq"):
        if r["paper_id"] not in papers:
            continue
        if lexicon.is_reference_section(r["section_path"]) or lexicon.is_boilerplate(r["text"]):
            continue
        body.append(dict(r))
    return papers, body


def _cards(papers: dict[str, dict], body: list[dict], seed: extract.Lexicon) -> dict[str, dict]:
    """每篇的论文卡片：标题 + 摘要（缺摘要退首页文本）+ 章节路径 + 种子实体密度最高的 8 块。"""
    by_paper: dict[str, list[dict]] = defaultdict(list)
    for c in body:
        by_paper[c["paper_id"]].append(c)
    cards: dict[str, dict] = {}
    for pid, p in papers.items():
        chunks = by_paper.get(pid, [])
        abstract = p.get("abstract") or ""
        if not abstract:
            abstract = " ".join(c["text"] for c in chunks if (c["page"] or 0) == 0)[:1200]
        secs: list[str] = []
        for c in chunks:
            s = c["section_path"] or ""
            if s and s not in secs:
                secs.append(s)
        ranked = sorted(chunks, key=lambda c: (-len(seed.find(c["text"])), c["seq"]))
        cards[pid] = llm_extract.make_card(p.get("title", ""), abstract, secs,
                                           [c["text"] for c in ranked])
    return cards


def _llm_stage(papers: dict[str, dict], cards: dict[str, dict], hints: dict[str, list[str]],
               use_llm: bool) -> tuple[dict[str, dict], dict[str, dict]]:
    """二档：按「卡片签名 + prompt 版本」复用缓存；LLM 关 / 不可用 / 失败如实记状态。

    → (pid → 校验后的结果, pid → 账本字段)。"""
    pv = prompt_version(llm_extract.PROMPT_MODULE, llm_extract.SLOT_EXTRACT)
    ready = bool(use_llm and llm.available())
    model = (settings.llm_endpoint or ("", "", ""))[2] if ready else ""
    results: dict[str, dict] = {}
    ledger: dict[str, dict] = {}
    for pid in papers:
        sig = llm_extract.card_sig(cards[pid])
        old = store.paper_ledger(pid)
        cached = None
        if old and old["card_sig"] == sig and old["prompt_version"] == pv and old["llm_status"] == "done" \
                and old["llm_json"]:
            try:
                cached = json.loads(old["llm_json"])
            except ValueError:
                cached = None
        if cached is not None:
            results[pid] = cached
            ledger[pid] = {"llm_status": "done", "model": old["model"], "prompt_version": pv}
        elif not use_llm:
            ledger[pid] = {"llm_status": "off", "model": "", "prompt_version": pv}
        elif not ready:
            ledger[pid] = {"llm_status": "unavailable", "model": "", "prompt_version": pv}
        else:
            err = ""
            try:
                res = llm_extract.extract(cards[pid], hints.get(pid))
            except Exception as e:  # noqa: BLE001 —— 单篇二档失败不拖垮整次构建，按 error 记账
                res = None
                err = f"{type(e).__name__}: {e}"
            if res is None:
                ledger[pid] = {"llm_status": "error", "model": "", "prompt_version": pv}
                logger.warning(f"kg 二档抽取失败（一档规则词表照常）: {pid} {err}", module="kg")
            else:
                results[pid] = res
                ledger[pid] = {"llm_status": "done", "model": model, "prompt_version": pv}
        ledger[pid]["card_sig"] = sig
        ledger[pid]["llm_json"] = json.dumps(results[pid], ensure_ascii=False) if pid in results else ""
    return results, ledger


def build_all(*, use_llm: bool | None = None, now: float | None = None) -> dict:
    """全量重建实体图 + 文献关系 + 实体社区；返回统计。LLM 关 / 不可用时纯规则、确定性。"""
    now = time.time() if now is None else now
    use_llm = settings.kg_llm_extract if use_llm is None else use_llm
    t0 = time.time()
    papers, body = _load_corpus()
    by_id = {c["id"]: c for c in body}
    lex = extract.seed_lexicon()
    cards = _cards(papers, body, lex)
    # 一档规则候选先在全库上发现（要语料统计），再作为二档的提示词；参考文献作者名用来排除人名形态的候选
    authors = extract.author_tokens(db.query('SELECT authors FROM "references"'))
    rule = extract.rule_candidates([c["text"] for c in body], lex, authors)
    paper_text = {pid: " ".join(c["text"] for c in body if c["paper_id"] == pid) for pid in papers}
    hints = {pid: [w for w, _n in sorted(rule.items(), key=lambda kv: -kv[1].n) if w in paper_text[pid]][:40]
             for pid in papers}
    llm_res, ledger = _llm_stage(papers, cards, hints, use_llm)

    # 词表 = 种子 ∪ LLM 实体 ∪ 规则候选。先到者的类型保留：种子（人工）> LLM > 规则（提示语票数）
    llm_ents: dict[str, dict] = {}
    llm_rels: list[tuple[str, str, dict]] = []
    for pid, res in llm_res.items():
        for e in res.get("entities") or []:
            llm_ents.setdefault(e["name"], e)
            lex.add(e["name"], e["type"], e.get("aliases") or [], source="llm",
                    description=e.get("description", ""))
        for r in res.get("relations") or []:
            llm_rels.append((r["source"], r["target"], {"relation": r["relation"], "paper_id": pid}))
    for name, cand in rule.items():
        # 并入已有实体的变体（GANs / RoBERTaBASE / auto-regressive）不另立节点；其余按规则档新增
        if not lex.merge_into_known(name):
            lex.add(name, cand.type, [], source="rule")
    lex.build()   # LLM 的中文别名是种子 build 之后加的：重排一次保证最长匹配优先

    # 接地：LLM / 规则给的名字要回到块文本里匹配到才算实体（零提及的不进图）
    chunk_hits: dict[str, list[tuple[str, int, int, str]]] = {}
    occ: Counter = Counter()
    papers_of: dict[str, set[str]] = defaultdict(set)
    for c in body:
        hits = lex.find(c["text"])
        if not hits:
            continue
        chunk_hits[c["id"]] = hits
        for eid, _a, _b, _s in hits:
            occ[eid] += 1
            papers_of[eid].add(c["paper_id"])
    n_papers = max(1, len(papers))
    idf = {eid: math.log(1.0 + n_papers / max(1, len(ps))) for eid, ps in papers_of.items()}

    # 实体边：块内共现（每块按 idf 取最稀有的 N 个）+ LLM 类型化关系（两端都必须接地）
    pair: Counter = Counter()
    pair_ev: dict[tuple[str, str], list[dict]] = {}
    for c in body:
        hits = chunk_hits.get(c["id"])
        if not hits:
            continue
        eids = sorted({h[0] for h in hits}, key=lambda e: (-idf[e], e))[:MAX_ENTITIES_PER_CHUNK]
        for a, b in combinations(sorted(eids), 2):
            pair[(a, b)] += 1
            if len(pair_ev.setdefault((a, b), [])) < EDGE_EVIDENCE_MAX:
                pair_ev[(a, b)].append({"chunk_id": c["id"], "paper_id": c["paper_id"],
                                        "page": (c["page"] or 0) + 1})
    typed: dict[tuple[str, str, str], set[str]] = {}
    for src_name, dst_name, meta in llm_rels:
        s, t = lex.resolve(src_name), lex.resolve(dst_name)
        if not s or not t or s == t or not occ.get(s) or not occ.get(t):
            continue
        typed.setdefault((s, t, meta["relation"]), set()).add(meta["paper_id"])
    degree: Counter = Counter()
    edges: list[tuple] = []
    for (a, b), n in pair.items():
        degree[a] += n
        degree[b] += n
        edges.append((a, b, "cooccur", float(n), json.dumps(pair_ev[(a, b)]), "rule"))
    for (s, t, rel), pset in sorted(typed.items()):
        degree[s] += 1.0
        degree[t] += 1.0
        ev = pair_ev.get((min(s, t), max(s, t)), [])[:1]
        edges.append((s, t, rel, 1.0 + 0.1 * (len(pset) - 1), json.dumps(ev), "llm"))

    entities: dict[str, dict] = {}
    for eid, n_occ in occ.items():
        e = lex.ents[eid]
        entities[eid] = {
            "id": eid, "name": e.name, "type": e.type,
            "aliases": [a for a in e.aliases if lexicon.norm(a) != lexicon.norm(e.name)][:8],
            "description": e.description, "source": e.source,
            "paper_count": len(papers_of[eid]), "mention_count": n_occ, "degree": round(degree[eid], 2)}
    # 未接地 = 解析后（名字或其别名）在语料里零提及。LLM 给的名字若是已有实体的别名
    # （「few-shot learning」→ in-context learning），算接地到那个实体，不算丢弃。
    ungrounded = sum(1 for name in llm_ents if (lex.resolve(name) or "") not in entities)

    # 文献关系：引用（复用 citation_graph）/ 共引 / 共享实体 / 同社区
    pids = list(papers)
    cite_edges = [(e["source"], e["target"]) for e in citation_graph(pids)["edges"]] if pids else []
    groups: dict[str, dict] = {}
    if pids:
        ph = ",".join("?" * len(pids))
        ref_rows = db.query(f'SELECT paper_id, arxiv_id, title_norm, title, year, doi FROM "references" '
                            f'WHERE paper_id IN ({ph})', tuple(pids))
        groups, _total, _unres = litgraph.group_references([dict(r) for r in ref_rows])
    cocites = litgraph.cocitation_edges(groups)
    paper_ents = {pid: set() for pid in pids}
    for eid, ps in papers_of.items():
        for p in ps:
            paper_ents[p].add(eid)
    shares = litgraph.shares_entities_edges(paper_ents, idf, {e: x["name"] for e, x in entities.items()})
    merged: dict[tuple[str, str], float] = {}
    max_coc = max((w for _a, _b, w, _ev in cocites), default=1.0) or 1.0
    for a, b, w, _ev in cocites:
        merged[(a, b)] = merged.get((a, b), 0.0) + w / max_coc
    for a, b, w, _ev in shares:
        merged[(a, b)] = merged.get((a, b), 0.0) + w
    for s, t in cite_edges:
        k = (min(s, t), max(s, t))
        merged[k] = merged.get(k, 0.0) + 0.5
    comm_of, paper_mod, paper_insufficient = litgraph.paper_communities(
        pids, [(a, b, w) for (a, b), w in merged.items()])
    adj = litgraph.adjacency(pids, cite_edges, cocites, shares, comm_of)

    bg = store.BuiltGraph(entities=entities, edges=edges, adj=adj)
    per_paper_ents: dict[str, set] = defaultdict(set)
    per_paper_mentions: Counter = Counter()
    for cid, hits in chunk_hits.items():
        c = by_id[cid]
        for eid, n in Counter(h[0] for h in hits).items():
            bg.mentions.append((eid, cid, c["paper_id"], c["page"], n))
            per_paper_ents[c["paper_id"]].add(eid)
            per_paper_mentions[c["paper_id"]] += n
    for pid in pids:
        row = {"card_sig": "", "n_entities": len(per_paper_ents[pid]), "n_mentions": per_paper_mentions[pid],
               "llm_status": "off", "llm_json": "", "model": "", "prompt_version": ""}
        row.update(ledger.get(pid, {}))
        bg.papers[pid] = row
    store.persist(bg, now=now)
    paper_years = {pid: _int_year(p.get("pub_year")) for pid, p in papers.items()}
    comms, modularity, insufficient = comm_mod.build_communities(entities, edges, paper_years)
    cstats = comm_mod.persist(comms, now=now)
    cache.bump_revision()

    _last_build.clear()
    _last_build.update({
        "papers": len(pids), "chunks": len(body), "entities": len(entities),
        "by_source": dict(Counter(e["source"] for e in entities.values())),
        "by_type": dict(Counter(e["type"] for e in entities.values())),
        "mentions": len(bg.mentions), "edges": len(edges), "typed_edges": len(typed),
        "rule_candidates": len(rule), "llm_entities": len(llm_ents),
        "ungrounded_dropped": ungrounded,
        "adjacency": dict(Counter(k for _s, _t, k, _w, _e in adj)),
        "paper_communities": len(set(comm_of.values())), "paper_modularity": paper_mod,
        "paper_communities_insufficient": paper_insufficient,
        "communities": len(comms), "modularity": modularity, "communities_insufficient": insufficient,
        "llm": dict(Counter(r["llm_status"] for r in bg.papers.values())),
        "elapsed_s": round(time.time() - t0, 2), "built_at": now, **cstats,
    })
    logger.info(f"实体图重建完成：{_last_build}", module="kg")
    return dict(_last_build)


def _int_year(v) -> int | None:
    try:
        return int(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def last_build() -> dict:
    return dict(_last_build)


# ---------- 触发 ----------

def register_post_hook(fn) -> None:
    """登记「构建成功后」的回调（在后台构建线程里串行执行，拿到本次 stats；异常只记日志）。
    用回调而不是直接 import：社区摘要生成在 agents 包，rag 不得反向依赖（架构规则 R1）。"""
    if fn not in _post_hooks:
        _post_hooks.append(fn)


def _drain() -> None:
    """排队标记 → 循环重建直到没有新的排队（同一时刻只有一个构建在跑）。"""
    while True:
        with _lock:
            if not _state["queued"]:
                _state["running"] = False     # 「退出」与 running 复位在同一把锁里：schedule 不漏记
                return
            _state["queued"] = False
            _state["running"] = True
        try:
            stats = build_all()
        except Exception as e:  # noqa: BLE001 —— 后台构建失败不影响入库与问答（图检索通道按空图降级）
            logger.warning(f"实体图后台构建失败: {type(e).__name__}: {e}", module="kg")
            continue
        for fn in _post_hooks[:]:       # 快照：回调里登记新回调不影响本轮
            try:
                fn(stats)
            except Exception as e:  # noqa: BLE001 —— 回调失败不影响已落库的图
                logger.warning(f"实体图构建后回调失败: {type(e).__name__}: {e}", module="kg")


def schedule(delay: float = 0.0) -> bool:
    """后台重建。已在排队 → False（全量重算，重复排队没有意义）；构建进行中 → 只记一笔、
    本轮结束后再算一遍（删除 / 新入库发生在构建途中时，产物里不能残留旧论文）。"""
    with _lock:
        if _state["queued"]:
            return False
        _state["queued"] = True
        busy = _state["running"]
    if busy:
        return True
    t = threading.Timer(delay, _drain) if delay > 0 else threading.Thread(target=_drain)
    t.daemon = True
    t.start()
    return True


def schedule_startup_build(delay_s: float = 25.0) -> None:
    """启动后延迟构建：库里还没图、或有论文的二档状态是 unavailable / error（LLM 现在可用了）时触发。"""
    def _run() -> None:
        try:
            st = store.stats()
            pending_llm = any(st["llm_status"].get(k) for k in ("unavailable", "error"))
            if not st["built"] or pending_llm:
                schedule()
        except Exception as e:  # noqa: BLE001 —— 启动期后台任务，失败只记日志
            logger.warning(f"实体图启动构建未触发: {type(e).__name__}: {e}", module="kg")

    timer = threading.Timer(delay_s, _run)
    timer.daemon = True
    timer.start()
