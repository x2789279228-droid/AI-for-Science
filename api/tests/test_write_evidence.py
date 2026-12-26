"""write_evidence.py 纯函数单测（T0-2）：三种门禁日志解析 / 证据日期 / README 区块渲染。

解析器是 README / /judge / /health 数字唯一事实源的入口——正则漂移会让全站数字
静默归零，所以每个字段的提取都有归档真实格式样本钉住。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import write_evidence as we

# ---------- parse_pytest ----------

def test_parse_pytest_archive_format():
    text = "747 passed, 1 skipped, 1 warning in 205.35s (0:03:25)"
    r = we.parse_pytest(text)
    assert r == {"passed": 747, "failed": 0, "errors": 0, "skipped": 1, "total": 748}


def test_parse_pytest_with_failures_and_errors():
    text = "2 failed, 980 passed, 1 error, 1 skipped in 300s"
    r = we.parse_pytest(text)
    assert r["passed"] == 980 and r["failed"] == 2 and r["errors"] == 1
    assert r["total"] == 984


def test_parse_pytest_empty_log_zeroes():
    assert we.parse_pytest("")["total"] == 0
    assert we.parse_pytest("no summary line here")["passed"] == 0


def test_parse_pytest_prefers_parallel_summary():
    """并行日志里第一个 `N passed` 是分片数；必须认「并行合计：」合计行（旧日志无后缀也兼容）。"""
    text = ("  [分片 0] 完成 · 153 passed · 116s · rc=0\n"
            "  [分片 5] 完成 · 9 passed · 169s · rc=0\n"
            "\n并行合计：1757 passed · 0 failed · 0 errors · 4 skipped · 墙钟 171s（6 进程）\n")
    r = we.parse_pytest(text)
    assert r == {"passed": 1757, "failed": 0, "errors": 0, "skipped": 4, "total": 1761}
    old = ("  [分片 0] 完成 · 153 passed\n"
           "\n并行合计：1757 passed · 墙钟 171s（6 进程）\n")
    assert we.parse_pytest(old)["passed"] == 1757


# ---------- parse_vitest ----------

def test_parse_vitest_current_format():
    text = (" Test Files  10 passed (10)\n"
            "      Tests  41 passed (41)\n"
            "   Duration  2.70s\n")
    r = we.parse_vitest(text)
    assert r == {"passed": 41, "failed": 0, "skipped": 0, "total": 41}


def test_parse_vitest_with_fail_and_skip():
    text = " Tests  38 passed | 2 failed | 1 skipped (41)\n"
    r = we.parse_vitest(text)
    assert r == {"passed": 38, "failed": 2, "skipped": 1, "total": 41}


# ---------- parse_playwright ----------

def test_parse_playwright_pass_line():
    r = we.parse_playwright("  29 passed (2.9m)\n")
    assert r == {"passed": 29, "failed": 0, "skipped": 0, "total": 29}


def test_parse_playwright_skipped_mentioned():
    r = we.parse_playwright("  36 passed, 1 skipped (5.2m)\n")
    assert r["skipped"] == 1 and r["total"] == 37


# ---------- 日志日期 ----------

def test_log_mtime_of_existing_and_missing(tmp_path):
    p = tmp_path / "pytest.log"
    p.write_text("1 passed", encoding="utf-8")
    assert we._log_mtime(p) != ""
    assert we._log_mtime(tmp_path / "absent.log") == ""
    empty = tmp_path / "empty.log"
    empty.write_text("", encoding="utf-8")
    assert we._log_mtime(empty) == ""  # 空日志不算有效证据


# ---------- freshness（STALE 守卫）----------

def test_freshness_stale_when_sources_newer(tmp_path, monkeypatch):
    pl = tmp_path / "pytest.log"; pl.write_text("1 passed", encoding="utf-8")
    el = tmp_path / "e2e.log"; el.write_text("1 passed", encoding="utf-8")
    vl = tmp_path / "vitest.log"; vl.write_text("1 passed", encoding="utf-8")
    src = tmp_path / "api" / "app"
    src.mkdir(parents=True)
    (src / "late.py").write_text("x = 1", encoding="utf-8")
    # 把源码文件 mtime 推到日志之后
    import os
    future = pl.stat().st_mtime + 3600
    os.utime(src / "late.py", (future, future))
    monkeypatch.setattr(we, "ROOT", tmp_path)
    monkeypatch.setattr(we, "STALE_SOURCE_DIRS", ("api/app",))
    monkeypatch.setattr(we, "STALE_SKIP_PREFIXES", ())   # 夹具路径本身在 _ses_ 下，绕过前缀跳过
    monkeypatch.setattr(we, "STALE_SKIP_PARTS", {"__pycache__"})   # tmp 路径含 pytest-of-Admin，同样绕过
    monkeypatch.setattr(we, "STALE_SKIP_PREFIXES", ())
    out = we.freshness(pl, el, vl)
    assert out["stale"] is True and out["staleNote"] != ""
    assert set(out["dates"]) == {"pytest", "e2e", "vitest"}


def test_freshness_fresh_when_logs_newer(tmp_path, monkeypatch):
    import os
    pl = tmp_path / "pytest.log"; pl.write_text("1 passed", encoding="utf-8")
    el = tmp_path / "e2e.log"; el.write_text("1 passed", encoding="utf-8")
    vl = tmp_path / "vitest.log"; vl.write_text("1 passed", encoding="utf-8")
    src = tmp_path / "scripts"
    src.mkdir()
    (src / "early.py").write_text("x = 1", encoding="utf-8")
    past = pl.stat().st_mtime - 3600
    os.utime(src / "early.py", (past, past))
    monkeypatch.setattr(we, "ROOT", tmp_path)
    monkeypatch.setattr(we, "STALE_SOURCE_DIRS", ("scripts",))
    monkeypatch.setattr(we, "STALE_SKIP_PREFIXES", ())
    out = we.freshness(pl, el, vl)
    assert out["stale"] is False and out["staleNote"] == ""


def test_freshness_no_logs_is_not_stale(tmp_path, monkeypatch):
    monkeypatch.setattr(we, "ROOT", tmp_path)
    monkeypatch.setattr(we, "STALE_SOURCE_DIRS", ())
    out = we.freshness(tmp_path / "a.log", tmp_path / "b.log", tmp_path / "c.log")
    assert out["stale"] is False and out["dates"] == {"pytest": "", "e2e": "", "vitest": ""}


def _seal_fixture(tmp_path, monkeypatch):
    import os
    repo = tmp_path / "repo"
    (repo / "api" / "app").mkdir(parents=True)
    (repo / "api" / "app" / "a.py").write_text("x = 1\ny = 2\n", encoding="utf-8")
    logs = repo / "logs"
    logs.mkdir()
    pl = logs / "pytest.log"; pl.write_text("并行合计：10 passed · 0 failed · 0 errors · 2 skipped\n", encoding="utf-8")
    el = logs / "e2e.log"; el.write_text("10 passed\n", encoding="utf-8")
    vl = logs / "vitest.log"; vl.write_text("Tests  10 passed (10)\n", encoding="utf-8")
    monkeypatch.setattr(we, "ROOT", repo)
    monkeypatch.setattr(we, "STALE_SOURCE_DIRS", ("api/app",))
    monkeypatch.setattr(we, "STALE_SKIP_PREFIXES", ())
    monkeypatch.setattr(we, "STALE_SKIP_PARTS", {"__pycache__"})
    sp = we.write_seal(pl, el, vl, repo / "seal.json")
    return repo, pl, el, vl, sp, os


def test_freshness_seal_new_clone_mtime_order_no_false_stale(tmp_path, monkeypatch):
    """内容指纹模式：模拟全新克隆检出顺序（源码 mtime 晚于日志，内容未变）不得误报 STALE。"""
    repo, pl, el, vl, sp, os = _seal_fixture(tmp_path, monkeypatch)
    future = pl.stat().st_mtime + 7200
    os.utime(repo / "api" / "app" / "a.py", (future, future))
    out = we.freshness(pl, el, vl, seal_path=sp)
    assert out["mode"] == "seal" and out["stale"] is False and out["staleNote"] == ""
    # CRLF 检出差异同样不算变化（哈希前统一换行符）
    (repo / "api" / "app" / "a.py").write_bytes(b"x = 1\r\ny = 2\r\n")
    out2 = we.freshness(pl, el, vl, seal_path=sp)
    assert out2["stale"] is False, out2


def test_freshness_seal_detects_source_or_log_change(tmp_path, monkeypatch):
    repo, pl, el, vl, sp, _os = _seal_fixture(tmp_path, monkeypatch)
    (repo / "api" / "app" / "a.py").write_text("x = 1\ny = 3\n", encoding="utf-8")
    out = we.freshness(pl, el, vl, seal_path=sp)
    assert out["stale"] is True and "源码" in out["staleNote"]
    # 还原源码 → 不 stale；再改日志 → stale 且点名该日志
    (repo / "api" / "app" / "a.py").write_text("x = 1\ny = 2\n", encoding="utf-8")
    assert we.freshness(pl, el, vl, seal_path=sp)["stale"] is False
    pl.write_text("并行合计：9 passed · 0 failed · 0 errors · 2 skipped\n", encoding="utf-8")
    out2 = we.freshness(pl, el, vl, seal_path=sp)
    assert out2["stale"] is True and "pytest 日志" in out2["staleNote"]


# ---------- README 区块渲染 ----------

def _fake_ev() -> dict:
    return {
        "generatedAt": "2026-12-12 12:00 +08", "commit": "abc1234", "branch": "main",
        "dirty": False,
        "pytest": {"passed": 981, "failed": 0, "errors": 0, "skipped": 1, "total": 982},
        "e2e": {"passed": 37, "failed": 0, "skipped": 0, "total": 37},
        "vitest": {"passed": 41, "failed": 0, "skipped": 0, "total": 41},
        "eval": {"round": "eval-x", "gatesPassed": 20, "gatesTotal": 23,
                 "compareOk": True, "profile": "full", "baselineDate": "2026-11-30",
                 "kappa": {"pipeline": 0.0, "judge": 0.0, "n": 100, "label_source": "人工"}},
        "corpus": {"papers": 20, "references": 2391, "source": "scholar.db"},
        "freshness": {"dates": {"pytest": "2026-12-12 11:00", "vitest": "2026-12-12 10:00",
                                "e2e": "2026-12-12 09:00"}, "stale": False, "staleNote": ""},
    }


def test_gates_recent_contains_all_gates_and_dates():
    blocks = we.gen_readme_blocks(_fake_ev(), None)
    g = blocks["gates_recent"]
    assert "pytest **981 passed**" in g
    assert "vitest **41/41**" in g
    assert "Playwright e2e **37 条**" in g
    assert "2026-12-12 11:00" in g  # pytest 日志日期入册
    assert "STALE" not in g


def test_gates_recent_marks_dirty_and_stale():
    ev = _fake_ev()
    ev["dirty"] = True
    ev["freshness"]["stale"] = True
    g = we.gen_readme_blocks(ev, None)["gates_recent"]
    assert "未提交改动" in g and "STALE" in g


def test_test_numbers_block_mentions_vitest():
    blocks = we.gen_readme_blocks(_fake_ev(), None)
    assert "pnpm test:unit" in blocks["test_numbers"]
    assert "41 条" in blocks["test_numbers"]


def test_render_ts_includes_new_fields():
    ts = we.render_ts(_fake_ev())
    assert "vitest: { passed: 41" in ts
    assert "gateDates: { pytest: \"2026-12-12 11:00\"" in ts
    assert "dirty: false" in ts and "stale: false" in ts
    # 生成物必须仍是合法 TS 字面量：用 json 兜底校验花括号配平
    assert ts.count("{") == ts.count("}")


def test_render_summary_rows():
    s = we.render_summary(_fake_ev())
    assert "| vitest 前端单测 | 41 passed" in s
    assert "工作区状态：干净" in s
    assert "2026-12-12 11:00" in s
