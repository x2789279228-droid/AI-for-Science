"""V1/V2 写路径开销基准（性能收口 2026-12-24）。

回答落库后的写路径 = seal_artifact：manifest 构建 → artifacts 行（V1）→ claims 入图（V2）。
它在 responder 节点内同步执行、位于 final 组装之前——处于用户等待回答的关键路径上。

口径：
- 驱动真实 seal 组件（build_manifest / with_record / persist_claims），不走 LLM——直接
  构造 VerificationResult；
- 嵌入打在**真实网络边界**（rag.indexing.embeddings._embed_texts：所有嵌入花费的必经点）
  的计数桩：calls / texts / http_batches（批大小取 settings.embed_batch_size——限流按请求
  与令牌计，批次数才是真正打到供应商的请求数）；
- tx = 全局写锁（db._write_lock：进程级单把、不可重入；P9 异步 checkpoint 写线程抢的是
  同一把）的获取次数；
- ms = 本机墙钟（含 SQLite 提交 fsync，不含网络）。嵌入量与池子规模的关系是确定性的、
  与供应商无关；墙钟只反映本机开销。

每格 = VERIFICATION_MANIFEST × CLAIMS_GRAPH × 池子规模（同论文既有 claim 数），逐回答
记录（第 1 个回答单列：可能含存量无向量行的补嵌）。每格末尾另跑一次真实入口
seal_artifact，交叉校验分解口径；并断言行数确实落库——persist_claims 吞异常，不断言会把
「静默失败」测成「零开销」。

用法：cd api && python scripts/bench_writepath.py --out <目录>/writepath_before.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import statistics
import subprocess
import sys
import threading
import time
import zlib
from contextlib import contextmanager
from pathlib import Path

API = Path(__file__).resolve().parents[1]
REPO = API.parent
sys.path.insert(0, str(API))

# .env 可能带真实 key：嵌入与 LLM 一律关掉——本基准只打桩，不得有任何真实调用
for _k in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_PROVIDER", "DEEPSEEK_API_KEY",
           "MINIMAX_API_KEY", "DASHSCOPE_API_KEY", "EMBEDDING_API_KEY"):
    os.environ[_k] = ""
os.environ["EMBEDDING_BACKEND"] = "off"

_FLAGS = ((False, False), (True, False), (False, True), (True, True))


def _words(idx: int, n_words: int = 8) -> list[str]:
    """由序号派生的互不相同的伪词（5 个字母）：论断文本之间只共享少量模板 n-gram。"""
    out = []
    for j in range(n_words):
        h = hashlib.sha1(f"{idx}:{j}".encode()).digest()
        out.append("".join(chr(97 + (b % 26)) for b in h[:5]))
    return out


def _claim_text(idx: int) -> str:
    w = _words(idx)
    return (f"{w[0]} {w[1]} {w[2]} reports {idx % 97} on the {w[3]} {w[4]} "
            f"with {w[5]} {w[6]} and {w[7]}")


def _vec(text: str, dim: int = 64) -> list[float]:
    """确定性伪向量（字符 3-gram + 词 feature hashing，L2 归一）：相似文本 cosine 更高，
    让近似合并走 cosine 路径而不是 difflib 兜底；不依赖任何模型。"""
    v = [0.0] * dim
    toks = [text[i:i + 3] for i in range(max(1, len(text) - 2))] + text.split()
    for t in toks:
        if not t:
            continue
        h = zlib.crc32(t.encode("utf-8"))
        v[h % dim] += 1.0 if h & 1 else -1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


class EmbedMeter:
    """网络边界计数桩：模拟 _embed_texts 的返回契约（与输入逐位对齐的向量）。"""

    def __init__(self, batch: int) -> None:
        self.batch = max(1, int(batch))
        self.reset()

    def reset(self) -> None:
        self.calls = 0
        self.texts = 0

    def __call__(self, texts, kind: str = "text"):
        self.calls += 1
        self.texts += len(texts)
        return [_vec(t) for t in texts]

    def snapshot(self) -> dict:
        return {"embed_calls": self.calls, "embed_texts": self.texts,
                "http_batches": -(-self.texts // self.batch)}


class TxMeter:
    """全局写锁获取次数 + 事务内墙钟（含提交 fsync）。"""

    def __init__(self, inner) -> None:
        self.inner = inner
        self.reset()

    def reset(self) -> None:
        self.count = 0
        self.ms = 0.0

    @contextmanager
    def __call__(self):
        self.count += 1
        t0 = time.perf_counter()
        try:
            with self.inner() as conn:
                yield conn
        finally:
            self.ms += (time.perf_counter() - t0) * 1000


def _git() -> dict:
    def _run(*a: str) -> str:
        try:
            return subprocess.run(["git", *a], cwd=str(REPO), capture_output=True,
                                  text=True, encoding="utf-8", errors="replace",
                                  timeout=20, check=False).stdout.strip()
        except Exception:  # noqa: BLE001 —— git 不可用时如实留空
            return ""
    return {"head": _run("rev-parse", "--short", "HEAD") or None,
            "branch": _run("branch", "--show-current") or None,
            "dirty": bool(_run("status", "--porcelain"))}


def main() -> int:
    ap = argparse.ArgumentParser(description="V1/V2 写路径开销基准（隔离库 + 计数桩）")
    ap.add_argument("--out", required=True, help="输出 JSON（docs/acceptance/<轮次>/…）")
    ap.add_argument("--claims-per-answer", type=int, default=8, help="每个回答的 claim 数 K")
    ap.add_argument("--answers", type=int, default=5, help="每格连续回答数 R（第 1 个单列）")
    ap.add_argument("--pools", default="0,25,50,100,200,400",
                    help="同论文既有 claim 池规模档位（逗号分隔）")
    args = ap.parse_args()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    iso = out.parent / "_writepath_isolated"      # 目录名含 _isolated：复用 .gitignore
    iso.mkdir(parents=True, exist_ok=True)
    os.environ["SCHOLAR_DATA_DIR"] = str(iso)

    import app.db._runtime as _rt
    import app.rag.claims.store as st
    import app.rag.indexing as idx_pkg
    import app.rag.indexing.embeddings as emb_mod
    from app import db
    from app.config import settings
    from app.rag.claims.extract import claim_id_for, normalize_claim_text, polarity_of
    from app.verification import bus
    from app.verification.manifest import build_manifest
    from app.verification.models import VerificationResult

    pools = sorted({int(p) for p in args.pools.split(",") if p.strip()})
    k, r = max(1, args.claims_per_answer), max(2, args.answers)
    pid = "p_writepath"
    seed_idx = 100_000            # 种子池与新论断的词表序号区间不重叠

    em = EmbedMeter(settings.embed_batch_size or 8)
    emb_mod._embed_texts = em
    idx_pkg._embed_texts = em     # 包门面的同名 re-export 一并打上（两条导入路径同源）
    txm = TxMeter(_rt.tx)
    db.tx = txm                   # 总线经包门面取 db.tx
    st.tx = txm                   # store 在导入期绑定了 tx 名字

    def fresh_db(name: str) -> None:
        target = iso / f"{name}.db"
        for suf in ("", "-wal", "-shm"):
            p = Path(str(target) + suf)
            if p.exists():
                p.unlink()
        db.DB_PATH = str(target)
        _rt._local = threading.local()
        db.init_db()

    def seed(n: int) -> None:
        """同论文池：按 claims 表的真实列直插（存量库形态——没有向量）。"""
        rows, now = [], time.time()
        for i in range(n):
            norm = normalize_claim_text(_claim_text(seed_idx + i))
            pol = polarity_of(norm)
            cid = claim_id_for(norm, "", pol)
            rows.append((cid, norm, cid, "", pol, pid, now - n + i, now - n + i, 1, 0, "", ""))
        if rows:
            with _rt.tx() as conn:
                conn.executemany(
                    "INSERT INTO claims(id, text_norm, text_hash, scope, polarity, paper_id,"
                    " first_seen, last_seen, support_count, conflict_count, artifact_id,"
                    " thread_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)

    def make_result(a: int) -> VerificationResult:
        claims, eid_map = [], {}
        for j in range(k):
            claims.append({
                "text": _claim_text(a * k + j), "status": "supported",
                "support": [{"eid": f"E{j + 1}", "chunk_id": f"chk_{a}_{j}", "paper_id": pid,
                             "page": j + 1, "quote": f"quote {a} {j}"}]})
            eid_map[j + 1] = {"chunk_id": f"chk_{a}_{j}", "paper_id": pid, "page": j + 1,
                              "section_path": "intro", "text": "evidence text " * 40}
        return VerificationResult(artifact_type="answer", claims=claims, guardrails=[],
                                  eid_map=eid_map)

    def counts() -> tuple[int, int]:
        n_claims = db.query("SELECT COUNT(*) n FROM claims WHERE paper_id = ?", (pid,))[0]["n"]
        n_alias = db.query("SELECT COUNT(*) n FROM claim_aliases WHERE method = 'near0.90'")[0]["n"]
        return int(n_claims), int(n_alias)

    def one_answer(a: int, manifest: bool, claims_on: bool, *, e2e: bool = False) -> dict:
        res = make_result(a)
        n0, al0 = counts()
        art_id = f"art_bench_{a}"
        rec: dict = {"n": a, "pool_before": n0}
        em.reset()
        txm.reset()
        t0 = time.perf_counter()
        if e2e:
            art_id = bus.seal_artifact(res, text="answer " + " ".join(_words(a)),
                                       eid_map=res.eid_map, thread_id="thr_bench",
                                       paper_ids=[pid], model="bench")
            t_end = time.perf_counter()
            rec["ms_seal_e2e"] = round((t_end - t0) * 1000, 2)
        else:
            if manifest:
                res.manifest = build_manifest("answer", "answer " + " ".join(_words(a)),
                                              res.claims, res.guardrails, res.eid_map,
                                              paper_ids=[pid], model="bench")
                t1 = time.perf_counter()
                bus.with_record(art_id, res, thread_id="thr_bench")
                t2 = time.perf_counter()
                rec["ms_manifest"], rec["ms_record"] = (round((t1 - t0) * 1000, 2),
                                                        round((t2 - t1) * 1000, 2))
            if claims_on:
                t3 = time.perf_counter()
                bus.persist_claims(res, thread_id="thr_bench", paper_ids=[pid],
                                   artifact_id=art_id)
                t4 = time.perf_counter()
                rec["ms_claims"] = round((t4 - t3) * 1000, 2)
            t_end = time.perf_counter()
        rec.update(em.snapshot())
        rec["tx"] = txm.count
        rec["tx_ms"] = round(txm.ms, 2)
        rec["ms_total"] = round((t_end - t0) * 1000, 2)
        n1, al1 = counts()
        rec["new_nodes"], rec["near_merges"] = n1 - n0, al1 - al0
        if manifest or e2e:
            n_art = int(db.query("SELECT COUNT(*) n FROM artifacts")[0]["n"])
            assert n_art == a + 1, f"artifacts 行数 {n_art} != 应有 {a + 1}（落库被吞）"
        # 落库断言：开关开着就必须真的写了（persist_claims 吞异常——静默失败 ≠ 零开销）
        if claims_on:
            assert rec["new_nodes"] + rec["near_merges"] == k, (
                f"第 {a} 个回答：新增 {rec['new_nodes']} + 合并 {rec['near_merges']} != {k}"
                f"（claims 沉淀被吞或文本生成器撞词）")
            assert rec["embed_texts"] > 0, "claims 开着却零嵌入——引擎桩没接上"
        else:
            assert rec["embed_texts"] == 0, "claims 关着不该有嵌入"
            if not (manifest or e2e):
                assert rec["tx"] == 0, "两个开关都关着不该拿写锁"
        return rec

    scenarios: list[dict] = []
    for manifest, claims_on in _FLAGS:
        settings.verification_manifest, settings.claims_graph = manifest, claims_on
        for pool in pools:
            tag = f"m{int(manifest)}c{int(claims_on)}_p{pool}"
            # 真实入口交叉校验：两份**池子状态相同**的全新库，分解口径 vs seal_artifact
            # （池子每答一题都在长，拿长大一档的末尾回答去比会误报不一致）
            fresh_db(tag + "_d"); seed(pool)
            dec = one_answer(0, manifest, claims_on)
            fresh_db(tag + "_e"); seed(pool)
            e2e = one_answer(0, manifest, claims_on, e2e=True)
            # seal_artifact 自身不读 verification_manifest（该开关在调用点）——e2e 恒写 artifacts 行
            e2e_ok = (e2e["embed_texts"] == dec["embed_texts"]
                      and e2e["tx"] == dec["tx"] + (0 if manifest else 1)
                      and e2e["new_nodes"] == dec["new_nodes"])
            fresh_db(tag); seed(pool)
            answers = [one_answer(a, manifest, claims_on) for a in range(r)]
            scenarios.append({"manifest": manifest, "claims": claims_on, "pool": pool,
                              "answers": answers, "decomposed_ref": dec, "seal_e2e": e2e,
                              "e2e_matches_decomposed": bool(e2e_ok)})

    def _steady(sc: dict, key: str) -> float:
        return round(statistics.median(a[key] for a in sc["answers"][1:]), 2)

    summary = []
    for sc in scenarios:
        first, last = sc["answers"][0], sc["answers"][-1]
        summary.append({
            "manifest": sc["manifest"], "claims": sc["claims"], "pool": sc["pool"],
            "first_answer_embed_texts": first["embed_texts"],
            "first_answer_http_batches": first["http_batches"],
            "steady_embed_texts": _steady(sc, "embed_texts"),
            "steady_http_batches": _steady(sc, "http_batches"),
            "steady_tx": _steady(sc, "tx"), "steady_ms": _steady(sc, "ms_total"),
            "last_pool": last["pool_before"] + last["new_nodes"]})
    e2e_all_ok = all(sc["e2e_matches_decomposed"] for sc in scenarios)

    report = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"), "git": _git(),
        "params": {"claims_per_answer": k, "answers": r, "pools": pools,
                   "embed_batch_size": settings.embed_batch_size,
                   "embedding_model": settings.embedding_model},
        "scenarios": scenarios, "summary": summary,
        "e2e_matches_decomposed_all": e2e_all_ok,
        "note": ("embed_* 与 tx 是确定性的成本计数（与供应商无关）；ms 为本机墙钟、不含网络。"
                 "池子规模 = 回答前同论文既有 claim 数；first=该格第 1 个回答，steady=其余回答的中位数。"
                 "真实入口 seal_artifact 的交叉校验：" + ("全部一致" if e2e_all_ok else "存在不一致")),
    }
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"git {report['git']}  K={k} R={r}  batch={settings.embed_batch_size}")
    print(f"{'M':>1} {'C':>1} {'pool':>4} | {'first_texts':>11} {'first_batch':>11} | "
          f"{'steady_texts':>12} {'steady_batch':>12} {'steady_tx':>9} {'steady_ms':>9} | e2e")
    for s, sc in zip(summary, scenarios):
        print(f"{int(s['manifest'])} {int(s['claims'])} {s['pool']:>4} | "
              f"{s['first_answer_embed_texts']:>11} {s['first_answer_http_batches']:>11} | "
              f"{s['steady_embed_texts']:>12} {s['steady_http_batches']:>12} "
              f"{s['steady_tx']:>9} {s['steady_ms']:>9.2f} | "
              f"{'ok' if sc['e2e_matches_decomposed'] else 'MISMATCH'}")
    print(f"e2e 交叉校验：{report['note'].split('：', 1)[1]}")
    print(f"已写出 {out}")
    return 0 if e2e_all_ok else 3


if __name__ == "__main__":
    sys.exit(main())
