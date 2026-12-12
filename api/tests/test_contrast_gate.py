"""对比度门禁脚本（scripts/audit_theme_contrast.py）的时间机文字检查单测。

评审整改收尾：此前检查只看选择器的**首次出现**——媒体查询里的覆盖、伪类选择器、
分组选择器、同一规则里的第二个 color 都能绕过。这里对真实 tokens.css 解析，
用合成 CSS 逐种绕过手法验证门禁会拦截。

R0 勘误（2026-12-03）：v4 收尾把脚本改为单一主题 + `audit_tm_text(sources, root)`
新签名（sources=(标签, 路径) 列表），本测试当时未同步——基线上即为 9 ERROR + 1 FAIL。
本文件对齐新 API；各用例断言语义与旧版逐字一致（绕过手法全拦截 / 近似类不误报 /
缺失声明 fail-closed / 失败信息按类别陈述）。

v5 勘误（2026-12-06）：v5 把脚本改为双主题（`parse_tokens` 返回 {light, dark} 两张令牌表，
`audit()` 的时间机检查两套主题各查一遍），本测试当时又未同步——把两张表的字典当单张
令牌表传进 `audit_tm_text`，令牌一律解不出，基线即 4 FAIL。现对齐双主题 API：
`audit_tm_text` 按单套令牌表断言（语义与旧版逐字一致）；`audit()` 的全量门禁两套主题各
计一次，同一处违规记 2 条，汇总行按类别陈述。
"""
from __future__ import annotations

import importlib.util
import tempfile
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


@pytest.fixture(scope="module", params=["light", "dark"], ids=lambda t: f"{t}-theme")
def token_root(request, audit_mod):
    """单套主题的令牌表（audit_tm_text 的口径）。亮 / 暗两面各跑一遍。"""
    return audit_mod.parse_tokens(
        audit_mod.DEFAULT_TOKENS.read_text(encoding="utf-8"))[request.param]


BASE = ".tm-year { color: var(--ink); }\n.tm-stats { color: var(--ink); }\n"


def _run(audit_mod, token_root, extra: str) -> tuple[int, int]:
    """合成 CSS 落临时文件 → (sources, root) 形式调用新签名。"""
    with tempfile.TemporaryDirectory() as td:
        css = Path(td) / "globals.css"
        css.write_text(BASE + extra, encoding="utf-8")
        lines, fails, warns = audit_mod.audit_tm_text([("test", css)], token_root)
    assert all("|" in ln for ln in lines)
    return fails, warns


def test_tm_text_baseline_passes(audit_mod, token_root):
    assert _run(audit_mod, token_root, "") == (0, 0)


def test_tm_text_nonwhitelisted_var_fails(audit_mod, token_root):
    """白名单外令牌必须拦截（--accent ∉ {--ink, --ink-2, --ink-3}）。
    v4 起白名单三档 ink 对 --surface 全部 ≥4.5:1，比例维度的 FAIL 只能由
    非白名单令牌 / 字面量触发——旧版「--ink-2 不可读」反例随之改写。"""
    fails, _ = _run(audit_mod, token_root, ".tm-stats { color: var(--accent); }\n")
    assert fails == 1


@pytest.mark.parametrize("extra", [
    "@media (max-width: 600px) { .tm-year { color: var(--accent); } }",   # 媒体查询内覆盖（白名单外令牌）
    ".tm-year:hover { color: var(--accent); }",                            # 伪类（白名单外令牌）
    ".x, span.tm-year { color: #475467; }",                                # 分组 + 标签.类 + 字面颜色
    ".tm-stats { color: var(--ink); color: var(--accent); }",              # 同一规则第二个 color（白名单外）
    ".tm-year { background: var(--surface); COLOR : var(--accent) ; }",    # 大小写/空格容错
], ids=["media", "pseudo", "grouped", "second-color", "case-space"])
def test_tm_text_bypass_attempts_are_caught(audit_mod, token_root, extra):
    fails, _ = _run(audit_mod, token_root, extra + "\n")
    assert fails >= 1, f"绕过手法未被拦截：{extra}"


def test_tm_text_near_miss_class_not_flagged(audit_mod, token_root):
    """`.tm-year-old` 不是时间机文字选择器，不得误报。"""
    fails, _ = _run(audit_mod, token_root, ".tm-year-old { color: #475467; }\n")
    assert fails == 0


def test_tm_text_missing_declaration_fails(audit_mod, token_root):
    """选择器完全没有 color 声明 → FAIL（fail-closed）。"""
    with tempfile.TemporaryDirectory() as td:
        css = Path(td) / "globals.css"
        css.write_text(".tm-year { font-size: 11px; }\n", encoding="utf-8")
        lines, fails, _ = audit_mod.audit_tm_text([("test", css)], token_root)
    assert fails == 2 and any("未找到 color 声明" in ln for ln in lines)


def test_gate_message_names_failing_category(audit_mod, tmp_path):
    """失败信息按类别陈述：只有时间机文字失败时，不得写成「核心文字对 FAIL」。
    全量门禁两套主题各查一遍——同一处违规记 2 条，且两条都归在时间机文字名下。"""
    bad = tmp_path / "globals.css"
    bad.write_text(BASE + ".tm-year { color: var(--accent); }\n", encoding="utf-8")
    report, fails = audit_mod.audit(audit_mod.DEFAULT_TOKENS, [("test", bad)])
    assert fails == len(audit_mod.THEMES), "一处违规 × 两套主题"
    tail = report.split("== 汇总 ==")[-1]      # 只看结论行（表头的门禁说明本就含「核心文字对 FAIL」字样）
    assert "时间机文字 FAIL=2" in tail
    assert "核心文字对 FAIL=" not in tail and "非文字 FAIL=" not in tail
    # 证据计数：时间机的 WARN 计入汇总
    assert "WARN=" in tail


def test_gate_summary_clean_when_nothing_fails(audit_mod):
    """真实 tokens.css + 真实样式：门禁通过，汇总行不带任何失败类别。"""
    report, fails = audit_mod.audit(audit_mod.DEFAULT_TOKENS, audit_mod.default_css_sources())
    assert fails == 0
    tail = report.split("== 汇总 ==")[-1]
    assert "门禁通过" in tail and "FAIL=0" in tail
    assert "时间机文字 FAIL" not in tail and "核心文字对 FAIL" not in tail
