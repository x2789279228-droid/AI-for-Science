"""答案级缓存补测（A1）：answer_cache 的命中/未命中、TTL、刷盘、统计与降级。

全部在 tmp_path 的独立 SQLite 库上执行（打桩 ac.db.tx/query/now，不碰会话库）；
每个用例显式钉住用到的 settings 字段（enabled / ttl / max_rows），不依赖 .env。
"""
from __future__ import annotations

import hashlib
import sqlite3
from contextlib import contextmanager

import pytest

from app import answer_cache as ac
from app import cache
from app.config import settings
from app.llm import prompts

_DDL = """
CREATE TABLE answer_cache (
  key             TEXT PRIMARY KEY,
  question        TEXT NOT NULL,
  paper_ids_json  TEXT NOT NULL,
  doc_mode        TEXT NOT NULL,
  thinking_effort TEXT NOT NULL,
  model           TEXT NOT NULL,
  prompt_version  TEXT NOT NULL,
  data_revision   INTEGER NOT NULL,
  memory_revision INTEGER NOT NULL,
  answer          TEXT NOT NULL,
  claims_json     TEXT DEFAULT '[]',
  guardrails_json TEXT DEFAULT '[]',
  mode            TEXT DEFAULT '',
  anchors_json    TEXT DEFAULT '{}',
  trace_json      TEXT DEFAULT '[]',
  created_at      REAL NOT NULL,
  hits            INTEGER DEFAULT 0
);
"""


class _Env:
    """tmp SQLite + 可控时钟 + 独立 settings。"""

    def __init__(self, tmp_path, monkeypatch):
        self.db_path = tmp_path / "answer_cache.db"
        conn = sqlite3.connect(self.db_path)
        conn.executescript(_DDL)
        conn.commit()
        conn.close()
        self.clock = {"t": 1000.0}
        self._monkeypatch = monkeypatch

        @contextmanager
        def fake_tx():
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            try:
                yield conn
                conn.commit()
            finally:
                conn.close()

        def fake_query(sql, params=()):
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            try:
                return [dict(r) for r in conn.execute(sql, params).fetchall()]
            finally:
                conn.close()

        monkeypatch.setattr(ac.db, "tx", fake_tx)
        monkeypatch.setattr(ac.db, "query", fake_query)
        monkeypatch.setattr(ac.db, "now", lambda: self.clock["t"])
        monkeypatch.setattr(settings, "answer_cache_enabled", True)
        monkeypatch.setattr(settings, "answer_cache_ttl_s", 86400)
        monkeypatch.setattr(settings, "answer_cache_max_rows", 2000)
        ac.reset_stats()
        ac._hits_pending.clear()

    def rows(self, sql: str, params=()) -> list[dict]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()

    def exec(self, sql: str, params=()):
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()

    def store(self, key: str, final: dict | None = None, **kw):
        final = final if final is not None else {
            "answer": "答案正文", "mode": "generative", "claims": [], "guardrails": [],
            "anchors": {}, "trace": []}
        params = {"question": "问题 q", "paper_ids": ["p1"], "doc_mode": "paper",
                  "thinking_effort": "auto", "model": "m", "use_memory": False}
        params.update(kw)
        ac.store(key, final, **params)

    def cleanup(self):
        ac._hits_pending.clear()
        ac.reset_stats()


@pytest.fixture()
def env(tmp_path, monkeypatch):
    e = _Env(tmp_path, monkeypatch)
    yield e
    e.cleanup()


# ---------- 归一化 / prompt 指纹 ----------

def test_normalize_question_collapses_whitespace_and_lowercases():
    """问题归一化：strip + 小写 + 空白折叠；中文与空值安全。"""
    assert ac.normalize_question("  How\t Does\nX  WORK? ") == "how does x work?"
    assert ac.normalize_question(" 注意力  机制 ") == "注意力 机制"
    assert ac.normalize_question(None) == ""
    assert ac.normalize_question("   ") == ""


def test_prompt_fingerprint_deterministic_and_version_sensitive(monkeypatch):
    """提示词指纹 = 排序后 module:version 的 sha256[:16]；顺序无关、版本变化即变。"""
    cat = [{"module": "translate", "version": "1"}, {"module": "qa", "version": "2"}]
    monkeypatch.setattr(prompts, "catalog", lambda: list(cat))
    expected = hashlib.sha256(b"qa:2|translate:1").hexdigest()[:16]
    assert ac.prompt_fingerprint() == expected
    # 目录顺序无关
    monkeypatch.setattr(prompts, "catalog", lambda: list(reversed(cat)))
    assert ac.prompt_fingerprint() == expected
    # 任一版本 bump → 指纹变化
    monkeypatch.setattr(prompts, "catalog",
                        lambda: [{"module": "qa", "version": "3"},
                                 {"module": "translate", "version": "1"}])
    assert ac.prompt_fingerprint() != expected
    # 缺字段兜底 '?'
    monkeypatch.setattr(prompts, "catalog", lambda: [{"module": "qa"}])
    assert ac.prompt_fingerprint() == hashlib.sha256(b"qa:?").hexdigest()[:16]


