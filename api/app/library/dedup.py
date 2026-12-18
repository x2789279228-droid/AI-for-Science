"""内容级语义去重（R3 自 jobs.py 逐字迁出）：blocking → 精判 → 三态决策。

可 patch 缝合点：`_llm_judge_pair` 经 jobs facade 运行时解析
（test_m1_dedup_upgrade 在 jobs 名上打桩，语义不变）。`_dedup_lock` 是 upload
与去重扫描的 TOCTOU 串行化原语（upload.py 亦从此导入）。"""
from __future__ import annotations

import json
import math
import threading

from .. import cache, db
from ..config import settings
from ..log import logger
from ..rag import fingerprint, indexing
from ..textutil import split_arxiv as _split_arxiv
from .families import _FINAL_ALERT_STATUSES, rebuild_families
from .versions import _norm_doi, _ver_int

# TOCTOU 防线一：上传插入 + 去重扫描串行化（并发上传 v7/v1 时后完成方在锁内重查必见先完成方）
_dedup_lock = threading.Lock()

# 综合分权重（9 层方案 L2-L6）：8 特征线性加权 + 缺失分量按剩余权重归一化——
# 缺失是「无证据」，不是 0 分。identifier 不进加权（走旗标/抬底逻辑）；llm 由灰区复核
# 单独处理；终值由 scripts/calibrate_dedup.py 的消融表与 LR 学习权重复核。
_WEIGHTS = {"vector": 0.30, "title": 0.20, "author": 0.10, "minhash": 0.20,
            "rerank": 0.10, "ngram": 0.05, "containment": 0.05, "year": 0.05}


def _authors_of(paper_row) -> list:
    try:
        arr = json.loads(paper_row["authors_json"] or "[]")
        return arr if isinstance(arr, list) else []
    except Exception:  # noqa: BLE001
        return []


def _rerank_pair(row_a, row_b) -> float | None:
    """cross-encoder 精判（L6）：bge-reranker 对 (title+abstract) 成对打分（0~1）。
    复用 indexing.rerank_hits（截断/超时/失败返 None 齐备），零新增基础设施；
    无 key / 失败 → None（分量缺失走权重归一化，与 vector 同机制）。"""
    if not indexing.rerank_available():
        return None

    def _txt(r) -> str:
        return f"{r['title'] or ''}\n{(r['abstract'] or '')[:800]}".strip()

    q, d = _txt(row_a), _txt(row_b)
    if not q or not d:
        return None
    hits = indexing.rerank_hits(q, [{"text": d}], top_k=1)
    if not hits:
        return None
    try:
        return max(0.0, min(1.0, float(hits[0]["rerank"])))
    except (KeyError, TypeError, ValueError):
        return None


def _llm_judge_pair(row_a, row_b) -> dict | None:
    """LLM 判重（L7）：成对判断「同一论文的不同版本/重复入库」vs「仅主题相似」。
    结构化输出 DedupVerdict（same_family/confidence/reason）；端点不可用或校验
    失败 → None（调用方降级，不影响规则分）。prompt 版本化落 qa_logs 审计。"""
    from ..llm import client
    from ..llm.schemas import DedupVerdict

    if not client.available():
        return None

    def _fmt(r) -> str:
        names = ", ".join((a.get("name", "") if isinstance(a, dict) else str(a))
                          for a in _authors_of(r)) or "未知"
        return (f"标题：{r['title'] or '未知'}\n"
                f"摘要：{(r['abstract'] or '未知')[:800]}\n"
                f"作者：{names}\n年份：{r['pub_year'] or '未知'}\n"
                f"DOI：{r['doi'] or '未知'}\narXiv：{r['arxiv_id'] or '未知'}")

    messages = [
        {"role": "system", "content": (
            "你是学术文献判重助手。判断两篇论文是否为「同一篇论文的不同版本或重复入库」"
            "（same_family=true），而非仅主题相似的不同论文。判同族依据：标题实质相同、"
            "权威 id（DOI/arXiv）相同、作者团队一致、摘要核心工作一致。"
            "主题相近但研究工作不同 → same_family=false。只输出 JSON。")},
        {"role": "user", "content": f"论文 A：\n{_fmt(row_a)}\n\n论文 B：\n{_fmt(row_b)}"},
    ]
    return client.chat_json_validated(messages, DedupVerdict, module="dedup_judge",
                                      prompt_version="dedup-judge-v1", max_tokens=256)


