"""V2 claims 写路径（性能收口 2026-12-24）：每条论断的向量只算一次。

回归 phase-d 全量轮实测到的缺陷：每条未命中精确别名的 claim 都把同论文池（≤400 条）
整池重嵌，嵌入量 K×(池子+2)/回答、随池子线性增长，且位于回答关键路径（responder 在
final 之前同步 seal）——14 个回答把池子养到 66，单回答重嵌 72 个批次并打爆嵌入配额。

桩打在**真实网络边界**（rag.indexing.embeddings._embed_texts：所有嵌入花费的必经点），
而不是 store 内部的 _embed_texts_safe——后者换实现也测不出回归。
"""
from __future__ import annotations

import hashlib
import sys
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.rag.claims.extract import claim_id_for, normalize_claim_text, polarity_of
from app.rag.claims.store import upsert_claims

PAPER = "p_writepath"


def _text(idx: str) -> str:
    """互不相关的论断文本：单个长十六进制串——没有模板词，cosine 与 difflib
    （含数值剥除后的关系判定口径）都远低于阈值，既不近似合并也不产出规则边。"""
    return hashlib.sha1(idx.encode()).hexdigest()


def _vec(text: str, dim: int = 64) -> list[float]:
    """字符 3-gram feature hashing（确定性）：不同十六进制串几乎无共享 n-gram。"""
    v = [0.0] * dim
    for i in range(max(1, len(text) - 2)):
        h = int(hashlib.sha1(text[i:i + 3].encode()).hexdigest(), 16)
        v[h % dim] += 1.0 if h & 1 else -1.0
    n = sum(x * x for x in v) ** 0.5 or 1.0
    return [x / n for x in v]


class _Meter:
    """网络边界计数桩：记录调用次数与嵌入文本数。"""

    def __init__(self, vecfn) -> None:
        self.vecfn = vecfn
        self.calls = 0
        self.texts = 0

    def __call__(self, texts, kind: str = "text"):
        self.calls += 1
        self.texts += len(texts)
        return [self.vecfn(t) for t in texts]


def _patch_boundary(monkeypatch, vecfn) -> _Meter:
    import app.rag.indexing as idx_pkg
    import app.rag.indexing.embeddings as emb_mod
    m = _Meter(vecfn)
    monkeypatch.setattr(emb_mod, "_embed_texts", m)
    monkeypatch.setattr(idx_pkg, "_embed_texts", m, raising=False)   # 包门面同名 re-export
    return m


def _claims(start: int, k: int) -> list[dict]:
    return [{"text": _text(f"claim-{start + j}"), "status": "supported",
             "support": [{"eid": f"E{j + 1}", "chunk_id": f"c{start + j}", "paper_id": PAPER}]}
            for j in range(k)]