def test_prompt_fingerprint_catalog_failure_is_stable_fallback(monkeypatch):
    """提示词目录读取失败不抛异常：退到固定 'unavailable' 标识（本轮不命中旧行）。"""
    def boom():
        raise RuntimeError("catalog down")

    monkeypatch.setattr(prompts, "catalog", boom)
    assert ac.prompt_fingerprint() == hashlib.sha256(b"unavailable").hexdigest()[:16]


# ---------- lookup / store ----------

def test_lookup_miss_returns_none_and_counts_miss(env):
    """未命中：返回 None，misses +1，不写任何行。"""
    assert ac.lookup("no_such_key") is None
    st = ac.stats()
    assert (st["hits"], st["misses"], st["errors"], st["entries"]) == (0, 1, 0, 0)
    assert st["hit_rate"] == 0.0


def test_store_then_lookup_replays_fields_and_ages(env):
    """store → lookup：回放 answer/claims/guardrails/mode/anchors/trace 与 cache_age_s。"""
    final = {"answer": "最终答案", "mode": "extractive",
             "claims": [{"text": "断言", "status": "supported"}],
             "guardrails": ["g1"], "anchors": {"E1": {"page": 2}},
             "trace": [{"kind": "trace", "data": {"n": 1}}]}
    env.store("k_round", final)
    env.clock["t"] = 1010.0
    hit = ac.lookup("k_round")
    assert hit is not None and hit["cached"] is True
    assert hit["answer"] == "最终答案" and hit["mode"] == "extractive"
    assert hit["claims"] == final["claims"] and hit["guardrails"] == ["g1"]
    assert hit["anchors"] == {"E1": {"page": 2}} and hit["trace"] == final["trace"]
    assert hit["cache_age_s"] == 10
    assert hit["data_revision"] == cache.get_revision()
    assert ac._hits_pending["k_round"] == 1
    st = ac.stats()
    assert (st["hits"], st["misses"], st["entries"]) == (1, 0, 1)
    assert st["hit_rate"] == 1.0


def test_lookup_expired_entry_deleted_and_counted_as_miss(env, monkeypatch):
    """TTL 过期：命中行被 DELETE，按 miss 计数。"""
    monkeypatch.setattr(settings, "answer_cache_ttl_s", 100)
    env.store("k_exp")
    env.clock["t"] = 1101.0                       # age 101 > ttl 100
    assert ac.lookup("k_exp") is None
    assert env.rows("SELECT key FROM answer_cache") == [], "过期行应顺手删除"
    st = ac.stats()
    assert st["misses"] == 1 and st["hits"] == 0
    assert ac._hits_pending.get("k_exp") is None


def test_lookup_disabled_returns_none_without_counting(env, monkeypatch):
    """开关关闭：lookup/store 都直接返回，不查不写、不计数。"""
    monkeypatch.setattr(settings, "answer_cache_enabled", False)
    env.store("k_off")
    assert env.rows("SELECT key FROM answer_cache") == []
    assert ac.lookup("k_off") is None
    st = ac.stats()
    assert (st["hits"], st["misses"], st["errors"]) == (0, 0, 0)
    assert st["enabled"] is False


def test_lookup_db_error_degrades_to_miss_not_raises(env, monkeypatch):
    """DB 异常降级为 miss 并计 errors，不把缓存故障抛进问答主流程。"""
    def boom(*a, **k):
        raise sqlite3.OperationalError("db locked")

    monkeypatch.setattr(ac.db, "query", boom)
    assert ac.lookup("k_err") is None
    st = ac.stats()                              # stats 内 db.query 同样失败 → entries=-1
    assert st["errors"] == 1 and st["entries"] == -1


def test_lookup_malformed_json_row_counts_error_and_returns_none(env):
    """坏行（claims_json 非法 JSON）：decode 异常走降级分支，返回 None 且 errors+1。"""
    env.exec(
        "INSERT INTO answer_cache(key,question,paper_ids_json,doc_mode,thinking_effort,"
        "model,prompt_version,data_revision,memory_revision,answer,claims_json,"
        "guardrails_json,mode,anchors_json,trace_json,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("k_bad", "q", "[]", "paper", "auto", "m", "v", 0, -1, "a", "{bad json",
         "[]", "generative", "{}", "[]", 1000.0))
    assert ac.lookup("k_bad") is None
    assert ac.stats()["errors"] == 1