def _score_pair(new, old, rerank_budget: list[int] | None = None,
                disable: set[str] | None = None) -> tuple[float, dict]:
    """两篇论文的同族综合分（0~1）+ 各分量 breakdown；数据缺失的分量按权重归一化。

    rerank_budget：形如 [剩余额度] 的可变计数（每次扫描共享，防 cross-encoder 放量）；
    disable：标定消融用——把指定分量视为缺失（不进 avail；确定性同源抬底不受影响）。
    """
    off = disable or set()
    base_new, _ = _split_arxiv(new["arxiv_id"] or "")
    base_old, _ = _split_arxiv(old["arxiv_id"] or "")
    same_family = bool(new["family_id"]) and new["family_id"] == old["family_id"]
    same_arxiv = bool(base_new) and base_new == base_old
    doi_new, doi_old = _norm_doi(new["doi"]), _norm_doi(old["doi"])
    same_doi = bool(doi_new) and doi_new == doi_old
    t_sim = fingerprint.title_sim(new["title"], old["title"])
    vec_cos = fingerprint.vec_cosine(new["paper_vec"], old["paper_vec"])

    # 快筛：任一命中才算候选（确定性同源 ×3 / 标题门 / 向量门）——与 blocking 层一致
    if not (same_family or same_arxiv or same_doi or t_sim >= 0.6 or vec_cos >= 0.85):
        return 0.0, {}

    avail: dict[str, float] = {}
    if "vector" not in off and new["paper_vec"] and old["paper_vec"]:
        avail["vector"] = vec_cos
    if "title" not in off:
        avail["title"] = t_sim
    authors_new, authors_old = _authors_of(new), _authors_of(old)
    if "author" not in off and authors_new and authors_old:
        avail["author"] = fingerprint.author_jaccard(authors_new, authors_old)
    if "minhash" not in off and new["content_sig"] and old["content_sig"]:
        avail["minhash"] = fingerprint.minhash_jaccard(new["content_sig"], old["content_sig"])
    if "containment" not in off and new["abstract"] and old["abstract"]:
        # 版本演进 v1⊂v7：Jaccard 系统性低估，containment（|A∩B|/min）更宽容；
        # 只用 DB 现有列（title+abstract），不读 DocIR。
        avail["containment"] = fingerprint.containment_from_sets(
            fingerprint.tokens(f"{new['title']} {new['abstract']}"),
            fingerprint.tokens(f"{old['title']} {old['abstract']}"))
    if "ngram" not in off and new["abstract"] and old["abstract"]:
        # 统计向量用 title+abstract；摘要缺失时不退化为纯标题 n-gram——那会与
        # title 分量同证据双计（标定集难负例实证：同题无摘要对综合分虚高 1.0）
        avail["ngram"] = fingerprint.char_ngram_cosine(
            f"{new['title']} {new['abstract']}", f"{old['title']} {old['abstract']}")
    if "rerank" not in off and rerank_budget is not None and rerank_budget[0] > 0:
        r = _rerank_pair(new, old)
        if r is not None:
            avail["rerank"] = r
            rerank_budget[0] -= 1
    if "year" not in off:
        year_new, year_old = int(new["pub_year"] or 0), int(old["pub_year"] or 0)
        if year_new and year_old:
            avail["year"] = math.exp(-abs(year_new - year_old) / 3.0)
    if not avail:
        return 0.0, {}
    wsum = sum(_WEIGHTS[k] for k in avail)
    score = sum(_WEIGHTS[k] * v for k, v in avail.items()) / wsum
    breakdown = {k: round(v, 4) for k, v in avail.items()}
    if same_arxiv or same_family or same_doi:
        breakdown["same_arxiv_id"] = same_arxiv
        breakdown["same_family"] = same_family
        breakdown["same_doi"] = same_doi
        if same_arxiv or same_doi:
            # 确定性同源是最强同族证据（方案 Step0 快速指纹的本意）：真 v1→v7
            # 正文差异本就大，嵌入/元数据降级场景文本分量会低估——id/DOI 同源直接
            # 抬到底线判定分（0.90），保证官方用例 3.1 在任何降级环境都命中。
            score = max(score, 0.90)
    return round(score, 4), breakdown


