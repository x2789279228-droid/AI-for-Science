"""V2 论断图谱查询链路（真实写入 → HTTP 读取）：claims/query.py + api_routes/claims_routes.py。

数据一律经公开写入口 `rag.claims.store.upsert_claims` 落库（与问答回答后的沉淀路径一致），
再经 FastAPI TestClient 打 `GET /api/claims` / `GET /api/claims/{id}` / `GET /api/claims/conflicts`。
断言字段口径对照前端 `web/lib/api/claims.ts`（ClaimItem / ClaimDetail / ClaimConflict）。
密闭：tmp_path 隔离库；嵌入边界打桩返回 None（difflib 兜底、零网络）；用到的 settings 显式钉住。
"""
from __future__ import annotations

import threading

import pytest
from fastapi.testclient import TestClient

from app import db
from app.config import settings
from app.rag.claims.query import claim_detail, list_claims, list_conflicts
from app.rag.claims.store import upsert_claims

ITEM_KEYS = {"id", "text_norm", "polarity", "paper_id", "support_count",
             "conflict_count", "last_seen"}
DETAIL_EXTRA_KEYS = {"scope", "first_seen", "artifact_id", "thread_id",
                     "evidence", "edges_out", "edges_in", "aliases"}
EVIDENCE_KEYS = {"chunk_id", "paper_id", "page", "quote", "status", "artifact_id", "seen_at"}
EDGE_OUT_KEYS = {"dst_claim_id", "relation", "confidence", "relation_source"}
EDGE_IN_KEYS = {"src_claim_id", "relation", "confidence", "relation_source"}
CONFLICT_KEYS = {"src_claim_id", "dst_claim_id", "confidence", "relation_source",
                 "src_text", "dst_text", "src_paper", "dst_paper"}


@pytest.fixture()
def claims_db(tmp_path, monkeypatch):
    """隔离库 + 钉住本链路用到的 settings 与嵌入边界（零真实模型调用）。"""
    import app.rag.indexing.embeddings as embeddings_mod

    monkeypatch.setattr(settings, "embedding_model", "stub-embed-model")
    monkeypatch.setattr(embeddings_mod, "_embed_texts", lambda texts, kind="text": None)
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "claims_query.db"))
    import app.db._runtime as rt
    monkeypatch.setattr(rt, "_local", threading.local())
    db.init_db()
    yield
    conn = getattr(rt._local, "conn", None)
    if conn is not None:
        conn.close()


def _claim(text: str, *, chunk: str, paper: str, page: int, quote: str,
           status: str = "supported", eid: str = "E1") -> dict:
    return {"text": text, "status": status,
            "support": [{"eid": eid, "chunk_id": chunk, "paper_id": paper,
                         "page": page, "quote": quote}]}


