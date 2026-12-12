"""fixlib 回归（审查清单 #12 / #13 / #14 / #15c-e）：导出路径穿越、推荐画像、术语边界、
指标计数、limit 下限、copilot 翻译 404。

数据目录是 conftest 的会话隔离目录；本文件自建的行、术语与文件用完即清。
"""
from __future__ import annotations

import json
import random
import time
import uuid

import pytest

from app import db, threads_store, translate
from app.agents import recommend
from app.config import DATA_DIR


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient

    from app.main import app
    return TestClient(app)


def _pid() -> str:
    return f"p_fxm{uuid.uuid4().hex[:10]}"


# ---------- #12 md/html 导出路径穿越 ----------

def test_md_export_rejects_path_traversal_paper_id(client):
    """`..\\<name>` 作为 paper_id 会拼进 DocIR 读取路径与 exports/ 输出文件名。"""
    stem = f"zzfx{uuid.uuid4().hex[:6]}"
    outside_docir = DATA_DIR / f"{stem}.json"       # 数据目录根下（docir/ 与 exports/ 之外）
    stray_out = DATA_DIR / f"{stem}.zh.academic.md"
    outside_docir.write_text(json.dumps(
        {"meta": {"title": "traversal"}, "blocks": [], "tables": [], "figures": []}),
        encoding="utf-8")
    try:
        r = client.get(f"/api/papers/..%5C{stem}/export", params={"fmt": "md"})
        assert r.status_code == 404, "论文行不存在必须 404，不得按 id 拼路径读取"
        assert not stray_out.exists(), "不得在 exports/ 之外写文件"
    finally:
        outside_docir.unlink(missing_ok=True)
        stray_out.unlink(missing_ok=True)


# ---------- #13 推荐反馈只存增量 ----------

def test_feedback_profile_keeps_library_baseline_out_of_stored_deltas():
    user = f"fx{uuid.uuid4().hex[:8]}"
    # 随机段不含 s / e：recommend._tokens 会做去复数词干（…s → …），词尾撞上 s 时
    # 画像里的键就和 tag 对不上，用例会随机失败
    tag = "fixq" + "".join(random.choices("bcdfghjklmnpqrtvwxyz", k=6))
    lib_title = f"{tag} zorba quux report"
    cand_title = f"{tag} wobble xyloph"
    lib_pid, rec_id = _pid(), f"r_{uuid.uuid4().hex[:10]}"
    try:
        with db.tx() as c:
            c.execute("INSERT INTO papers(id,title,status,file_path,file_hash,created_at)"
                      " VALUES(?,?,?,?,?,?)", (lib_pid, lib_title, "active", "", f"h_{lib_pid}", 0.0))
            c.execute("INSERT INTO recommendations(id,user_id,title,arxiv_id,pdf_url,scores,"
                      "reason,created_at) VALUES(?,?,?,?,?,?,?,?)",
                      (rec_id, user, cand_title, "", "", "{}", "r", time.time()))
        base = recommend.profile_keywords(user, limit=10_000)
        assert base[tag] == 1 and base["zorba"] == 1, "测试前提：库内标题词频基线各 1"

        recommend.record_feedback(rec_id, user, 1)
        recommend.record_feedback(rec_id, user, 1)
        kw = recommend.profile_keywords(user, limit=10_000)
        assert kw["wobble"] == 4 and kw["xyloph"] == 4, "每次 👍 +2：两次后应为 4"
        assert kw[tag] == base[tag] + 4, "被赞词 = 库内基线 + 反馈增量"
        assert kw["zorba"] == base["zorba"], "库内基线词频不得被写进画像后逐次放大"
        stored = json.loads(db.query(
            "SELECT keywords FROM user_profiles WHERE user_id=?", (user,))[0]["keywords"])
        assert set(stored) == {tag, "wobble", "xyloph"}, "画像只存反馈增量，不并入基础词频"
    finally:
        with db.tx() as c:
            c.execute("DELETE FROM papers WHERE id=?", (lib_pid,))
            c.execute("DELETE FROM recommendations WHERE id=?", (rec_id,))
            c.execute("DELETE FROM recommend_feedback WHERE user_id=?", (user,))
            c.execute("DELETE FROM user_profiles WHERE user_id=?", (user,))


# ---------- #14 术语替换的词边界 ----------