def _version_advice(ver_new: int, ver_old: int) -> str:
    if ver_new and ver_old and ver_new != ver_old:
        if ver_old > ver_new:
            return f"库中已有版本较新（v{ver_old} > v{ver_new}），建议保留已有版本，新上传仅作历史参照"
        return f"新上传版本较新（v{ver_new} > v{ver_old}），建议保留新版本并可归档旧版本"
    return "版本号未知或相同，请人工核对内容差异"


def _blocking_hit(new, row, band_keys: set[str], title_tokens: set[str]) -> bool:
    """blocking 层（L3）：LSH band 命中 ∪ 确定性同源（family/arXiv/DOI）∪
    标题 token 门 ∪ 向量门——任一命中才进入精判。全部用便宜键，贵的
    SequenceMatcher/minhash/cross-encoder 只花在候选上。"""
    base_new, _ = _split_arxiv(new["arxiv_id"] or "")
    base_old, _ = _split_arxiv(row["arxiv_id"] or "")
    if base_new and base_new == base_old:
        return True
    if new["family_id"] and new["family_id"] == row["family_id"]:
        return True
    doi_new, doi_old = _norm_doi(new["doi"]), _norm_doi(row["doi"])
    if doi_new and doi_new == doi_old:
        return True
    if band_keys:
        for k in fingerprint.lsh_bands(row["content_sig"]):
            if k in band_keys:
                return True
    tt = fingerprint.tokens(row["title"] or "")
    if title_tokens and tt and \
            len(title_tokens & tt) / max(1, len(title_tokens | tt)) >= 0.6:
        return True
    return fingerprint.vec_cosine(new["paper_vec"], row["paper_vec"]) >= 0.85


def _write_alert_pair(new, old_row, score: float, breakdown: dict,
                      extra_reason: str = "") -> dict:
    """写双向去重预警（判定路径统一出口）+ supersedes 指针 + 族重建。
    兼容旧字段 duplicate_of/title/existing_version/new_version/reason。"""
    ver_new, ver_old = _ver_int(new), _ver_int(old_row)
    comp_str = " · ".join(f"{k} {v:.2f}" for k, v in breakdown.items()
                          if isinstance(v, float))
    advice = _version_advice(ver_new, ver_old)
    reason = (f"综合相似度 {score:.0%}（{comp_str}）"
              + ("，且 arXiv id 同源" if breakdown.get("same_arxiv_id") else "")
              + ("，且 DOI 同源" if breakdown.get("same_doi") else "")
              + (f" · {extra_reason}" if extra_reason else "")
              + f" · {advice}")
    reverse_reason = (f"库中后上传了疑似同族版本（综合相似度 {score:.0%}）"
                      + (f" · {extra_reason}" if extra_reason else "")
                      + f" · {_version_advice(ver_old, ver_new)}")

    alert_id = db.create_dedup_alert(new["id"], old_row["id"], score, breakdown, reason)
    # 对称补警（TOCTOU 防线二）：先完成解析的一方也补一条指向后上传方的 pending，
    # 幂等（同对已存在即复用），双向都能看到预警并做出决策
    db.create_dedup_alert(old_row["id"], new["id"], score,
                          {**breakdown, "reverse": True}, reverse_reason)
    # supersedes 方向按**版本号**判定（修「先传 v7 后传 v1」的方向反转：旧实现无条件
    # new.supersedes=old，导致 v1.supersedes=v7——较旧版本指向较新版本）：
    #   较新 → supersedes 指向较旧；较旧 → superseded_by 指向较新（版本链正反向字段）。
    # 版本相同/不可解析（0）时不写：方向无从判断，留待人工三态决策
    # （apply_dedup_decision 的覆盖/保留语义不变）。
    with db.tx() as c:
        if ver_new > 0 and ver_old > 0 and ver_new != ver_old:
            newer_id, older_id = (new["id"], old_row["id"]) if ver_new > ver_old \
                else (old_row["id"], new["id"])
            c.execute("UPDATE papers SET supersedes=? WHERE id=?", (older_id, newer_id))
            c.execute("UPDATE papers SET superseded_by=? WHERE id=?", (newer_id, older_id))
    rebuild_families()

    return {"duplicate_of": old_row["id"], "title": old_row["title"],
            "existing_version": f"v{ver_old}" if ver_old else (old_row["version"] or ""),
            "new_version": f"v{ver_new}" if ver_new else "",
            "same_arxiv_id": bool(breakdown.get("same_arxiv_id")),
            "score": score, "breakdown": breakdown, "alert_id": alert_id,
            "passed": score >= settings.dedup_threshold,
            "reason": reason}