def _seed() -> dict:
    """造一组有支持的 / 未支持的 / 冲突的 / 近似合并（alias）的论断。"""
    ids: dict[str, str] = {}
    # p_a：同一条论断两次支撑（support_count=2、2 条 evidence，last_seen=150）
    sup = [{"eid": "E1", "chunk_id": "c_a1", "paper_id": "p_a", "page": 2,
            "quote": "110M parameters", "status": "supported"}]
    ids["bert"] = upsert_claims(
        [{"text": "BERT base 的总参数量为 110M。", "status": "supported", "support": sup}],
        thread_id="t1", paper_ids=["p_a"], artifact_id="art_a", now=100.0)[0]
    upsert_claims(
        [{"text": "BERT base 的总参数量为 110M。", "status": "supported",
          "support": [{**sup[0], "chunk_id": "c_a2", "page": 4}]}],
        thread_id="t1", paper_ids=["p_a"], artifact_id="art_a", now=150.0)
    # p_b：未支撑（空 support、status=absent、否定极性）
    ids["absent"] = upsert_claims(
        [{"text": "未检索到 ViT 的许可证信息。", "status": "absent", "support": []}],
        thread_id="t2", paper_ids=["p_b"], artifact_id="art_b", now=250.0)[0]
    # p_c：同模板单数值位不同 → contradicts 规则边（conflict_count 双方各 1）
    ids["conf_a"] = upsert_claims(
        [_claim("模型在 ImageNet 上达到 88.55% 的准确率", chunk="c_c1", paper="p_c",
                page=3, quote="88.55% accuracy")],
        thread_id="t3", paper_ids=["p_c"], artifact_id="art_c1", now=200.0)[0]
    ids["conf_b"] = upsert_claims(
        [_claim("模型在 ImageNet 上达到 90.10% 的准确率", chunk="c_c2", paper="p_c",
                page=5, quote="90.10% accuracy")],
        thread_id="t3", paper_ids=["p_c"], artifact_id="art_c2", now=300.0)[0]
    # p_n：两条同极性改述（difflib ≥ 0.90）→ 近似合并到同一节点 + alias 账本
    ids["near"] = upsert_claims(
        [_claim("Transformer 在 WMT14 英译法任务上取得 41.0 BLEU", chunk="c_n1",
                paper="p_n", page=6, quote="41.0 BLEU")],
        thread_id="t4", paper_ids=["p_n"], artifact_id="art_n", now=400.0)[0]
    ids["near_again"] = upsert_claims(
        [_claim("Transformer 在 WMT14 英译法任务上取得 41.0 BLEU 分数", chunk="c_n2",
                paper="p_n", page=7, quote="41.0 BLEU score")],
        thread_id="t4", paper_ids=["p_n"], artifact_id="art_n", now=450.0)[0]
    from app.rag.claims.extract import claim_id_for, normalize_claim_text, polarity_of
    alias_text = "Transformer 在 WMT14 英译法任务上取得 41.0 BLEU 分数"
    ids["near_alias"] = claim_id_for(normalize_claim_text(alias_text), "", polarity_of(alias_text))
    return ids


# 场景：多篇多类论断经 upsert 落库后查 /api/claims；预期：字段对齐 ClaimItem、last_seen 倒序、paper_id/q/limit 过滤与 422 边界正确。
def test_list_claims_filters_orders_and_returns_claim_item_shape(claims_db):
    ids = _seed()
    assert ids["near"] == ids["near_again"], "近似改述必须合并到同一节点"
    assert ids["conf_a"] != ids["conf_b"]

    client = TestClient(__import__("app.main", fromlist=["app"]).app)
    r = client.get("/api/claims")
    assert r.status_code == 200
    claims = r.json()["claims"]
    assert [c["id"] for c in claims] == [ids["near"], ids["conf_b"], ids["absent"],
                                        ids["conf_a"], ids["bert"]], "last_seen 倒序"
    assert len(claims) == 5
    for c in claims:
        assert set(c) == ITEM_KEYS, f"清单项字段应与前端 ClaimItem 对齐，实得 {set(c)}"
    by_id = {c["id"]: c for c in claims}
    assert by_id[ids["bert"]]["support_count"] == 2
    assert by_id[ids["bert"]]["last_seen"] == 150.0
    assert by_id[ids["bert"]]["paper_id"] == "p_a"
    assert by_id[ids["absent"]]["polarity"] in ("positive", "negative", "qualified")
    assert by_id[ids["near"]]["support_count"] == 2
    # 冲突双方 conflict_count 都为 1
    assert by_id[ids["conf_a"]]["conflict_count"] == 1
    assert by_id[ids["conf_b"]]["conflict_count"] == 1

    # paper_id 过滤
    r = client.get("/api/claims", params={"paper_id": "p_c"})
    assert [c["id"] for c in r.json()["claims"]] == [ids["conf_b"], ids["conf_a"]]
    # q 过滤（对归一文本 LIKE；SQLite ASCII 大小写不敏感）
    r = client.get("/api/claims", params={"q": "imagenet"})
    assert [c["id"] for c in r.json()["claims"]] == [ids["conf_b"], ids["conf_a"]]
    # 组合过滤 + limit
    r = client.get("/api/claims", params={"paper_id": "p_c", "q": "90.10", "limit": 1})
    assert [c["id"] for c in r.json()["claims"]] == [ids["conf_b"]]
    # 无匹配 → 空列表不报错
    r = client.get("/api/claims", params={"q": "zzz-not-found"})
    assert r.status_code == 200 and r.json()["claims"] == []
    # 边界参数校验：limit 越界 422（路由 Query(ge=1, le=200)）
    assert client.get("/api/claims", params={"limit": 0}).status_code == 422
    assert client.get("/api/claims", params={"limit": 201}).status_code == 422