@pytest.fixture()
def _terms():
    added: list[str] = []
    yield added
    for t in added:
        db.delete_terminology(t)


def test_ascii_term_requires_word_boundary(_terms):
    db.upsert_terminology("AI", "人工智能")
    _terms.append("AI")
    assert [t["term"] for t in translate.hit_terms("maintain said detail AI")] == ["AI"], \
        "maintain/said/detail 内的 ai 子串不得命中术语 AI"
    protected, mapping = translate.protect("maintain said detail AI")
    assert protected == "maintain said detail ⟦1⟧" and mapping == {1: "人工智能"}
    restored, ok = translate.restore(protected, mapping)
    assert ok and restored == "maintain said detail 人工智能"
    # 边界允许标点/连字符/空白：BERT-large、(AI) 仍命中；BERTology 不命中
    db.upsert_terminology("BERT", "双向编码器")
    _terms.append("BERT")
    out, _ = translate.protect("(BERT) BERT-large BERTology")
    assert out == "(⟦1⟧) ⟦1⟧-large BERTology"


def test_cjk_term_keeps_substring_match(_terms):
    db.upsert_terminology("神经网络", "neural network")
    _terms.append("神经网络")
    assert translate.hit_terms("深度神经网络模型")[0]["term"] == "神经网络", \
        "纯中文术语两侧是汉字也算命中（保持原行为）"
    protected, mapping = translate.protect("本文采用深度神经网络模型。")
    restored, ok = translate.restore(protected, mapping)
    assert ok and restored == "本文采用深度neural network模型。"


# ---------- #15(c) /api/metrics 的 in_flight 不得变负 ----------

def test_metrics_in_flight_survives_rate_limited_requests(monkeypatch, client):
    from app import main
    monkeypatch.setattr(main._limiter, "rate", 1)       # 1 次/分：首个请求放行，其后 429
    main._limiter.reset()
    try:
        before = client.get("/api/metrics").json()["requests"]["in_flight"]
        codes = [client.post("/api/papers", headers={"X-User-Id": "fixlib-rl"},
                             files={"file": ("x.pdf", b"x", "application/pdf")}).status_code
                 for _ in range(4)]
        assert codes[0] == 400 and codes[1:] == [429, 429, 429], codes
        after = client.get("/api/metrics").json()["requests"]
        assert after["rate_limited"] >= 3
        # 两次读数都取自 metrics 请求自身在途期间（各含自己这一次），应相等且不为负
        assert after["in_flight"] == before >= 0, "429 分支不得与 finally 重复扣减 in_flight"
    finally:
        main._limiter.reset()


# ---------- #15(d) limit 下限 ----------

def test_negative_limit_does_not_dump_whole_table(client):
    base = f"fx{uuid.uuid4().hex[:8]}"
    convs = [f"{base}_{i}" for i in range(3)]
    threads_store.init()
    try:
        with db.tx() as c:
            c.executemany("INSERT INTO qa_logs(ts,module) VALUES(?,?)",
                          [(time.time(), "fixlib_limit") for _ in range(205)])
        for conv in convs:
            for turn in range(1, 4):
                threads_store.start_thread(f"{conv}:{turn}", conv, turn, "q", [])

        logs = client.get("/api/audit/prompts", params={"limit": -1}).json()["logs"]
        assert 0 < len(logs) <= 200, "负 limit 不得绕过上限返回全表"
        assert 0 < len(threads_store.list_threads(convs[0], "", -1)) < 3
        listed = threads_store.list_conversations(-1)
        assert 0 < len(listed) and sum(1 for c in listed if c["id"] in convs) < 3
        assert 0 < len(threads_store.conversation_turns(convs[0], -1)) < 3
    finally:
        with db.tx() as c:
            c.execute("DELETE FROM qa_logs WHERE module='fixlib_limit'")
            c.execute("DELETE FROM chat_threads WHERE conversation_id LIKE ?", (f"{base}_%",))
            c.execute("DELETE FROM chat_conversations WHERE conversation_id LIKE ?",
                      (f"{base}_%",))


# ---------- #15(e) copilot 翻译：论文未解析 → 404 ----------

def test_copilot_translate_unparsed_paper_is_404(client):
    r = client.post("/api/copilot/translate", json={"paper_id": _pid(), "scope": "full"})
    assert r.status_code == 404, "论文未解析/不存在应 404，而非 FileNotFoundError 500"
