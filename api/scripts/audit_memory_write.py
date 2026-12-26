#!/usr/bin/env python
"""V8 写入精度审计（纵向拓展方针 V8 验收缺口②）：记忆事件导出 + 人工标注 + 自动统计。

三个子命令形态（同一脚本）：
1. 导出（默认）：--db 以**只读**方式打开 sqlite（file:...?mode=ro，绝不写），按 kind/origin
   分层随机抽样 --n 条（不足 N 就全量并在产物里写明实际 n 与原因），导出 CSV + JSON。
   人工列留空：label_correct(yes/no/unsure) / note / annotator / annotated_at——
   **写入精度是人工审计**，脚本不冒充自动指标。
2. 统计（--score <已填写的 csv>）：算写入精度 = label_correct=yes / (yes+no)（unsure
   单列不计入分母），产物写清 n、annotator、抽样方式。prec 在 CSV 里由填写者自证，
   脚本如实转记，不代判人工。
3. 自动统计（导出时一并产出，JSON 里单独成节、标注「自动」——不是验收口径的「人工
   写入精度」）：
   - origin 纪律：显式 meta.origin 存在率；只能 user/literature（越界值计数）；
     OWN_ONLY_KINDS（hypothesis/decision/preference）显式 origin=literature 为违纪；
     literature 摘录缺 e_refs 为违纪（extract._apply_origin_rules 的写入约定）。
     存量行没有显式 origin 字段的，如实计 origin_missing——不冒充 100%。
   - 重复率：与**更早的活跃集事件**重复的占比，口径复用 memory/extract._dedupe——
     本人陈述 (kind, content) 精确重复；文献摘录 bigram Jaccard ≥ 0.60（_NOTE_DUP_JACCARD）。

隐私：记忆是用户私有数据。导出目录默认 data-scratch/memory_audit/（gitignored），
**不要**把事件内容写进 docs/——SUMMARY 里只放统计数字。
原始用户话术无法由已存字段回溯（qa_logs 无 conversation_id 列），导出只带
conversation_id / turn / thread_id 溯源键。

用法：cd api && python scripts/audit_memory_write.py --n 100 --seed 20261225 \
        --out ../data-scratch/memory_audit [--db <只读库路径>]
      cd api && python scripts/audit_memory_write.py --score ../data-scratch/memory_audit/memory_audit_export.csv \
        --out ../data-scratch/memory_audit/score.json
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import random
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = ROOT / "data-scratch" / "memory_audit"   # gitignored（.gitignore data-*/）
PRECISION_LINE = 0.85       # V8 验收线：100 条事件写入精度 ≥0.85（人工标注）

# 与 app/memory/store.py 同口径（审计脚本独立打开 sqlite，不经 app.db 连接面）
OWN_ONLY_KINDS = {"hypothesis", "decision", "preference"}
ORIGINS = {"user", "literature"}
CLOSED_STATUSES = ("superseded", "refuted")

CSV_COLUMNS = [
    "event_id", "kind", "origin", "origin_explicit", "status", "source", "importance",
    "ts_iso", "t_valid_from_iso", "t_valid_to_iso",
    "conversation_id", "turn", "thread_id", "content", "subject",
    "label_correct", "note", "annotator", "annotated_at",
]


def default_db_path() -> str:
    """默认库：SCHOLAR_DATA_DIR（评测隔离同款语义）否则仓库 api/data/scholar.db。
    不 import app.config——审计工具可能指向任意库，避免 config 的目录副作用。"""
    env = os.environ.get("SCHOLAR_DATA_DIR")
    base = Path(env) if env else Path(__file__).resolve().parents[1] / "data"
    return str(base / "scholar.db")


def open_ro(db_path: str):
    """只读打开（mode=ro）：审计绝不写库；WAL 未合并内容以只读视角能读到多少算多少
    （-wal 与主库同目录时可读；只拷走 .db 的离线审计读不到未合并页，产物里如实注明）。"""
    import sqlite3

    conn = sqlite3.connect(f"file:{Path(db_path).resolve()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _iso(ts) -> str:
    """UTC epoch → ISO 8601（schema 注释口径：API 层输出 ISO 8601）；NULL 留空。"""
    if ts is None:
        return ""
    try:
        return datetime.fromtimestamp(float(ts), tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OSError, OverflowError):
        return ""


def fetch_events(conn) -> list[dict]:
    """全量事件（不带 vec BLOB——审计只需要元数据与内容）。"""
    rows = conn.execute(
        "SELECT id,user_id,conversation_id,turn,thread_id,ts,kind,content,subject,"
        "t_valid_from,t_valid_to,status,confidence,verdict_source,importance,"
        "access_count,strength,layer,source,meta_json FROM memory_events ORDER BY ts, id")
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["meta"] = json.loads(d.pop("meta_json") or "{}")
        except ValueError:
            d["meta"] = {}
        out.append(d)
    return out


def origin_of(ev: dict) -> str:
    """有效 origin（store.origin_of 同口径）：显式字段不在合法集 → 回落 user（历史行回填）。"""
    o = (ev.get("meta") or {}).get("origin")
    return o if o in ORIGINS else "user"


# ---------- 分层抽样（kind × origin；种子固定可复现） ----------

def stratified_sample(events: list[dict], n: int, seed: int) -> tuple[list[dict], dict]:
    """按 (kind, 有效origin) 分层等比抽样（大余数法分配，层内 random.Random(seed,层) 抽样）。
    总量 ≤ n 时全量保留并在 note 里写明原因。返回 (样本, 抽样说明)。"""
    total = len(events)
    strata: dict[tuple, list[int]] = {}
    for i, ev in enumerate(events):
        strata.setdefault((ev["kind"], origin_of(ev)), []).append(i)
    note: dict = {"method": "kind×origin 分层等比随机（大余数法分配；层内种子=seed+层序号）",
                  "seed": seed, "n_total": total, "n_requested": n,
                  "strata": {f"{k}|{o}": len(v) for (k, o), v in sorted(strata.items())}}
    if total <= n:
        note["n_actual"] = total
        note["reason"] = (f"库内记忆事件共 {total} 条，不超过抽样目标 {n}：全量导出"
                          if total < n else f"库内记忆事件恰为 {n} 条：全量导出")
        return list(events), note
    quota: dict[tuple, int] = {}
    exact: dict[tuple, float] = {k: len(v) * n / total for k, v in strata.items()}
    assigned = 0
    for k, q in exact.items():
        quota[k] = int(q)
        assigned += quota[k]
    # 大余数法把余数分给小数部分最大的层（总量补齐到 n）
    for k in sorted(exact, key=lambda k: exact[k] - int(exact[k]), reverse=True):
        if assigned >= n:
            break
        quota[k] += 1
        assigned += 1
    picked: list[int] = []
    for si, (k, idxs) in enumerate(sorted(strata.items())):
        take = min(quota.get(k, 0), len(idxs))
        rng = random.Random(seed * 100003 + si)
        picked += rng.sample(idxs, take)
    note["n_actual"] = len(picked)
    note["quota"] = {f"{k}|{o}": quota.get((k, o), 0) for (k, o) in sorted(strata)}
    return [events[i] for i in sorted(picked)], note


# ---------- 自动统计（导出时一并产出；单独成节、标注「自动」） ----------

def origin_stats(events: list[dict]) -> dict:
    """origin 纪律（自动）：显式存在率 / 越界值 / OWN_ONLY_KINDS 违纪 / 文献摘录缺 e_refs。
    「origin 只能是 user/literature」是对**显式字段**的检查——存量行没有显式 origin 的
    如实计 origin_missing（store.origin_of 会回落 user，但那不是写入纪律的证据）。"""
    n = len(events)
    missing, bad_value, own_violations, note_violations = [], [], [], []
    dist = Counter()
    for ev in events:
        explicit = (ev.get("meta") or {}).get("origin")
        if explicit is None or (isinstance(explicit, str) and not explicit.strip()):
            missing.append(ev["id"])
            dist[origin_of(ev)] += 1        # 回落口径仍计入分布（标注回落）
            continue
        if explicit not in ORIGINS:
            bad_value.append({"id": ev["id"], "origin": str(explicit)})
            dist[str(explicit)] += 1
            continue
        dist[explicit] += 1
        if ev["kind"] in OWN_ONLY_KINDS and explicit == "literature":
            own_violations.append({"id": ev["id"], "kind": ev["kind"]})
        if (explicit == "literature" and ev["kind"] not in OWN_ONLY_KINDS
                and not (ev.get("meta") or {}).get("e_refs")):
            # OWN_ONLY_KINDS 被标 literature 已在上一条单独计入（更严重的分类违纪），
            # 不再重复计 e_refs 纪律
            note_violations.append(ev["id"])
    return {
        "label": "自动（不是人工写入精度）",
        "n": n,
        "explicit_origin_present": n - len(missing),
        "explicit_origin_rate": round((n - len(missing)) / n, 3) if n else None,
        "origin_missing": missing[:20],
        "origin_missing_n": len(missing),
        "origin_missing_note": ("存量行无显式 meta.origin 时 store.origin_of 回落 user"
                                "——回落不算写入纪律的证据，单列不冒充 100%"),
        "invalid_origin_values": bad_value,
        "own_only_kind_marked_literature": own_violations,
        "literature_without_e_refs": note_violations[:20],
        "literature_without_e_refs_n": len(note_violations),
        "distribution": dict(dist),
        "discipline_ok": not (bad_value or own_violations or note_violations),
    }


def _local_bigrams(text: str) -> set[str]:
    """app.memory.extract._bigrams 的本地镜像（cjk bigram；import 失败时的兜底，
    口径一致：文本非空白 token 再切 bigram）。优先走真实 import（见 duplicate_stats）。"""
    try:
        from app.rag.cjk import cjk_bigram
    except ImportError:
        from app.textutil import cjk_bigram  # 同一实现的旧路径（re-export 前身）
    return {t for t in cjk_bigram(text or "").split() if t}


def duplicate_stats(events: list[dict]) -> dict:
    """重复率（自动）：与**更早的活跃集事件**重复的占比。口径复用 memory/extract._dedupe：
    - 本人陈述：同 (kind, content) 精确重复；
    - 文献摘录：同 kind 的 bigram Jaccard ≥ 0.60（extract._NOTE_DUP_JACCARD）。
    已退出活跃集（superseded/refuted）的更早事件不算重复基准——抽取器当时的去重就是
    只对活跃集做（CLOSED_STATUSES 语义），审计口径与写入口径一致才公平。"""
    try:
        from app.memory.extract import _NOTE_DUP_JACCARD, _bigrams, _jaccard
        engine = "app.memory.extract._bigrams/_jaccard（真实 import）"
    except ImportError:
        _bigrams = _local_bigrams
        _jaccard = None
        _NOTE_DUP_JACCARD = 0.60
        engine = "本地镜像（import 不可用；口径与 extract.py 一致）"

    def _jac(a: set[str], b: set[str]) -> float:
        if _jaccard is not None:
            return _jaccard(a, b)
        return len(a & b) / len(a | b) if a and b else 0.0

    ordered = sorted(events, key=lambda e: (e.get("ts") or 0.0, e["id"]))
    live_own: set[tuple[str, str]] = set()
    live_note_grams: dict[str, list[tuple[str, set[str]]]] = {}
    dup_exact, dup_jaccard = [], []
    for ev in ordered:
        closed = ev.get("status") in CLOSED_STATUSES
        key = (ev["kind"], ev["content"])
        if origin_of(ev) == "literature":
            g = _bigrams(ev["content"])
            dup = ""
            for pid, pg in live_note_grams.get(ev["kind"], []):
                if g and _jac(g, pg) >= _NOTE_DUP_JACCARD:
                    dup = pid
                    break
            if dup:
                dup_jaccard.append({"id": ev["id"], "dup_with": dup,
                                    "rule": f"bigram_jaccard>={_NOTE_DUP_JACCARD}"})
            if not closed:      # 已退出活跃集的摘录不作后续重复的基准
                live_note_grams.setdefault(ev["kind"], []).append((ev["id"], g))
            continue
        if key in live_own:
            dup_exact.append({"id": ev["id"], "rule": "exact_kind_content"})
        elif not closed:        # 同上：superseded/refuted 的更早事件不作基准
            live_own.add(key)
    n = len(events)
    n_dup = len(dup_exact) + len(dup_jaccard)
    return {
        "label": "自动（不是人工写入精度）",
        "n": n,
        "n_duplicate": n_dup,
        "duplicate_rate": round(n_dup / n, 4) if n else None,
        "duplicate_line": 0.05,
        "duplicate_pass": bool(n and n_dup / n <= 0.05),
        "exact_duplicates": dup_exact[:20],
        "jaccard_duplicates": dup_jaccard[:20],
        "n_exact": len(dup_exact), "n_jaccard": len(dup_jaccard),
        "method_note": ("口径与 memory/extract._dedupe 一致：本人陈述 (kind, content) 精确；"
                        "文献摘录 bigram Jaccard ≥ 0.60；基准=更早的活跃集事件"
                        "（superseded/refuted 不作基准，与写入时去重口径一致）"),
        "engine": engine,
    }


def auto_stats(events: list[dict]) -> dict:
    return {"origin_discipline": origin_stats(events), "duplicate": duplicate_stats(events)}


# ---------- 导出 ----------

def export_csv(events: list[dict], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        w.writeheader()
        for ev in events:
            meta = ev.get("meta") or {}
            w.writerow({
                "event_id": ev["id"], "kind": ev["kind"],
                "origin": origin_of(ev), "origin_explicit": meta.get("origin", ""),
                "status": ev.get("status", ""), "source": ev.get("source", ""),
                "importance": ev.get("importance", ""),
                "ts_iso": _iso(ev.get("ts")),
                "t_valid_from_iso": _iso(ev.get("t_valid_from")),
                "t_valid_to_iso": _iso(ev.get("t_valid_to")),
                "conversation_id": ev.get("conversation_id", ""),
                "turn": ev.get("turn", ""), "thread_id": ev.get("thread_id", ""),
                "content": ev.get("content", ""), "subject": ev.get("subject", ""),
                # 人工列留空：标注者填 label_correct(yes/no/unsure)/note/annotator/annotated_at
                "label_correct": "", "note": "", "annotator": "", "annotated_at": "",
            })


def run_export(args: argparse.Namespace) -> dict:
    db_path = args.db or default_db_path()
    conn = open_ro(db_path)
    try:
        events = fetch_events(conn)
    finally:
        conn.close()
    sample, note = stratified_sample(events, args.n, args.seed)
    stats = auto_stats(events)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    csv_path = out / "memory_audit_export.csv"
    export_csv(sample, csv_path)
    report = {
        "tool": "audit_memory_write.py", "mode": "export",
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "db": db_path, "db_readonly": True,
        "sampling": note,
        "columns": {"human": ["label_correct(yes/no/unsure)", "note", "annotator", "annotated_at"],
                    "auto": "其余列由库内容导出；source_utterance 不导出（qa_logs 无 "
                            "conversation_id 列，原始用户话术无法由已存字段回溯）"},
        "privacy_note": "记忆是用户私有数据：本目录（data-scratch，gitignored）之外不得分发"
                        "事件内容；docs/ 只放统计数字",
        "auto_stats": stats,
        "csv": str(csv_path), "n_exported": len(sample),
        "precision_note": f"写入精度 = 人工标注 label_correct=yes/(yes+no)，验收线 ≥{PRECISION_LINE}"
                          "；标注完成后用 --score <该 csv> 计算（unsure 不进分母，单独列）",
    }
    (out / "memory_audit_export.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return report


# ---------- 人工标注计分 ----------

def run_score(args: argparse.Namespace) -> dict:
    csv_path = Path(args.score)
    with csv_path.open(encoding="utf-8-sig") as f:
        rows = [r for r in csv.DictReader(f)]
    labeled = [r for r in rows if (r.get("label_correct") or "").strip()]
    cnt = Counter((r.get("label_correct") or "").strip().lower() for r in labeled)
    yes, no, unsure = cnt.get("yes", 0), cnt.get("no", 0), cnt.get("unsure", 0)
    bad = {k: v for k, v in cnt.items() if k not in ("yes", "no", "unsure")}
    annotators = sorted({(r.get("annotator") or "").strip() for r in labeled if (r.get("annotator") or "").strip()})
    precision = round(yes / (yes + no), 4) if yes + no else None
    report = {
        "tool": "audit_memory_write.py", "mode": "score",
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "csv": str(csv_path), "n_rows": len(rows), "n_labeled": len(labeled),
        "n_yes": yes, "n_no": no, "n_unsure": unsure,
        "invalid_labels": bad,
        "write_precision": precision, "precision_line": PRECISION_LINE,
        "precision_pass": bool(precision is not None and precision >= PRECISION_LINE),
        "annotator": annotators or ["（CSV annotator 列为空——如实转记，无法归因标注者）"],
        "sampling": ("kind×origin 分层等比随机，seed 见同目录 memory_audit_export.json 的 "
                     "sampling 字段（审计口径：n、annotator、抽样方式三件套如实随产物）"),
        "honesty_note": ("write_precision 的「人工」属性由 CSV 的 annotator 列自证：模型/脚本"
                         "代标的行必须在 annotator 里如实写明，不得冒充人工"),
    }
    out = Path(args.out)
    if out.suffix == ".json":
        out.parent.mkdir(parents=True, exist_ok=True)
    else:
        out.mkdir(parents=True, exist_ok=True)
        out = out / "memory_audit_score.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description="V8 写入精度审计：只读导出 + 人工标注计分 + 自动统计")
    ap.add_argument("--db", default="", help="sqlite 路径（只读打开；默认 SCHOLAR_DATA_DIR 下的库）")
    ap.add_argument("--n", type=int, default=100, help="抽样目标（不足则全量并注明）")
    ap.add_argument("--seed", type=int, default=20261225, help="抽样种子（可复现）")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="导出目录（默认 data-scratch/memory_audit）")
    ap.add_argument("--score", default="", help="已填写的导出 CSV → 计算写入精度（--out 为 JSON 路径）")
    args = ap.parse_args()

    if args.score:
        report = run_score(args)
        print(f"标注 {report['n_labeled']}/{report['n_rows']} · yes {report['n_yes']}"
              f" · no {report['n_no']} · unsure {report['n_unsure']}"
              f" · 写入精度 {report['write_precision']}"
              f"（线 ≥{report['precision_line']}，"
              f"{'过' if report['precision_pass'] else '未过'}）"
              f" · annotator {report['annotator']}")
        print(f"已写出 {args.out if Path(args.out).suffix == '.json' else Path(args.out) / 'memory_audit_score.json'}")
    else:
        report = run_export(args)
        s = report["sampling"]
        od, dup = report["auto_stats"]["origin_discipline"], report["auto_stats"]["duplicate"]
        print(f"库 {report['db']}（只读）· 全量 {s['n_total']} · 导出 {s['n_actual']}"
              f"（{s['reason']}）")
        print(f"[自动] origin 显式率 {od['explicit_origin_rate']} · 越界值 {len(od['invalid_origin_values'])}"
              f" · OWN_ONLY 违纪 {len(od['own_only_kind_marked_literature'])}"
              f" · 文献缺 e_refs {od['literature_without_e_refs_n']}")
        print(f"[自动] 重复率 {dup['duplicate_rate']}"
              f"（exact {dup['n_exact']} + jaccard {dup['n_jaccard']}，线 ≤{dup['duplicate_line']}）")
        print(f"人工列留空，标注后 --score {report['csv']} 计算写入精度")
    return 0


if __name__ == "__main__":
    sys.exit(main())