# 场景：查询冲突/被指/近似合并节点的 /api/claims/{id} 及不存在 id；预期：详情字段齐全、证据按 seen_at 升序、出入边/aliases 正确、404。
def test_claim_detail_returns_evidence_edges_aliases_and_404(claims_db):
    ids = _seed()
    from app.main import app
    client = TestClient(app)

    # 冲突节点：evidence + edges_out（contradicts，规则口径）
    r = client.get(f"/api/claims/{ids['conf_b']}")
    assert r.status_code == 200
    d = r.json()
    assert ITEM_KEYS | DETAIL_EXTRA_KEYS <= set(d), f"缺前端 ClaimDetail 字段：{DETAIL_EXTRA_KEYS - set(d)}"
    assert d["scope"] == "" and d["first_seen"] == 300.0
    assert d["artifact_id"] == "art_c2" and d["thread_id"] == "t3"
    assert len(d["evidence"]) == 1
    ev = d["evidence"][0]
    assert set(ev) == EVIDENCE_KEYS
    assert ev["chunk_id"] == "c_c2" and ev["paper_id"] == "p_c" and ev["page"] == 5
    assert ev["quote"] == "90.10% accuracy" and ev["status"] == "supported"
    assert ev["artifact_id"] == "art_c2" and ev["seen_at"] == 300.0
    assert len(d["edges_out"]) == 1
    eo = d["edges_out"][0]
    assert set(eo) == EDGE_OUT_KEYS
    assert eo["dst_claim_id"] == ids["conf_a"] and eo["relation"] == "contradicts"
    assert eo["relation_source"] == "rule" and eo["confidence"] > 0
    assert d["edges_in"] == [] and d["aliases"] == []

    # 被指向节点：edges_in 带 src_claim_id
    d_a = client.get(f"/api/claims/{ids['conf_a']}").json()
    assert len(d_a["edges_in"]) == 1
    ei = d_a["edges_in"][0]
    assert set(ei) == EDGE_IN_KEYS
    assert ei["src_claim_id"] == ids["conf_b"] and ei["relation"] == "contradicts"

    # 近似合并节点：2 条 evidence 按 seen_at 升序，aliases 记录被合并变体 id（非 canonical）
    d_n = client.get(f"/api/claims/{ids['near']}").json()
    assert [(e["chunk_id"], e["seen_at"]) for e in d_n["evidence"]] == [
        ("c_n1", 400.0), ("c_n2", 450.0)]
    assert d_n["aliases"] == [ids["near_alias"]]
    assert ids["near_alias"] != ids["near"], "alias 是变体的确定性 id，不是 canonical 本身"

    # 未支撑论断：evidence 的 chunk/page/quote/status 如实为空/None
    d_abs = client.get(f"/api/claims/{ids['absent']}").json()
    assert len(d_abs["evidence"]) == 1
    assert d_abs["evidence"][0]["chunk_id"] == ""
    assert d_abs["evidence"][0]["page"] is None and d_abs["evidence"][0]["status"] == "absent"
    assert d_abs["support_count"] == 1 and d_abs["conflict_count"] == 0

    # 不存在的 id → 404
    r = client.get("/api/claims/clm_missing")
    assert r.status_code == 404 and "claim 不存在" in r.json()["detail"]


