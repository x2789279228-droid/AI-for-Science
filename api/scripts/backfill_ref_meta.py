#!/usr/bin/env python
"""references 外部元数据回填（深挖工程 1a.4）：年份/DOI/规范标题/引用数。

解析顺序与限速（方案 1a.4）：
1. 有 arXiv id 的行 → S2 batch（每批 20，`DOI:`/`ARXIV:` 前缀同接口）；
2. 有 DOI 的行 → 同一 batch 接口按 `DOI:` 前缀；
3. 其余按标题 → OpenAlex（带 mailto）→ 未命中的再走 S2 `search/match`。
全程单线程、每秒 ≤1 次请求、429/5xx 指数退避；每次查询结果写 tool_cache，
重跑零成本；已解析行（resolved_at>0）跳过 → 可中断续跑。

采纳规则（比 resolve_identifier 严格）：归一标题全等（NFKC、小写、去所有非
字母数字），或双方较短边 ≥25 字的包含关系；其余记为未解析（不取「第一个候选」）。

写入（--apply）：year（与解析年份冲突时以外部为准，冲突数进报告）、doi、
ext_title（规范标题，**不覆盖** title）、citation_count、ext_source、ext_id、
resolved_at、year_source='external'；并同步写回 DocIR 的 references[]。
backfill_ref_years 与此协调：只重算 year_source 为空或 'parse' 的行。

默认 dry-run；--trial 跑 200 条分层试跑（arXiv 80 / DOI 20 / 标题 100）输出
实测匹配率与限流情况，用来把年份目标定下来。

用法：cd api && uv run python scripts/backfill_ref_meta.py [--trial|--apply]
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import httpx

from app import db
from app.agents.tools import _tool_cache_read, _tool_cache_write
from app.config import DOCIR_DIR
from app.rag.citation_match import norm_title
from app.rag.discovery import _S2_FIELDS, _UA, _openalex_provider, _s2_entries

S2_BATCH = "https://api.semanticscholar.org/graph/v1/paper/batch"
S2_MATCH = "https://api.semanticscholar.org/graph/v1/paper/search/match"
CONTAIN_MIN = 25


def is_merged_row(raw: str) -> bool:
    """合并条目检测（误配审计后的收紧，2026-11-30）：raw 里有 ≥2 个 arXiv id、
    ≥2 个 [key] 字母键标记，或超长（>300，多条并一行）——这类行的 id 归属不可靠
    （id 常属于行内靠后的另一条文献），**不做外部解析**（保持未解析，如实降级）。"""
    r = raw or ""
    ids = re.findall(r"\d{4}\.\d{4,5}", r)
    keys = re.findall(r"\[[A-Z][A-Za-z0-9+]{1,8}\]", r)
    return len(ids) >= 2 or len(keys) >= 2 or len(r) > 300


class Limiter:
    """单线程限速：请求间隔 ≥1s；429/5xx 指数退避（1,2,4,…封顶 30s），最多 5 重试。"""

    def __init__(self, min_interval: float = 1.0):
        self.min_interval = min_interval
        self._last = 0.0
        self.rate_limited = 0

    def wait(self) -> None:
        dt = time.time() - self._last
        if dt < self.min_interval:
            time.sleep(self.min_interval - dt)
        self._last = time.time()

    def get(self, url: str, **kw) -> httpx.Response | None:
        for attempt in range(6):
            self.wait()
            try:
                resp = httpx.get(url, headers=_UA, timeout=30, **kw)
                if resp.status_code in (429, 500, 502, 503, 504):
                    self.rate_limited += 1
                    if attempt < 5:
                        time.sleep(min(30.0, 2.0 ** attempt))
                        continue
                    return None
                resp.raise_for_status()
                return resp
            except Exception:  # noqa: BLE001 —— 网络故障退避重试
                if attempt < 5:
                    time.sleep(min(30.0, 2.0 ** attempt))
                    continue
                return None
        return None

    def post(self, url: str, **kw) -> httpx.Response | None:
        for attempt in range(6):
            self.wait()
            try:
                resp = httpx.post(url, headers=_UA, timeout=40, **kw)
                if resp.status_code in (429, 500, 502, 503, 504):
                    self.rate_limited += 1
                    if attempt < 5:
                        time.sleep(min(30.0, 2.0 ** attempt))
                        continue
                    return None
                resp.raise_for_status()
                return resp
            except Exception:  # noqa: BLE001
                if attempt < 5:
                    time.sleep(min(30.0, 2.0 ** attempt))
                    continue
                return None
        return None


def adopted(ext_title: str, our_title: str) -> bool:
    """采纳规则：归一标题全等，或较短边 ≥25 字的包含关系。"""
    a, b = norm_title(ext_title), norm_title(our_title)
    if not a or not b:
        return False
    if a == b:
        return True
    return min(len(a), len(b)) >= CONTAIN_MIN and (a in b or b in a)


def fetch_s2_ids(ids: list[str], limiter: Limiter) -> dict[str, dict]:
    """S2 batch（ARXIV:/DOI: 前缀，每批 20）；结果逐条进 tool_cache，重跑零成本。"""
    out: dict[str, dict] = {}
    for k in range(0, len(ids), 20):
        chunk = ids[k:k + 20]
        resolved_chunk = []
        for sid in chunk:
            cached = _tool_cache_read("s2_meta", sid)
            if cached and cached.get("entry"):
                out[sid] = cached["entry"]
            else:
                resolved_chunk.append(sid)
        if not resolved_chunk:
            continue
        resp = limiter.post(S2_BATCH, params={"fields": _S2_FIELDS},
                            json={"ids": resolved_chunk})
        if resp is None:
            continue
        data = resp.json()
        for sid, p in zip(resolved_chunk, data if isinstance(data, list) else []):
            entry = _s2_entries({"data": [p]})[0] if p else None
            _tool_cache_write("s2_meta", sid, {"entry": entry})
            if entry:
                out[sid] = entry
    return out


def fetch_by_title(title: str, limiter: Limiter) -> dict | None:
    """标题解析：OpenAlex（带 mailto）→ 未命中再 S2 search/match；采纳规则把关。"""
    cached = _tool_cache_read("s2_match", title)
    if cached is not None:
        return cached.get("entry")
    oa = _openalex_provider(title, 3)
    best = None
    for e in oa.get("entries") or []:
        if adopted(e.get("title") or "", title):
            best = {**e, "ext_source": "openalex",
                    "ext_id": (e.get("doi") or e.get("title") or "")[:120]}
            break
    if best is None:
        resp = limiter.get(S2_MATCH, params={"query": title, "fields": _S2_FIELDS})
        if resp is not None:
            payload = resp.json()
            entries = _s2_entries({"data": [payload] if payload.get("paperId") else []})
            for e in entries:
                if adopted(e.get("title") or "", title):
                    best = {**e, "ext_source": "s2_match",
                            "ext_id": (e.get("arxiv_id") or e.get("doi")
                                       or e.get("title") or "")[:120]}
                    break
    _tool_cache_write("s2_match", title, {"entry": best})
    return best


def main() -> int:
    ap = argparse.ArgumentParser(description="references 外部元数据回填（dry-run 默认）")
    ap.add_argument("--apply", action="store_true", help="落库（含 DocIR 回写）")
    ap.add_argument("--trial", action="store_true",
                    help="200 条分层试跑（arXiv 80 / DOI 20 / 标题 100）只输出匹配率")
    ap.add_argument("--limit", type=int, default=0, help="总处理行数上限（0=不限）")
    args = ap.parse_args()
    if args.trial:
        args.apply = False   # 试跑只观测，不落库

    db.init_db()
    rows = [dict(r) for r in db.query(
        'SELECT id, paper_id, idx, raw, title, arxiv_id, doi, year, year_source '
        'FROM "references" ORDER BY paper_id, idx')]
    done = {r["id"] for r in db.query(
        'SELECT id FROM "references" WHERE resolved_at > 0')}
    todo_all = [r for r in rows if r["id"] not in done]
    by_arxiv = [r for r in todo_all if (r["arxiv_id"] or "").strip()]
    by_doi = [r for r in todo_all if not (r["arxiv_id"] or "").strip()
              and (r["doi"] or "").strip()]
    by_title = [r for r in todo_all if not (r["arxiv_id"] or "").strip()
                and not (r["doi"] or "").strip()]
    if args.trial:
        rng = random.Random(42)
        picked = (rng.sample(by_arxiv, min(80, len(by_arxiv)))
                  + rng.sample(by_doi, min(20, len(by_doi)))
                  + rng.sample(by_title, min(100, len(by_title))))
    else:
        picked = by_arxiv + by_doi + by_title
    if args.limit:
        picked = picked[:args.limit]
    print(f"references 总 {len(rows)} · 已解析 {len(done)} · 待处理 "
          f"(arxiv {len(by_arxiv)} / doi {len(by_doi)} / title {len(by_title)})"
          f" · 本次 {len(picked)} 条（{'trial' if args.trial else 'apply' if args.apply else 'dry-run'}）")

    limiter = Limiter()
    t0 = time.time()
    stats = {"matched": 0, "unresolved": 0, "year_filled": 0, "year_conflict": 0,
             "doi_filled": 0, "by_source": {}}
    # 阶段 1/2：arXiv 与 DOI 走 S2 batch——标识即身份，命中即采纳（标题采纳规则
    # 只管标题解析；误配由验收的 100 条人工审计把关）
    merged_skip = sum(1 for r in picked if is_merged_row(r.get("raw") or ""))
    id_rows = [(f"ARXIV:{(r['arxiv_id'] or '').split('v')[0]}", r) for r in picked
               if (r["arxiv_id"] or "").strip() and not is_merged_row(r.get("raw") or "")]
    id_rows += [(f"DOI:{r['doi']}", r) for r in picked
                if not (r["arxiv_id"] or "").strip() and (r["doi"] or "").strip()
                and not is_merged_row(r.get("raw") or "")]
    s2 = fetch_s2_ids([i for i, _ in id_rows], limiter)
    updates: list[tuple] = []
    for sid, r in id_rows:
        e = s2.get(sid)
        if not e:
            stats["unresolved"] += 1
            continue
        stats["matched"] += 1
        stats["by_source"]["s2_batch"] = stats["by_source"].get("s2_batch", 0) + 1
        updates.append((e, r))
    # 阶段 3：标题解析（限流熔断：429/5xx 新增 ≥40 次即中止本段，如实报剩余——
    # 2026-11-30 试跑实测 S2 match 持续 429、OpenAlex 本环境 0/100，硬扛会烧数小时）
    breaker_at = limiter.rate_limited
    title_aborted = 0
    for r in picked:
        if (r["arxiv_id"] or "").strip() or (r["doi"] or "").strip():
            continue
        if limiter.rate_limited - breaker_at >= 40:
            title_aborted += 1
            stats["unresolved"] += 1
            continue
        if is_merged_row(r.get("raw") or ""):
            stats["unresolved"] += 1
            continue
        e = fetch_by_title(r["title"] or "", limiter)
        if not e:
            stats["unresolved"] += 1
            continue
        stats["matched"] += 1
        src = e.get("ext_source") or "title"
        stats["by_source"][src] = stats["by_source"].get(src, 0) + 1
        updates.append((e, r))

    n = max(1, len(picked))
    for e, r in updates:
        ext_year = int(e.get("year") or 0)
        old_year = int(r["year"] or 0)
        if ext_year and old_year and ext_year != old_year:
            stats["year_conflict"] += 1
        if ext_year and not old_year:
            stats["year_filled"] += 1
        if (e.get("doi") or "").strip() and not (r["doi"] or "").strip():
            stats["doi_filled"] += 1
        if not args.apply:
            continue
        year = ext_year or old_year
        year_source = "external" if ext_year else (r.get("year_source") or "")
        with db.tx() as c:
            c.execute('UPDATE "references" SET year=?, year_source=?, doi=?, ext_title=?, '
                      'citation_count=?, ext_source=?, ext_id=?, resolved_at=? WHERE id=?',
                      (year, year_source, (r["doi"] or e.get("doi") or "").strip(),
                       (e.get("title") or "")[:200], int(e.get("citation_count") or 0),
                       e.get("ext_source") or "s2", (e.get("ext_id") or "")[:200],
                       time.time(), r["id"]))

    elapsed = time.time() - t0
    print(f"合并条目跳过（id 归属不可靠）: {merged_skip} 条")
    print(f"匹配 {stats['matched']}/{len(picked)} = {stats['matched'] / n:.2%}"
          f"（{stats['by_source']}）· 未解析 {stats['unresolved']}")
    print(f"年份：补 {stats['year_filled']} · 冲突 {stats['year_conflict']}（以外部为准）"
          f" · DOI 补 {stats['doi_filled']}")
    print(f"限速：429/5xx 退避 {limiter.rate_limited} 次 · 耗时 {elapsed:.0f}s"
          + (f" · 标题段限流熔断跳过 {title_aborted} 条（未解析，可续跑）" if title_aborted else ""))
    cover = db.query('SELECT COUNT(*) n FROM "references" WHERE year > 0')[0]["n"]
    total = db.query('SELECT COUNT(*) n FROM "references"')[0]["n"]
    print(f"年份覆盖 {cover}/{total} = {cover / max(1, total):.1%}（库内现值）")
    if args.apply:
        # DocIR 回写（同 backfill_ref_years 的幂等语义，逐文件异常保护）
        n_files = n_refs = 0
        for p in sorted(Path(DOCIR_DIR).glob("*.json")):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                refs = data.get("references")
                if not isinstance(refs, list) or not refs:
                    continue
                # DB 行按 (paper_id, idx) 对齐回写
                pid = p.stem
                db_rows = {int(x["idx"]): x for x in db.query(
                    'SELECT idx, year, doi, ext_title, citation_count, ext_source '
                    'FROM "references" WHERE paper_id=?', (pid,)) if x["idx"] is not None}
                touched = False
                for ref in refs:
                    if not isinstance(ref, dict):
                        continue
                    key = int(ref.get("index", -1))
                    d = db_rows.get(key)
                    if not d:
                        continue
                    if int(ref.get("year") or 0) != int(d["year"] or 0):
                        ref["year"] = int(d["year"] or 0)
                        touched = True
                    for src_key, dst_key in (("ext_title", "ext_title"),
                                             ("ext_source", "ext_source"),
                                             ("citation_count", "citation_count")):
                        if ref.get(src_key) != d[src_key]:
                            ref[src_key] = d[src_key]
                            touched = True
                if touched:
                    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                    n_files += 1
                    n_refs += 1
            except (ValueError, OSError, TypeError) as e:
                print(f"DocIR 回写失败 {p.name}: {type(e).__name__}: {e}")
        print(f"DocIR 回写：{n_files} 个文件更新")
    return 0


if __name__ == "__main__":
    sys.exit(main())