def test_store_skips_uncacheable_rounds(env, monkeypatch):
    """空答案 / mode=none / 执行失败文案 / user_stopped 本轮都不落缓存。"""
    cases = [
        ("k_empty", {"answer": "   ", "mode": "generative"}),
        ("k_none", {"answer": "有内容", "mode": "none"}),
        ("k_fail", {"answer": "[执行失败：boom]", "mode": "generative"}),
        ("k_stop", {"answer": "半截", "mode": "generative",
                    "guardrails": ["user_stopped:user"]}),
    ]
    for key, final in cases:
        env.store(key, final)
    assert env.rows("SELECT key FROM answer_cache") == []
    # 开关关闭时连正常轮也不写
    monkeypatch.setattr(settings, "answer_cache_enabled", False)
    env.store("k_disabled", {"answer": "正常答案", "mode": "generative"})
    assert env.rows("SELECT key FROM answer_cache") == []


def test_store_truncates_long_answer_and_claims_with_explicit_markers(env):
    """超长 answer / claims 截断并写 answer_cache_truncated:* 标记（不静默截断）。"""
    long_answer = "长" * 9001
    huge_claims = [{"text": "x" * 200001}]
    env.store("k_trunc", {"answer": long_answer, "mode": "generative",
                          "claims": huge_claims, "guardrails": [], "anchors": {}})
    row = env.rows("SELECT answer, claims_json, guardrails_json FROM answer_cache "
                   "WHERE key='k_trunc'")[0]
    assert len(row["answer"]) == 8000
    assert len(row["claims_json"]) <= 200000
    assert "answer_cache_truncated:answer" in row["guardrails_json"]
    assert "answer_cache_truncated:claims" in row["guardrails_json"]


def test_store_prunes_expired_rows_and_respects_max_rows(env, monkeypatch):
    """写入顺带 prune：超 max_rows 淘汰最旧；TTL 过期行在下次写入时清理。"""
    monkeypatch.setattr(settings, "answer_cache_ttl_s", 100)
    monkeypatch.setattr(settings, "answer_cache_max_rows", 3)
    for i, key in enumerate(("k1", "k2", "k3", "k4")):
        env.clock["t"] = 1000.0 + i
        env.store(key)
    # 第 4 条写入时行数 4 > 3 → 淘汰 created_at 最旧的 k1
    left = {r["key"] for r in env.rows("SELECT key FROM answer_cache")}
    assert left == {"k2", "k3", "k4"}
    # TTL：时钟前进到所有旧行过期，再写 k5 → 旧行全部被清，只剩 k5
    env.clock["t"] = 1200.0
    env.store("k5")
    left = {r["key"] for r in env.rows("SELECT key FROM answer_cache")}
    assert left == {"k5"}


# ---------- flush_hits / stats ----------

def test_flush_hits_batches_pending_counts_and_noop_when_empty(env):
    """命中计数内存累计；flush_hits 批量落库并按待落键条数返回；无待落时不写。"""
    env.store("k_hits")
    hit1 = ac.lookup("k_hits")
    hit2 = ac.lookup("k_hits")
    assert hit1 is not None and hit1["answer"] == "答案正文"
    assert hit2 is not None and hit2["answer"] == "答案正文"
    assert ac._hits_pending == {"k_hits": 2}
    assert ac.flush_hits() == 1
    assert env.rows("SELECT hits FROM answer_cache WHERE key='k_hits'")[0]["hits"] == 2
    assert ac._hits_pending == {}
    assert ac.flush_hits() == 0, "无待落计数 → 零写入"


def test_flush_hits_swallows_db_error_and_keeps_pending(env, monkeypatch):
    """flush_hits 落库失败不抛（观测性尽力而为），待落计数保留供下次重试。"""
    ac._hits_pending["k_keep"] = 3

    def boom():
        raise sqlite3.OperationalError("locked")

    monkeypatch.setattr(ac.db, "tx", boom)
    assert ac.flush_hits() == 0
    assert ac._hits_pending.get("k_keep") == 3


def test_stats_shape_counters_and_reset(env):
    """stats 返回健康面板所需字段；hit_rate 在无请求时为 None，reset_stats 清零进程计数。"""
    env.clock["t"] = 1000.0
    st0 = ac.stats()
    assert set(st0) == {"enabled", "entries", "hits", "misses", "errors",
                        "hit_rate", "ttl_s", "max_rows"}
    assert st0["hit_rate"] is None and st0["entries"] == 0
    assert st0["ttl_s"] == 86400 and st0["max_rows"] == 2000
    # 1 miss + 1 hit → hit_rate 0.5
    assert ac.lookup("k_absent") is None
    env.store("k_present")
    hit_present = ac.lookup("k_present")
    assert hit_present is not None and hit_present["answer"] == "答案正文"
    st = ac.stats()
    assert (st["hits"], st["misses"], st["entries"]) == (1, 1, 1)
    assert st["hit_rate"] == 0.5
    ac.reset_stats()
    assert ac.stats()["hits"] == 0 and ac.stats()["misses"] == 0
