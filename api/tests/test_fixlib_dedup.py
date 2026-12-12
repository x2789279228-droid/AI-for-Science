"""fixlib 回归（审查清单 #1 / #2）：去重预警与三态决策。

#1 列表里的去重预警不得指向自己（同一对论文的双向预警行按「本篇 + 对方」合并成一条）；
#2 三态决策：谁是新上传按上传时间判定（与实参顺序无关）、决策时清掉旧指针、
   已决策的论文对不因重新解析而重开、扫描候选排除 archived。
夹具直插 papers 行并经 jobs._write_alert_pair 落双向预警（与解析完成后的真实写法一致），
不依赖 PDF 解析；用完即清。
"""
from __future__ import annotations

import uuid

import pytest

from app import db, jobs

_SEQ = iter(range(1, 9999))
_T0 = 1_700_000_000.0


def _pid() -> str:
    return f"p_fx{uuid.uuid4().hex[:10]}"


def _arxiv() -> str:
    """每次调用派生唯一 arXiv 基 id（同基即同族，且不与其它用例的论文互配）。"""
    return f"2699.{next(_SEQ):05d}"


def _paper(pid: str, title: str, *, created: float, arxiv: str = "", version: str = "",
           status: str = "active") -> dict:
    """直插 papers 行；created_at 显式给定——决策的「新/旧」角色按上传时间判定。"""
    with db.tx() as c:
        c.execute(
            "INSERT INTO papers(id,title,file_path,file_hash,arxiv_id,version,status,"
            "created_at,meta_json,doc_type) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (pid, title, f"x/{pid}.pdf", f"h_{pid}", arxiv, version, status, created,
             "{}", "paper"))
    return _row(pid)


def _row(pid: str) -> dict:
    return dict(db.query("SELECT * FROM papers WHERE id=?", (pid,))[0])


def _ptr(pid: str) -> tuple[str, str, str]:
    r = _row(pid)
    return r["status"], r["supersedes"], r["superseded_by"]


def _drop(*pids: str) -> None:
    for pid in pids:
        with db.tx() as c:
            c.execute("DELETE FROM dedup_alerts WHERE new_paper_id=? OR existing_paper_id=?",
                      (pid, pid))
            c.execute("DELETE FROM jobs WHERE paper_id=?", (pid,))
            c.execute("DELETE FROM papers WHERE id=?", (pid,))


def _pending_pair(x: str, y: str) -> int:
    """x↔y 这一对的 pending 预警行数（双向各一行）。"""
    return db.query(
        "SELECT COUNT(*) c FROM dedup_alerts WHERE status='pending' AND "
        "((new_paper_id=? AND existing_paper_id=?) OR (new_paper_id=? AND existing_paper_id=?))",
        (x, y, y, x))[0]["c"]


def _pending(*pids: str) -> int:
    return db.query(
        "SELECT COUNT(*) c FROM dedup_alerts WHERE status='pending' AND "
        "(new_paper_id IN (?,?) OR existing_paper_id IN (?,?))", (*pids, *pids))[0]["c"]


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient

    from app.main import app
    return TestClient(app)


@pytest.fixture()
def pair():
    """同族两版：A 先上传（v7）、B 后上传（v1）——对应「先传 v7 后传 v1」。
    B 解析完成时写双向 pending 预警 + 按版本号的自动指针（v7.supersedes=v1）。"""
    a, b, base = _pid(), _pid(), _arxiv()
    _paper(a, "Fixlib Pair Paper", created=_T0, arxiv=base, version="v7")
    _paper(b, "Fixlib Pair Paper", created=_T0 + 60, arxiv=base, version="v1")
    jobs._write_alert_pair(_row(b), _row(a), 0.93, {"title": 1.0})
    yield a, b
    _drop(a, b)


def _reset_pair(*pids: str) -> None:
    with db.tx() as c:
        c.execute("UPDATE papers SET status='active', supersedes='', superseded_by='' "
                  "WHERE id IN (?,?)", tuple(pids))


# ---------- #1 列表预警指向自己 ----------

def test_list_alerts_merge_pair_and_never_point_to_self(pair, client):
    a, b = pair
    by_id = {p["id"]: p for p in client.get("/api/papers").json()["papers"]}
    for pid, other in ((a, b), (b, a)):
        alerts = by_id[pid]["dedup_alerts"]
        assert all(x["other_paper_id"] != pid for x in alerts), "预警不得指向自己"
        assert len(alerts) == 1 and alerts[0]["other_paper_id"] == other, \
            "同一对论文的双向预警行应合并成一条"
        assert by_id[pid]["dedup_alert"]["duplicate_of"] == other
    # 方向按上传时间：先上传的 A 是「库中既有」，后上传的 B 是「新上传」
    assert by_id[a]["dedup_alert"]["direction"] == "existing"
    assert by_id[b]["dedup_alert"]["direction"] == "new"
    assert by_id[a]["dedup_alert"]["other_title"] == by_id[b]["title"]


def test_self_targeted_decision_rejected(pair, client):
    a, b = pair
    r = client.post(f"/api/papers/{a}/dedup-decision",
                    json={"decision": "cover", "target_id": a})
    assert r.status_code == 400, "决策双方是同一篇论文必须 400"
    assert _ptr(a) == ("active", b, ""), "被拒的决策不得落库（自动指针原样保留）"
    assert _pending(a, b) == 2


# ---------- #2(a) 决策角色按上传时间，不依赖实参顺序 ----------