# 场景：空库与含冲突库分别查清单/冲突面/详情；预期：空库返回空集合不报错、/conflicts 不被 /{claim_id} 遮蔽、冲突字段完整且 limit 钳制。
def test_conflicts_route_and_empty_database(claims_db):
    from app.main import app
    client = TestClient(app)
    # 空库：清单 / 冲突面 / 详情均不报错
    assert client.get("/api/claims").json() == {"claims": []}
    assert client.get("/api/claims/conflicts").json() == {"conflicts": []}
    assert client.get("/api/claims/clm_none").status_code == 404
    assert list_claims() == [] and claim_detail("clm_none") is None
    assert list_conflicts() == []

    ids = _seed()
    r = client.get("/api/claims/conflicts")
    assert r.status_code == 200, "/conflicts 是静态路径，不得被 /{claim_id} 吃掉"
    conflicts = r.json()["conflicts"]
    assert len(conflicts) == 1
    c = conflicts[0]
    assert set(c) == CONFLICT_KEYS
    assert c["src_claim_id"] == ids["conf_b"] and c["dst_claim_id"] == ids["conf_a"]
    assert c["confidence"] > 0 and c["relation_source"] == "rule"
    assert "90.10%" in c["src_text"] and "88.55%" in c["dst_text"]
    assert (c["src_paper"], c["dst_paper"]) == ("p_c", "p_c")
    # limit 钳制（queries 侧 max(1, min(limit, 200))）
    assert len(list_conflicts(limit=0)) == 1
    assert len(list_conflicts(limit=999)) == 1


