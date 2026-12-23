"""引用图动态分析（图谱动态化）：社区演化 / 研究谱系（主路径）/ 主题爆发检测。

三个子分析互不依赖、各自降级（status + caveat 如实下发，不编造事件）：

A. community_evolution —— 累计快照 + 社区血缘匹配（Greene–Doyle–O'Callaghan 2010 事件模型）。
   每个出现过的年份取「year ≤ t 的节点 + 诱导边」为一个累计快照；无年份节点进全部快照
   （与前端时间机「未知年份恒显」同口径）；全图孤立节点不参与（前端本就不渲染）。
   快照节点 ≥ EVO_MIN_NODES 且边 ≥ EVO_MIN_EDGES 才跑 Louvain（与 enrich 同图同种子），
   否则沿用上一快照的演化线、新节点按「多数邻居所在社区」挂入——小样本年份只报「加入」。
   相邻快照按成员重叠率连线：1→1 延续、多→1 并入、1→多 分裂、无前驱 诞生、无后继 解散；
   归属变化小于显著性阈值（EVENT_MIN_SHARE）视为 Louvain 抖动，平滑回原演化线。
   末快照的划分直接取 enrich 的社区号——时间机拖回最后一年时颜色与默认视图逐点一致。
   这与「时序生态」清单 §二#7 删除的逐年 Louvain 不是一回事：那是把 20 篇按年切开各算一次，
   这里是累计快照 + 门槛 + 血缘匹配，样本不足的年份如实标注而不是硬算。

B. research_lineage —— 主路径分析（Hummon & Doreian 1989，SPNP 遍历权重）。知识流方向为
   被引 → 引用（反转边）；库内边 < LINEAGE_MIN_EDGES 时只报 sparse（沿用清单第 0 步阈值）。
   全局主路径（按拓扑序 DP）/ 局部主路径 / 关键路线（top-k 边前后回溯）。

C. topic_bursts —— Kleinberg (2002) 突发检测（基线态 + 3 个突发态，Viterbi 求最小代价状态序列）。
   语料 = 所选论文的参考文献标题（去重）+ 库内论文标题，时间轴 = 发表年：库内只有几十篇论文时，
   参考文献才是有统计意义的时间序列。

依赖：纯 Python + networkx（已有）；不新增依赖、不落库（结果随 graph_cache 缓存失效）。
探测入口：`python -m app.agents.insights.dynamics` 在当前数据目录打印三组结果与耗时。
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from itertools import count as _count
from itertools import pairwise

from ... import db
from ...log import logger
from ...textutil import cjk_bigram
from ..tools import _pagerank_py
from . import common

# ---- 阈值（集中在此便于在真实语料上校准） ----
EVO_MIN_NODES = 5         # 快照节点数门槛：低于它不跑 Louvain，只做「加入」归属
EVO_MIN_EDGES = 3         # 快照边数门槛
MATCH_OVERLAP = 0.5       # 血缘连线：|A∩B| / min(|A|,|B|) ≥ 该值
EVENT_MIN_SHARE = 0.25    # 归属变化显著性：涉及成员 ≥ max(2, 该比例 × 原社区规模)
RANK_TREND_DELTA = 0.15   # 相对名次变化 ≥ 该值才算上升 / 下降
LINEAGE_MIN_EDGES = 15    # 库内边不足时谱系只列直接邻居（时序生态清单第 0 步阈值）
KEY_ROUTES = 4            # 关键路线条数
MAX_PATHS = 6
MAX_NETWORK_PATHS = 8     # 主线网络取权重最高的前若干条候选路线求并集
PATH_DEDUPE_JACCARD = 0.6  # 与已列主线的边 Jaccard ≥ 该值时不重复列出
PATH_MIN_NEW_NODES = 2     # 新路线至少带来这么多未出现过的节点
BURST_RATIO = 2.0         # Kleinberg：第 k 阶突发态概率 = 基线 × ratio^k
# Kleinberg 原文 γ=1.0；在参考文献语料（N≈1.3k）上实测：1.0 / 0.5 漏掉 bert 2019 这类单年尖峰
# （19/283 篇，3.7× 基线，付不起两次切换），0.25 混入会议名碎片——0.35 是这批已知事实的分界点
BURST_GAMMA = 0.35
BURST_LEVELS = 3          # 突发态阶数（1 = 突起 … 3 = 爆发）
BURST_MIN_WEIGHT_TAU = 1.0  # 突发权重至少挣回一次切换代价（τ 的倍数），滤掉末尾小样本年份的噪声
MIN_TERM_DF = 3           # 主题词总频次下限
BIGRAM_COOC = 0.2         # 二元组相对共现下限：count(ab) / min(count(a), count(b))
MAX_DF_RATIO = 0.15       # 语料级高频词（文档占比 > 该值）视为停用词
BURST_MIN_YEAR_DOCS = 20  # 时间轴起点：首个当年文档数 ≥ 该值的年份
BURST_MIN_HITS = 3        # 突发区间内出现次数下限
BURST_MIN_DOCS = 5        # 突发区间内文档数下限
MISSING_YEAR_WARN = 0.30  # 参考文献缺年份比例超过它 → 提示口径
MAX_BURSTS = 12
MAX_EVENTS = 40


# ============================================================
# 主题词抽取（爆发检测与谱系 / 社区标签共用）
# ============================================================
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]{2}")
_KEY_STRIP_RE = re.compile(r"[^a-z0-9\u4e00-\u9fff]+")
_STOP = frozenset({
    # 功能词与标题套话
    "a", "an", "the", "and", "or", "of", "in", "on", "for", "to", "with", "by", "from", "as", "at",
    "via", "into", "over", "under", "between", "among", "through", "without", "within", "toward",
    "towards", "upon", "per", "vs", "versus", "its", "their", "our", "his", "her", "we", "you",
    "they", "it", "this", "that", "these", "those", "is", "are", "was", "were", "be", "been",
    "being", "can", "could", "may", "might", "will", "would", "shall", "should", "must", "have",
    "has", "had", "do", "does", "did", "not", "no", "nor", "but", "if", "then", "than", "so",
    "such", "very", "more", "most", "less", "least", "also", "only", "just", "both", "each", "all",
    "any", "some", "other", "others", "same", "one", "two", "three", "first", "second", "third",
    "well", "how", "what", "when", "where", "which", "who", "why", "non", "about", "beyond",
    "across", "behind", "using", "use", "used", "based", "novel", "note", "notes", "letter",
    "short", "preliminary", "extended", "version", "paper",
    # 月份与序数词（venue 串碎片："Fourteenth IJCAI…"、"January"）
    "january", "february", "march", "april", "june", "july", "august", "september",
    "october", "november", "december", "fourth", "fifth", "sixth", "seventh", "eighth",
    "ninth", "tenth", "eleventh", "twelfth", "thirteenth", "fourteenth", "fifteenth",
    "sixteenth", "seventeenth", "eighteenth", "nineteenth", "twentieth",
    # 会议 / 出版物碎片（被解析成标题的 venue 串）
    "proceedings", "conference", "journal", "international", "annual", "workshop", "symposium",
    "advances", "chapter", "transactions", "association", "press", "university", "technical",
    "report", "preprint", "arxiv", "doi", "pp", "vol", "ed", "eds", "edition", "series", "volume",
    "number", "issue", "part", "inc", "springer", "elsevier", "ieee", "acm", "natural",
    "processing", "information",
})
# 领域泛词：不是主题，不能单独成为爆发词（model / language / deep 在 NLP 文献标题里占 6%~11%）；
# 但保留在词序列里，让 language model / deep learning / machine translation 这类短语能成词
_GENERIC = frozenset({
    "model", "language", "deep", "machine", "representation", "training", "learning",
    "understanding", "data", "text", "task", "feature", "framework", "system", "method",
    "approach", "study", "analysis", "large", "human", "technologies", "technology",
})
_IRREG = {"analyses": "analysis", "indices": "index", "matrices": "matrix", "axes": "axis"}
_KEEP_S = ("ss", "us", "is", "as", "ics")   # 以它们结尾的词多数不是复数（bias / focus / statistics）


def _norm_word(w: str) -> str:
    """轻量词形归一（去复数；不引入词干算法——标题语料上够用且可解释）。"""
    w = w.lower()
    if w in _IRREG:
        return _IRREG[w]
    if len(w) >= 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) >= 4 and w.endswith("s") and not w.endswith(_KEEP_S):
        return w[:-1]
    return w


def extract_terms(text: str) -> list[str]:
    """标题 → 主题词列表：英文 unigram + 原序列相邻 bigram + 中文 bigram。

    连字符词整体保留（self-attention / low-rank / chain-of-thought），以 -based 结尾时
    额外补词干（transformer-based → transformer）；停用词会切断 bigram
    （Attention is All You Need 不会拼出 attention need）。"""
    if not text:
        return []
    seq: list[str | None] = []
    out: list[str] = []
    for m in _WORD_RE.finditer(text):
        w = _norm_word(m.group(0))
        if len(w) < 2 or w in _STOP:
            seq.append(None)
            continue
        seq.append(w)
        out.append(w)
        if w.endswith("-based"):
            head = _norm_word(w[:-6])
            if len(head) >= 3 and head not in _STOP:
                out.append(head)
    out.extend(f"{a} {b}" for a, b in pairwise(seq)
               if a is not None and b is not None and a != b)
    out.extend(_CJK_RE.findall(cjk_bigram(text)))
    return out


def top_terms(texts, k: int = 3, corpus=None) -> list[str]:
    """若干标题 → 最能代表它们的 k 个主题词。

    按文档计频；给了 corpus（全图标题）时按 IDF 加权——组内常见、全图少见的词才是这个组的
    标签（预训练语言模型社区 → bert / pre-training / bidirectional，而不是 language / model）。
    领域泛词与停用词不作标签，非泛词不足 k 个时才补。"""
    df: Counter = Counter()
    texts = [t or "" for t in texts]
    for t in texts:
        df.update(set(extract_terms(t)))
    weight: dict[str, float] = {}
    if corpus is not None:
        corpus = [t or "" for t in corpus]
        all_df: Counter = Counter()
        for t in corpus:
            all_df.update(set(extract_terms(t)))
        weight = {w: math.log(1 + len(corpus) / all_df[w]) for w in df}
    unigrams = [w for w in df if " " not in w and df[w] >= 1]

    def rank(words: list[str]) -> list[str]:
        return sorted(words, key=lambda w: (-df[w] * weight.get(w, 1.0), w))

    strong = [w for w in unigrams if df[w] >= 2 and w not in _STOP and w not in _GENERIC]
    specific = [w for w in unigrams if w not in _STOP and w not in _GENERIC and w not in strong]
    out = (rank(strong) + rank(specific))[:k]
    if len(out) < k:
        out += [w for w in rank(unigrams) if w not in out][:k - len(out)]
    return out


def _short(title: str, n: int = 22) -> str:
    t = (title or "").strip().replace("\n", " ")
    return t if len(t) <= n else t[:n - 1] + "…"


# ============================================================
# A. 社区演化
# ============================================================
def _partition(nodes: list[str], edges: list[tuple[str, str]]) -> list[set[str]] | None:
    """快照上的 Louvain 划分（与 enrich 同图同种子）；networkx 不可用 / 失败返回 None。"""
    try:
        import networkx as nx
        g = nx.Graph()
        g.add_nodes_from(nodes)
        g.add_edges_from(edges)
        return [set(c) for c in nx.community.louvain_communities(g, seed=42)]
    except Exception as e:  # noqa: BLE001 —— 划分失败按「未划分」降级
        logger.warning(f"快照 Louvain 失败 → 按未划分处理: {type(e).__name__}: {e}", module="insights")
        return None


def _final_partition(nodes: list[str], edges: list[tuple[str, str]]) -> dict[str, int]:
    """全图划分 → {pid: 社区号}，编号口径与 enrich 一致（按规模降序 0,1,2…）。"""
    groups = _partition(sorted(nodes), edges)
    if not groups:
        return {p: 0 for p in nodes}
    ordered = sorted(groups, key=lambda s: -len(s))
    return {p: i for i, g in enumerate(ordered) for p in g}


def _modularity(nodes, edges, groups) -> float | None:
    try:
        import networkx as nx
        g = nx.Graph()
        g.add_nodes_from(nodes)
        g.add_edges_from(edges)
        return round(float(nx.community.modularity(g, [set(x) for x in groups])), 4)
    except Exception:  # noqa: BLE001 —— 模块度是锦上添花
        return None


def _rel_rank(nodes, edges) -> dict[str, float]:
    """快照 PageRank → 相对名次（0 = 第一，1 = 最后），跨不同规模的快照可比。

    边按有向 (引用方 → 被引方) 计算，与 _graph_metrics 的静态 PageRank 同语义：被引越多名次越高。"""
    if not nodes:
        return {}
    pr = _pagerank_py([{"id": p} for p in nodes],
                      [{"source": a, "target": b} for a, b in edges])
    order = sorted(nodes, key=lambda p: (-pr.get(p, 0.0), p))
    n = len(order)
    return {p: (i / (n - 1) if n > 1 else 0.0) for i, p in enumerate(order)}


def community_evolution(nodes: list[str], edges: list[tuple[str, str]],
                        years: dict[str, int | None], titles: dict[str, str],
                        final_communities: dict[str, int] | None = None) -> dict:
    """累计快照 + 血缘匹配。edges 为无向对 (a, b)；years 缺省 / None 视为「未知年份」。"""
    deg: Counter = Counter()
    for a, b in edges:
        deg[a] += 1
        deg[b] += 1
    active = [p for p in nodes if deg.get(p)]
    out = {"status": "ok", "isolated": len(nodes) - len(active), "years": [],
           "snapshots": [], "threads": [], "events": [], "trends": {},
           "n_insufficient": 0, "caveat": ""}
    if not active:
        return {**out, "status": "no_edges"}
    dated = [p for p in active if years.get(p)]
    if not dated:
        return {**out, "status": "no_years"}
    undated = sorted(p for p in active if not years.get(p))
    T = sorted({years[p] for p in dated})
    act = set(active)
    E = [(a, b) for a, b in edges if a in act and b in act]
    nbr: dict[str, set[str]] = defaultdict(set)
    for a, b in E:
        nbr[a].add(b)
        nbr[b].add(a)
    if final_communities is None:
        final_communities = _final_partition(active, E)

    ids = _count()
    threads: dict[int, dict] = {}

    def new_thread(year: int) -> int:
        tid = next(ids)
        threads[tid] = {"first": year, "last": year, "sizes": [], "members": set(),
                        "last_members": set()}
        return tid

    def sig(inter: int, size: int) -> bool:
        return inter >= max(2, EVENT_MIN_SHARE * size)

    assign: dict[str, int] = {}
    prev_groups: dict[int, set[str]] = {}
    prev_S: set[str] = set()
    events: list[dict] = []
    snaps_out: list[dict] = []
    first_rel: dict[str, tuple[int, float]] = {}
    last_rel: dict[str, tuple[int, float]] = {}
    peak_rel: dict[str, float] = {}
    n_insufficient = 0

    for i, t in enumerate(T):
        S = set(undated) | {p for p in dated if years[p] <= t}
        Es = [(a, b) for a, b in E if a in S and b in S]
        new_nodes = sorted(S - prev_S, key=lambda p: (years.get(p) or 0, p))
        year_events: list[dict] = []
        groups = None
        insufficient = len(S) < EVO_MIN_NODES or len(Es) < EVO_MIN_EDGES
        if i == len(T) - 1:
            # 末快照 = 全图：直接取 enrich 的社区号（与默认视图逐点一致，且省一次 Louvain）
            by: dict[int, set[str]] = defaultdict(set)
            for p in S:
                by[final_communities.get(p, 0)].add(p)
            groups = list(by.values())
            insufficient = False
        elif not insufficient:
            groups = _partition(sorted(S), Es)
            insufficient = groups is None
        if insufficient:
            n_insufficient += 1

        cur: dict[str, int] = {}
        if groups is None:
            # 不足快照：沿用上一快照的演化线，新节点挂到多数邻居所在线；无边则成单节点新线
            cur = {p: assign[p] for p in S if p in assign}
            for p in new_nodes:
                cnt = Counter(cur[q] for q in nbr[p] if q in cur)
                if cnt:
                    tid = cnt.most_common(1)[0][0]
                    year_events.append({"type": "join", "thread": tid, "papers": [p]})
                else:
                    tid = new_thread(t)
                    year_events.append({"type": "birth", "thread": tid, "papers": [p]})
                cur[p] = tid
        elif not prev_groups:
            # 首个有划分的快照：每个群各起一条演化线（没有「之前」可比，不产生事件）
            for g in groups:
                tid = new_thread(t)
                for p in g:
                    cur[p] = tid
        else:
            groups = [g for g in groups if g]
            # 血缘连线：重叠率 = |prev ∩ cur| / min(|prev|, |cur|)
            links: dict[int, dict[int, int]] = defaultdict(dict)
            for tid, mem in prev_groups.items():
                for gi, g in enumerate(groups):
                    inter = len(mem & g)
                    if inter and inter / min(len(mem), len(g)) >= MATCH_OVERLAP:
                        links[tid][gi] = inter
            preds: dict[int, dict[int, int]] = defaultdict(dict)
            for tid, d in links.items():
                for gi, inter in d.items():
                    preds[gi][tid] = inter
            # 每条旧线的最佳后继（交叠最大）；只有「是某群最佳前驱」的旧线才把自己的 id 传下去
            best_succ = {tid: max(d.items(), key=lambda kv: (kv[1], -kv[0]))[0]
                         for tid, d in links.items()}
            gid_tid: dict[int, int] = {}
            split_cands: list[tuple[int, int, int, set[str], int]] = []
            for gi, g in enumerate(groups):
                pr = preds.get(gi, {})
                if not pr:
                    tid = new_thread(t)
                    year_events.append({"type": "birth", "thread": tid, "papers": sorted(g)})
                else:
                    dom = max(pr.items(), key=lambda kv: (kv[1], -kv[0]))[0]
                    if best_succ[dom] == gi:
                        tid = dom                       # 延续主导前驱的演化线
                    else:
                        tid = new_thread(t)             # 父线的最佳后继是别的群 → 分裂出去
                        split_cands.append((dom, tid, gi, g, pr[dom]))
                gid_tid[gi] = tid
                for p in g:
                    cur[p] = tid
            # ① 抖动平滑：分裂出去的成员太少 → 不算分裂，并回父线
            for parent, child, gi, g, inter in split_cands:
                if not sig(inter, len(prev_groups[parent])):
                    for p in g:
                        cur[p] = parent
                    gid_tid[gi] = parent
                    threads.pop(child, None)
            # ② 并入：旧线的最佳后继是本群，本群却继承了别的线
            merged: dict[int, list[int]] = defaultdict(list)
            for gi, g in enumerate(groups):
                dom = gid_tid[gi]
                for other, inter in preds.get(gi, {}).items():
                    if other == dom or best_succ[other] != gi:
                        continue
                    if len(prev_groups[other]) <= 1:
                        # 单论文的旧线并入 = 该论文加入演化线（不叫「合并」）
                        for p in sorted(prev_groups[other]):
                            year_events.append({"type": "join", "thread": dom, "papers": [p]})
                    elif sig(inter, len(prev_groups[other])):
                        merged[dom].append(other)
            for dom, others in merged.items():
                moved = sorted(p for o in others for p in prev_groups[o] if cur.get(p) == dom)
                year_events.append({"type": "merge", "thread": dom, "threads": sorted(others),
                                    "papers": moved})
            # ③ 分裂：旧线的显著成员散入 ≥2 条不同的演化线（只进一条线是并入，不是分裂）
            for parent, mem in prev_groups.items():
                child_tids = {gid_tid[gi] for gi, inter in links.get(parent, {}).items()
                              if sig(inter, len(mem))}
                children = sorted(child_tids - {parent})
                if len(child_tids) >= 2 and children:
                    moved = sorted(p for p in mem if cur.get(p) in children)
                    year_events.append({"type": "split", "thread": parent,
                                        "children": children, "papers": moved})
            # ④ 解散：旧线在任何后继群里都不再是主要成分 → 成员散入哪些线
            for parent, mem in prev_groups.items():
                if links.get(parent):
                    continue
                year_events.append({"type": "death", "thread": parent,
                                    "threads": sorted({cur[p] for p in mem}),
                                    "papers": sorted(mem)})
            # ⑤ 新论文落进已有演化线 = 加入（落进新线的情况已由 birth 覆盖）
            joins: dict[int, list[str]] = defaultdict(list)
            for p in new_nodes:
                if cur[p] in prev_groups:
                    joins[cur[p]].append(p)
            for tid, ps in sorted(joins.items()):
                year_events.append({"type": "join", "thread": tid, "papers": ps})
        for p in sorted(S - cur.keys()):     # 划分未覆盖到的节点（异常划分）→ 单节点新线兜底
            cur[p] = new_thread(t)

        sizes = Counter(cur.values())
        for tid, n in sizes.items():
            th = threads[tid]
            members = {p for p, x in cur.items() if x == tid}
            th["sizes"].append([t, n])
            th["last"] = t
            th["last_members"] = members
            th["members"] |= members
        rel = _rel_rank(S, Es)
        for p in S:
            first_rel.setdefault(p, (t, rel[p]))
            last_rel[p] = (t, rel[p])
            peak_rel[p] = min(peak_rel.get(p, 1.0), rel[p])
        snaps_out.append({"year": t, "nodes": len(S), "edges": len(Es),
                          "insufficient": groups is None,
                          "modularity": _modularity(S, Es, groups) if groups else None,
                          "communities": dict(sorted(cur.items()))})
        events += [{"year": t, **e} for e in year_events]
        prev_groups = {tid: {p for p, x in cur.items() if x == tid} for tid in sizes}
        assign = cur
        prev_S = S

    # 演化线收尾：活到最后的线颜色 = 最终社区号；中途解散的线用后续色号
    n_final = len({final_communities.get(p, 0) for p in active})
    dead = 0
    th_out = []
    for tid, th in threads.items():
        alive = th["last"] == T[-1]
        if alive:
            fc = Counter(final_communities.get(p, 0) for p in th["last_members"]).most_common(1)[0][0]
            color = int(fc)
        else:
            fc = None
            color = n_final + dead
            dead += 1
        th_out.append({
            "id": tid, "first_year": th["first"], "last_year": th["last"],
            "peak": max(n for _, n in th["sizes"]), "size": len(th["last_members"]),
            "sizes": th["sizes"], "members": sorted(th["last_members"]),
            "final_community": fc, "color_index": color,
            "terms": top_terms((titles.get(p, "") for p in th["last_members"]),
                               corpus=titles.values())})

    trends = {}
    for p, (y0, r0) in first_rel.items():
        y1, r1 = last_rel[p]
        if y1 == y0:
            trend = None
        elif r1 <= r0 - RANK_TREND_DELTA:
            trend = "rising"
        elif r1 >= r0 + RANK_TREND_DELTA:
            trend = "declining"
        else:
            trend = "stable"
        trends[p] = {"trend": trend, "first_year": y0, "first_rank": round(r0, 3),
                     "last_rank": round(r1, 3), "peak_rank": round(peak_rel[p], 3)}

    caveats = []
    if n_insufficient:
        caveats.append(f"{n_insufficient} 个年份快照的节点或边不足（<{EVO_MIN_NODES} 节点或 "
                       f"<{EVO_MIN_EDGES} 边），未做社区划分，只记录新论文的加入")
    if len(active) < 15:
        caveats.append(f"库内有引用关系的论文仅 {len(active)} 篇，社区演化为示意性结果")
    return {**out, "years": [T[0], T[-1]], "snapshots": snaps_out, "threads": th_out,
            "events": events[:MAX_EVENTS], "trends": trends, "n_insufficient": n_insufficient,
            "caveat": "；".join(caveats)}


# ============================================================
# B. 研究谱系（主路径分析）
# ============================================================
def research_lineage(nodes: list[str], flow_edges: list[tuple[str, str]],
                     years: dict[str, int | None], titles: dict[str, str],
                     edge_weights: dict[tuple[str, str], float] | None = None) -> dict:
    """主路径分析。flow_edges 为知识流方向 (被引, 引用)；edge_weights 键同向、可选。"""
    out = {"status": "ok", "edge_count": len(flow_edges), "cycles_removed": 0,
           "paths": [], "network": {"nodes": [], "edges": []},
           "generations": {}, "front": [], "roots": [], "max_generation": 0,
           "caveat": ""}
    if len(flow_edges) < LINEAGE_MIN_EDGES:
        return {**out, "status": "sparse",
                "caveat": f"库内引用边 {len(flow_edges)} 条 < {LINEAGE_MIN_EDGES}："
                          f"谱系只列直接邻居，不做主路径分析"}
    node_set = set(nodes) | {x for e in flow_edges for x in e}
    succ: dict[str, dict[str, float]] = defaultdict(dict)
    pred: dict[str, dict[str, float]] = defaultdict(dict)
    for u, v in flow_edges:
        if u != v:
            succ[u][v] = 1.0
            pred[v][u] = 1.0
    all_edges = [(u, v) for u in succ for v in succ[u]]
    # 含金量加权：多数边带权时，遍历权重乘以边权（实质性引用的主线更突出）
    if edge_weights and sum(e in edge_weights for e in all_edges) >= len(all_edges) / 2:
        for u, v in all_edges:
            w = edge_weights.get((u, v))
            if w:
                succ[u][v] = pred[v][u] = max(0.1, float(w))

    # 去环：按年份升序做 DFS，回边（指向栈中节点）= 逆知识流的噪声边，剔除
    removed: list[tuple[str, str]] = []
    color: dict[str, int] = {}
    for start in sorted(node_set, key=lambda p: (years.get(p) or 9999, p)):
        if color.get(start):
            continue
        color[start] = 1
        stack = [(start, iter(sorted(succ[start])))]
        while stack:
            u, it = stack[-1]
            advanced = False
            for v in it:
                if color.get(v) == 1:
                    removed.append((u, v))
                elif not color.get(v):
                    color[v] = 1
                    stack.append((v, iter(sorted(succ[v]))))
                    advanced = True
                    break
            if not advanced:
                color[u] = 2
                stack.pop()
    for u, v in removed:
        succ[u].pop(v, None)
        pred[v].pop(u, None)

    indeg = {u: len(pred[u]) for u in node_set}
    queue = [u for u in sorted(node_set) if indeg[u] == 0]
    topo: list[str] = []
    while queue:
        u = queue.pop()
        topo.append(u)
        for v in sorted(succ[u]):
            indeg[v] -= 1
            if indeg[v] == 0:
                queue.append(v)
    if len(topo) != len(node_set) or not any(succ[u] for u in topo):
        return {**out, "status": "no_dag", "cycles_removed": len(removed)}

    spnc: dict[str, float] = {}      # 源点到 u 的路径数（正向传播）
    spnp: dict[str, float] = {}      # u 到汇点的路径数（反向传播）
    gen: dict[str, int] = {}
    for u in topo:
        spnc[u] = 1 if not pred[u] else sum(spnc[p] for p in pred[u])
        gen[u] = 0 if not pred[u] else 1 + max(gen[p] for p in pred[u])
    for u in reversed(topo):
        spnp[u] = 1 if not succ[u] else sum(spnp[v] for v in succ[u])
    tw = {(u, v): spnc[u] * spnp[v] * w for u in succ for v, w in succ[u].items()}

    def weight_of(path: list[str]) -> float:
        return float(sum(tw[e] for e in pairwise(path)))

    def backtrack_from(u: str) -> list[str]:
        chain = [u]
        while u in arg:
            u = arg[u]
            chain.append(u)
        return chain[::-1]

    # 全局主路径：按拓扑序 DP 取最大遍历权重的源→汇路径
    best: dict[str, float] = defaultdict(float)
    arg: dict[str, str] = {}
    for u in topo:
        if pred[u]:
            p = max(pred[u], key=lambda q: (best[q] + tw[(q, u)], q))
            best[u] = best[p] + tw[(p, u)]
            arg[u] = p

    candidates: list[tuple[str, list[str]]] = []
    sinks = sorted((u for u in node_set if not succ[u] and pred[u]), key=lambda u: -best[u])
    for s in sinks:
        candidates.append(("global", backtrack_from(s)))
    # 局部主路径：从 SPNP 最大的源点出发，每步走遍历权重最大的出边
    sources = [u for u in node_set if not pred[u] and succ[u]]
    if sources:
        u = max(sources, key=lambda s: (spnp[s], -len(s), s))
        chain = [u]
        while succ[u]:
            u = max(succ[u], key=lambda v: (tw[(u, v)], v))
            chain.append(u)
        candidates.append(("local", chain))
    # 关键路线：遍历权重 top-k 的边各自向前 / 向后回溯
    for (u, v), _w in sorted(tw.items(), key=lambda kv: (-kv[1], kv[0]))[:KEY_ROUTES]:
        back = [u]
        while pred[back[-1]]:
            back.append(max(pred[back[-1]], key=lambda q: (tw[(q, back[-1])], q)))
        fwd = [v]
        while succ[fwd[-1]]:
            fwd.append(max(succ[fwd[-1]], key=lambda x: (tw[(fwd[-1], x)], x)))
        candidates.append(("key_route", back[::-1] + fwd))      # …→u, u→v, v→…

    paths: list[dict] = []
    path_edges: list[set[tuple[str, str]]] = []
    path_edges_nodes: list[set[str]] = []
    seen: set[tuple[str, ...]] = set()
    for kind, chain in sorted(candidates, key=lambda kc: (-weight_of(kc[1]), -len(kc[1]))):
        key = tuple(chain)
        if key in seen or len(chain) < 2:
            continue
        seen.add(key)
        es = set(pairwise(chain))
        # 与已列主线高度重合（边 Jaccard ≥ 阈值）或几乎不带来新节点的路线不重复列出——
        # 完整分支结构由 network（主线网络）保留
        covered = set().union(*path_edges_nodes) if path_edges_nodes else set()
        if (any(len(es & pe) / len(es | pe) >= PATH_DEDUPE_JACCARD for pe in path_edges)
                or len(set(chain) - covered) < PATH_MIN_NEW_NODES):
            continue
        path_edges.append(es)
        path_edges_nodes.append(set(chain))
        ys = [years.get(p) for p in chain]
        paths.append({"kind": kind, "papers": chain, "hops": len(chain) - 1,
                      "weight": round(weight_of(chain), 3), "years": ys,
                      "labels": [_short(titles.get(p, "") or p[:10]) for p in chain],
                      "pivot": max(chain, key=lambda p: (len(pred[p]), -(years.get(p) or 9999), p)),
                      "root": chain[0], "front": chain[-1],
                      "terms": top_terms((titles.get(p, "") for p in chain),
                                         corpus=titles.values())})
        if len(paths) >= MAX_PATHS:
            break
    wmax = max((p["weight"] for p in paths), default=0.0) or 1.0
    for i, p in enumerate(paths, 1):
        p["id"] = f"P{i}"
        p["weight_norm"] = round(p["weight"] / wmax, 3)
    # 主线网络：全部候选路线的边并集（按权重取前若干条）——分支结构在这里，供画布高亮
    net: set[tuple[str, str]] = set()
    for _kind, chain in sorted(candidates, key=lambda kc: (-weight_of(kc[1]), -len(kc[1])))[:MAX_NETWORK_PATHS]:
        net.update(pairwise(chain))
    network = {"edges": [list(e) for e in sorted(net)],
               "nodes": sorted({x for e in net for x in e})}
    caveat = ""
    if removed:
        caveat = (f"引用数据存在 {len(removed)} 处环路（版本漂移或模糊匹配），"
                  f"已按时间先后剔除后分析")
    return {**out, "cycles_removed": len(removed), "paths": paths, "network": network,
            "generations": {u: gen[u] for u in sorted(node_set)},
            "front": sorted((u for u in node_set if not succ[u]),
                            key=lambda p: (-(years.get(p) or 0), p)),
            "roots": sorted(u for u in node_set if not pred[u]),
            "max_generation": max(gen.values(), default=0), "caveat": caveat}


# ============================================================
# C. 主题爆发检测
# ============================================================
def kleinberg_bursts(counts: dict[int, int], docs: dict[int, int], *,
                     ratio: float = BURST_RATIO, gamma: float = BURST_GAMMA,
                     levels: int = BURST_LEVELS) -> list[dict]:
    """Kleinberg (2002) 突发检测：基线态 + `levels` 个突发态（概率 = 基线 × ratio^k）。

    counts / docs：年份 → 含词文档数 / 当年文档数。状态切换代价 τ = γ·ln N，跨 k 阶记 k·τ；
    Viterbi 求最小代价状态序列。每个突发区间给出：weight（区间内基线态与实际态的代价差，
    扣除进出的切换代价；延续到末年只扣进入）、level（区间内达到的最高阶）、hits / docs。
    返回按时间排列的区间列表，只保留 weight > 0 的。"""
    years = sorted(docs)
    d = [docs[y] for y in years]
    c = [counts.get(y, 0) for y in years]
    N, C = sum(d), sum(c)
    if not N or not C or not years or levels < 1:
        return []
    p0 = C / N
    if p0 >= 0.5:
        return []
    ps = [min(p0 * ratio ** k, 0.999) for k in range(levels + 1)]
    lp = [-math.log(p) for p in ps]
    lq = [-math.log(1 - p) for p in ps]
    # 盈亏平衡点：某年份额超过它，一阶突发态才在该年更便宜——无一年超过则必无突发（预筛）
    theta = (lq[0] - lq[1]) / ((lq[0] - lq[1]) + (lp[1] - lp[0]))
    if not any(ci / di > theta for ci, di in zip(c, d) if di):
        return []
    tau = gamma * math.log(N)
    K = levels
    # cost[t][k]：第 t 年处于状态 k 的负对数似然
    cost = [[ci * lp[k] + (di - ci) * lq[k] for k in range(K + 1)] for ci, di in zip(c, d)]
    V = [[cost[0][k] + tau * k for k in range(K + 1)]]      # 首年即处于突发态也算切换
    B = [[0] * (K + 1)]
    for t in range(1, len(years)):
        prev = V[t - 1]
        row, back = [], []
        for k in range(K + 1):
            j = min(range(K + 1), key=lambda x: (prev[x] + tau * abs(k - x), x))
            row.append(cost[t][k] + prev[j] + tau * abs(k - j))
            back.append(j)
        V.append(row)
        B.append(back)
    s = min(range(K + 1), key=lambda k: (V[-1][k], k))
    states = [0] * len(years)
    for t in range(len(years) - 1, -1, -1):
        states[t] = s
        s = B[t][s]
    out: list[dict] = []
    t = 0
    while t < len(years):
        if states[t] == 0:
            t += 1
            continue
        u = t
        while u + 1 < len(years) and states[u + 1] > 0:
            u += 1
        gain = sum(cost[i][0] - cost[i][states[i]] for i in range(t, u + 1))
        switches = states[t] + (states[u] if u < len(years) - 1 else 0)
        weight = gain - tau * switches
        if weight > 0:
            out.append({"start": years[t], "end": years[u], "weight": round(weight, 2),
                        "level": max(states[t:u + 1]),
                        "hits": sum(c[t:u + 1]), "docs": sum(d[t:u + 1])})
        t = u + 1
    return out


def load_corpus(paper_ids: list[str]) -> dict:
    """爆发检测语料：所选论文的参考文献标题（按归一标题去重）+ 库内论文标题。

    返回 {"docs": [{year, text, cites}], "total_refs", "with_year_refs"}。
    参考文献取 ext_title（S2 / OpenAlex 回填）优先，其次解析出的 title。"""
    import datetime
    max_year = datetime.date.today().year + 1
    ids = [p for p in dict.fromkeys(paper_ids or []) if p]
    docs: dict[str, dict] = {}
    total = with_year = 0

    def put(text: str, year: int, pid: str) -> None:
        key = _KEY_STRIP_RE.sub(" ", text.lower()).strip()
        if not key or not 1900 <= year <= max_year:
            return
        doc = docs.setdefault(key, {"year": year, "text": text, "cites": []})
        if pid not in doc["cites"]:
            doc["cites"].append(pid)

    for i in range(0, len(ids), 400):
        chunk = ids[i:i + 400]
        ph = ",".join("?" * len(chunk))
        rows = db.query(f'SELECT paper_id, title, ext_title, year FROM "references" '
                        f'WHERE paper_id IN ({ph}) ORDER BY paper_id, idx', tuple(chunk))
        total += len(rows)
        for r in rows:
            try:
                y = int(r["year"] or 0)
            except (TypeError, ValueError):
                y = 0
            if not y:
                continue
            with_year += 1
            text = (r["ext_title"] or r["title"] or "").strip()
            if len(text) >= 8:
                put(text, y, r["paper_id"])
    for i in range(0, len(ids), 400):
        chunk = ids[i:i + 400]
        ph = ",".join("?" * len(chunk))
        for p in db.query("SELECT id,title,arxiv_id,created_at,pub_year FROM papers "
                          f"WHERE status='active' AND id IN ({ph})", tuple(chunk)):
            y, _src = common._year_info(dict(p))
            if y and len(p["title"] or "") >= 4:
                put(p["title"], y, p["id"])
    return {"docs": list(docs.values()), "total_refs": total, "with_year_refs": with_year}


def topic_bursts(docs: list[dict], missing_year: float = 0.0) -> dict:
    """docs = [{year, text, cites?}] → 爆发主题列表 + 逐年主题时间线。纯函数。"""
    out = {"status": "ok", "corpus": {"docs": 0, "years": [], "terms": 0}, "items": [],
           "timeline": [], "caveat": ""}
    if not docs:
        return {**out, "status": "no_docs"}
    by_year_all = Counter(d["year"] for d in docs)
    years_all = sorted(by_year_all)
    # 时间轴起点：更早的年份每年只有零星几篇，份额噪声大——从首个「当年 ≥ N 篇」的年份起算
    start = next((y for y in years_all if by_year_all[y] >= BURST_MIN_YEAR_DOCS), years_all[0])
    years = [y for y in years_all if y >= start]
    docs = [d for d in docs if d["year"] >= start]
    d_year = {y: by_year_all[y] for y in years}
    N = len(docs)
    caveats = []
    if start > years_all[0]:
        caveats.append(f"时间轴自 {start} 年起（此前每年文献不足 {BURST_MIN_YEAR_DOCS} 篇）")
    if N < 50:
        caveats.append(f"语料仅 {N} 条有年份文献，爆发检测参考性有限")
    if missing_year > MISSING_YEAR_WARN:
        caveats.append(f"{missing_year:.0%} 的参考文献缺发表年份，未纳入统计")

    uni_df: Counter = Counter()
    bi_df: Counter = Counter()
    docs_terms = []
    for d in docs:
        ts = extract_terms(d["text"])
        docs_terms.append(ts)
        for t in set(ts):
            (bi_df if " " in t else uni_df)[t] += 1
    stop = {t for t, df in uni_df.items() if df / N > MAX_DF_RATIO}
    # unigram：非语料级高频、非领域泛词；bigram：允许含泛词（language model / deep learning），
    # 但两端都是泛词的不算主题，并用相对共现过滤偶然相邻
    cands = {t for t, df in uni_df.items()
             if df >= MIN_TERM_DF and t not in stop and t not in _GENERIC}
    for t, df in bi_df.items():
        a, b = t.split(" ", 1)
        floor = min(uni_df[a], uni_df[b])
        if (df >= MIN_TERM_DF and a not in stop and b not in stop and floor
                and df / floor >= BIGRAM_COOC and not (a in _GENERIC and b in _GENERIC)):
            cands.add(t)
    c_year: dict[str, Counter] = defaultdict(Counter)
    cites: dict[str, dict[int, Counter]] = defaultdict(lambda: defaultdict(Counter))
    for d, ts in zip(docs, docs_terms):
        for t in set(ts):
            if t in cands:
                c_year[t][d["year"]] += 1
                if d.get("cites"):
                    cites[t][d["year"]].update(d["cites"])
    tau = BURST_GAMMA * math.log(N)
    last = years[-1]
    tail_docs = sum(d_year[y] for y in years[-2:])
    items: list[dict] = []
    for t, c in c_year.items():
        total = sum(c.values())
        for iv in kleinberg_bursts(c, d_year):
            # 从时间轴起点就处于突发态 = 语料左截断（看不到它的上升），不算爆发
            if (iv["start"] == years[0] or iv["hits"] < BURST_MIN_HITS
                    or iv["docs"] < BURST_MIN_DOCS
                    or iv["weight"] < BURST_MIN_WEIGHT_TAU * tau):
                continue
            related: Counter = Counter()
            for y in years:
                if iv["start"] <= y <= iv["end"]:
                    related.update(cites[t][y])
            # 「仍在持续」：区间延到末年，且最后两年的份额仍明显高于基线（末尾年份样本少，不能只看区间）
            tail_share = sum(c[y] for y in years[-2:]) / tail_docs if tail_docs else 0.0
            base = total / N
            items.append({**iv, "term": t, "base": round(base, 4),
                          "share": round(iv["hits"] / iv["docs"], 4),
                          "series": [[y, c.get(y, 0)] for y in years],
                          "still_active": bool(iv["end"] == last and tail_share >= 1.5 * base),
                          "related": [p for p, _ in related.most_common(5)]})
    # 按时间排：爆发列表读起来是该领域的一段时间线（bert 2019 → transformer 2020 → diffusion 2021）
    items.sort(key=lambda x: (x["start"], x["end"], -x["weight"], x["term"]))
    kept: list[dict] = []
    for it in items:
        toks = set(it["term"].split())
        clash = -1
        for i, k in enumerate(kept):
            kt = set(k["term"].split())
            # 词面包含、区间重叠且命中数相近（≥0.6）→ 同一批文献的两种说法，留更短的那个
            if ((toks <= kt or kt <= toks)
                    and min(it["end"], k["end"]) - max(it["start"], k["start"]) + 1 > 0
                    and min(it["hits"], k["hits"]) >= 0.6 * max(it["hits"], k["hits"])):
                clash = i
                break
        if clash < 0:
            kept.append(it)
        elif len(toks) < len(kept[clash]["term"].split()):
            kept[clash] = it
        if len(kept) > MAX_BURSTS:
            break
    kept = sorted(kept[:MAX_BURSTS], key=lambda x: (x["start"], -x["weight"]))
    timeline = []
    for y in years:
        # 逐年主题词 = 当年份额高于全期基线的词，按「次数 × ln(提升度)」排——
        # 只按次数排会年年都是 network / neural；短语与组成词去重
        pool = []
        for t, c in c_year.items():
            if c[y] >= 3 and d_year[y]:
                lift = (c[y] / d_year[y]) / (sum(c.values()) / N)
                if lift > 1.2:
                    pool.append((c[y] * math.log(lift), t))
        terms: list[str] = []
        for _s, t in sorted(pool, key=lambda st: (-st[0], st[1])):
            if all(not (set(t.split()) & set(x.split())) for x in terms):
                terms.append(t)
            if len(terms) >= 3:
                break
        timeline.append({"year": y, "docs": d_year[y], "terms": terms})
    return {**out, "corpus": {"docs": N, "years": [years[0], years[-1]], "terms": len(cands)},
            "items": kept, "timeline": timeline, "caveat": "；".join(caveats)}


# ============================================================
# 汇总入口 / 提示词投影
# ============================================================
def _nid(n: dict) -> str | None:
    """节点主键：原始图（_citation_graph 产物）用 id；enrich 产物只有 paper_id——两种都收，
    免得误传 enrich 后的图时节点集为空、演化静默降级成 no_edges。"""
    return n.get("id") or n.get("paper_id")


def compute(graph: dict, years: dict[str, int | None],
            final_communities: dict[str, int] | None = None,
            paper_ids: list[str] | None = None) -> dict:
    """引用图 → {status, evolution, lineage, bursts, caveats}。三个子分析各自降级。"""
    nodes = [pid for pid in (_nid(n) for n in graph.get("nodes", [])) if pid]
    raw = graph.get("edges", []) or []
    titles = {_nid(n): (n.get("title") or "") for n in graph.get("nodes", []) if _nid(n)}
    edges = [(e.get("source"), e.get("target")) for e in raw
             if e.get("source") and e.get("target") and e["source"] != e["target"]]
    flow = [(t, s) for s, t in edges]          # 知识流：被引 → 引用
    weights = {(e.get("target"), e.get("source")): e["weight"] for e in raw if e.get("weight")}
    deg: Counter = Counter(x for e in edges for x in e)
    linked = [n for n in nodes if deg[n]]      # 孤立节点不进谱系（前端本就不渲染）
    out = {"status": "ok", "evolution": None, "lineage": None, "bursts": None, "caveats": []}

    def safe(name: str, fn, *args):
        try:
            return fn(*args)
        except Exception as e:  # noqa: BLE001 —— 子分析失败不拖垮图谱主载荷
            logger.warning(f"图谱动态分析失败（{name}）→ 降级: {type(e).__name__}: {e}",
                           module="insights")
            return {"status": "error", "error": type(e).__name__}

    def bursts() -> dict:
        corpus = load_corpus(paper_ids or graph.get("source_papers") or [])
        missing = 0.0 if not corpus["total_refs"] else (
            1 - corpus["with_year_refs"] / corpus["total_refs"])
        return topic_bursts(corpus["docs"], min(1.0, max(0.0, missing)))

    out["evolution"] = safe("evolution", community_evolution, nodes, edges, years, titles,
                            final_communities)
    out["lineage"] = safe("lineage", research_lineage, linked, flow, years, titles,
                          weights or None)
    out["bursts"] = safe("bursts", bursts)
    sub_status = {k: (out[k].get("status") if isinstance(out[k], dict) else "error")
                  for k in ("evolution", "lineage", "bursts")}
    out["sub_status"] = sub_status
    # error = 全部失败；partial = 有子分析失败或无数据（无年份 / 无语料）；sparse 是正常结论
    if all(v == "error" for v in sub_status.values()):
        out["status"] = "error"
    elif any(v in ("error", "no_edges", "no_years", "no_docs") for v in sub_status.values()):
        out["status"] = "partial"
    out["caveats"] = [c for c in (out[k].get("caveat") for k in sub_status
                                  if isinstance(out[k], dict)) if c]
    return out


def _key_events(events: list[dict], n_major: int = 9, n_join: int = 5) -> list[dict]:
    """提示词用的事件子集：结构性事件（分裂 / 并入 / 解散 / 诞生）取最近的 n_major 条，
    「加入」只取最近 n_join 条，按年份排好——直接截前 N 条会把最近的演变截掉。"""
    major = [e for e in events if e.get("type") != "join"][-n_major:]
    joins = [e for e in events if e.get("type") == "join"][-n_join:]
    return sorted(major + joins, key=lambda e: (e.get("year", 0), e.get("thread", 0)))


def lite(dyn: dict | None) -> dict | None:
    """Agent 侧精简投影：去掉逐年社区映射 / 序列 / 成员清单，只留计数与 Top 列表
    （进 checkpoint 与提示词的体积可控）。"""
    if not isinstance(dyn, dict):
        return None
    evo = dyn.get("evolution") or {}
    lin = dyn.get("lineage") or {}
    bur = dyn.get("bursts") or {}
    trends = evo.get("trends") or {}
    return {
        "status": dyn.get("status"), "caveats": list(dyn.get("caveats") or [])[:4],
        "evolution": {
            "status": evo.get("status"), "years": evo.get("years"),
            "n_insufficient": evo.get("n_insufficient"),
            "threads": [{k: t.get(k) for k in ("id", "first_year", "last_year", "peak", "size",
                                                "color_index", "final_community", "terms")}
                        for t in (evo.get("threads") or [])[:12]],
            "events": _key_events(evo.get("events") or [], 9, 5),
            "trend_counts": dict(Counter(v.get("trend") or "new" for v in trends.values())),
        },
        "lineage": {
            "status": lin.get("status"), "edge_count": lin.get("edge_count"),
            "cycles_removed": lin.get("cycles_removed"),
            "max_generation": lin.get("max_generation"),
            "paths": [{k: p.get(k) for k in ("id", "kind", "hops", "weight", "weight_norm",
                                              "years", "labels", "papers", "pivot", "terms")}
                      for p in (lin.get("paths") or [])[:4]],
            "front": (lin.get("front") or [])[:8],
        },
        "bursts": {
            "status": bur.get("status"), "corpus": bur.get("corpus"),
            "items": [{k: it.get(k) for k in ("term", "start", "end", "weight", "level",
                                               "hits", "still_active")}
                      for it in (bur.get("items") or [])[:8]],
            "timeline": (bur.get("timeline") or [])[-8:],
        },
    }


_EVENT_ZH = {"birth": "诞生", "join": "加入", "split": "分裂出", "merge": "并入", "death": "解散"}
TEXT_MAX_CHARS = 1500     # 提示词数据块预算：只放最能支撑「演进 / 谱系 / 爆发」论断的事实


def _chain_text(path: dict, titles: dict[str, str], max_nodes: int = 7) -> str:
    """路径 →「标题(年份) → …」；超过 max_nodes 个节点时保留头尾、中间省略。"""
    names = path.get("labels") or [_short(titles.get(x, "") or x[:10]) for x in path["papers"]]
    pairs = [f"{n}({y})" if y is not None else str(n) for n, y in zip(names, path.get("years") or [])]
    if len(pairs) > max_nodes:
        pairs = pairs[:max_nodes - 2] + ["…"] + pairs[-2:]
    return " → ".join(pairs)


def _thread_names(evo: dict) -> dict[int, str]:
    """演化线 → 提示词里的称呼：活到最后的是「社区 N」（N = 最终社区号，与画布一致），
    中途解散的叫「分支 N」（N 是演化线 id，避免与最终社区号混淆）。"""
    return {t["id"]: (f"社区 {t['final_community']}" if t.get("final_community") is not None
                      else f"分支 {t['id']}")
            for t in (evo.get("threads") or [])}


def _event_phrase(e: dict, names: dict[int, str]) -> str:
    kind, tid = e["type"], e.get("thread", 0)
    label = names.get(tid, f"社区 {tid}")
    others = "、".join(names.get(c, f"社区 {c}")
                      for c in (e.get("threads") or e.get("children") or []))
    if kind == "split":
        return f"{label} 分裂出{others}"
    if kind == "merge":
        return f"{others} 并入{label}"
    if kind == "death":
        return f"{label} 解散（成员散入{others}）"
    if kind == "join":
        return f"{len(e.get('papers') or [])} 篇论文加入{label}"
    return f"{label} 诞生（{len(e.get('papers') or [])} 篇）"


def _events_line(events: list[dict], names: dict[int, str], n_major: int = 8,
                 n_join: int = 4) -> str:
    """演化事件 → 「【社区演化】2017：…；2019：…」。结构性事件优先，「加入」只留最近的。"""
    ev = [e for e in events if e.get("type") in _EVENT_ZH]
    if not ev:
        return ""
    major = [e for e in ev if e["type"] != "join"][-n_major:]
    joins = [e for e in ev if e["type"] == "join"][-n_join:]
    by_year: dict[int, list[str]] = defaultdict(list)
    for e in sorted(major + joins, key=lambda e: e["year"]):
        by_year[e["year"]].append(_event_phrase(e, names))
    return "【社区演化】" + "；".join(f"{y}：{'，'.join(v)}" for y, v in sorted(by_year.items()))


def _bursts_line(items: list[dict], with_active: bool = True) -> str:
    return "【主题爆发】" + "；".join(
        f"{it['term']} {it['start']}–{it['end']}（{it.get('level', 1)} 级"
        + ("，仍在持续" if with_active and it.get("still_active") else "") + "）"
        for it in items)


def dynamics_text(dyn: dict | None, titles: dict[str, str] | None = None) -> str:
    """动态分析结果 → 提示词里的中文数据块（LLM 据此写演进 / 谱系 / 爆发，不另造事实）。"""
    if not isinstance(dyn, dict) or dyn.get("status") == "error":
        return ""
    titles = titles or {}
    lines: list[str] = []
    lin = dyn.get("lineage") or {}
    paths = [p for p in (lin.get("paths") or []) if (p.get("hops") or 0) >= 2][:2]
    if paths:
        lines.append("【研究谱系】" + "；".join(
            f"{p['id']}：" + _chain_text(p, titles) for p in paths))
    evo = dyn.get("evolution") or {}
    events_line = _events_line(evo.get("events") or [], _thread_names(evo))
    if events_line:
        lines.append(events_line)
    bur = dyn.get("bursts") or {}
    items = (bur.get("items") or [])[:8]
    if items:
        lines.append(_bursts_line(items))
    if dyn.get("caveats"):
        lines.append("【样本说明】" + "；".join(dyn["caveats"]))
    text = "\n".join(lines)
    if len(text) > TEXT_MAX_CHARS and items:    # 超预算时先压缩爆发列表
        lines = [ln for ln in lines if not ln.startswith("【主题爆发】")]
        idx = next((i for i, ln in enumerate(lines) if ln.startswith("【样本说明】")), len(lines))
        lines.insert(idx, _bursts_line(items[:5], with_active=False))
        text = "\n".join(lines)
    return text[:TEXT_MAX_CHARS + 200]


def thread_text(dyn: dict | None, community_id: int,
                titles: dict[str, str] | None = None) -> str:
    """某个最终社区 → 提示词数据块：它的演化线、相关事件、经过它的研究主线、成员影响力趋势。

    community_summary 用它把「奠基期 → 发展期 → 近期」的三阶段叙述落到计算得到的年份上。"""
    if not isinstance(dyn, dict) or dyn.get("status") == "error":
        return ""
    titles = titles or {}
    evo = dyn.get("evolution") or {}
    mine = [t for t in (evo.get("threads") or []) if t.get("final_community") == community_id]
    if not mine:
        return ""
    names = _thread_names(evo)
    mine_ids = {t["id"] for t in mine}
    members = {p for t in mine for p in (t.get("members") or [])}
    lines = [f"社区 {community_id} 的演化线："
             + "；".join(f"{t['first_year']} 年出现，主题词 {'、'.join(t.get('terms') or []) or '—'}，"
                        f"逐年规模 " + "、".join(f"{y} 年 {n} 篇" for y, n in t.get("sizes") or [])
                        for t in mine)]
    related = [e for e in (evo.get("events") or [])
               if e.get("thread") in mine_ids
               or mine_ids & set(e.get("threads") or e.get("children") or [])]
    line = _events_line(related, names)
    if line:
        lines.append(line)
    paths = [p for p in ((dyn.get("lineage") or {}).get("paths") or [])
             if len(members & set(p.get("papers") or [])) >= 2][:2]
    if paths:
        lines.append("【经过本社区的研究主线】" + "；".join(_chain_text(p, titles) for p in paths))
    trends = evo.get("trends") or {}
    rising = [titles.get(p, p)[:16] for p in sorted(members)
              if (trends.get(p) or {}).get("trend") == "rising"]
    declining = [titles.get(p, p)[:16] for p in sorted(members)
                 if (trends.get(p) or {}).get("trend") == "declining"]
    if rising or declining:
        lines.append("【影响力趋势（库内相对名次）】"
                     + (f"上升：{'、'.join(rising)}" if rising else "")
                     + ("；" if rising and declining else "")
                     + (f"下降：{'、'.join(declining)}" if declining else ""))
    if dyn.get("caveats"):
        lines.append("【样本说明】" + "；".join(dyn["caveats"]))
    return "\n".join(lines)[:TEXT_MAX_CHARS]


def match_bursts(texts: list[str], docs: list[dict], missing_year: float = 0.0) -> list[dict | None]:
    """每条文本 → 与之匹配的爆发主题（文本里的术语命中爆发词，取权重最高者；无命中为 None）。

    future_works 用它给「值得做的方向」标注所属主题是否正在升温。"""
    items = topic_bursts(docs, missing_year)["items"]
    keys = ("term", "start", "end", "level", "still_active", "weight")
    out: list[dict | None] = []
    for text in texts:
        terms = set(extract_terms(text or ""))
        hits = [it for it in items if it["term"] in terms]
        best = max(hits, key=lambda it: (it["weight"], it["level"])) if hits else None
        out.append({k: best[k] for k in keys} if best else None)
    return out


if __name__ == "__main__":   # pragma: no cover —— 真实语料探测 / 校准入口
    import json
    import time

    from ..tools import _citation_graph

    t0 = time.perf_counter()
    ids = [r["id"] for r in db.query(
        "SELECT id FROM papers WHERE status='active' ORDER BY created_at")]
    graph = _citation_graph(ids)
    papers = {r["id"]: dict(r) for r in db.query(
        "SELECT id,title,arxiv_id,created_at,pub_year FROM papers WHERE status='active'")}
    years = {pid: common._year_info(p)[0] for pid, p in papers.items()}
    t_graph = time.perf_counter() - t0
    t0 = time.perf_counter()
    dyn = compute(graph, years, None, ids)
    t_dyn = time.perf_counter() - t0
    titles = {p["id"]: p["title"] for p in papers.values()}
    evo, lin, bur = dyn["evolution"], dyn["lineage"], dyn["bursts"]
    print(f"nodes={len(graph['nodes'])} edges={len(graph['edges'])} "
          f"graph={t_graph * 1000:.0f}ms dynamics={t_dyn * 1000:.0f}ms status={dyn['status']}")
    for name, part, keys in (("evolution", evo, ("status", "years", "n_insufficient", "isolated",
                                                 "caveat")),
                             ("lineage", lin, ("status", "edge_count", "cycles_removed",
                                               "max_generation", "caveat")),
                             ("bursts", bur, ("status", "corpus", "caveat"))):
        print(f"--- {name}:", {k: part.get(k) for k in keys})
    for th in (evo.get("threads") or []):
        print(f"  thread {th['id']} {th['first_year']}–{th['last_year']} peak={th['peak']} "
              f"size={th['size']} color={th['color_index']} final={th['final_community']} "
              f"terms={th['terms']} sizes={th['sizes']}")
    for e in (evo.get("events") or []):
        print("  event", e["year"], e["type"],
              {k: v for k, v in e.items() if k not in ("year", "type")})
    for s in (evo.get("snapshots") or []):
        print(f"  snapshot {s['year']} nodes={s['nodes']} edges={s['edges']} "
              f"insufficient={s['insufficient']} Q={s['modularity']} "
              f"sizes={sorted(Counter(s['communities'].values()).values(), reverse=True)}")
    for p in (lin.get("paths") or []):
        print(f"  path {p['id']} [{p['kind']}] hops={p['hops']} w={p['weight']} "
              f"norm={p['weight_norm']} terms={p['terms']}")
        print("     ", " → ".join(f"{l}({y})" for l, y in zip(p["labels"], p["years"])))
    print("  front:", [(titles.get(p, p)[:18], years.get(p)) for p in (lin.get("front") or [])])
    for it in (bur.get("items") or []):
        print(f"  burst {it['term']!r} {it['start']}–{it['end']} w={it['weight']} "
              f"level={it['level']} hits={it['hits']}/{it['docs']} share={it['share']} "
              f"base={it['base']} active={it['still_active']}")
        print("      series", [n for _, n in it["series"]])
    print("  timeline:", [(t["year"], t["docs"], t["terms"]) for t in (bur.get("timeline") or [])])
    print(dynamics_text(lite(dyn)))
    print("lite bytes:", len(json.dumps(lite(dyn), ensure_ascii=False)),
          "full bytes:", len(json.dumps(dyn, ensure_ascii=False, default=str)))
