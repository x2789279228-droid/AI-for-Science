#!/usr/bin/env python
"""译文缓存 stale 行重译工具（只重译当前 stale 行；默认干跑）。

口径与 `scripts/audit_translation_freshness.py` 一致：
- fresh：译文行 src_hash == 当前 DocIR 对应块源文本（sha256[:16]）的 hash；
- stale：块仍在 DocIR，但 src_hash 与当前源文本不一致（需要重译）；
- orphan：块已不在 DocIR（本次不处理、不删除，只报数）。

默认干跑（不导入 app / 不调 LLM / 只读 SQLite，打印将重译的 stale 行与汇总/预计调用量/耗时）；
`--apply` 才真正执行：逐行调用阅读器按需翻译的同一条代码路径
`app.translate.translate_blocks(paper_id, [block_id], lang=..., mode=...)` 重译并写回缓存
（同一组列：text/src_hash/format_ok/fidelity_*/alignment_json/created_at，UNIQUE 键 upsert）。
逐行幂等可续跑（每次启动重新计算 stale 集合）；单行失败不中断整批、保留旧译文并写入 --report。

退出码：0 = 全成功（或 dry-run）；2 = 有失败行 / 参数或数据目录错误。

用法（api/ 下）：
    python scripts/retranslate_stale.py --data-dir <data_dir>                  # 干跑
    python scripts/retranslate_stale.py --data-dir <data_dir> --apply --report out.json
    python scripts/retranslate_stale.py --data-dir <data_dir> --apply --paper p_xxx --limit 20
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DEFAULT_CONCURRENCY = 2
DEFAULT_PROGRESS_EVERY = 20


# ---------- 纯函数口径（与 audit script / translate 一致，不导入 app） ----------

def _src_hash(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


def _docir_texts(docir: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    for b in docir.get("blocks", []) or []:
        t = b.get("text") or ""
        if b.get("id") and t:
            out[b["id"]] = t
    for t in docir.get("tables", []) or []:
        md = t.get("markdown") or ""
        if t.get("id") and md:
            out[t["id"]] = md
    for f in docir.get("figures", []) or []:
        cap = (f.get("caption") or "").strip()
        if f.get("id") and cap:
            out[f["id"]] = cap
    return out


def _docir_kinds(docir: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    for b in docir.get("blocks", []) or []:
        if b.get("id"):
            out[b["id"]] = b.get("type") or "block"
    for t in docir.get("tables", []) or []:
        if t.get("id"):
            out[t["id"]] = "table"
    for f in docir.get("figures", []) or []:
        if f.get("id"):
            out[f["id"]] = "figure"
    return out


def _est_tokens(text: str) -> int:
    """粗估 token：CJK 字符 ×1 + 其余字符 /4（向上取整）。"""
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    return cjk + (len(text) - cjk + 3) // 4


def _norm_no_dollar_space(s: str) -> str:
    return re.sub(r"\s+", "", (s or "").replace("$", ""))


def _open_ro(db_path: Path) -> sqlite3.Connection:
    uri = f"file:{Path(db_path).resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _load_json(path: Path | None) -> dict | None:
    if path is None or not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _docir_path_for(conn: sqlite3.Connection, data_dir: Path, pid: str) -> Path | None:
    """与应用口径一致：papers.docir_path 优先，数据目录 docir/<id>.json 回退。"""
    cands: list[Path] = []
    try:
        row = conn.execute("SELECT docir_path FROM papers WHERE id=?", (pid,)).fetchone()
        if row and row[0]:
            cands.append(Path(row[0]))
    except sqlite3.Error:
        pass
    cands.append(data_dir / "docir" / f"{pid}.json")
    cands.append(data_dir / "docir" / f"p_{pid}.json")
    for p in cands:
        if p.is_file():
            return p
    return None


def _bak_docir_for(docir_path: Path | None) -> dict | None:
    if docir_path is None:
        return None
    return _load_json(Path(str(docir_path) + ".bak-inline-math"))


def _classify_cause(old_hash: str, bid: str, cur_text: str, bak_texts: dict[str, str],
                    cur_hash_ids: dict[str, str], bak_hash_ids: dict[str, str]) -> str:
    """按旧 src_hash 与当前/备份 DocIR 的文本对比归类 stale 成因（纯启发式，用于报告）。"""
    old_same = bak_texts.get(bid)
    if old_same is not None and _src_hash(old_same) == old_hash:
        if _norm_no_dollar_space(old_same) == _norm_no_dollar_space(cur_text):
            return "inline-math-backfill"
        if cur_text.count("$") > old_same.count("$"):
            return "inline-math-caption-truncation"
        return "reparse-other"
    if old_hash in cur_hash_ids or old_hash in bak_hash_ids:
        return "block-id-shift"
    return "unknown-source-not-found"


def _latency_stats(conn: sqlite3.Connection) -> tuple[float, float]:
    """历史 translate 调用耗时（ms）的 median / p90；无 qa_logs 表/无记录时给保守默认。"""
    try:
        rows = conn.execute(
            "SELECT latency_ms FROM qa_logs WHERE module='translate' AND latency_ms>0 "
            "ORDER BY id DESC LIMIT 300").fetchall()
        vals = sorted(float(r[0]) for r in rows)
    except sqlite3.Error:
        vals = []
    if not vals:
        return 1500.0, 3000.0
    med = vals[len(vals) // 2]
    p90 = vals[min(len(vals) - 1, int(len(vals) * 0.9))]
    return med, p90


def _split_lang_mode(lang: str) -> tuple[str, str, str] | None:
    """translations.lang → (target_lang, mode, cache_key)；仅支持复合键 target|mode。"""
    if "|" in (lang or ""):
        target, mode = lang.split("|", 1)
        return target, mode, lang
    return None


def scan_plan(data_dir: Path, *, paper: str = "", limit: int = 0) -> dict:
    """只读扫描 stale 行并生成计划（不导入 app、不触网）。"""
    db_path = data_dir / "scholar.db"
    if not db_path.is_file():
        raise FileNotFoundError(f"数据库不存在：{db_path}")
    conn = _open_ro(db_path)
    try:
        rows = [dict(r) for r in conn.execute(
            "SELECT t.paper_id, t.block_id, t.lang, t.src_hash, t.format_ok, t.created_at, "
            "p.title FROM translations t LEFT JOIN papers p ON p.id=t.paper_id "
            "ORDER BY t.paper_id, t.block_id, t.lang")]
        med_ms, p90_ms = _latency_stats(conn)
        docir_cache: dict[str, tuple[Path | None, dict | None]] = {}
        stale: list[dict] = []
        total = fresh = orphan = 0
        for r in rows:
            total += 1
            pid, bid = r["paper_id"], r["block_id"]
            if pid not in docir_cache:
                dp = _docir_path_for(conn, data_dir, pid)
                docir_cache[pid] = (dp, _load_json(dp))
            dp, docir = docir_cache[pid]
            texts = _docir_texts(docir) if isinstance(docir, dict) else {}
            cur = texts.get(bid)
            if not cur:
                orphan += 1
                continue
            h = _src_hash(cur)
            if r["src_hash"] == h:
                fresh += 1
                continue
            # stale
            bak = _bak_docir_for(dp)
            bak_texts = _docir_texts(bak) if isinstance(bak, dict) else {}
            cur_rev = {_src_hash(t): i for i, t in texts.items()}
            bak_rev = {_src_hash(t): i for i, t in bak_texts.items()}
            kind = _docir_kinds(docir).get(bid, "?")
            cause = _classify_cause(r["src_hash"], bid, cur, bak_texts, cur_rev, bak_rev)
            stale.append({
                "paper_id": pid, "block_id": bid, "lang": r["lang"],
                "title": (r["title"] or "")[:60], "kind": kind,
                "chars": len(cur), "est_tokens": _est_tokens(cur),
                "cause": cause, "src_hash_old": r["src_hash"],
                "src_hash_new": h, "format_ok_old": r["format_ok"],
                "current_text": cur,
            })
    finally:
        conn.close()

    # filters: --paper then --limit (stable order: paper_id, block_id, lang)
    all_stale = stale
    if paper:
        selected = [s for s in all_stale if s["paper_id"] == paper]
    else:
        selected = list(all_stale)
    if limit and limit > 0:
        selected = selected[:limit]
    skipped = len(all_stale) - len(selected)
    return {"data_dir": str(data_dir), "total_rows": total, "fresh": fresh,
            "stale": all_stale, "orphan": orphan, "selected": selected,
            "skipped": skipped, "median_ms": med_ms, "p90_ms": p90_ms}


# ---------- 应用（--apply） ----------

class _ThreadLogCapture:
    """包装 translate.logger：记录每个线程最近一条 warning（用于失败原因提取）。"""

    def __init__(self, real):
        self.real = real
        self._lock = threading.Lock()
        self._last: dict[int, str] = {}

    def warning(self, msg, *args, **kwargs):
        with self._lock:
            self._last[threading.get_ident()] = str(msg)
        try:
            return self.real.warning(msg, *args, **kwargs)
        except Exception:  # noqa: BLE001
            return None

    def last_for_current_thread(self) -> str:
        with self._lock:
            return self._last.get(threading.get_ident(), "")

    def clear_current_thread(self) -> None:
        with self._lock:
            self._last.pop(threading.get_ident(), None)

    def __getattr__(self, name):
        return getattr(self.real, name)


def _apply_selected(data_dir: Path, selected: list[dict], *, concurrency: int,
                    progress_every: int) -> tuple[list[dict], float]:
    """逐行调用 translate_blocks 重译并写回缓存；返回 (结果列表, 总耗时秒)。"""
    api_dir = str(Path(__file__).resolve().parents[1])
    if api_dir not in sys.path:
        sys.path.insert(0, api_dir)
    import app.db._runtime as _rt
    import app.docir as _docir_mod
    from app import db, translate

    old_db_path = db.DB_PATH
    old_local = _rt._local
    old_docir_dir = _docir_mod.DOCIR_DIR
    old_logger = translate.logger
    cap = _ThreadLogCapture(old_logger)

    db.DB_PATH = str(data_dir / "scholar.db")
    _rt._local = threading.local()
    _docir_mod.DOCIR_DIR = data_dir / "docir"
    translate.logger = cap
    try:                      # 预热连接：先切 WAL 建库，避免多线程首次连接并发切日志模式互锁
        db.query("SELECT 1")
    except Exception:         # noqa: BLE001, S110 —— 预热失败不阻断（真写时仍会报错）
        pass
    t_start = time.monotonic()

    def work(item: dict) -> dict:
        t0 = time.monotonic()
        pid, bid = item["paper_id"], item["block_id"]
        split = _split_lang_mode(item["lang"])
        res = {k: item.get(k) for k in (
            "paper_id", "block_id", "lang", "title", "kind", "chars", "est_tokens",
            "cause", "src_hash_old", "src_hash_new")}
        if split is None:
            res.update(status="failed", reason="unsupported_legacy_lang_key",
                       elapsed_ms=0, format_bad=False)
            return res
        target_lang, mode, key = split
        progress_seen: list[tuple[str, bool]] = []
        fail_reason: list[str] = []

        def progress(done, total, block_id, text, ok):
            progress_seen.append((text or "", bool(ok)))
            if block_id == bid and not ok and not (text or "").strip():
                msg = cap.last_for_current_thread()
                if "translate block 失败:" in msg:
                    fail_reason.append(msg.split("translate block 失败:", 1)[1].strip())
                elif msg:
                    fail_reason.append(msg)
                else:
                    fail_reason.append("translate_failed")

        exc_msg = ""
        try:
            stats = translate.translate_blocks(pid, [bid], lang=target_lang, mode=mode,
                                               progress=progress)
        except Exception as e:  # noqa: BLE001 —— 单行失败不中断整批
            stats = {}
            exc_msg = f"{type(e).__name__}: {e}"
        finally:
            cap.clear_current_thread()

        try:
            rows = db.query(
                "SELECT text, src_hash, format_ok FROM translations "
                "WHERE paper_id=? AND block_id=? AND lang=?", (pid, bid, key))
        except Exception as e:  # noqa: BLE001
            rows = []
            exc_msg = exc_msg or f"post_check_query_failed: {type(e).__name__}: {e}"
        if not rows:
            res.update(status="failed", elapsed_ms=int((time.monotonic() - t0) * 1000),
                       format_bad=False,
                       reason=exc_msg or (fail_reason[0] if fail_reason
                                          else "translation_row_missing_after_apply"))
            return res
        row = rows[0]
        new_hash = row["src_hash"]
        new_text = row["text"] or ""
        failed = bool(exc_msg or fail_reason or stats.get("failed", 0) > 0 or not new_text
                      or new_hash != item["src_hash_new"])
        if failed:
            reason = exc_msg or (fail_reason[0] if fail_reason else
                                 "src_hash_not_updated" if new_hash != item["src_hash_new"]
                                 else "empty_translation")
            res.update(status="failed", reason=reason,
                       elapsed_ms=int((time.monotonic() - t0) * 1000),
                       format_bad=False, src_hash_after=new_hash)
            return res
        fmt_bad = bool(progress_seen and progress_seen[-1][1] is False
                       or stats.get("format_bad", 0) > 0 or int(row["format_ok"] or 0) == 0)
        res.update(status="success", reason="", format_bad=fmt_bad,
                   elapsed_ms=int((time.monotonic() - t0) * 1000),
                   src_hash_after=new_hash, text_len=len(new_text))
        return res

    results: list[dict] = []
    try:
        with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
            futures = [pool.submit(work, item) for item in selected]
            for i, fut in enumerate(as_completed(futures), 1):
                try:
                    results.append(fut.result())
                except Exception as e:  # noqa: BLE001
                    results.append({"status": "failed", "reason": f"worker_error: {type(e).__name__}: {e}",
                                    "elapsed_ms": 0})
                if i % max(1, progress_every) == 0 or i == len(selected):
                    done = Counter(r.get("status") for r in results)
                    print(f"[progress] {i}/{len(selected)} 成功 {done.get('success', 0)} "
                          f"失败 {done.get('failed', 0)} 用时 {time.monotonic() - t_start:.1f}s",
                          flush=True)
    finally:
        translate.logger = old_logger
        try:
            conn = getattr(_rt._local, "conn", None)
            if conn is not None:
                conn.close()
        except Exception:  # noqa: BLE001, S110 —— 关闭连接失败不掩盖结果
            pass
        db.DB_PATH = old_db_path
        _rt._local = old_local
        _docir_mod.DOCIR_DIR = old_docir_dir
    return results, round(time.monotonic() - t_start, 2)


# ---------- 输出 / 报告 ----------

def _summary_text(plan: dict, results: list[dict] | None, elapsed: float,
                  remaining_stale: int | None = None) -> str:
    sel = plan["selected"]
    lines = []
    if results is None:
        by_cause = Counter(s["cause"] for s in sel)
        chars = sum(s["chars"] for s in sel)
        toks = sum(s["est_tokens"] for s in sel)
        lines.append(
            f"== DRY-RUN 重译计划：缓存行 {plan['total_rows']}，fresh {plan['fresh']}，"
            f"stale {len(plan['stale'])}，orphan {plan['orphan']}（不处理），"
            f"选中 {len(sel)}，过滤跳过 {plan['skipped']} ==")
        for s in sel:
            lines.append(f"{s['paper_id']} | {s['block_id']} | {s['kind']} | "
                         f"{s['chars']} 字符 | ~{s['est_tokens']} tok | {s['cause']}")
        lines.append(f"== 选中 {len(sel)} 行：总字符 {chars}，估算 token ~{toks}；"
                     f"成因分布 {dict(sorted(by_cause.items()))} ==")
        calls = len(sel)
        c = max(1, plan.get("concurrency", DEFAULT_CONCURRENCY))
        med, p90 = plan.get("median_ms", 1500.0), plan.get("p90_ms", 3000.0)
        low = calls * med / 1000.0 / c
        high = calls * p90 / 1000.0 / c
        lines.append(f"== 预计 LLM 调用：{calls} 次（成功 1 次/行；失败重试最多 2 次/行）；"
                     f"预计耗时（并发 {c}，历史 median {med:.0f}ms / p90 {p90:.0f}ms）："
                     f"约 {low:.0f}~{high:.0f}s ==")
        lines.append("== DRY-RUN：未调用 LLM、未写数据库 ==")
        return "\n".join(lines)
    success = sum(1 for r in results if r.get("status") == "success")
    failed = sum(1 for r in results if r.get("status") == "failed")
    fmt_bad = sum(1 for r in results if r.get("status") == "success" and r.get("format_bad"))
    lines.append(f"== APPLY 汇总：stale {len(plan['stale'])}，选中 {len(sel)}，成功 {success}，"
                 f"失败 {failed}，跳过 {plan['skipped']}，format_bad {fmt_bad}，总耗时 {elapsed:.2f}s ==")
    reasons = Counter(r.get("reason") or "unknown" for r in results if r.get("status") == "failed")
    if reasons:
        lines.append("失败原因分布：" + "；".join(f"{k} ×{v}" for k, v in reasons.most_common()))
    if remaining_stale is not None:
        lines.append(f"写回后 stale 剩余：{remaining_stale}")
    return "\n".join(lines)


def _write_report(path: str, payload: dict) -> None:
    p = Path(path)
    if p.parent and not p.parent.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="重译译文缓存 stale 行（默认干跑）")
    ap.add_argument("--data-dir", required=True, help="数据目录（含 scholar.db 与 docir/）")
    ap.add_argument("--apply", action="store_true", help="真正重译并写回缓存（默认干跑）")
    ap.add_argument("--dry-run", action="store_true", help="显式干跑（默认）")
    ap.add_argument("--paper", default="", help="只处理指定论文 id")
    ap.add_argument("--limit", type=int, default=0, help="最多处理 N 行（0=不限）")
    ap.add_argument("--concurrency", type=int, default=DEFAULT_CONCURRENCY,
                    help=f"并发行数（默认 {DEFAULT_CONCURRENCY}，建议 ≤4）")
    ap.add_argument("--report", default="", help="将 JSON 报告写到该路径")
    ap.add_argument("--progress-every", type=int, default=DEFAULT_PROGRESS_EVERY,
                    help="apply 时每 N 行打印一次汇总进度")
    args = ap.parse_args(argv)
    if args.apply and args.dry_run:
        print("--apply 与 --dry-run 不能同时使用", file=sys.stderr)
        return 2
    if args.limit < 0:
        print("--limit 必须 ≥ 0", file=sys.stderr)
        return 2
    if args.concurrency < 1:
        print("--concurrency 必须 ≥ 1", file=sys.stderr)
        return 2
    data_dir = Path(args.data_dir)
    try:
        plan = scan_plan(data_dir, paper=args.paper, limit=args.limit)
    except FileNotFoundError as e:
        print(str(e), file=sys.stderr)
        return 2
    except sqlite3.Error as e:
        print(f"数据库读取失败：{type(e).__name__}: {e}", file=sys.stderr)
        return 2
    plan["concurrency"] = args.concurrency

    if not args.apply:
        print(_summary_text(plan, None, 0.0))
        if args.report:
            _write_report(args.report, {
                "mode": "dry-run", "data_dir": str(data_dir),
                "filters": {"paper": args.paper, "limit": args.limit},
                "summary": {"total_rows": plan["total_rows"], "fresh": plan["fresh"],
                            "stale": len(plan["stale"]), "orphan": plan["orphan"],
                            "selected": len(plan["selected"]), "skipped": plan["skipped"]},
                "rows": [{k: s[k] for k in ("paper_id", "block_id", "lang", "title", "kind",
                                            "chars", "est_tokens", "cause", "src_hash_old",
                                            "src_hash_new", "format_ok_old")}
                         for s in plan["selected"]],
            })
        return 0

    if not plan["selected"]:
        print(_summary_text(plan, [], 0.0, remaining_stale=len(plan["stale"])))
        return 0

    results, elapsed = _apply_selected(data_dir, plan["selected"],
                                       concurrency=args.concurrency,
                                       progress_every=args.progress_every)
    # 重新只读体检剩余 stale（输出给操作者核对）
    try:
        after = scan_plan(data_dir)
        remaining = len(after["stale"])
    except Exception:  # noqa: BLE001
        remaining = None
    print(_summary_text(plan, results, elapsed, remaining_stale=remaining))
    failed = sum(1 for r in results if r.get("status") == "failed")
    if args.report:
        _write_report(args.report, {
            "mode": "apply", "data_dir": str(data_dir),
            "filters": {"paper": args.paper, "limit": args.limit},
            "summary": {
                "total_rows": plan["total_rows"], "fresh": plan["fresh"],
                "stale": len(plan["stale"]), "orphan": plan["orphan"],
                "selected": len(plan["selected"]), "skipped": plan["skipped"],
                "success": sum(1 for r in results if r.get("status") == "success"),
                "failed": failed,
                "format_bad": sum(1 for r in results if r.get("status") == "success"
                                  and r.get("format_bad")),
                "elapsed_s": elapsed, "remaining_stale": remaining,
                "failure_reasons": dict(Counter(
                    r.get("reason") or "unknown" for r in results
                    if r.get("status") == "failed")),
            },
            "rows": results,
        })
    return 2 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