# 已人工决策的终态：这类论文对不再参与自动查重（状态写法两套并存，见 families）
def decided_partners(paper_id: str) -> set[str]:
    """与 paper_id 已有过人工决策终态的对方论文 id 集合（双向）。"""
    return {r["other"] for r in db.query(
        "SELECT CASE WHEN new_paper_id=? THEN existing_paper_id ELSE new_paper_id END AS other "
        "FROM dedup_alerts WHERE status IN ("
        + ",".join("?" * len(_FINAL_ALERT_STATUSES)) + ") "
        "AND (new_paper_id=? OR existing_paper_id=?)",
        (paper_id, *_FINAL_ALERT_STATUSES, paper_id, paper_id))}


def dedup_scan(paper_id: str) -> dict | None:
    """内容级语义查重（L3 blocking → 精判 → 三级候选选择 → 落 dedup_alerts）。

    必须在 _dedup_lock 内调用（与 upload_pdf 插入互斥，消除 TOCTOU 读后写竞态）。
    返回 dict（含 passed 标记）；无候选或灰区外未过阈返回 None。
    灰区近失对（阈值下方一个 dedup_gray_zone 带宽内）返回但不落警——
    由 post_parse_dedup 在锁外走 LLM 复核决定补警。
    已人工决策的论文对跳过（重新解析不得把终态对写回 pending、指针改回自动判定）；
    archived 不作候选（新上传只与库中在用版本比对，预警须指向可保留的那个版本）。
    """
    rows = db.query("SELECT * FROM papers WHERE id=?", (paper_id,))
    if not rows or not rows[0]["title"]:
        return None
    new = rows[0]
    ver_new = _ver_int(new)

    # blocking：一次取全库（元数据列本就要读），band keys 预建，候选外零特征成本
    band_keys = set(fingerprint.lsh_bands(new["content_sig"]))
    title_tokens = fingerprint.tokens(new["title"])
    budget = [settings.dedup_rerank_max]
    candidates: list[tuple[float, object, dict]] = []
    best_miss: tuple[float, object, dict] | None = None
    th = settings.dedup_threshold
    decided = decided_partners(paper_id)
    for row in db.query("SELECT * FROM papers WHERE id != ? AND COALESCE(doc_type,'paper')=?"
                        " AND status='active'",
                        (paper_id, new["doc_type"] or "paper")):
        if row["id"] in decided or not _blocking_hit(new, row, band_keys, title_tokens):
            continue
        score, breakdown = _score_pair(new, row, rerank_budget=budget)
        if score >= th:
            candidates.append((score, row, breakdown))
        elif score >= th - settings.dedup_gray_zone and \
                (best_miss is None or score > best_miss[0]):
            best_miss = (score, row, breakdown)
    if not candidates:
        if best_miss is None:
            return None
        score, old, breakdown = best_miss
        return {"duplicate_of": old["id"], "title": old["title"],
                "existing_version": old["version"] or "",
                "new_version": f"v{ver_new}" if ver_new else "",
                "same_arxiv_id": bool(breakdown.get("same_arxiv_id")),
                "score": score, "breakdown": breakdown, "alert_id": None,
                "passed": False, "reason": ""}
    # 候选选择三级优先（修跨族挤占）：同族(family_id) → 同 arXiv 基/DOI 确定性同源
    # → 其余。前两级是「版本治理可执行」的正主（预警要指向可保留的那个版本）；
    # 兜底池保留 newer 语义：库中已有更新版本时只在更新者中取「版本最新、分数最高」。
    fam_new = new["family_id"] or ""
    base_new, _ = _split_arxiv(new["arxiv_id"] or "")
    doi_new = _norm_doi(new["doi"])

    def _same_root(c: tuple[float, object, dict]) -> bool:
        _s, r, _b = c
        if fam_new and r["family_id"] == fam_new:
            return True
        rbase, _ = _split_arxiv(r["arxiv_id"] or "")
        if base_new and rbase == base_new:
            return True
        return bool(doi_new) and _norm_doi(r["doi"]) == doi_new

    same_root = [c for c in candidates if _same_root(c)]
    pool = same_root or candidates
    if not same_root:
        newer = [c for c in pool if _ver_int(c[1]) >= ver_new > 0]
        pool = newer or pool
    score, old, breakdown = max(pool, key=lambda c: (_ver_int(c[1]), c[0]))
    return _write_alert_pair(new, old, score, breakdown)


