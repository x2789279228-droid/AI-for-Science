#!/usr/bin/env python
"""V9 收口统一评测：三项指标一个入口，产物 JSON + 控制台摘要。

三项（全部离线、零 LLM；唯一调模型的步骤在 --live 之后，由主控统一执行）：

1. align_holdout —— 句级对齐留出集（scripts/goldset_translation_align_holdout.json，
   agent 构造 / 真值由构造方式给定，未参与对齐算法调参）。
   口径：**句对级**——参考映射的 (英文句, 中文句) 单元对集合，与实现 pairs 的片段映射回
   参考单元后的集合做微平均 P/R/F1；另报块级全对率、切分一致率与漏译句检出率
   （漏译句 = 映射为空的英文句是否落进实现 unmatched_src）。
2. fidelity_challenge —— 保真告警挑战集（对抗样例 + 合法改写对照）。
   口径：正类 = 应告警的对抗样例（范围 = 数字 / 单位 / 否定 / 术语 / 漏译五类；
   主客体对调按方针属规则检查能力之外，单列检出率不计入范围线），预测正类 = 出现
   任意保真警告（生产语义：任一警告即标「待核对」）。P / R 对方针线 ≥0.80 / 0.70。
3. term_consistency —— 既有译文（--db，开发库 939 条）上的关键术语一致性覆盖率。
   口径：术语由规则从源块抽取（模型名 / 数据集名 / 指标名 / 缩写，无术语表依赖——
   开发库 terminology 表为空）；覆盖率 = 译文按原形（或等价译法）保留的 (块, 术语)
   实例占比；一致性 = 同一论文同一术语在各块译文中的呈现形式是否唯一。
   规则抽取（启发式），非人工核对；只读打开数据库，失效行（src_hash 对不上）剔除并计数。

用法：cd api && python scripts/eval_translation_v9.py \
    --out ../docs/acceptance/vfix-round4-20261225/v9_translation/eval_translation_v9.json \
    --db <开发库>/scholar.db --docir <开发库>/docir        # 第三项需要；不给则跳过
  加 --live 会在第三项之外把挑战集原文经真实翻译管线重译后再检（调 LLM，主控执行）。
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(__file__).resolve().parents[2]


def _prf(tp: int, fp: int, fn: int) -> dict:
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    f = 2 * p * r / (p + r) if p is not None and r is not None and p + r else None
    return {"precision": round(p, 3) if p is not None else None,
            "recall": round(r, 3) if r is not None else None,
            "f1": round(f, 3) if f is not None else None,
            "tp": tp, "fp": fp, "fn": fn}


# ---------------------------------------------------------------------------
# 1. 句级对齐留出集
# ---------------------------------------------------------------------------

def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def eval_align_holdout(gold_path: Path) -> dict:
    from app.translate import align_sentences
    from scripts.eval_translation_align import _units_of, split_dst, split_src

    gold = json.loads(gold_path.read_text(encoding="utf-8"))
    items = gold.get("items") or []
    tp = fp = fn = 0
    n_seg_src = n_seg_dst = n_seg_both = n_exact = 0
    n_omit = n_omit_found = 0
    per_cat: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])   # tp/fp/fn
    rows = []
    for it in items:
        src, dst = it["src"], it["dst"]
        s_spans, d_spans = split_src(src), split_dst(dst)
        ref = {(int(s) - 1, d - 1) for s, ds in it["mapping"].items() for d in (ds or [])}
        out = align_sentences(src, dst)
        pred: set[tuple[int, int]] = set()
        pos_s = pos_d = 0
        for p in out.get("pairs") or []:
            su, pos_s = _units_of(str(p.get("src") or ""), src, s_spans, pos_s)
            du, pos_d = _units_of(str(p.get("dst") or ""), dst, d_spans, pos_d)
            pred |= {(a, b) for a in su for b in du}
        hit = pred & ref
        tp += len(hit)
        fp += len(pred - ref)
        fn += len(ref - pred)
        ctp, cfp, cfn = per_cat[it["category"]]
        per_cat[it["category"]] = [ctp + len(hit), cfp + len(pred - ref), cfn + len(ref - pred)]
        seg_src = out["n_src"] == len(s_spans)
        seg_dst = out["n_dst"] == len(d_spans)
        n_seg_src += int(seg_src)
        n_seg_dst += int(seg_dst)
        n_seg_both += int(seg_src and seg_dst)
        exact = pred == ref
        n_exact += int(exact)
        # 漏译句检出：映射为空的参考句是否落进实现的 unmatched_src（归一化后按包含关系判）
        found_empty = []
        for s, ds in it["mapping"].items():
            if ds:
                continue
            n_omit += 1
            sent = _norm(src[s_spans[int(s) - 1][0]:s_spans[int(s) - 1][1]])
            in_unmatched = any(
                sent == _norm(u) or (len(sent) >= 8 and (sent in _norm(u) or _norm(u) in sent))
                for u in out.get("unmatched_src") or [])
            n_omit_found += int(in_unmatched)
            if not in_unmatched:
                found_empty.append(int(s))
        rows.append({"id": it["id"], "category": it["category"], "n_src_ref": len(s_spans),
                     "n_dst_ref": len(d_spans), "n_src_impl": out["n_src"], "n_dst_impl": out["n_dst"],
                     "segmentation_identical": seg_src and seg_dst, "exact": exact,
                     "n_ref_pairs": len(ref), "n_pred_pairs": len(pred), "n_hit": len(hit),
                     "omitted_not_in_unmatched": found_empty,
                     "unmatched_src": out.get("unmatched_src"), "unmatched_dst": out.get("unmatched_dst")})
    n = len(items)
    cats = sorted(per_cat)
    report = {
        "goldset": str(gold_path), "label_source": gold.get("label_source"),
        "holdout_discipline": gold.get("holdout_discipline"), "n_blocks": n,
        "n_ref_pairs": tp + fn,
        "definition": ("句对级（单元对微平均 P/R/F1）：参考映射的 (英文句, 中文句) 对集合 vs 实现片段"
                       "映射回参考单元的集合；块级全对率 = 预测对集合恰等于参考集合的块占比；"
                       "切分一致率 = 实现句数与参考句数（英 / 中）一致的块占比。"),
        "unit_pair_micro": _prf(tp, fp, fn),
        "block_exact_rate": round(n_exact / n, 3) if n else None,
        "segmentation_agreement": {"src": round(n_seg_src / n, 3) if n else None,
                                   "dst": round(n_seg_dst / n, 3) if n else None,
                                   "both": round(n_seg_both / n, 3) if n else None},
        "omission_detection": {"n_omitted_sentences": n_omit,
                               "found_in_unmatched_src": n_omit_found,
                               "rate": round(n_omit_found / n_omit, 3) if n_omit else None},
        "per_category_micro": {c: _prf(*per_cat[c]) for c in cats},
        "rows": rows,
    }
    return report


# ---------------------------------------------------------------------------
# 2. 保真告警挑战集
# ---------------------------------------------------------------------------

_OUT_OF_SCOPE = {"subject_object_swapped"}


def eval_fidelity_challenge(gold_path: Path) -> dict:
    from app.translate import check_fidelity

    gold = json.loads(gold_path.read_text(encoding="utf-8"))
    items = gold.get("items") or []
    per_cat: dict[str, dict] = {}
    tp = fp = fn = 0
    out_scope: dict[str, dict] = {}
    rows = []
    for it in items:
        terms = it.get("terms") or None
        codes = {str(w.get("code")) for w in
                 check_fidelity(it["src"], it["dst"], terms)["warnings"]}
        cat = it["category"]
        d = per_cat.setdefault(cat, {"n_flag": 0, "hit": 0, "missed": [], "n_clean": 0,
                                     "false_alarm": [], "codes_on_flag": Counter(),
                                     "codes_on_clean": Counter()})
        if it["expected"] == "flag":
            hit = bool(codes)
            d["n_flag"] += 1
            d["hit"] += int(hit)
            if not hit:
                d["missed"].append(it["id"])
            for c in sorted(codes):
                d["codes_on_flag"][c] += 1
            if cat not in _OUT_OF_SCOPE:
                tp += int(hit)
                if not hit:
                    fn += 1
            out_scope.setdefault(cat, {"n": 0, "detected": 0})
            out_scope[cat]["n"] += 1
            out_scope[cat]["detected"] += int(hit)
        else:
            alarm = bool(codes)
            d["n_clean"] += 1
            if alarm:
                d["false_alarm"].append(it["id"])
                fp += 1
            for c in sorted(codes):
                d["codes_on_clean"][c] += 1
        rows.append({"id": it["id"], "category": cat, "expected": it["expected"],
                     "note": it.get("note"), "codes": sorted(codes),
                     "expected_codes": it.get("expected_codes")})
    for d in per_cat.values():
        d["codes_on_flag"] = dict(d["codes_on_flag"])
        d["codes_on_clean"] = dict(d["codes_on_clean"])
        d["detection_rate"] = round(d["hit"] / d["n_flag"], 3) if d["n_flag"] else None
        d["false_alarm_rate"] = round(len(d["false_alarm"]) / d["n_clean"], 3) if d["n_clean"] else None
    in_scope_def = ("范围 = 应告警五类（数字被改 / 换算掩盖篡改 / 否定翻转 / 术语被换 / 漏译整句）；"
                    "预测正类 = 出现任意保真警告（任一码、任一等级——生产语义是任一警告即标待核对）；"
                    "负类 = 合法改写对照（等价写法 / 单位换算同量 / 否定与术语保留）。"
                    "主客体对调属规则检查能力之外，单列检出率（见 out_of_scope），不计入本口径。")
    report = {
        "goldset": str(gold_path), "label_source": gold.get("label_source"), "n_items": len(items),
        "definition": in_scope_def,
        "in_scope": _prf(tp, fp, fn),
        "per_category": per_cat,
        "out_of_scope": {c: {"n": v["n"], "detected": v["detected"],
                             "detection_rate": round(v["detected"] / v["n"], 3) if v["n"] else None,
                             "note": "规则法按方针只查数字/否定/实体/引用/术语，主客体语义对调检不出"}
                         for c, v in out_scope.items() if c in _OUT_OF_SCOPE},
        "rows": rows,
    }
    return report


# ---------------------------------------------------------------------------
# 3. 既有译文上的关键术语一致性覆盖率（只读）
# ---------------------------------------------------------------------------

# 关键术语抽取（规则、启发式）：缩写 / 型号名 / 驼峰名 / 数据集名 / 指标名。
_ABBREV_RE = re.compile(r"\b[A-Z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*\b")
_CAMEL_RE = re.compile(r"\b[A-Z][a-z]+[A-Z][A-Za-z0-9]*\b")
_METRIC_LOW_RE = re.compile(r"\b(?:accuracy|perplexity|top-[15])\b", re.IGNORECASE)
_DATASETS = {"imagenet", "imagenet-21k", "squad", "glue", "superglue", "mnli", "sst-2", "qnli",
             "qqp", "rte", "mrpc", "sts-b", "cola", "wnli", "xnli", "multinli", "snli", "coco",
             "cifar", "librispeech", "wikitext", "bookcorpus", "commoncrawl", "c4", "wmt",
             "iwslt", "swag", "hellaswag", "arc", "mmlu", "triviaqa", "naturalquestions",
             "lambada", "penn treebank", "ptb", "enwik8", "gigaword", "lcc", "the pile", "pile"}
_METRICS = {"bleu", "rouge", "meteor", "cider", "wer", "cer", "map", "f1", "em", "auc", "ndcg",
            "mrr", "ppl", "accuracy", "perplexity", "top-1", "top-5"}
# 常见词表会滤掉的领域专名：显式放行（Transformer 在本语料是核心术语）
_MODEL_ALLOW = {"transformer", "transformers"}
_EQUIV = {
    "nlp": ("自然语言处理",), "gpu": ("显卡", "图形处理器"), "tpu": ("张量处理器",),
    "cpu": ("处理器",), "lm": ("语言模型",), "ai": ("人工智能",), "flops": ("浮点",), "flop": ("浮点",),
    "url": ("链接", "网址"), "accuracy": ("准确率",), "perplexity": ("困惑度",),
}
_MIN_LEN = 2


def _is_key_form(token: str) -> bool:
    """「≥2 个大写字母或含数字」——缩写 / 型号名的形态判据（与文档口径一致，滤掉
    Liu / When / Processed 这类只有一个大写的句首词与作者姓）。"""
    return sum(1 for ch in token if ch.isupper()) >= 2 or bool(re.search(r"\d", token))


def _term_class(term: str) -> str:
    t = term.lower()
    if t in _DATASETS:
        return "dataset"
    if t in _METRICS:
        return "metric"
    if t in _MODEL_ALLOW:
        return "model"
    if re.search(r"\d", term) or ("-" in term and re.search(r"[A-Za-z]-[A-Za-z]", term)):
        return "model"
    if _CAMEL_RE.fullmatch(term):
        return "model"
    return "abbreviation"


def _extract_terms(src: str) -> list[str]:
    from app.translate import _ENTITY_COMMON_WORDS

    out: list[str] = []
    seen = set()
    for rx in (_ABBREV_RE, _CAMEL_RE, _METRIC_LOW_RE):
        for m in rx.finditer(src):
            t = m.group(0)
            key = t.lower()
            if key in seen or len(t) < _MIN_LEN:
                continue
            if key not in _MODEL_ALLOW and (key in _ENTITY_COMMON_WORDS or t.isdigit()
                                            or not _is_key_form(t)):
                continue
            seen.add(key)
            out.append(t)
    return out


def _kept_rendering(term: str, dst: str) -> str:
    """术语在译文里的呈现：verbatim / singular / parts / equiv:<译法> / missing。

    连字符术语（DiT-style / BERT-base）按段判：每段要么在译文里、要么是普通词
    （style / base 这类修饰语被译成汉语是正常改写），关键段保留了就算一致呈现。"""
    from app.translate import _ENTITY_COMMON_WORDS, _term_pattern

    if _term_pattern(term).search(dst):
        return "verbatim"
    low = term.lower()
    if low.endswith("s") and _term_pattern(term[:-1]).search(dst):
        return "singular"
    parts = [p for p in term.split("-") if p]
    if len(parts) > 1 and all(
            p.lower() in _ENTITY_COMMON_WORDS or _term_pattern(p).search(dst) for p in parts):
        return "parts"
    for e in _EQUIV.get(low, ()):
        if _term_pattern(e).search(dst):
            return f"equiv:{e}"
    return "missing"


def eval_term_consistency(db_path: str, docir_dir: str) -> dict:
    from app.translate import src_hash

    con = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    rows = con.execute("SELECT paper_id, block_id, text, src_hash FROM translations "
                       "WHERE lang LIKE 'zh%' AND text IS NOT NULL AND text<>''").fetchall()
    con.close()
    docir_cache: dict[str, dict[str, str]] = {}
    n_stale = n_no_source = 0
    inst_total = 0
    inst_kept = 0
    by_class: dict[str, list[int]] = defaultdict(lambda: [0, 0])     # kept/total
    by_paper: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    render: dict[tuple[str, str], Counter] = defaultdict(Counter)    # (paper, term) → 呈现计数
    missing_examples: Counter = Counter()
    n_blocks_with_terms = 0
    for r in rows:
        pid = r["paper_id"]
        if pid not in docir_cache:
            p = Path(docir_dir) / f"{pid}.json"
            blocks = {}
            if p.exists():
                data = json.loads(p.read_text(encoding="utf-8"))
                blocks = {b["id"]: (b.get("text") or "") for b in data.get("blocks", [])
                          if b.get("type") in ("paragraph", "heading")}
            docir_cache[pid] = blocks
        src = docir_cache[pid].get(r["block_id"]) or ""
        if not src:
            n_no_source += 1
            continue
        if r["src_hash"] != src_hash(src):
            n_stale += 1      # 失效行（论文重析后块错位），译文对应别的块——剔除
            continue
        terms = _extract_terms(src)
        if not terms:
            continue
        n_blocks_with_terms += 1
        dst = str(r["text"] or "")
        for t in terms:
            ren = _kept_rendering(t, dst)
            cls = _term_class(t)
            inst_total += 1
            by_class[cls][1] += 1
            by_paper[pid][1] += 1
            if ren != "missing":
                inst_kept += 1
                by_class[cls][0] += 1
                by_paper[pid][0] += 1
            else:
                missing_examples[t] += 1
            render[(pid, t)][ren] += 1
    # 覆盖率 = 保留的 (块, 术语) 实例占比；一致性 = 同一 (论文, 术语) 的非缺失呈现形式唯一
    multi = {k: c for k, c in render.items() if sum(c.values()) >= 2}
    consistent = sum(1 for c in multi.values() if len({k for k in c if k != "missing"}) == 1)
    all_missing = sum(1 for c in multi.values() if all(k == "missing" for k in c))
    per_paper = [{"paper_id": pid, "instances": v[1],
                  "coverage": round(v[0] / v[1], 4) if v[1] else None}
                 for pid, v in sorted(by_paper.items())]
    top_missing = [{"term": t, "class": _term_class(t), "n_missing": n}
                   for t, n in missing_examples.most_common(20)]
    return {
        "definition": ("口径：术语由规则从源块抽取（≥2 个大写字母或含数字的 token / 驼峰名 /"
                       " 常见数据集名与指标名清单；普通词表滤掉 Table/Figure 等，Transformer 显式放行）。"
                       "覆盖率 = 译文中按原形（不分大小写、含单复数）或等价译法"
                       "（NLP→自然语言处理、GPU→显卡、accuracy→准确率等小清单）保留的 (块,术语) 实例占比。"
                       "一致性 = 同一论文同一术语（≥2 块出现）在各块译文中的非缺失呈现形式是否唯一。"
                       "术语抽取是启发式，非人工核对；开发库 terminology 表为空，本指标不依赖术语表。"),
        "db": str(db_path), "docir": str(docir_dir),
        "n_translation_rows": len(rows), "n_no_source": n_no_source, "n_stale_excluded": n_stale,
        "n_blocks_with_terms": n_blocks_with_terms,
        "n_instances": inst_total,
        "coverage_overall": round(inst_kept / inst_total, 4) if inst_total else None,
        "coverage_by_class": {c: {"coverage": round(v[0] / v[1], 4) if v[1] else None,
                                  "kept": v[0], "total": v[1]}
                              for c, v in sorted(by_class.items())},
        "coverage_by_paper": per_paper,
        "consistency_definition": ("同一 (论文, 术语) 在 ≥2 个块出现；一致 = 各块非缺失呈现形式唯一；"
                                   "全缺失的 (论文, 术语) 单独计数，不进一致性分母。"),
        "n_paper_terms_multi_block": len(multi),
        "n_paper_terms_all_missing": all_missing,
        "consistency_overall": (round(consistent / (len(multi) - all_missing), 4)
                                if len(multi) - all_missing else None),
        "top_missing_terms": top_missing,
    }


# ---------------------------------------------------------------------------
# --live：真实翻译管线重译挑战集（调 LLM；主控统一执行，默认关）
# ---------------------------------------------------------------------------

def run_live(gold_path: Path) -> dict:
    from app.translate import _llm_translate, check_fidelity, detect_lang, protect, restore

    gold = json.loads(gold_path.read_text(encoding="utf-8"))
    rows = []
    n_format_bad = 0
    for it in gold.get("items") or []:
        src = it["src"]
        terms = it.get("terms") or []
        target = "en" if detect_lang(src) == "zh" else "zh"
        protected, mapping = protect(src, terms or None)
        try:
            raw = _llm_translate(protected, terms, target_lang=target, mode="academic")
            restored, ok = restore(raw, mapping)
            if not ok:
                n_format_bad += 1
            fid = check_fidelity(src, restored if ok else src, terms or [])
            rows.append({"id": it["id"], "category": it["category"], "format_ok": ok,
                         "translation_head": (restored if ok else raw)[:160],
                         "codes": [w["code"] for w in fid["warnings"]],
                         "fidelity_ok": fid["fidelity_ok"]})
        except Exception as e:  # noqa: BLE001 —— 单条失败不断链，如实记录
            rows.append({"id": it["id"], "category": it["category"], "error": f"{type(e).__name__}: {e}"})
    flagged = sum(1 for r in rows if r.get("codes"))
    return {"n_items": len(rows), "n_format_bad": n_format_bad,
            "n_any_warning": flagged,
            "per_category": {c: {"n": sum(1 for r in rows if r["category"] == c),
                                 "any_warning": sum(1 for r in rows if r["category"] == c and r.get("codes"))}
                             for c in sorted({r["category"] for r in rows})},
            "rows": rows,
            "note": ("真跑口径：挑战集原文经 protect → _llm_translate → restore → check_fidelity "
                     "真实管线重译（逐条 1 次 LLM 调用），看真实模型输出上的告警分布与 format_ok。")}


# ---------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description="V9 收口统一评测（对齐留出集 / 保真挑战集 / 术语一致性）")
    ap.add_argument("--align-goldset",
                    default=str(ROOT / "api" / "scripts" / "goldset_translation_align_holdout.json"))
    ap.add_argument("--challenge-goldset",
                    default=str(ROOT / "api" / "scripts" / "goldset_translation_fidelity_challenge.json"))
    ap.add_argument("--db", default="", help="开发库 scholar.db（只读；第三项需要）")
    ap.add_argument("--docir", default="", help="DocIR 目录（第三项需要）")
    ap.add_argument("--out", required=True)
    ap.add_argument("--live", action="store_true",
                    help="把挑战集原文经真实翻译管线重译后再检（调 LLM，主控统一执行）")
    args = ap.parse_args()

    out = Path(args.out)
    if args.live:
        # 真跑走隔离库（同 eval_gold）：protect → hit_terms 要读术语表，库与文档用副本；
        # 必须在任何 app 模块导入之前就位（下面三项都是调用时才 import app）
        import eval_gold
        iso = eval_gold._setup_isolation(out.parent / "_live_isolated")
    else:
        iso = None

    report: dict = {"created": "2026-12-26", "label_note": "两份金标均为 agent 构造的合成数据（见各 goldset 的 label_source）"}
    if iso:
        report["isolated_dir"] = str(iso)
    report["align_holdout"] = eval_align_holdout(Path(args.align_goldset))
    report["fidelity_challenge"] = eval_fidelity_challenge(Path(args.challenge_goldset))
    if args.db and args.docir:
        report["term_consistency"] = eval_term_consistency(args.db, args.docir)
    else:
        report["term_consistency"] = {"status": "skipped",
                                      "note": "需要 --db 与 --docir（开发库 939 条译文所在库）"}
    report["live"] = (run_live(Path(args.challenge_goldset)) if args.live
                      else {"status": "not_run",
                            "note": "真实模型重译挑战集需要调 LLM：由主控加 --live 统一执行，本轮未跑"})

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")

    a = report["align_holdout"]
    f = report["fidelity_challenge"]
    print(f"[对齐留出集] {a['n_blocks']} 块 / {a['n_ref_pairs']} 句对 · 句对级 "
          f"P {a['unit_pair_micro']['precision']} / R {a['unit_pair_micro']['recall']} / F1 {a['unit_pair_micro']['f1']}"
          f" · 块级全对 {a['block_exact_rate']} · 切分一致(英/中/双) "
          f"{a['segmentation_agreement']['src']}/{a['segmentation_agreement']['dst']}/{a['segmentation_agreement']['both']}"
          f" · 漏译句检出 {a['omission_detection']['found_in_unmatched_src']}/{a['omission_detection']['n_omitted_sentences']}")
    for c, v in a["per_category_micro"].items():
        print(f"    {c}: P {v['precision']} / R {v['recall']} / F1 {v['f1']} (tp {v['tp']} fp {v['fp']} fn {v['fn']})")
    s = f["in_scope"]
    print(f"[保真挑战集] 范围内 P {s['precision']} / R {s['recall']} / F1 {s['f1']} (tp {s['tp']} fp {s['fp']} fn {s['fn']})")
    for c, v in f["per_category"].items():
        print(f"    {c}: 告警命中 {v['hit']}/{v['n_flag']} · 误报 {len(v['false_alarm'])}/{v['n_clean']}"
              f" · 码 {v['codes_on_flag'] or '-'}")
    for c, v in f["out_of_scope"].items():
        print(f"    [能力外] {c}: 检出 {v['detected']}/{v['n']}（规则法检不出，缺口）")
    t = report["term_consistency"]
    if t.get("status") != "skipped":
        print(f"[术语一致性] {t['n_translation_rows']} 条译文（失效行剔除 {t['n_stale_excluded']}）· "
              f"实例 {t['n_instances']} · 覆盖率 {t['coverage_overall']} · 跨块一致率 {t['consistency_overall']}")
        for c, v in t["coverage_by_class"].items():
            print(f"    {c}: 覆盖 {v['coverage']} ({v['kept']}/{v['total']})")
    else:
        print("[术语一致性] 跳过（缺 --db/--docir）")
    print(f"[真跑] {report['live'].get('status', 'done')}")
    print(f"已写出 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