def test_decision_role_follows_upload_order_on_existing_row(pair, client):
    a, b = pair
    # 在先上传（库中既有）的 A 那一行点「覆盖（启用新版）」→ 后上传的 B 接管，A 归档
    r = client.post(f"/api/papers/{a}/dedup-decision",
                    json={"decision": "cover", "target_id": b})
    assert r.status_code == 200, r.text
    assert _ptr(b) == ("active", a, ""), "覆盖：新上传的 B 成为 canonical"
    assert _ptr(a) == ("archived", "", b), "覆盖：库中既有版本归档并指向新版"
    # 响应键沿用请求实参（向后兼容）：new=路径论文，target=target_id 那篇
    assert (r.json()["new"]["id"], r.json()["target"]["id"]) == (a, b)
    _reset_pair(a, b)

    # 同一行点「保留库中版本」→ 保留先上传的 A，归档后上传的 B
    r = client.post(f"/api/papers/{a}/dedup-decision",
                    json={"decision": "keep", "target_id": b})
    assert r.status_code == 200, r.text
    assert _ptr(a) == ("active", "", ""), "保留：库中既有版本保持 active"
    assert _ptr(b) == ("archived", "", a), "保留：新上传的那篇归档"


# ---------- #2(b) 决策时清理自动判定写入的旧指针 ----------

@pytest.mark.parametrize("decision, want_a, want_b", [
    ("cover", ("archived", "", "B"), ("active", "A", "")),
    ("keep", ("active", "", ""), ("archived", "", "A")),
    ("coexist", ("active", "", ""), ("active", "", "")),
])
def test_decision_clears_stale_auto_pointers(pair, client, decision, want_a, want_b):
    a, b = pair
    assert _ptr(a) == ("active", b, "") and _ptr(b) == ("active", "", a), \
        "测试前提：预警写入的自动版本指针在决策前双向在场"
    r = client.post(f"/api/papers/{b}/dedup-decision",
                    json={"decision": decision, "target_id": a})
    assert r.status_code == 200, r.text
    resolve = {"A": a, "B": b}
    assert _ptr(a) == tuple(resolve.get(x, x) for x in want_a)
    assert _ptr(b) == tuple(resolve.get(x, x) for x in want_b)


# ---------- #2(c) 重新解析不得让已决策的论文对重开 ----------

def test_rescan_does_not_reopen_decided_pair(pair, client):
    a, b = pair
    r = client.post(f"/api/papers/{b}/dedup-decision",
                    json={"decision": "cover", "target_id": a})
    assert r.status_code == 200, r.text
    snapshot = (_ptr(a), _ptr(b))
    for pid in (a, b):          # 任一侧重新解析后的内容级查重
        jobs.post_parse_dedup(pid)
    assert (_ptr(a), _ptr(b)) == snapshot, "已决策对的状态与指针不得被改回自动判定"
    assert _pending(a, b) == 0, "已决策的论文对不得重新出现 pending 预警"
    assert {r0["status"] for r0 in db.query(
        "SELECT status FROM dedup_alerts WHERE new_paper_id IN (?,?) "
        "OR existing_paper_id IN (?,?)", (a, b, a, b))} == {"cover"}, "终态行原样保留"
    listing = {p["id"]: p for p in client.get("/api/papers?include_archived=1").json()["papers"]}
    assert "dedup_alerts" not in listing[a] and "dedup_alerts" not in listing[b]


def test_rebuild_families_keeps_pair_linked_only_by_decision(client):
    """无 arXiv/DOI、仅靠人工决策成簇的论文对：族重建必须认决策落库的状态写法
    （决策写 cover/keep/coexist，旧版族重建只认 covered/kept/coexisted → 下次重建即拆族）。"""
    x, y = _pid(), _pid()
    try:
        _paper(x, "Fixlib Decision Family Paper", created=_T0)
        _paper(y, "Fixlib Decision Family Paper Two", created=_T0 + 60)
        db.create_dedup_alert(y, x, 0.9, {}, "预警")       # 决策落在 pending 预警上（真实流程）
        r = client.post(f"/api/papers/{y}/dedup-decision",
                        json={"decision": "coexist", "target_id": x})
        assert r.status_code == 200, r.text
        assert db.query("SELECT status FROM dedup_alerts WHERE new_paper_id=?", (y,))[0]["status"] \
            == "coexist", "测试前提：决策把预警落成终态（写的是决策名）"
        assert _ptr(x) == ("active", "", "") and _ptr(y) == ("active", "", "")
        jobs.rebuild_families()
        fx = db.query("SELECT family_id FROM papers WHERE id=?", (x,))[0]["family_id"]
        fy = db.query("SELECT family_id FROM papers WHERE id=?", (y,))[0]["family_id"]
        assert fx == fy != "", "已决策对是族边：重建后不得拆成两个单成员族"
    finally:
        _drop(x, y)


# ---------- #2 扫描候选排除 archived ----------

def test_scan_prefers_active_over_archived_candidate():
    base = _arxiv()
    p1, p7, new = _pid(), _pid(), _pid()
    try:
        _paper(p1, "Fixlib Candidate Paper", created=_T0, arxiv=base, version="v1")
        # v7 曾因「保留库中版本」决策被归档（版本号更高但不在库中生效）
        _paper(p7, "Fixlib Candidate Paper", created=_T0 + 60, arxiv=base, version="v7",
               status="archived")
        _paper(new, "Fixlib Candidate Paper", created=_T0 + 120, arxiv=base, version="v2")
        res = jobs.dedup_scan(new)
        assert res and res["passed"]
        assert res["duplicate_of"] == p1, "预警应指向库中 active 版本，而非已归档版本"
        assert _pending_pair(new, p1) == 2 and _pending_pair(new, p7) == 0
    finally:
        _drop(p1, p7, new)