def _refine_with_judge(paper_id: str, result: dict) -> dict | None:
    """L7 灰区 LLM 复核（锁外执行，不拉长 _dedup_lock 持有）。默认开，上限
    dedup_llm_judge_max 次/扫描（当前实现每篇只复核 top1 对，天然 ≤1 次）：
    - 近失对（passed=False 且 ≥阈值-灰区）：判同族且 conf≥0.8 → 补警抬至阈值；
    - 过阈但正文指纹弱（minhash<0.5）：复核防「特征分虚高」；
      判异族且无确定性同源 → 双向 pending 撤销；判同族 → 记 llm 分量+理由；
    - same_arxiv/same_doi/same_family 抬底的对不受 veto（确定性证据优先，仅附注意见）。
    """
    if not settings.dedup_llm_judge or not result:
        return result
    th = settings.dedup_threshold
    breakdown = result.get("breakdown", {})
    score = float(result.get("score", 0.0))
    floor_hit = bool(breakdown.get("same_arxiv_id") or breakdown.get("same_doi")
                     or breakdown.get("same_family"))
    gray_low = not result.get("passed") and score >= th - settings.dedup_gray_zone
    weak = bool(result.get("passed")) and breakdown.get("minhash", 1.0) < 0.5
    if not (gray_low or weak):
        return result
    rows_a = db.query("SELECT * FROM papers WHERE id=?", (paper_id,))
    rows_b = db.query("SELECT * FROM papers WHERE id=?", (result["duplicate_of"],))
    if not rows_a or not rows_b:
        return result
    from .. import jobs as _jobs  # 缝合点：经 facade 供测试 patch（R3）
    verdict = _jobs._llm_judge_pair(rows_a[0], rows_b[0])
    if verdict is None:   # 端点不可用/输出不合法：维持规则分结论（降级语义）
        return result
    conf = float(verdict.get("confidence", 0.5))
    note = (f"LLM 复核 conf {conf:.0%}："
            f"{'同族' if verdict['same_family'] else '不同论文'}——{verdict.get('reason', '')}")
    # create_dedup_alert 幂等复用不会更新字段，先清双向 pending 再按结论重写
    db.delete_pending_alert_pair(paper_id, result["duplicate_of"])
    if verdict["same_family"]:
        new_bd = {**breakdown, "llm": round(conf, 4)}
        new_score = max(score, th) if (gray_low and conf >= 0.8) else score
        logger.info(f"LLM 判重补证 {paper_id} ↔ {result['duplicate_of']} "
                    f"score→{new_score:.2f}", module="dedup")
        return _write_alert_pair(rows_a[0], rows_b[0], new_score, new_bd, extra_reason=note)
    if floor_hit:   # 确定性同源优先：保留预警，附 LLM 存疑意见，人工最终裁决
        logger.info(f"LLM 判重存疑但 id 同源，保留 {paper_id} ↔ {result['duplicate_of']}",
                    module="dedup")
        return _write_alert_pair(rows_a[0], rows_b[0], score, breakdown, extra_reason=note)
    logger.info(f"LLM 判重否决 {paper_id} ↔ {result['duplicate_of']}，预警撤销",
                module="dedup")
    return None


def post_parse_dedup(paper_id: str) -> dict | None:
    """解析完成后内容级查重（官方用例 1：先 v7 后 v1）。
    锁内扫描落警；LLM 灰区复核在锁外（防 API 延迟拉长 TOCTOU 串行段）。"""
    with _dedup_lock:
        result = dedup_scan(paper_id)
        rebuild_families()
    if result:
        result = _refine_with_judge(paper_id, result)
    return result


# ---------- 去重决策（覆盖 / 保留 / 并存，软归档语义） ----------

# ---------- 去重决策（覆盖 / 保留 / 并存，软归档语义） ----------

_DECISIONS = ("cover", "keep", "coexist")


def later_upload(row_a, row_b) -> bool:
    """row_a 是否比 row_b 后上传（created_at 严格更晚；同刻/缺失返回 False，并列规则由调用方定）。

    去重里的「新/旧」是**上传顺序**语义（库中既有 vs 新上传），不是版本号大小——
    「先传 v7 后传 v1」时 v7 版本号更大却是库中既有。"""
    return (row_a["created_at"] or 0) > (row_b["created_at"] or 0)


