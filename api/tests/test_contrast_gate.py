"""对比度门禁脚本（scripts/audit_theme_contrast.py）的时间机文字检查单测。

评审整改收尾：此前检查只看选择器的**首次出现**——媒体查询里的覆盖、伪类选择器、
分组选择器、同一规则里的第二个 color 都能绕过。这里对真实 tokens.css 逐皮肤解析，
用合成 CSS 逐种绕过手法验证门禁会拦截。
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = _ROOT / "scripts" / "audit_theme_contrast.py"


def _load():
    spec = importlib.util.spec_from_file_location("audit_theme_contrast", _SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def audit_mod():
    return _load()


@pytest.fixture(scope="module")
def theme_tables(audit_mod):
    root, themes = audit_mod.parse_tokens(audit_mod.DEFAULT_TOKENS.read_text(encoding="utf-8"))
    return root, themes


BASE = ".tm-year { color: var(--stage-ring); }\n.tm-stats { color: var(--stage-ring); }\n"


def _run(audit_mod, theme_tables, extra: str) -> tuple[int, int]:
    lines, fails, warns = audit_mod.audit_tm_text(BASE + extra, *theme_tables)
    assert all("|" in ln for ln in lines)
    return fails, warns


def test_tm_text_baseline_passes(audit_mod, theme_tables):
    assert _run(audit_mod, theme_tables, "") == (0, 0)


def test_tm_text_ink2_fails(audit_mod, theme_tables):
    """复检 B2 原始问题：--ink-2 在 --stage-bg 上不可读（classic 2.44:1）。"""
    fails, _ = _run(audit_mod, theme_tables, ".tm-stats { color: var(--ink-2); }\n")
    assert fails == 1


@pytest.mark.parametrize("extra", [
    "@media (max-width: 600px) { .tm-year { color: var(--ink-2); } }",   # 媒体查询内覆盖
    ".tm-year:hover { color: var(--ink-2); }",                             # 伪类
    ".x, span.tm-year { color: #475467; }",                                # 分组 + 标签.类 + 字面颜色
    ".tm-stats { color: var(--stage-ring); color: var(--ink-2); }",        # 同一规则第二个 color
    ".tm-year { background: var(--stage-bg); COLOR : var(--ink-2) ; }",    # 大小写/空格容错
], ids=["media", "pseudo", "grouped", "second-color", "case-space"])
def test_tm_text_bypass_attempts_are_caught(audit_mod, theme_tables, extra):
    fails, _ = _run(audit_mod, theme_tables, extra + "\n")
    assert fails >= 1, f"绕过手法未被拦截：{extra}"


def test_tm_text_near_miss_class_not_flagged(audit_mod, theme_tables):
    """`.tm-year-old` 不是时间机文字选择器，不得误报。"""
    fails, _ = _run(audit_mod, theme_tables, ".tm-year-old { color: #475467; }\n")
    assert fails == 0


def test_tm_text_missing_declaration_fails(audit_mod, theme_tables):
    """选择器完全没有 color 声明 → FAIL（fail-closed）。"""
    lines, fails, _ = audit_mod.audit_tm_text(".tm-year { font-size: 11px; }\n", *theme_tables)
    assert fails == 2 and any("未找到 color 声明" in ln for ln in lines)


def test_gate_message_names_failing_category(audit_mod, tmp_path, monkeypatch):
    """失败信息按类别陈述：只有时间机文字失败时，不得写成「核心文字对 FAIL」。"""
    bad = tmp_path / "globals.css"
    bad.write_text(BASE + ".tm-year { color: var(--ink-2); }\n", encoding="utf-8")
    report, fails = audit_mod.audit(audit_mod.DEFAULT_TOKENS, bad)
    assert fails == 1
    tail = report.split("== 汇总 ==")[-1]      # 只看结论行（表头的门禁说明本就含「核心文字对 FAIL」字样）
    assert "时间机文字 FAIL=1" in tail
    assert "核心文字对 FAIL=" not in tail
    # 证据计数：时间机的 WARN 计入汇总
    assert "WARN=" in tail
