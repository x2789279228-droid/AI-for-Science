"""重排 A/B 评测（方案 §三 第 1 步 + 评审 F2）：把重排变成可度量的环节。

现有评测的确定性指标只调 hybrid_search（重排不执行）——换重排模型在现有门禁上
零变化。本工具把「hybrid 候选 → 逐配置重排 → 排序质量」放到同一把尺子下：

- 题池：goldset_47q.json 的 questions 字段 + eval_gold 内置 15 题（import 复用，
  按题面去重）；金标匹配复用 eval_gold._strict_hit。
- 候选（评审 F2.1）：每题 hybrid_search top-`--depth`（默认 10，对齐生产每步
  深度）；对照与重排使用**同一份候选 id 列表**（脚本内断言）——此前候选取
  top-20 而对照/融合基线取 top-10，两组数字不在同一深度。20 作为次级口径：
  --depth 20 另跑一轮。
- 配置矩阵：模型 × {章节前缀 开/关} × {截断 600/1200}，外加不重排对照。
  模型列表按实际供应商探测（--models 可覆盖）——方案 §六：型号列表必须对照
  实际端点。
- 指标：Recall@5 / 严格命中@5（及 @10 参照）/ MRR@5 / nDCG@10 + 每次调用
  p50/p95 延迟、失败数、超时数。
- 配对统计（评审 F2.2）：每个候选对不重排对照的胜/负/平、符号检验 p 值、
  倒数排名差均值与 95% 置信区间；p ≥ 0.05 输出「差异不显著」。
- 失败处理（评审 F2.3）：429/5xx 指数退避重试；最终失败条目计数并**从指标
  分母剔除**（此前静默按融合序计分，掩盖失败）。
- 融合侧扫描（只扫参数、不加开关）：RRF k × dense 通道权重；summary_rrf_weight
  开关候选一并扫描（kind=summary 概览块融合后降权——方案 §三.3）。
- 决策：按方案 §三.4 预先写死的规则给出建议（并列保留现模型）；开关判定
  （评审 F2.4）前缀与截断长度**分开比较**（此前截断档把前缀状态混在一起）、
  取最优 MRR、enable 如实写入。

用法：cd api && ./.venv/Scripts/python scripts/eval_rerank_ab.py \
        --out ../docs/acceptance/<轮次>/rerank_ab.json
可选：--limit N（题池前 N 题冒烟）/ --models a,b / --depth 20 / --skip-fusion-sweep / --skip-rerank
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import eval_gold

# 429/5xx 退避重试（评审 F2.3）：最多 2 次重试，指数退避
_RETRY_DELAYS_S = (2.0, 6.0)
# 可重试错误（复检中5）：httpx 的 HTTPStatusError 文案是「Server error '500 Internal
# Server Error' for url …」——状态码不带括号，此前只匹配 \(5\d\d\) 导致 5xx 实际不重试。
# \b\d{3}\b 限定三位数字（不会误吞 5000/1450 这类数字），429/5xx/超时/连接中断可重试。
_TRANSIENT = re.compile(r"\b(?:429|5\d\d)\b|Timeout|timed out|RemoteProtocol|ConnectError|ReadError|WriteError",
                        re.IGNORECASE)

# ---------- 题池 ----------

def load_pool() -> list[dict]:
    """goldset questions（accepted）+ eval_gold 内置 15 题；按题面精确去重。"""
    raw = json.loads((Path(__file__).parent / "goldset_47q.json").read_text(encoding="utf-8"))
    pool: list[dict] = []
    for q, golds in raw.get("questions", []):
        pool.append({"q": q, "golds": tuple(golds), "src": "goldset_47q"})
    for q, golds in eval_gold._EN_FACTS:
        pool.append({"q": q, "golds": tuple(golds), "src": "eval_gold_en"})
    for q, gold in eval_gold._ZH_FACTS:
        pool.append({"q": q, "golds": (gold,), "src": "eval_gold_zh"})
    seen: set[str] = set()
    out: list[dict] = []
    dropped = 0
    for item in pool:
        if item["q"] in seen:
            dropped += 1
            continue
        seen.add(item["q"])
        out.append(item)
    out.append({"_pool_meta": {"goldset_accepted": len(raw.get("questions", [])),
                               "goldset_rejected": len(raw.get("rejected", [])),
                               "eval_gold_builtin": 15, "duplicates_dropped": dropped,
                               "pool_size": len(out)}})
    return out


# ---------- 指标（与 eval_gold.retrieval_metrics 同口径） ----------

def _wide_hit(golds: tuple[str, ...], text: str) -> bool:
    t = (text or "").lower()
    return any(g.lower() in t for g in golds)


def score_ranking(golds: tuple[str, ...], hits: list[dict]) -> dict:
    """对一段排序（前 10）算 Recall@5 / 严格@5·@10 / MRR@5 / nDCG@10。"""
    top5, top10 = hits[:5], hits[:10]
    hit5 = any(_wide_hit(golds, h.get("text") or "") for h in top5)
    strict5 = any(eval_gold._strict_hit(golds, h.get("text") or "") for h in top5)
    strict10 = any(eval_gold._strict_hit(golds, h.get("text") or "") for h in top10)
    rank5 = next((i + 1 for i, h in enumerate(top5) if _wide_hit(golds, h.get("text") or "")), 0)
    rels = [1.0 if _wide_hit(golds, h.get("text") or "") else 0.0 for h in top10]
    ideal = sorted(rels, reverse=True)
    dcg = sum(rel / (i + 1 if i else 1) ** 0.5 for i, rel in enumerate(rels))
    idcg = sum(rel / (i + 1 if i else 1) ** 0.5 for i, rel in enumerate(ideal)) or 1.0
    return {"hit5": hit5, "strict5": strict5, "strict10": strict10,
            "rr5": 1.0 / rank5 if rank5 else 0.0, "ndcg10": dcg / idcg}


def _agg(rows: list[dict]) -> dict:
    n = len(rows)
    return {"n": n,   # 评审 F2.3：指标分母 = 成功条目数（失败已剔除并如实计数）
            "recall_at5": round(sum(r["hit5"] for r in rows) / n, 3) if n else 0.0,
            "strict_at5": round(sum(r["strict5"] for r in rows) / n, 3) if n else 0.0,
            "strict_at10": round(sum(r["strict10"] for r in rows) / n, 3) if n else 0.0,
            "mrr_at5": round(sum(r["rr5"] for r in rows) / n, 3) if n else 0.0,
            "ndcg_at10": round(sum(r["ndcg10"] for r in rows) / n, 3) if n else 0.0}


def _pct(sorted_ms: list[float], p: float) -> float:
    if not sorted_ms:
        return 0.0
    k = (len(sorted_ms) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(sorted_ms) - 1)
    return round(sorted_ms[lo] + (sorted_ms[hi] - sorted_ms[lo]) * (k - lo), 1)


def _rerank_with_retry(q: str, cand: list[dict], *, model: str | None,
                       documents: list[str] | None, top_k: int,
                       failed: list[dict]) -> list[dict] | None:
    """重排调用 + 429/5xx/超时指数退避重试（评审 F2.3）。最终失败：计入 failed
    清单（如实报告）并返回 None——由调用方把该题**从指标分母剔除**，不再静默
    按融合序计分。"""
    from app.rag import indexing
    err = ""
    for attempt in range(len(_RETRY_DELAYS_S) + 1):
        # 每次调用前清掉上一题的残留错误：rerank_hits 的部分返回路径（未配置 key /
        # 无候选 / 对齐检查拒绝）不写 _RERANK_LAST_ERROR，残留的旧 5xx 文案会把
        # 非瞬时失败误判成可重试 → 无谓退避 + 错误的失败归因
        indexing.rerank._RERANK_LAST_ERROR = ""
        out = indexing.rerank_hits(q, cand, top_k=top_k, model=model,
                                   documents=documents)
        if out is not None:
            return out
        err = indexing.rerank._RERANK_LAST_ERROR or ""
        if not err:
            # 无错误信息 = 非瞬时失败（未配置 key / 无候选 / 结果为空）：重试无意义
            err = "rerank 返回 None 且无错误信息（非瞬时失败，不重试）"
            break
        transient = bool(_TRANSIENT.search(err))
        if attempt < len(_RETRY_DELAYS_S) and transient:
            delay = _RETRY_DELAYS_S[attempt]
            print(f"    [重试 {attempt + 1}] {q[:40]} {err[:80]} → {delay}s 后重试")
            time.sleep(delay)
            continue
        break
    failed.append({"q": q, "error": err[:200]})
    return None


def paired_stats(rr_cand: list[float], rr_base: list[float]) -> dict:
    """配对统计（评审 F2.2）：胜/负/平、符号检验 p（双侧，纯 math 实现）、
    倒数排名差均值与 95% 置信区间（正态近似）。

    复检中4：样本为空（无共同题）→ p=None 且如实标注「无配对证据」——
    此前空样本算出 p=1.0 被当「差异不显著」的证据引用，是不成立的。
    非空但无不一致对（全平）→ p=1.0（符号检验在 0 个不一致对时的正确值）。"""
    diffs = [a - b for a, b in zip(rr_cand, rr_base)]
    if not diffs:
        return {"n": 0, "wins": 0, "losses": 0, "ties": 0, "sign_test_p": None,
                "rr_diff_mean": None, "rr_diff_ci95": None,
                "significant": False, "note": "样本为空，无配对证据（不能引用 p 值）"}
    wins = sum(1 for d in diffs if d > 0)
    losses = sum(1 for d in diffs if d < 0)
    ties = sum(1 for d in diffs if d == 0)
    n = wins + losses
    if n == 0:
        p_value = 1.0
    else:
        tail = sum(math.comb(n, k) for k in range(min(wins, losses) + 1)) / 2 ** n
        p_value = min(1.0, 2 * tail)
    mean = sum(diffs) / len(diffs)
    if len(diffs) > 1:
        var = sum((d - mean) ** 2 for d in diffs) / (len(diffs) - 1)
        half = 1.96 * math.sqrt(var) / math.sqrt(len(diffs))
    else:
        half = 0.0
    return {"n": len(diffs), "wins": wins, "losses": losses, "ties": ties,
            "sign_test_p": round(p_value, 4),
            "rr_diff_mean": round(mean, 4),
            "rr_diff_ci95": [round(mean - half, 4), round(mean + half, 4)],
            "significant": p_value < 0.05,
            "note": "" if p_value < 0.05 else "差异不显著（p ≥ 0.05）"}


# ---------- 重排配置矩阵 ----------

def _default_models(base_url: str, current: str) -> list[str]:
    """按实际端点给候选型号（方案 §六：必须对照供应商支持情况）。"""
    if "siliconflow" in base_url:
        extras = ["Qwen/Qwen3-Reranker-0.6B", "Qwen/Qwen3-Reranker-4B"]
    elif "bigmodel" in base_url:
        extras = ["rerank-pro"]
    else:
        extras = []
    return [current] + [m for m in extras if m != current]


def _classify_failure() -> str:
    from app.rag import indexing
    err = indexing._RERANK_LAST_ERROR or ""
    return "timeout" if re.search(r"Timeout|timed out", err, re.IGNORECASE) else "error"


def run_rerank_sweep(pool: list[dict], paper_id: str, models: list[str],
                     title_of: dict[str, str], depth: int = 10) -> tuple[list[dict], dict[str, list[dict]], dict[str, str]]:
    """逐配置重排 + 不重排对照（评审 F2.1：候选与对照同一深度同一份 id 列表）。

    失败条目从指标分母剔除并如实计数（评审 F2.3）；每个候选输出对不重排对照的
    配对统计块（评审 F2.2）。"""
    from app.rag import indexing

    hits_by_q: dict[str, list[dict]] = {}
    for item in pool:
        q = item["q"]
        res = indexing.hybrid_search([paper_id], q, top_k=depth)
        hits_by_q[q] = res.get("hits", [])
        print(f"  [候选] {len(hits_by_q[q]):>2} 块  {q[:56]}")

    # 型号探测：1 次小调用，不支持的型号如实记入报告后跳过
    usable: list[str] = []
    probe: dict[str, str] = {}
    for m in models:
        out = indexing.rerank_hits("probe", [{"text": "a b c"}, {"text": "d e f"}],
                                   top_k=1, model=m)
        if out is not None:
            usable.append(m)
            probe[m] = "ok"
        else:
            probe[m] = indexing._RERANK_LAST_ERROR or "unavailable"
        print(f"  [探测] {m}: {probe[m][:80]}")

    # 不重排对照：hybrid 融合序直接截断（与重排同一份候选、同一深度）
    control_rows = {item["q"]: {**score_ranking(item["golds"], hits_by_q[item["q"]][:depth]),
                                "q": item["q"]}
                    for item in pool}
    configs: list[dict] = [{
        "id": "no_rerank", "model": None, "doc_context": None, "doc_chars": None,
        "depth": depth, "metrics": _agg(list(control_rows.values())),
        "per_question": [control_rows[item["q"]] for item in pool],
        "latency_ms": {"calls": 0, "failures": 0, "timeouts": 0,
                       "p50": 0.0, "p95": 0.0, "mean": 0.0}}]

    for m in usable:
        for ctx in (False, True):
            for chars in (600, 1200):
                ms: list[float] = []
                fails = timeouts = 0
                failed: list[dict] = []
                rows: list[dict] = []
                rr_by_q: dict[str, float] = {}
                for item in pool:
                    q, cand = item["q"], hits_by_q[item["q"]]
                    docs = indexing.build_rerank_docs(cand, chars=chars, with_context=ctx,
                                                      title_of=title_of)
                    t0 = time.perf_counter()
                    out = _rerank_with_retry(q, cand, model=m, documents=docs,
                                             top_k=depth, failed=failed)
                    dt = (time.perf_counter() - t0) * 1000
                    ms.append(dt)
                    if out is None:
                        fails += 1
                        timeouts += _classify_failure() == "timeout"
                        continue    # 失败条目不进指标（分母剔除，如实计数）
                    # 评审 F2.1 断言：重排输出必须来自与对照同一份候选 id 列表
                    cand_ids = {h["chunk_id"] for h in cand}
                    assert all(h["chunk_id"] in cand_ids for h in out), \
                        "重排结果出现了候选列表之外的 chunk（对照与重排不同源）"
                    rr = score_ranking(item["golds"], out)
                    rr["q"] = q   # 配对统计按题面对齐（失败剔除后仍可对齐）
                    rows.append(rr)
                    rr_by_q[q] = rr["rr5"]
                s = sorted(ms)
                # 配对统计（评审 F2.2）：对不重排对照，只取两侧都成功的题
                paired_qs = [item["q"] for item in pool
                             if item["q"] in rr_by_q and item["q"] in control_rows]
                paired = paired_stats([rr_by_q[q] for q in paired_qs],
                                      [control_rows[q]["rr5"] for q in paired_qs])
                configs.append({
                    "id": f"rerank::{m}::ctx={'on' if ctx else 'off'}::chars={chars}",
                    "model": m, "doc_context": ctx, "doc_chars": chars,
                    "depth": depth,
                    "metrics": _agg(rows), "per_question": rows,
                    "latency_ms": {"calls": len(ms), "failures": fails, "timeouts": timeouts,
                                   "p50": _pct(s, 0.5), "p95": _pct(s, 0.95),
                                   "mean": round(sum(s) / len(s), 1) if s else 0.0},
                    "failures_detail": failed,
                    "paired": paired,
                })
                c = configs[-1]
                print(f"  [配置] {c['id']}: mrr@5={c['metrics']['mrr_at5']} "
                      f"r@5={c['metrics']['recall_at5']} strict@5={c['metrics']['strict_at5']} "
                      f"p95={c['latency_ms']['p95']}ms fail={fails} "
                      f"(n={c['metrics'].get('n', len(rows))}) "
                      f"vs对照 w/l/t={paired['wins']}/{paired['losses']}/{paired['ties']} "
                      f"p={paired['sign_test_p']}{(' · ' + paired['note']) if paired['note'] else ''}")
    # 对照块也补 paired（对自身 = 全平，p=1 差异不显著）
    configs[0]["paired"] = paired_stats(
        [control_rows[item["q"]]["rr5"] for item in pool],
        [control_rows[item["q"]]["rr5"] for item in pool])
    return configs, hits_by_q, probe


# ---------- 融合侧扫描（RRF k / dense 权重 / summary 降权） ----------

def run_fusion_sweep(pool: list[dict], paper_id: str, depth: int = 10) -> list[dict]:
    from app.rag import indexing

    grid = ([{"rrf_k": k, "dense_weight": w, "summary_weight": 1.0}
             for k in (20, 60, 120) for w in (0.5, 1.0, 2.0)]
            + [{"rrf_k": 60, "dense_weight": 1.0, "summary_weight": sw}
               for sw in (0.0, 0.25, 0.5)])
    out: list[dict] = []
    for g in grid:
        rows = []
        for item in pool:
            res = indexing.hybrid_search([paper_id], item["q"], top_k=depth,
                                         rrf_k=g["rrf_k"],
                                         dense_weight=g["dense_weight"],
                                         summary_weight=g["summary_weight"])
            rows.append({**score_ranking(item["golds"], res.get("hits", [])), "q": item["q"]})
        rec = {"id": (f"fusion::k={g['rrf_k']}::dw={g['dense_weight']}"
                      f"::sw={g['summary_weight']}"), **g, "metrics": _agg(rows),
               "per_question": rows}
        out.append(rec)
        print(f"  [融合] {rec['id']}: mrr@5={rec['metrics']['mrr_at5']} "
              f"r@5={rec['metrics']['recall_at5']}")
    return out


# ---------- 决策（方案 §三.4 规则预先写死） ----------

def decide(configs: list[dict]) -> dict:
    """采纳条件：Recall@5 与严格命中不低于基线、MRR@5 绝对提升 ≥0.03、
    p95 延迟 ≤ 基线 1.5 倍、零超时；并列保留基线（现模型）。"""
    base = next((c for c in configs if c["id"] == "no_rerank"), None)
    cur = next((c for c in configs if c["model"] and c["doc_context"] is False
                and c["doc_chars"] == 1200), None)
    if cur is None or base is None:
        return {"adopted": None, "reason": "基线配置缺失"}
    bm, bp = cur["metrics"], cur["latency_ms"]
    rows = []
    adopted, reason = cur["id"], "现模型默认参数即基线（无更优候选）"
    for c in configs:
        if c["id"] in ("no_rerank", cur["id"]) or not c["model"]:
            continue
        m, lat = c["metrics"], c["latency_ms"]
        meets = {
            "recall_at5>=base": m["recall_at5"] >= bm["recall_at5"],
            "strict_at5>=base": m["strict_at5"] >= bm["strict_at5"],
            "mrr_gain>=0.03": round(m["mrr_at5"] - bm["mrr_at5"], 3) >= 0.03,
            "p95<=1.5x": lat["p95"] <= bp["p95"] * 1.5,
            "zero_timeout": lat["timeouts"] == 0,
        }
        rows.append({"id": c["id"], "meets": meets, "all": all(meets.values()),
                     "mrr_delta": round(m["mrr_at5"] - bm["mrr_at5"], 3),
                     "ndcg_delta": round(m["ndcg_at10"] - bm["ndcg_at10"], 3)})
        if (all(meets.values()) and m["mrr_at5"] > bm["mrr_at5"]
                and (adopted == cur["id"]
                     or m["mrr_at5"] > next(x["metrics"]["mrr_at5"]
                                            for x in configs if x["id"] == adopted))):
            # 并列（MRR 相同）保留基线；否则取 MRR 最高者
            adopted, reason = c["id"], "满足全部采纳条件（方案 §三.4）"
    return {"baseline": cur["id"], "no_rerank_control": base["id"],
            "adopted": adopted, "reason": reason, "candidates": rows}


def decide_switches(configs: list[dict], fusion: list[dict], current_model: str,
                    min_gain: float = 0.03) -> dict:
    """开关候选生效判定（默认全部保持关闭，除非同模型内显著更优）。

    评审 F2.4：前缀与截断长度**分开比较**——前缀档只在截断 1200（生产口径）下
    判定，截断档只在前缀关（生产口径）下判定，避免互相混入对方的收益。
    评审 F2.3：enable 要求候选对**基线配置**的配对符号检验显著（p < 0.05）——
    未开启时也如实记录最优候选的配对证据（「差异不显著」要有数字支撑）。
    采纳配置取指标条件满足者中 MRR@5 最优的一个，enable/proposed_value 如实写入。
    enable 还要求 MRR@5 绝对提升 ≥ min_gain（默认 0.03，与方案 §三.4 的有效性门槛
    同值——此前该门槛只在重排型号的 decide() 里，开关判定未落代码而文档已引用）。
    summary_rrf_weight 同口径（对照 k=60/dw=1.0/sw=1.0 的融合基线）。"""
    cur_model_cfgs = [c for c in configs if c["model"] == current_model]
    base = next((c for c in cur_model_cfgs if c["doc_context"] is False
                 and c["doc_chars"] == 1200), None)
    out: dict[str, dict] = {}
    if base:
        bm = base["metrics"]
        base_rr = {r["q"]: r["rr5"] for r in base.get("per_question", []) if "q" in r}

        def _paired_vs_base(c: dict) -> dict:
            rr = {r["q"]: r["rr5"] for r in c.get("per_question", []) if "q" in r}
            common = [q for q in rr if q in base_rr]
            return paired_stats([rr[q] for q in common], [base_rr[q] for q in common])

        def _verdict(cands: list[dict]) -> dict:
            """指标条件（MRR@5 严格提升且 r@5/strict@5 不降）满足者中取最优 MRR；
            enable 还要求配对显著。未开启时记录最优候选与其配对证据。"""
            best = max(cands, key=lambda c: c["metrics"]["mrr_at5"], default=None)
            if best is None:
                return {"enable": False, "config_id": None,
                        "evidence": bm["mrr_at5"], "baseline_mrr": bm["mrr_at5"]}
            paired = _paired_vs_base(best)
            gain = round(best["metrics"]["mrr_at5"] - bm["mrr_at5"], 3)
            enough = gain >= min_gain
            return {"enable": bool(paired["significant"]) and enough,
                    "config_id": best["id"],
                    "evidence": best["metrics"]["mrr_at5"],
                    "baseline_mrr": bm["mrr_at5"],
                    "mrr_gain": gain,
                    "min_gain": min_gain,
                    "paired_vs_baseline": paired,
                    "note": "" if (paired["significant"] and enough)
                            else (f"最优候选 {best['id']} MRR +{gain}"
                                  + ("" if enough else f" 低于 {min_gain} 有效性门槛")
                                  + ("" if paired["significant"]
                                     else f"，配对 {paired['note']}")
                                  + "，保持默认")}

        # 前缀开关：只在生产截断（1200）档内比较；截断开关：只在前缀关档内比较
        ctx_cands = [c for c in cur_model_cfgs
                     if c["doc_context"] and c["doc_chars"] == 1200
                     and c["metrics"]["mrr_at5"] > bm["mrr_at5"]
                     and c["metrics"]["recall_at5"] >= bm["recall_at5"]
                     and c["metrics"]["strict_at5"] >= bm["strict_at5"]]
        out["rerank_doc_context"] = _verdict(ctx_cands)
        chars_cands = [c for c in cur_model_cfgs
                       if c["doc_context"] is False and c["doc_chars"] == 600
                       and c["metrics"]["mrr_at5"] > bm["mrr_at5"]
                       and c["metrics"]["recall_at5"] >= bm["recall_at5"]
                       and c["metrics"]["strict_at5"] >= bm["strict_at5"]]
        v = _verdict(chars_cands)
        v["proposed_value"] = 600
        out["rerank_doc_chars"] = v
    fb = next((g for g in fusion if g["rrf_k"] == 60 and g["dense_weight"] == 1.0
               and g["summary_weight"] == 1.0), None)
    if fb:
        fm = fb["metrics"]
        fb_rr = {r["q"]: r["rr5"] for r in fb.get("per_question", []) if "q" in r}

        def _sw_paired(g: dict) -> dict:
            rr = {r["q"]: r["rr5"] for r in g.get("per_question", []) if "q" in r}
            common = [q for q in rr if q in fb_rr]
            return paired_stats([rr[q] for q in common], [fb_rr[q] for q in common])

        sw_cands = [g for g in fusion if g["summary_weight"] < 1.0
                    and g["rrf_k"] == 60 and g["dense_weight"] == 1.0
                    and g["metrics"]["mrr_at5"] > fm["mrr_at5"]
                    and g["metrics"]["recall_at5"] >= fm["recall_at5"]
                    and g["metrics"]["strict_at5"] >= fm["strict_at5"]]
        best_sw = max(sw_cands, key=lambda g: g["metrics"]["mrr_at5"], default=None)
        if best_sw is None:
            out["summary_rrf_weight"] = {"enable": False, "config_id": None,
                                         "proposed_value": None,
                                         "evidence": fm["mrr_at5"],
                                         "baseline_mrr": fm["mrr_at5"]}
        else:
            paired = _sw_paired(best_sw)
            gain = round(best_sw["metrics"]["mrr_at5"] - fm["mrr_at5"], 3)
            enough = gain >= min_gain
            out["summary_rrf_weight"] = {
                "enable": bool(paired["significant"]) and enough,
                "config_id": best_sw["id"],
                "proposed_value": best_sw["summary_weight"],
                "evidence": best_sw["metrics"]["mrr_at5"],
                "baseline_mrr": fm["mrr_at5"],
                "mrr_gain": gain,
                "min_gain": min_gain,
                "paired_vs_baseline": paired,
                "note": "" if (paired["significant"] and enough)
                        else (f"最优档 sw={best_sw['summary_weight']} MRR +{gain}"
                              + ("" if enough else f" 低于 {min_gain} 有效性门槛")
                              + ("" if paired["significant"]
                                 else f"，配对 {paired['note']}")
                              + "，保持默认")}
    out["_rule"] = (f"同模型/同融合基线下 MRR@5 绝对提升 ≥ {min_gain}、Recall@5 与严格@5 不降、"
                    "且对基线配置的配对符号检验显著（p < 0.05）才打开；"
                    "前缀与截断分开比较、取最优 MRR 档（评审 F2.3/F2.4）；"
                    "否则保持默认（方案 §三.3「A/B 证明有效才打开」）")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="重排 A/B 评测（hybrid top-20 候选逐配置重排）")
    ap.add_argument("--out", default="", help="报告 JSON 路径（docs/acceptance/<轮次>/rerank_ab.json）")
    ap.add_argument("--paper", default="")
    ap.add_argument("--models", default="", help="逗号分隔候选型号（默认按端点探测）")
    ap.add_argument("--limit", type=int, default=0, help="题池前 N 题（冒烟用）")
    ap.add_argument("--depth", type=int, default=10,
                    help="候选深度（评审 F2.1：默认 10 对齐生产每步深度；20 为次级口径另跑）")
    ap.add_argument("--skip-fusion-sweep", action="store_true")
    ap.add_argument("--skip-rerank", action="store_true", help="只跑融合侧扫描")
    ap.add_argument("--switch-min-gain", type=float, default=0.03,
                    help="开关生效的 MRR@5 绝对提升门槛（默认 0.03，与方案 §三.4 有效性门槛同值）")
    args = ap.parse_args()

    from app import db
    from app.config import settings

    db.init_db()
    paper_id = args.paper or eval_gold.pick_paper()
    pool_all = load_pool()
    meta = pool_all.pop()["_pool_meta"]
    pool = pool_all[:args.limit] if args.limit else pool_all
    print(f"题池 {len(pool)} 题（{meta}）")

    title_of = {r["id"]: (r["title"] or "") for r in db.query("SELECT id, title FROM papers")}

    report: dict = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "paper_id": paper_id,
                    "pool_meta": meta, "pool_used": len(pool), "depth": args.depth,
                    "rerank_base_url": settings.rerank_base_url,
                    "rerank_model_current": settings.rerank_model,
                    "embedding_model": settings.embedding_model}

    configs: list[dict] = []
    if not args.skip_rerank:
        models = ([m.strip() for m in args.models.split(",") if m.strip()]
                  or _default_models(settings.rerank_base_url, settings.rerank_model))
        print(f"重排候选型号：{models} · 候选深度 {args.depth}")
        configs, _, probe = run_rerank_sweep(pool, paper_id, models, title_of,
                                             depth=args.depth)
        report["rerank_configs"] = configs
        report["model_probe"] = probe   # 型号可用性对照实际供应商（方案 §六）
        report["decision"] = decide(configs)

    fusion: list[dict] = []
    if not args.skip_fusion_sweep:
        print(f"融合侧扫描（RRF k / dense 权重 / summary 降权 · 深度 {args.depth}）…")
        fusion = run_fusion_sweep(pool, paper_id, depth=args.depth)
        report["fusion_sweep"] = fusion

    if configs:
        report["switch_min_gain"] = args.switch_min_gain
        report["switch_verdicts"] = decide_switches(
            configs, fusion, settings.rerank_model, min_gain=args.switch_min_gain)

    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已写出：{out}")
    # 已知限制（评审整改 F3 登记）：缓存都在 API 进程内——进程外回填/重建后，运行中的
    # API 要等缓存过期才反映新数据（年份/图谱缓存 TTL 300s、向量矩阵缓存 TTL 120s；
    # 引用含金量缓存 TTL 600s）。
    print("提示：若在服务运行期间做过进程外回填/重建，年份/图谱缓存（TTL 300s）与"
          "矩阵缓存（TTL 120s）最多 300 秒后才反映新数据；需要立即生效请重启 API。")
    if report.get("decision"):
        d = report["decision"]
        print(f"\n== 重排决策 ==\n  基线 {d.get('baseline', '（缺失）')}\n"
              f"  采纳 {d.get('adopted')}（{d.get('reason', '')}）")
        # 评审 F2.3：结论文字与配对统计一致——现模型 vs 不重排对照的显著性如实陈述；
        # 样本为空（p=None）时不得印成「差异不显著」
        cur_cfg = next((c for c in configs if c["id"] == d.get("baseline")), None)
        if cur_cfg and cur_cfg.get("paired"):
            p = cur_cfg["paired"]
            if p.get("sign_test_p") is None:
                verdict = "无配对证据（样本为空）"
            else:
                verdict = "显著" if p["significant"] else "差异不显著"
            print(f"  现模型 vs 不重排对照：胜/负/平 {p['wins']}/{p['losses']}/{p['ties']}"
                  f" · 符号检验 p={p['sign_test_p']} → {verdict}"
                  f" · RR差均值 {p['rr_diff_mean']}（95% CI {p['rr_diff_ci95']}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