def apply_dedup_decision(new_paper_id: str, target_id: str, decision: str) -> dict:
    """三态决策落库（软归档：不物理删除，diff/审计链路始终可用）。

    - cover  覆盖：新版本 canonical，旧版本 archived（superseded_by 指向新）
    - keep   保留既有：旧版本 canonical，新上传 archived（对应「仅归档 v1」）
    - coexist 并存：双方 active，同族关联
    幂等：重复调用同一决策无副作用；决策后双向 pending alert 落终态。
    新/旧角色按上传时间判定（见 later_upload），不依赖实参顺序——前端在「库中既有」
    那一行决策时实参是反的，按实参会把归档对象弄反。响应里的 new/target 仍对应两个实参。
    """
    if decision not in _DECISIONS:
        raise ValueError(f"unknown decision: {decision}")
    if new_paper_id == target_id:
        # 对自己决策：旧实现不拦，会把这篇论文自己归档并写出指向自身的 supersedes/superseded_by
        raise ValueError("same paper: paper_id and target_id must differ")
    rows_a = db.query("SELECT * FROM papers WHERE id=?", (new_paper_id,))
    rows_b = db.query("SELECT * FROM papers WHERE id=?", (target_id,))
    if not rows_a or not rows_b:
        raise LookupError("paper not found")
    a, b = rows_a[0], rows_b[0]
    new, old = (b, a) if later_upload(b, a) else (a, b)   # 并列时路径论文视为新上传
    # 同族校验：family/arxiv/标题相似 任一成立才允许决策（防误传不相干的 id）
    if not _score_pair(new, old)[0]:
        t_sim = fingerprint.title_sim(new["title"], old["title"])
        if t_sim < 0.6:
            raise ValueError("papers are not the same family; refuse decision")

    # family 归一：双方取同族键（旧版 family 为空时用新版回填）
    fam = new["family_id"] or old["family_id"]
    with db.tx() as c:
        # 先清两篇的旧指针（预警写入的自动版本指针）再按决策写：不清会残留指向已归档那篇的
        # 「取代/被取代」（keep 后被保留的论文仍显示「已被新版取代」，coexist 后双向指针都在）
        c.execute("UPDATE papers SET supersedes='', superseded_by='' WHERE id IN (?,?)",
                  (a["id"], b["id"]))
        if decision == "cover":
            c.execute("UPDATE papers SET status='active', supersedes=?, family_id=? WHERE id=?",
                      (old["id"], fam, new["id"]))
            c.execute("UPDATE papers SET status='archived', superseded_by=? WHERE id=?",
                      (new["id"], old["id"]))
        elif decision == "keep":
            c.execute("UPDATE papers SET status='archived', superseded_by=?, family_id=? "
                      "WHERE id=?", (old["id"], fam, new["id"]))
            c.execute("UPDATE papers SET family_id=? WHERE id=?", (fam, old["id"]))
        else:  # coexist
            c.execute("UPDATE papers SET status='active', family_id=? WHERE id=?",
                      (fam, new["id"]))
            c.execute("UPDATE papers SET family_id=? WHERE id=?", (fam, old["id"]))
        c.execute("UPDATE dedup_alerts SET status=?, decided_at=? "
                  "WHERE status='pending' AND new_paper_id=? AND existing_paper_id=?",
                  (decision, db.now(), new["id"], old["id"]))
        c.execute("UPDATE dedup_alerts SET status=?, decided_at=? "
                  "WHERE status='pending' AND new_paper_id=? AND existing_paper_id=?",
                  (decision, db.now(), old["id"], new["id"]))
    rebuild_families()   # 已决策对成为族边（L8）：决策即成簇，闭包立即生效
    cache.bump_revision()   # 软归档/族变更 → 列表/族视图缓存失效
    cols = "SELECT id,title,status,supersedes,superseded_by,family_id FROM papers WHERE id=?"
    # 响应键沿用请求实参（向后兼容）：new=路径论文，target=target_id 那篇——与角色无关
    return {"decision": decision, "new": dict(db.query(cols, (a["id"],))[0]),
            "target": dict(db.query(cols, (b["id"],))[0])}