# 场景：写入 205 条直接行后调用 list_claims 各种 limit/过滤；预期：limit 钳到 1..200、默认 50、last_seen 倒序、无匹配返回空列表。
def test_list_claims_limit_clamp_and_no_match_boundaries(claims_db):
    rows = []
    for i in range(205):
        cid = f"clm_bulk_{i:03d}"
        rows.append((cid, f"bulk claim {i}", cid, "", "positive", "p_bulk",
                     float(i), float(i), 1, 0, "", ""))
    with db.tx() as conn:
        conn.executemany(
            "INSERT INTO claims(id,text_norm,text_hash,scope,polarity,paper_id,"
            "first_seen,last_seen,support_count,conflict_count,artifact_id,thread_id)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    assert len(list_claims()) == 50, "默认 limit=50"
    assert len(list_claims(limit=-5)) == 1, "过小 limit 钳到 1"
    assert len(list_claims(limit=0)) == 1
    top = list_claims(limit=999)
    assert len(top) == 200, "过大 limit 钳到 200"
    assert top[0]["id"] == "clm_bulk_204" and top[-1]["id"] == "clm_bulk_005"
    assert list_claims(paper_id="no_such_paper") == []
    assert list_claims(q="不会命中的词") == []


# 场景：无证据裸节点与缺 support/空文本的 upsert 边界；预期：空容器不报错、缺字段按空值落库、空文本跳过且返回空 id。
def test_claim_detail_boundaries_and_missing_fields(claims_db):
    # 缺 id → None
    assert claim_detail("clm_absent") is None
    # 只有主行、无证据/边/alias 的节点：detail 返回空容器而不是报错
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO claims(id,text_norm,text_hash,scope,polarity,paper_id,"
            "first_seen,last_seen,support_count,conflict_count,artifact_id,thread_id)"
            " VALUES('clm_bare','bare','clm_bare','','positive','p_x',1.0,1.0,0,0,'','')")
    bare = claim_detail("clm_bare")
    assert bare is not None
    assert bare["evidence"] == [] and bare["edges_out"] == []
    assert bare["edges_in"] == [] and bare["aliases"] == []

    # upsert 缺字段边界：空文本跳过、不产生行；缺 support 时以空 chunk/页码落库
    assert upsert_claims([{"text": "   "}], thread_id="t", paper_ids=["p_f"],
                         artifact_id="a", now=10.0) == [""]
    ids = upsert_claims([{"text": "没有 support 的论断"}],
                        thread_id="t", paper_ids=["p_f"], artifact_id="af", now=11.0)
    assert len(ids) == 1 and ids[0]
    d = claim_detail(ids[0])
    assert d is not None and len(d["evidence"]) == 1
    ev = d["evidence"][0]
    assert ev["chunk_id"] == "" and ev["page"] is None and ev["quote"] == ""
    assert ev["status"] == "" and ev["paper_id"] == "p_f"
    assert d["artifact_id"] == "af" and d["thread_id"] == "t"


# ---- 任务 0：论断搜索 q 归一化 / LIKE 通配转义 ----

def test_list_claims_q_normalizes_like_write_path_and_escapes_percent(claims_db):
    """q 复用写入 text_norm 的归一化函数：带空格 / 全角 / 大小写变体都能命中；
    `%` 按 LIKE 字面量转义（95% 不得命中 950）；`_` 不充当单字符通配；
    归一化后为空按无关键字处理；与 paper_id 组合分支同样生效。"""
    from app.main import app

    def add(text: str, chunk: str, paper: str, now: float) -> str:
        return upsert_claims([_claim(text, chunk=chunk, paper=paper, page=1, quote="q")],
                             thread_id="t", paper_ids=[paper], artifact_id="a",
                             now=now)[0]

    pct = add("测试集准确率为 95%", "c_pct", "p_q", 10.0)
    plain = add("吞吐量为 950 samples", "c_plain", "p_q", 20.0)
    layers = add("LayerNorm improves stability", "c_layers", "p_q", 30.0)
    other = add("Attention mechanism overview", "c_other", "p_other", 50.0)
    # 直插一条近似文本（避开写入期的近似合并，保证 q 的 `_` 非通配断言可观测）
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO claims(id,text_norm,text_hash,scope,polarity,paper_id,"
            "first_seen,last_seen,support_count,conflict_count,artifact_id,thread_id) "
            "VALUES('clm_direct_x','layerxnormimprovesstability','clm_direct_x','',"
            "'positive','p_q',45.0,45.0,1,0,'','')")
    # 前提：写入归一确实去掉空格/保持小写、百分号保留
    by_norm = {c["text_norm"] for c in list_claims()}
    assert "测试集准确率为95%" in by_norm
    assert "吞吐量为950samples" in by_norm
    assert "layernormimprovesstability" in by_norm
    # 带空格 / 全角 / 大小写变体：归一后命中同一条
    for q in ("LayerNorm improves stability",
              "layernorm  IMPROVES stability",
              "ＬＡＹＥＲＮＯＲＭ　improves　stability"):
        assert [c["id"] for c in list_claims(q=q)] == [layers], q
    # `%` 字面转义：95% 只命中有 % 的行，不能把 950 当通配命中
    assert [c["id"] for c in list_claims(q="95%")] == [pct]
    assert [c["id"] for c in list_claims(q="950")] == [plain]
    # `_` 归一后去掉（与写入一致），不充当单字符通配：layer_norm → layernorm
    assert [c["id"] for c in list_claims(q="layer_norm")] == [layers]
    # 归一化后 q 为空 → 按无关键字处理（全量 / 仅 paper_id 过滤）
    all_ids = {c["id"] for c in list_claims()}
    assert {c["id"] for c in list_claims(q="   ")} == all_ids
    assert {c["id"] for c in list_claims(q="。！？")} == all_ids
    assert {c["id"] for c in list_claims(paper_id="p_other", q="  ")} == {other}
    # paper_id + q 组合分支同样走归一化与转义
    assert [c["id"] for c in list_claims(paper_id="p_q", q="95%")] == [pct]
    assert [c["id"] for c in list_claims(paper_id="p_q", q="LayerNorm improves stability")] == [layers]
    assert list_claims(paper_id="p_other", q="95%") == []
    # HTTP 端到端一致
    client = TestClient(app)
    r = client.get("/api/claims", params={"q": "95%", "paper_id": "p_q"})
    assert r.status_code == 200 and [c["id"] for c in r.json()["claims"]] == [pct]
    r2 = client.get("/api/claims", params={"q": "LayerNorm improves stability"})
    assert [c["id"] for c in r2.json()["claims"]] == [layers]