def _seed_legacy(n: int) -> None:
    """存量行：本表上线前入库的 claims（没有向量）。"""
    import app.db._runtime as _rt
    now, rows = 1_700_000_000.0, []
    for i in range(n):
        norm = normalize_claim_text(_text(f"seed-{i}"))
        cid = claim_id_for(norm, "", polarity_of(norm))
        rows.append((cid, norm, cid, "", polarity_of(norm), PAPER, now, now, 1, 0, "", ""))
    with _rt.tx() as conn:
        conn.executemany(
            "INSERT INTO claims(id, text_norm, text_hash, scope, polarity, paper_id,"
            " first_seen, last_seen, support_count, conflict_count, artifact_id, thread_id)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)


def _counts() -> tuple[int, int, int]:
    from app import db
    q = db.query
    return (int(q("SELECT COUNT(*) n FROM claims")[0]["n"]),
            int(q("SELECT COUNT(*) n FROM claim_vectors")[0]["n"]),
            int(q("SELECT COUNT(*) n FROM claim_aliases WHERE method = 'near0.90'")[0]["n"]))


@pytest.fixture()
def fresh_db(monkeypatch):
    """隔离库（标准 fixture：monkeypatch 保证恢复，不污染同进程后续测试）。"""
    from app import db
    target = Path(tempfile.mkdtemp()) / "claims_writepath.db"
    monkeypatch.setattr(db, "DB_PATH", str(target))
    import app.db._runtime as _rt
    _rt._local = threading.local()
    db.init_db()
    yield target
    import app.db._runtime as _rt
    _rt._local = threading.local()


def test_embed_texts_do_not_grow_with_pool(fresh_db, monkeypatch):
    """嵌入量与池子规模无关：存量 300 行只补嵌一次，此后每个回答只嵌本批新论断。

    修复前同一场景实测第 1 个回答 2444 条（逐 claim 重嵌整池）；修复后 308 条。"""
    meter = _patch_boundary(monkeypatch, _vec)
    _seed_legacy(300)
    upsert_claims(_claims(0, 8), thread_id="t1", paper_ids=[PAPER], artifact_id="a1")
    cold = meter.texts
    assert cold == 8 + 300, f"冷启动应为 8 条新论断 + 300 条存量补嵌，实得 {cold}"
    meter.calls = meter.texts = 0
    upsert_claims(_claims(8, 8), thread_id="t2", paper_ids=[PAPER], artifact_id="a2")
    assert meter.texts == 8 and meter.calls == 1, (
        f"稳态只应嵌本批 8 条新论断（1 次调用），实得 {meter.texts} 条 / {meter.calls} 次")
    n_claims, n_vec, n_alias = _counts()
    assert (n_claims, n_vec, n_alias) == (316, 316, 0)


def test_pool_vector_written_in_node_transaction(fresh_db, monkeypatch):
    """向量随节点同一事务落库——不新增全局写锁获取（P9 的异步写线程抢同一把锁）。"""
    import app.rag.claims.store as st
    _patch_boundary(monkeypatch, _vec)
    real_tx, n_tx = st.tx, []

    @contextmanager
    def counting_tx():
        n_tx.append(1)
        with real_tx() as conn:
            yield conn

    monkeypatch.setattr(st, "tx", counting_tx)
    upsert_claims(_claims(0, 8), thread_id="t1", paper_ids=[PAPER], artifact_id="a1")
    assert len(n_tx) == 8, f"8 个新节点应为 8 个事务（向量同事务），实得 {len(n_tx)}"
    assert _counts()[:2] == (8, 8)


def test_stored_vector_still_merges_paraphrase_across_upserts(fresh_db, monkeypatch):
    """行为保持：跨回答的近似合并照旧成立，且用的是库里已存的向量——旧论断不重嵌。"""
    meter = _patch_boundary(monkeypatch, lambda t: [1.0, 0.0] if "110m" in t else [0.0, 1.0])
    sup = [{"eid": "E1", "chunk_id": "c1", "paper_id": "p_bert"}]
    id_a = upsert_claims([{"text": "BERT base 的总参数量为 110M。", "status": "supported",
                           "support": sup}],
                         thread_id="t1", paper_ids=["p_bert"], artifact_id="a1")[0]
    meter.calls = meter.texts = 0
    ids = upsert_claims([{"text": "BERT base 的总参数量是 110M。", "status": "supported",
                          "support": sup}],
                        thread_id="t2", paper_ids=["p_bert"], artifact_id="a2")
    assert ids == [id_a], "改述应借已存向量并入原节点"
    assert meter.texts == 1, f"只应嵌入新论断自身 1 条（旧论断取向量不重嵌），实得 {meter.texts}"


def test_vectors_isolated_per_engine_model(fresh_db, monkeypatch):
    """向量按引擎型号隔离：换模型后旧向量不参与比对（不同向量空间不可比），按新型号补嵌。"""
    from app.config import settings
    meter = _patch_boundary(monkeypatch, lambda t: [1.0, 0.0] if "110m" in t else [0.0, 1.0])
    sup = [{"eid": "E1", "chunk_id": "c1", "paper_id": "p_bert"}]
    model_before = settings.embedding_model
    id_a = upsert_claims([{"text": "BERT base 的总参数量为 110M。", "status": "supported",
                           "support": sup}],
                         thread_id="t1", paper_ids=["p_bert"], artifact_id="a1")[0]
    monkeypatch.setattr(settings, "embedding_model", "other-engine/model-x")
    meter.calls = meter.texts = 0
    ids = upsert_claims([{"text": "BERT base 一共有 110M 参数。", "status": "supported",
                          "support": sup}],
                        thread_id="t2", paper_ids=["p_bert"], artifact_id="a2")
    assert meter.texts == 2, (
        f"新型号下应嵌入新论断 1 条 + 旧论断按新型号补嵌 1 条，实得 {meter.texts}")
    assert ids == [id_a], "新型号向量之间比对，合并照旧"
    from app import db
    models = {r["model"] for r in db.query(
        "SELECT model FROM claim_vectors WHERE claim_id = ?", (id_a,))}
    assert models == {model_before, "other-engine/model-x"}, models


def test_engine_off_falls_back_to_difflib_and_writes_no_vectors(fresh_db):
    """引擎不可用（conftest EMBEDDING_BACKEND=off）：零向量行、不抛，difflib 兜底照旧去重。"""
    run = [{"text": _text("claim-1"), "status": "supported",
            "support": [{"eid": "E1", "chunk_id": "c1", "paper_id": PAPER}]}]
    ids1 = upsert_claims(run, thread_id="t1", paper_ids=[PAPER], artifact_id="a1")
    ids2 = upsert_claims(run, thread_id="t2", paper_ids=[PAPER], artifact_id="a2")
    assert ids1 == ids2, "同文本跨轮去重（difflib 兜底）"
    n_claims, n_vec, _ = _counts()
    assert (n_claims, n_vec) == (1, 0)


def test_near_pool_holds_the_most_recent_claims(fresh_db, monkeypatch):
    """同论文 claims 超过池上限时，比对池取最近见到的 400 条。

    此前查询无排序，取到的是最早入库的那批（行序）：第 401 条之后的论断从不参与近似
    比对，对它们的改述无法合并、静默长成重复节点。"""
    import app.db._runtime as _rt
    import app.rag.claims.store as st
    _patch_boundary(monkeypatch, _vec)
    n = st._NEAR_POOL + 5
    base = 1_700_000_000.0
    oldest = "the optimizer uses warmup steps before decaying the learning rate"
    newest = "sparse attention cuts memory cost for long sequences"
    rows = []
    for i in range(n):      # last_seen 随入库顺序递增：第 0 条最早、第 n-1 条最新
        text = oldest if i == 0 else newest if i == n - 1 else _text(f"seed-{i}")
        norm = normalize_claim_text(text)
        cid = claim_id_for(norm, "", polarity_of(norm))
        ts = base + i
        rows.append((cid, norm, cid, "", polarity_of(norm), PAPER, ts, ts, 1, 0, "", ""))
    with _rt.tx() as conn:
        conn.executemany(
            "INSERT INTO claims(id, text_norm, text_hash, scope, polarity, paper_id,"
            " first_seen, last_seen, support_count, conflict_count, artifact_id, thread_id)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    id_oldest, id_newest = rows[0][0], rows[n - 1][0]

    def claim(text: str, eid: str) -> dict:
        return {"text": text, "status": "supported",
                "support": [{"eid": eid, "chunk_id": "c1", "paper_id": PAPER}]}

    assert upsert_claims([claim(newest + " x", "E1")], thread_id="t1", paper_ids=[PAPER],
                         artifact_id="a1") == [id_newest], "最新的一条在池内：其改述应并入原节点"
    other = upsert_claims([claim(oldest + " x", "E1")], thread_id="t2", paper_ids=[PAPER],
                          artifact_id="a2")
    assert other != [id_oldest], "最早的 5 条已出池：不并入，如实长成新节点"
    n_claims, _, n_alias = _counts()
    assert (n_claims, n_alias) == (n + 1, 1)
