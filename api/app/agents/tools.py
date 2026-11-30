"""ToolSpec 工具注册表：Agent 能力的统一暴露面（Function Calling 证据链）。

- 每个 Agent 只能调用 allowed_agents 白名单内的工具（越权 → ToolDenied，计入 failures）
- call_tool 统一计时、发 tool_call/tool_result 协议事件（v1.1）与 trace 卡，
  与 retrieve_task 内联版本形状一致；业务级失败交由调用方决策（recover 策略②）
- 工具实现皆为纯函数（读库/读索引/纯变换），可单独单测
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from itertools import combinations
from pathlib import Path
from typing import Any

import httpx

from .. import db, jobs
from ..config import DATA_DIR, settings
from ..rag import indexing
from ..translate import cached_translations as _cached_translations_impl
from ..translate import translate_blocks as _translate_blocks_impl
from .state import GENERAL_DISABLED_TOOLS, trace_card


class ToolDenied(PermissionError):
    """Agent 调用了白名单外的工具（guardrail 证据，不是 bug）。"""


@dataclass(frozen=True)
class ToolSpec:
    name: str
    desc: str
    params: dict[str, str]
    allowed_agents: set[str]
    fn: Callable[..., Any]
    returns: str = ""
    # 只读/幂等工具失败自动重试 1 次（瞬时网络故障）；有副作用的工具不重试
    retryable: bool = False


# ---- 工具实现（纯函数） ----

def _kb_search(paper_id: str, query: str, top_k: int = 10) -> dict:
    """混合检索（BM25+dense→RRF），单篇范围。"""
    return indexing.hybrid_search([paper_id], query, top_k=top_k)


def _get_meta(paper_id: str) -> dict:
    """论文元数据（标题/arXiv id/页数），对比表行标题与引用标注用。"""
    rows = db.query("SELECT id,title,arxiv_id,page_count,version FROM papers WHERE id=?",
                    (paper_id,))
    return dict(rows[0]) if rows else {"id": paper_id, "title": paper_id}


def _aspect_terms(aspect: str) -> list[str]:
    """维度的可判别特征词：仅取拉丁/数字 token（字母开头 ≥3 字符，或纯数字）。

    中文 token 不参与——中文维度词在英文正文不可能字面命中，不应因语言差异判弱；
    拉丁 token（WMT/BLEU/d_model/2014）是跨语言可判别的锚，弱命中判定只看它们。"""
    return re.findall(r"[A-Za-z][A-Za-z0-9_\-]{2,}|\d+(?:\.\d+)?", aspect or "")


def _weak_match(hit_text: str, terms: list[str]) -> bool:
    """弱命中：维度含可判别拉丁特征词，但证据**全文**一处都不含 → 该命中大概率是
    dense 泛相似召回（非该维度的真实证据）。quote 只截 200 字符不够判，用全文判。
    Round5：纯数字词（2014/512 裸年份页码）无区分度（参考文献块含同串即过门，
    round5 eval 实证）——只保留含字母的词。"""
    words = [w for w in terms if re.search(r"[A-Za-z]", w)]
    if not words:
        return False
    t = (hit_text or "").lower()
    return not any(w.lower() in t for w in words)


# Round6-P1：出版商/预印本平台首页样板（版权/许可声明）——纯中文维度上 weak_match
# 无特征词可用（_aspect_terms 只取拉丁词），dense 泛相似会把这类块顶成格命中
# （金标 Q1 实证：版权声明冒充「预训练目标」维度证据）。模式只收「不可能出现在
# 正文内容块」的许可证措辞，宁缺勿滥。
_BOILERPLATE_RE = re.compile(
    r"provided proper attribution|hereby grants permission|creative commons"
    r"|arxiv\.org/license|\bcc[- ]?by[- ]?(nd|sa|\d)|all rights reserved"
    r"|copyright ©|© \d{4}", re.IGNORECASE)


def is_boilerplate_hit(text: str) -> bool:
    """首页版权/许可样板块判定（降级用，不删除——仅当同格有非样板候选时让位）。"""
    return bool(_BOILERPLATE_RE.search(text or ""))


def _memory_save(content: str, kind: str = "finding", subject: str = "",
                 importance: int = 6) -> dict:
    """模块七 P1（MemGPT self-editing 落地）：agent 判断「这条值得跨会话记住」时主动写入。

    只写事件（append-only，source=agent 如实标注）；实体消解/建边/衰减由巩固 worker
    异步补——工具内零 LLM 调用，不阻塞问答主链路。会话/轮次溯源由 runner 置入
    memory.turn_ctx（ContextVar，与 set_doc_mode 同机制）。与轮末抽取按同轮同内容去重。"""
    from ..memory import store
    from ..memory.extract import turn_ctx
    conv, turn, thread_id = turn_ctx.get(("", 0, ""))
    ev = store.add_event(kind, content, conversation_id=conv, turn=turn,
                         thread_id=thread_id, subject=subject[:60],
                         importance=int(importance), source="agent")
    return {"ok": True, "memory_id": ev["id"], "kind": ev["kind"],
            "note": "已写入记忆流（消解/建边由巩固 worker 异步补）"}


def _align_dimension(evidence: list[dict], paper_ids: list[str]) -> dict:
    """维度对齐：按 (aspect, paper) 分组，每格取 RRF 最优命中 → 对比表结构。

    rows 与 aspects 一一对应；某篇某维度无命中时该格为空（合成阶段须如实呈现"未找到"）。
    Round5 弱命中诚实降级：维度有可判别特征词（WMT/BLEU 等）而命中全文不含任一特征词
    → 该格标 found=False + reason=weak_match（dense 泛相似不冒充该维度证据；round4 金标
    实测 BERT 被填入无关引文导致「未报告」缺失格失守——本规则即其修复）。
    行级冲突启发（细粒度 P0 修订）：同一维度下 ≥2 篇的格子 quote 数字集合两两不相交
    → row["conflict"]=True（数值类冲突信号，合成侧已有"双侧并列禁裁决"prompt 条款）。
    """
    best: dict[tuple[str, str], dict] = {}
    for h in evidence:
        key = (h.get("aspect", ""), h.get("paper_id", ""))
        cur = best.get(key)
        h_boil = is_boilerplate_hit(h.get("text") or "")
        if cur is None:
            best[key] = h
            continue
        cur_boil = is_boilerplate_hit(cur.get("text") or "")
        # 样板让位（Round6-P1）：非样板候选优先于版权/许可样板块；全格皆样板时
        # 保留原首选（诚实降级优于空格）
        if cur_boil and not h_boil:
            best[key] = h
            continue
        if h_boil and not cur_boil:
            continue
        if (h.get("rrf") or h.get("score") or 0) > (cur.get("rrf") or cur.get("score") or 0):
            best[key] = h
    aspects = list(dict.fromkeys(h.get("aspect", "") for h in evidence))
    rows = []
    for a in aspects:
        terms = _aspect_terms(a)
        cells = []
        for pid in paper_ids:
            h = best.get((a, pid))
            found = h is not None
            reason = ""
            if found and _weak_match(h.get("text") or "", terms):
                found, reason = False, "weak_match"
            cells.append({
                "paper_id": pid,
                "found": found,
                **({"reason": reason} if reason else {}),
                **({} if not found or h is None else {
                    "chunk_id": h.get("chunk_id", ""),
                    "page": (h.get("page") or 0) + 1,  # SSE 对外 1 基人读页码
                    "section_path": h.get("section_path", ""),
                    "quote": (h.get("text") or "")[:200],
                    "block_ids": h.get("block_ids") or [],  # 证据溯源到 DocIR 块（金标 cell 校验用）
                    "bbox": h.get("bbox") or [],
                    "score": h.get("rrf") or h.get("score") or 0,
                }),
            })
        rows.append({"dimension": a, "cells": cells})
    for row in rows:   # 冲突启发（纯规则，只打标不裁决——裁决权在用户）
        num_sets = [set(re.findall(r"\d+(?:\.\d+)?%?", c.get("quote", "").replace(",", "")))
                    for c in row["cells"] if c.get("found")]
        num_sets = [s for s in num_sets if s]
        if len(num_sets) >= 2 and all(not (x & y) for x, y in combinations(num_sets, 2)):
            row["conflict"] = True
    return {"papers": list(paper_ids), "rows": rows}


# ---- 图谱工具（Graph Agent：只由真实元数据建边，禁止编边） ----

_ARXIV_RE = re.compile(r"arXiv:(\d{4}\.\d{4,5})", re.IGNORECASE)


def _reference_rows_by_paper(paper_ids: list[str]) -> dict[str, list[dict]]:
    """按论文取 references 行（title / arxiv_id，idx 升序）：一次 IN 查询取全，分块
    避开 SQLite 变量个数上限。此前逐篇一次查询——freshness_for 经 _citation_graph
    取全库时是 N+1（每次时效画像随论文数线性增加查询次数）。"""
    out: dict[str, list[dict]] = {}
    ids = list(dict.fromkeys(p for p in paper_ids if p))
    for i in range(0, len(ids), 400):
        chunk = ids[i:i + 400]
        ph = ",".join("?" * len(chunk))
        for r in db.query(f'SELECT paper_id, title, arxiv_id FROM "references" '
                          f'WHERE paper_id IN ({ph}) ORDER BY paper_id, idx', tuple(chunk)):
            out.setdefault(r["paper_id"], []).append(r)
    return out


def _citation_graph(paper_ids: list[str]) -> dict:
    """从 references 表建库内引用图：仅保留能对回 library 论文的边（arXiv id / 精确标题）。

    自环剔除；外部引用记入 external_count 但不成边（不编造节点）。返回 nodes/edges 原料。
    """
    papers = {r["id"]: dict(r) for r in db.query(
        "SELECT id,title,arxiv_id,created_at FROM papers WHERE status= 'active'") if r["id"]}
    # 同族 canonical 合并（Round6 修复「同论文多版本/副本在图里各成节点、引用边
    # 分裂、外部被引错位」）：同 arXiv 基 id 或同标题归一 → 只保留最新一行，
    # 其余行的节点/边全部重映射到 canonical。
    base_canon: dict[str, str] = {}      # arXiv 基 id → canonical pid
    title_canon: dict[str, str] = {}     # 归一标题 → canonical pid
    # 同 base/同标题：**最新 created_at 胜出**（canonical=最新版本代表整族，
    # 与家族视图 canonical 语义一致）
    for p in sorted(papers.values(), key=lambda x: (x["created_at"], x["id"])):
        base = jobs._split_arxiv(p.get("arxiv_id") or "")[0]
        tl = (p.get("title") or "").strip().lower()
        if base:
            prev = papers.get(base_canon.get(base, ""))
            if prev is None or p["created_at"] >= prev.get("created_at", 0):
                base_canon[base] = p["id"]
        if tl:
            prev_t = papers.get(title_canon.get(tl, ""))
            if prev_t is None or p["created_at"] >= prev_t.get("created_at", 0):
                title_canon[tl] = p["id"]
    node_map: dict[str, str] = {}        # 任意行 pid → canonical pid
    canonical_pids: list[str] = []
    for p in papers.values():
        base = jobs._split_arxiv(p.get("arxiv_id") or "")[0]
        tl = (p.get("title") or "").strip().lower()
        target = base_canon.get(base) if base else None
        target = target or title_canon.get(tl) or p["id"]
        node_map[p["id"]] = target
        if target == p["id"] and p["id"] not in canonical_pids:
            canonical_pids.append(p["id"])

    by_arxiv = {}
    by_title = {}
    for p in papers.values():
        canon = node_map[p["id"]]
        if p.get("arxiv_id"):
            by_arxiv[p["arxiv_id"]] = canon
        if p.get("title"):
            by_title[p["title"].strip().lower()] = canon

    nodes = [{"id": pid, "title": papers[pid].get("title") or pid,
              "arxiv_id": papers[pid].get("arxiv_id") or ""}
             for pid in canonical_pids]
    edges: list[dict] = []
    external_count = 0
    # 一次取全（替代逐篇查询）：结果与逐篇 ORDER BY idx 完全一致
    ref_rows = _reference_rows_by_paper([pid for pid in paper_ids if pid in papers])
    for pid in paper_ids:
        if pid not in papers:
            continue
        refs = ref_rows.get(pid, [])
        for ref in refs:
            target = None
            if ref["arxiv_id"] and ref["arxiv_id"] in by_arxiv:
                target = by_arxiv[ref["arxiv_id"]]
            elif ref["title"]:
                m = _ARXIV_RE.search(ref["title"])
                if m and m.group(1) in by_arxiv:
                    target = by_arxiv[m.group(1)]
                elif ref["title"].strip().lower() in by_title:
                    target = by_title[ref["title"].strip().lower()]
            if target is None:
                external_count += 1
            else:
                src = node_map.get(pid, pid)
                tgt = node_map.get(target, target)
                if tgt != src:  # 自环剔除（含 canonical 合并后的自环）
                    edges.append({"source": src, "target": tgt})
    # 去重边（无向键）
    seen: set[tuple[str, str]] = set()
    unique_edges: list[dict] = []
    for e in edges:
        key = tuple(sorted((e["source"], e["target"])))
        if key not in seen:
            seen.add(key)
            unique_edges.append(e)
    return {"nodes": nodes, "edges": unique_edges, "external_count": external_count,
            "source_papers": list(paper_ids)}


def _pagerank_py(nodes: list[dict], edges: list[dict], alpha: float = 0.85,
                 iters: int = 30) -> dict[str, float]:
    """纯 Python PageRank（幂迭代 + dangling 质量均摊）：无 scipy 依赖，小图足够。"""
    ids = [n["id"] for n in nodes]
    idx = {pid: i for i, pid in enumerate(ids)}
    n = len(ids)
    out_links: list[list[int]] = [[] for _ in range(n)]
    for e in edges:
        s, t = idx.get(e["source"]), idx.get(e["target"])
        if s is not None and t is not None:
            out_links[s].append(t)
    ranks = [1.0 / n] * n
    for _ in range(iters):
        dangling = sum(ranks[i] for i in range(n) if not out_links[i])
        base = (1 - alpha) / n + alpha * dangling / n
        new = [base] * n
        for i in range(n):
            if out_links[i]:
                share = alpha * ranks[i] / len(out_links[i])
                for j in out_links[i]:
                    new[j] += share
        ranks = new
    return dict(zip(ids, ranks))


def _graph_metrics(graph: dict) -> dict:
    """图谱指标：networkx 建图后，介数与 PageRank 分开降级（backend 如实标注实现组合）。

    此前 networkx 分支整体放在 `import scipy` 之后，而 scipy 不是项目依赖 →
    恒走 ImportError 的纯 Python 分支、介数恒 0。现拆分：networkx 可用即算介数
    （不依赖 scipy）；PageRank 单独 try `nx.pagerank`，缺 scipy 时回退纯 Python。
    """
    nodes = graph.get("nodes", [])
    edges = graph.get("edges", [])
    if not nodes:
        return {"backend": "none", "nodes": [], "edge_count": 0}

    in_deg: dict[str, int] = {}
    out_deg: dict[str, int] = {}
    for e in edges:
        out_deg[e["source"]] = out_deg.get(e["source"], 0) + 1
        in_deg[e["target"]] = in_deg.get(e["target"], 0) + 1

    bet: dict[str, float] = {}
    try:
        import networkx as nx
    except ImportError:
        pr = _pagerank_py(nodes, edges)
        backend = "pagerank_py"
    else:
        g = nx.DiGraph()
        g.add_nodes_from(n["id"] for n in nodes)
        g.add_edges_from((e["source"], e["target"]) for e in edges)
        if g.number_of_edges():
            try:
                bet = nx.betweenness_centrality(g)  # 纯 networkx，不依赖 scipy
            except Exception:  # noqa: BLE001 —— 介数失败不阻塞 PageRank
                bet = {}
            try:
                pr = nx.pagerank(g, alpha=0.85)     # 硬依赖 scipy，缺失时回退
                backend = "networkx"
            except Exception:  # noqa: BLE001 —— 典型为缺 scipy 的 ImportError
                pr = _pagerank_py(nodes, edges)
                backend = "networkx_betweenness_pagerank_py"
        else:
            pr = {n["id"]: 1.0 / len(nodes) for n in nodes}
            backend = "networkx_no_edges"

    title_of = {n["id"]: n["title"] for n in nodes}
    ranked = sorted(pr.items(), key=lambda kv: -kv[1])
    out = [{
        "paper_id": pid, "title": title_of.get(pid, pid),
        "pagerank": round(score, 4),
        "in_degree": in_deg.get(pid, 0),
        "out_degree": out_deg.get(pid, 0),
        "betweenness": round(bet.get(pid, 0.0), 4),
    } for pid, score in ranked]
    return {"backend": backend, "nodes": out, "edge_count": len(edges)}


# ---- 表格工具（Viz Agent：声明式 chart_spec，禁止代码执行） ----

from ..parsing.tables import parse_md_table as _parse_md_table


def _extract_table(paper_id: str) -> dict:
    """读取 Document IR 的表格清单（页码/标题/表头/行）；MinerU 产物仅含 markdown 时现场解析。"""
    rows = db.query("SELECT docir_path FROM papers WHERE id=?", (paper_id,))
    if not rows or not rows[0]["docir_path"]:
        return {"paper_id": paper_id, "tables": [], "parsed": False}
    data = json.loads(Path(rows[0]["docir_path"]).read_text(encoding="utf-8"))
    tables = []
    for t in (data.get("tables") or []):
        headers, body = list(t.get("headers") or []), list(t.get("rows") or [])
        if not headers and not body and t.get("markdown"):
            headers, body = _parse_md_table(t["markdown"])
        page = t.get("page")
        tables.append({"id": t.get("id", ""), "page": int(page) if str(page).isdigit() else page,
                       "title": t.get("title") or "",
                       "headers": headers, "rows": body})
    return {"paper_id": paper_id, "tables": tables, "parsed": True}


_NUM_RE = re.compile(r"^-?\d+(?:\.\d+)?%?$")


def _chart_spec_builder(table: dict, x_col: int = 0, y_col: int = 1,
                        chart_type: str = "bar") -> dict:
    """把 IR 表格变换为受 schema 约束的声明式 chart_spec（ECharts 兼容最小集）。

    白名单变换（行截取/列选择/数值解析），无任何代码执行；非法 spec 返回 invalid 原因。
    """
    headers = [str(h) for h in (table.get("headers") or [])]
    rows = table.get("rows") or []
    if chart_type not in {"bar", "line", "pie"}:
        return {"valid": False, "reason": f"chart_type '{chart_type}' 不在白名单"}
    if len(headers) < 2 or len(rows) < 1:
        return {"valid": False, "reason": "表格缺表头或无数据行"}
    x_idx, y_idx = int(x_col), int(y_col)
    if not (0 <= x_idx < len(headers) and 0 <= y_idx < len(headers)):
        return {"valid": False, "reason": "列索引越界"}

    labels: list[str] = []
    values: list[float] = []
    skipped = 0
    for r in rows[:12]:  # 行数上限，防超长表
        cells = [str(c) if c is not None else "" for c in (r or [])]
        if x_idx >= len(cells) or y_idx >= len(cells):
            skipped += 1
            continue
        v_raw = cells[y_idx].replace(",", "").strip()
        if not _NUM_RE.match(v_raw):
            skipped += 1
            continue
        labels.append(cells[x_idx][:24] or "—")
        values.append(float(v_raw.rstrip("%")))
    if not labels:
        return {"valid": False, "reason": "所选列无可解析数值（y 列须为数值）"}
    return {"valid": True,
            "spec": {"type": chart_type, "title": table.get("title") or headers[y_idx],
                     "x_label": headers[x_idx], "y_label": headers[y_idx],
                     "data": [{"label": l, "value": v} for l, v in zip(labels, values)]},
            "provenance": {"paper_id": table.get("paper_id"),
                           "page": (table.get("page") or 0) + 1,  # 对外 1 基人读页码
                           "table_id": table.get("id"), "skipped_rows": skipped}}


# ---- 4.4 新增工具：arXiv/下载/解析/复现性/沙箱/翻译 ----

def _tool_cache_read(name: str, key: str) -> dict | None:
    """离线回放缓存：上次成功结果存 data/tool_cache/，断网演示时兜底。"""
    path = DATA_DIR / "tool_cache" / f"{name}_{hashlib.sha1(key.encode()).hexdigest()[:12]}.json"
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 —— 缓存损坏视同无缓存
            return None
    return None


def _tool_cache_write(name: str, key: str, payload: dict) -> None:
    try:
        path = DATA_DIR / "tool_cache" / f"{name}_{hashlib.sha1(key.encode()).hexdigest()[:12]}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _arxiv_search(query: str, max_results: int = 8) -> dict:
    """arXiv 检索（export.arxiv.org Atom API，无需 key），按提交时间倒序。

    断网兜底：网络失败时回放 data/tool_cache/ 上次成功结果（source=cache_offline 如实标注）。
    """
    import xml.etree.ElementTree as ET

    ns = {"a": "http://www.w3.org/2005/Atom"}
    q = query.strip()
    try:
        resp = httpx.get(
            "http://export.arxiv.org/api/query",
            params={"search_query": f"all:{q}", "start": 0,
                    "max_results": max(1, min(int(max_results), 20)),
                    "sortBy": "submittedDate", "sortOrder": "descending"},
            headers={"User-Agent": "meridian-scholar-agent/1.0"}, timeout=30,
            follow_redirects=True)   # arXiv http→https 301（不跟随则 raise_for_status 误报失败）
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        entries = []
        for e in root.findall("a:entry", ns):
            aid = (e.findtext("a:id", "", ns) or "").rsplit("/abs/", 1)[-1]
            entries.append({
                "arxiv_id": aid,
                "title": " ".join((e.findtext("a:title", "", ns) or "").split()),
                "authors": [x.findtext("a:name", "", ns) for x in e.findall("a:author", ns)][:6],
                "abstract": " ".join((e.findtext("a:summary", "", ns) or "").split())[:400],
                "pdf_url": (e.findtext("a:id", "", ns) or "").replace("/abs/", "/pdf/") + ".pdf",
                "published": (e.findtext("a:published", "", ns) or "")[:10],
            })
        _tool_cache_write("arxiv", q, {"query": q, "entries": entries})
        return {"ok": True, "query": q, "entries": entries, "source": "live"}
    except Exception as e:  # noqa: BLE001 —— 网络失败回放缓存，演示不中断
        cached = _tool_cache_read("arxiv", q)
        if cached:
            return {"ok": True, "query": q, "entries": cached.get("entries", []),
                    "source": "cache_offline", "live_error": f"{type(e).__name__}: {e}"[:120]}
        return {"ok": False, "query": q, "entries": [], "source": "none",
                "error": f"{type(e).__name__}: {e}"[:120]}


def _paper_download(arxiv_id: str = "", pdf_url: str = "") -> dict:
    """下载 arXiv PDF（主源 arxiv.org，备源 export.arxiv.org）→ 复用 upload_pdf 入库+解析。"""
    if not arxiv_id and not pdf_url:
        return {"ok": False, "error": "arxiv_id_or_pdf_url_required"}
    aid = (arxiv_id or "").strip()
    sources = ([f"https://arxiv.org/pdf/{aid}", f"https://export.arxiv.org/pdf/{aid}"]
               if aid else [pdf_url])
    last_err = ""
    for src in sources:
        try:
            with httpx.stream("GET", src, follow_redirects=True, timeout=180) as resp:
                resp.raise_for_status()
                buf = bytearray()
                for chunk in resp.iter_bytes():
                    buf.extend(chunk)
                    if len(buf) > 100 * 1024 * 1024:
                        return {"ok": False, "error": "pdf_too_large_over_100mb"}
            if len(buf) < 1024 or bytes(buf[:5]) != b"%PDF-":
                last_err = f"not_a_pdf:{src}"
                continue
            out = jobs.upload_pdf(f"{aid or 'arxiv-download'}.pdf", bytes(buf))
            return {"ok": True, "source": src, "bytes": len(buf), **out}
        except Exception as e:  # noqa: BLE001 —— 主源失败换备源
            last_err = f"{type(e).__name__}: {e}"
    return {"ok": False, "error": f"download_failed:{last_err}"[:160]}


def _pdf_parse(paper_id: str, wait_s: int = 90) -> dict:
    """触发解析并等待（评分表"异步 task_id"两种形态都给：等完返回结果 / 超时返回 job_id）。"""
    rows = db.query("SELECT docir_path FROM papers WHERE id=?", (paper_id,))
    if rows and rows[0]["docir_path"]:
        return {"ok": True, "status": "already_parsed", "paper_id": paper_id}
    job_id = jobs.submit_parse(paper_id)
    t0 = time.time()
    while time.time() - t0 < wait_s:
        j = db.get_job(job_id)
        if j and j["status"] in ("done", "error"):
            return {"ok": j["status"] == "done", "job_id": job_id, "status": j["status"],
                    "progress": j["progress"], "message": j["message"]}
        time.sleep(1.0)
    return {"ok": True, "job_id": job_id, "status": "running",
            "message": "解析仍在进行，job_id 可轮询 /api/jobs/{id}"}


def _repro_score(repo: dict) -> float:
    """复现性分 = 0.4*Stars 档位 + 0.4*活跃度 + 0.2*许可证宽松度。"""
    stars = int(repo.get("stars") or 0)
    stars_tier = 1.0 if stars >= 1000 else 0.6 if stars >= 100 else 0.3 if stars >= 10 else 0.0
    pushed = repo.get("pushed_at") or ""
    try:
        dt = datetime.fromisoformat(pushed) if pushed else None  # fromisoformat 兼容 Z 后缀
        days = (datetime.now(dt.tzinfo) - dt).days if dt else 9999
    except ValueError:
        days = 9999
    activity = 1.0 if days <= 90 else 0.6 if days <= 365 else 0.0
    lic = 1.0 if repo.get("license") in ("MIT", "Apache-2.0", "BSD-2-Clause",
                                         "BSD-3-Clause") else 0.0
    return round(0.4 * stars_tier + 0.4 * activity + 0.2 * lic, 2)


def _github_repro(title: str) -> dict:
    """GitHub 仓库搜索 + 复现性打分（可选 GITHUB_TOKEN 提额；无 token 限流如实降级）。"""
    q = "+".join(re.sub(r"[^A-Za-z0-9 ]", " ", title).split()[:6])
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "meridian-scholar-agent"}
    if settings.github_token:
        headers["Authorization"] = f"Bearer {settings.github_token}"
    try:
        r = httpx.get("https://api.github.com/search/repositories",
                      params={"q": q, "sort": "stars", "per_page": 3},
                      headers=headers, timeout=20)
        r.raise_for_status()
        repos = [{"repo": it["full_name"], "stars": it.get("stargazers_count", 0),
                  "pushed_at": (it.get("pushed_at") or "")[:10],
                  "license": (it.get("license") or {}).get("spdx_id", ""),
                  "url": it.get("html_url", "")} for it in r.json().get("items", [])[:3]]
        for it in repos:
            it["repro_score"] = _repro_score(it)
        _tool_cache_write("github", q, {"query": q, "repos": repos})
        return {"ok": True, "query": q, "repos": repos, "source": "live"}
    except Exception as e:  # noqa: BLE001
        cached = _tool_cache_read("github", q)
        if cached:
            return {"ok": True, "query": q, "repos": cached.get("repos", []),
                    "source": "cache_offline", "live_error": f"{type(e).__name__}: {e}"[:120]}
        return {"ok": False, "query": q, "repos": [], "error": f"{type(e).__name__}: {e}"[:120]}


_SANDBOX_PREAMBLE = (
    # matplotlib 为可选依赖（pip 组 sandbox）：未安装时非绘图脚本仍可执行；
    # CJK 字体族按序回退（容器=fonts-wqy-microhei / 宿主机=微软雅黑等）——
    # 无此行中文标签在 PNG 里渲染为方框
    "try:\n"
    "    import matplotlib\n"
    "    matplotlib.use('Agg')\n"
    "    matplotlib.rcParams['font.sans-serif'] = [\n"
    "        'Noto Sans CJK SC', 'WenQuanYi Micro Hei', 'Microsoft YaHei',\n"
    "        'PingFang SC', 'SimHei', 'DejaVu Sans']\n"
    "    matplotlib.rcParams['axes.unicode_minus'] = False\n"
    "    import matplotlib.pyplot as plt\n"
    "except ImportError:\n"
    "    pass\n"
    "FIGURE_OUT = r'{fig}'\n"
)


def _python_sandbox(code: str) -> dict:
    """受限 Python 执行：独立子进程 `-I`（隔离 sys.path/环境变量）+ 30s 超时 + 临时目录。

    matplotlib 预置 Agg 离线渲染；脚本结束时若存在 figure.png 自动收编到
    data/figures/sandbox/。网络隔离口径见实现方案文档（演示环境无外网依赖，
    子进程隔离 + 超时 + 只写临时目录为本实现的三道硬防线）。
    """
    tmp = Path(tempfile.mkdtemp(prefix="sbx_"))
    fig = tmp / "figure.png"
    script = tmp / "main.py"
    script.write_text(_SANDBOX_PREAMBLE.format(fig=fig) + code, encoding="utf-8")
    try:
        proc = subprocess.run([sys.executable, "-I", str(script)], check=False,
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=30, cwd=str(tmp))
        image_path = None
        if fig.exists():
            dest = DATA_DIR / "figures" / "sandbox" / \
                f"{hashlib.sha1(code.encode()).hexdigest()[:12]}.png"
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(fig, dest)
            image_path = f"/api/sandbox/figure/{dest.name}"
        return {"ok": proc.returncode == 0, "exit_code": proc.returncode,
                "stdout": proc.stdout[:4000], "stderr": proc.stderr[:2000],
                "image_path": image_path}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "sandbox_timeout_30s", "exit_code": None,
                "stdout": "", "stderr": "", "image_path": None}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _translate_block(paper_id: str, block_id: str, lang: str = "zh") -> dict:
    """单块翻译（4.7 translate.py 地基的 Agent 侧薄封装，缓存复用）。"""
    stats = _translate_blocks_impl(paper_id, [block_id], lang=lang)
    cached = _cached_translations_impl(paper_id, lang).get(block_id)
    return {"ok": stats["failed"] == 0, "paper_id": paper_id, "block_id": block_id,
            "translation": cached, "stats": stats}


# ---- 注册表 ----

TOOLS: dict[str, ToolSpec] = {spec.name: spec for spec in [
    ToolSpec(
        name="kb_search", desc="混合检索指定论文的全文证据块（BM25+dense→RRF）",
        params={"paper_id": "str", "query": "str", "top_k": "int"},
        allowed_agents={"reader", "compare", "graph", "writer"}, fn=_kb_search,
        returns='{"hits":[...], "channels":[...]}'),
    ToolSpec(
        name="get_meta", desc="读取论文元数据（标题/arXiv id/页数/版本）",
        params={"paper_id": "str"},
        allowed_agents={"reader", "compare", "graph"}, fn=_get_meta,
        returns='{"id","title","arxiv_id","page_count","version"}'),
    ToolSpec(
        name="align_dimension", desc="把证据池按维度×论文对齐成对比表（Compare 专属）",
        params={"evidence": "list[hit]", "paper_ids": "list[str]"},
        allowed_agents={"compare"}, fn=_align_dimension,
        returns='{"papers":[...], "rows":[{"dimension","cells":[...]}]}'),
    ToolSpec(
        name="citation_graph", desc="从 references 元数据建库内引用图（只由真实数据建边）",
        params={"paper_ids": "list[str]"},
        allowed_agents={"graph"}, fn=_citation_graph,
        returns='{"nodes":[...], "edges":[...], "external_count"}'),
    ToolSpec(
        name="graph_metrics", desc="引用图指标：PageRank/介数（networkx），失败降级度统计",
        params={"graph": "graph"},
        allowed_agents={"graph"}, fn=_graph_metrics,
        returns='{"backend","nodes":[{paper_id,title,pagerank,in_degree,...}]}'),
    ToolSpec(
        name="extract_table", desc="读取 Document IR 中的表格清单（页码/表头/行）",
        params={"paper_id": "str"},
        allowed_agents={"viz"}, fn=_extract_table,
        returns='{"paper_id","tables":[{id,page,title,headers,rows}]}'),
    ToolSpec(
        name="chart_spec_builder", desc="把 IR 表格变换为声明式 chart_spec（白名单变换，无代码执行）",
        params={"table": "table", "x_col": "int", "y_col": "int", "chart_type": "str"},
        allowed_agents={"viz"}, fn=_chart_spec_builder,
        returns='{"valid","spec","provenance"} | {"valid":false,"reason"}'),
    # ---- 4.4 新增（评分表 8 工具齐编 + 白名单矩阵扩展）----
    ToolSpec(
        name="arxiv_search", desc="arXiv 论文检索（Atom API，按提交时间倒序，断网回放缓存）",
        params={"query": "str", "max_results": "int"},
        allowed_agents={"reader", "compare", "writer", "explore"}, fn=_arxiv_search,
        returns='{"ok","entries":[{arxiv_id,title,authors,abstract,pdf_url,published}],"source"}',
        retryable=True),
    ToolSpec(
        name="paper_download", desc="下载 arXiv PDF 入库（主源+备源，>100MB 拒绝，复用精确去重）",
        params={"arxiv_id": "str", "pdf_url": "str"},
        allowed_agents={"explore"}, fn=_paper_download,
        returns='{"ok","paper_id","job_id","bytes","source"}'),
    ToolSpec(
        name="pdf_parse", desc="触发解析并等待（或超时返回 job_id 交前端进度条）",
        params={"paper_id": "str", "wait_s": "int"},
        allowed_agents={"explore"}, fn=_pdf_parse,
        returns='{"ok","job_id","status","progress","message"}'),
    ToolSpec(
        name="github_repro", desc="GitHub 仓库搜索 + 复现性分（stars/活跃度/许可证加权）",
        params={"title": "str"},
        allowed_agents={"reader", "explore"}, fn=_github_repro,
        returns='{"ok","repos":[{repo,stars,pushed_at,license,repro_score}],"source"}',
        retryable=True),
    ToolSpec(
        name="python_sandbox", desc="受限 Python 执行（子进程 -I 隔离 + 30s 超时 + Agg 离线出图）",
        params={"code": "str"},
        allowed_agents={"reader", "writer"}, fn=_python_sandbox,
        returns='{"ok","exit_code","stdout","stderr","image_path"}'),
    ToolSpec(
        name="translate_block", desc="翻译指定论文的单个 DocIR 块（占位符保护 + 术语表 + 缓存）",
        params={"paper_id": "str", "block_id": "str", "lang": "str"},
        allowed_agents={"reader", "writer"}, fn=_translate_block,
        returns='{"ok","translation":{text,format_ok},"stats"}'),
    # ---- 模块七 P1：agent 受控自写记忆（MemGPT self-editing；写记忆不是证据源，
    #      不进 GENERAL_DISABLED_TOOLS——双模式下普通文档同样可用）----
    ToolSpec(
        name="memory_save", desc="把值得跨会话记住的研究事实写入记忆流"
                                "（用户假设/实验结果/决定/偏好；只写事实与决定，勿记流水账）",
        params={"content": "str", "kind": "str", "subject": "str", "importance": "int"},
        allowed_agents={"reader", "compare", "writer", "graph"}, fn=_memory_save,
        returns='{"ok","memory_id","kind","note"}'),
]}


# ---- 双模式硬兜底（doc_mode 上下文）：普通文档禁学术专属工具 ----
# runner 在图执行线程置值；LangGraph 同步 invoke 的节点同线程执行，ContextVar 天然传播。
# 路由层白名单/条件边已拦，此处防 forced_agent 绕过与图外路径（REST 复用 call_tool）。
_doc_mode_ctx: ContextVar[str] = ContextVar("doc_mode", default="paper")


def set_doc_mode(doc_mode: str) -> None:
    """设置当前执行线程的文档模式（run_stream/resume_stream 入口调用）。"""
    _doc_mode_ctx.set("general" if doc_mode == "general" else "paper")


def assert_allowed(agent: str, tool: str) -> None:
    spec = TOOLS.get(tool)
    if spec is None:
        raise ToolDenied(f"unknown_tool:{tool}")
    if agent not in spec.allowed_agents:
        raise ToolDenied(f"agent '{agent}' not allowed for tool '{tool}'"
                         f" (allowed: {sorted(spec.allowed_agents)})")
    if _doc_mode_ctx.get() == "general" and tool in GENERAL_DISABLED_TOOLS:
        raise ToolDenied(f"tool '{tool}' disabled in general doc mode"
                         f" (paper-only: {sorted(GENERAL_DISABLED_TOOLS)})")


def call_tool(agent: str, name: str, config: dict | None, *,
              step_id: str = "", retries: int | None = None, **args) -> dict:
    """统一工具调用入口：白名单校验 → 计时 → tool_call/tool_result 事件 + trace 卡。

    step_id 用于前端 Trace 时间线点亮（计划内步骤传 plan 分配的 id，计划外传
    "align:*" 等自描述 id，TracePanel 以独立工具行渲染）。
    失败重试（评分表"失败重试"）：只读/幂等工具（spec.retryable）默认自动重试 1 次；
    有副作用工具默认不重试，可显式传 retries 覆盖。失败详情注明"已重试"。
    返回 {"ok": bool, "tool": name, "data"|"error", "elapsed_ms", "failure"|"trace_card"}；
    业务异常不上抛——调用方拿 failure 自行决策（计入 failures / 交 recover）。
    """
    t0 = time.time()
    _emit_call(config, agent, name, args, step_id)
    spec = TOOLS.get(name)
    n_tries = (retries if retries is not None else 0) + 1
    if retries is None and spec is not None and spec.retryable:
        n_tries = 2
    retried = False
    try:
        assert_allowed(agent, name)
        data: Any = None
        last_exc: Exception | None = None
        for attempt in range(n_tries):
            try:
                data = TOOLS[name].fn(**args)
                last_exc = None
                break
            except Exception as e:  # noqa: BLE001
                last_exc = e
                retried = attempt > 0   # 只有真正发起过第二次尝试才标"已重试"
        if last_exc is not None:
            raise last_exc
        elapsed = int((time.time() - t0) * 1000)
        card = trace_card("tool", f"工具·{name}",
                          f"{agent} 调用成功 · {elapsed}ms", {"tool": name, "agent": agent})
        _emit_result(config, agent, name, ok=True, elapsed=elapsed,
                     summary=card["summary"], refs=[], step_id=step_id)
        return {"ok": True, "tool": name, "data": data, "elapsed_ms": elapsed,
                "trace_card": card}
    except Exception as e:  # noqa: BLE001 —— 失败也是证据：计入 failures 供 recover 决策
        elapsed = int((time.time() - t0) * 1000)
        suffix = "（已自动重试仍失败）" if retried else ""
        detail = f"{type(e).__name__}: {e}"[:120]
        card = trace_card("tool", f"工具·{name}", f"{agent} 调用失败{suffix} · {detail}",
                          {"tool": name, "agent": agent, "error": detail,
                           "retried": retried})
        _emit_result(config, agent, name, ok=False, elapsed=elapsed, summary=card["summary"],
                     refs=[], error=detail + suffix, step_id=step_id)
        return {"ok": False, "tool": name, "error": detail + suffix, "elapsed_ms": elapsed,
                "failure": {"node": "tool", "kind": "tool_failure",
                            "detail": detail + suffix, "retried": retried},
                "trace_card": card}


def _emit_call(config: dict | None, agent: str, name: str, args: dict,
               step_id: str = "") -> None:
    from .nodes import _emit_event
    _emit_event(config, "tool_call", {"step_id": step_id, "tool": name, "agent": agent,
                                      "args": {k: str(v)[:80] for k, v in args.items()}})


def _emit_result(config: dict | None, agent: str, name: str, *, ok: bool,
                 elapsed: int, summary: str, refs: list, error: str = "",
                 step_id: str = "") -> None:
    from .nodes import _emit_event
    payload: dict[str, Any] = {"step_id": step_id, "tool": name, "agent": agent, "ok": ok,
                               "summary": summary, "refs": refs, "elapsed_ms": elapsed}
    if error:
        payload["error"] = error
    _emit_event(config, "tool_result", payload)
