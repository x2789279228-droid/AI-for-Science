#!/usr/bin/env python
"""主题对比度门禁（v3 单主题版，design-tokens.md 使用规则 8）：校验核心语义色对的
WCAG 对比度，产出 docs/acceptance/latest-verify/contrast.log。

用法（系统 Python 均可，仅用标准库）：
  python scripts/audit_theme_contrast.py                 # 默认源/输出
  python scripts/audit_theme_contrast.py --out -         # 仅打印到 stdout
  python scripts/audit_theme_contrast.py --globals path  # 时间机检查只扫单个文件

门禁语义（退出码 0/1）：
  FAIL  <3.0  核心文字对（--ink/--bg、--ink/--surface、--ink-2/--surface、
              --accent/--accent-contrast、--accent/--surface）→ 拦截
  WARN  <4.5  弱化/占位文字对（--ink-3 系、--claim-absent，WCAG 豁免弱化文字）→ 记录不拦截
  PASS  >=4.5
  时间机文字：.tm-year/.tm-stats 的全部 color 声明（含伪类/@media 内覆盖）必须
  可解析为纯色，引用令牌 ∈ {--ink, --ink-2, --ink-3}，且对时间机底色 --surface 的
  比值 ≥4.5（<4.5 拦截）——v4 时间机为浅色工具条（白底），文字走主/次/三级墨灰。
  扫描范围：v4 起 globals.css 只是 @import 入口，样式按层拆在 web/app/styles/，
  默认扫 globals.css + styles/**/*.css（时间机规则现住 pages/graph.css）。

改 Semantic 取值后必须复跑；退出码非 0 不得合入。
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]          # scholar-agent/
DEFAULT_TOKENS = ROOT / "web" / "app" / "tokens.css"
DEFAULT_GLOBALS = ROOT / "web" / "app" / "globals.css"      # v4 起仅为 @import 入口
DEFAULT_CSS_DIR = ROOT / "web" / "app" / "styles"            # v4 分层样式目录
DEFAULT_OUT = ROOT / "docs" / "acceptance" / "latest-verify" / "contrast.log"

# 核心文字对：FAIL <3.0 拦截（4.5:1 为 WCAG AA 正文标准，此处门禁线取 3.0）
CORE_PAIRS = [
    ("--ink", "--bg", "主文字/主底"),
    ("--ink", "--surface", "主文字/卡片"),
    ("--ink-2", "--surface", "次级文字/卡片"),
    ("--accent", "--accent-contrast", "主按钮字/accent 底"),
    ("--accent", "--surface", "链接与激活文字/卡片"),
]
# 弱化文字对：仅 WARN 记录（占位/禁用文字 WCAG 豁免，但漂移需可见）
SOFT_PAIRS = [
    ("--ink-3", "--surface", "占位弱化文字/卡片"),
    ("--ink-3", "--bg", "占位弱化文字/主底"),
    ("--claim-absent", "--surface", "absent 中性徽章/卡片"),
]
# 时间机白名单：主 / 次 / 三级文字（坐在 --surface 白底工具条上；v4 起时间机不再是深墨浮条）
TM_ALLOWED_VARS = {"--ink", "--ink-2", "--ink-3"}
TM_BG_TOKEN = "--surface"
TM_MIN_RATIO = 4.5

# 时间机文字（评审整改 B2 延续项）：样式表里这两类的 color 声明全部扫描
TM_TEXT_SELECTORS = [
    (".tm-year", "时间机年份数字"),
    (".tm-stats", "时间机统计行"),
]


def _label(p: Path) -> str:
    """路径 → 报告里的相对写法（仓库外路径原样）。"""
    try:
        return p.relative_to(ROOT).as_posix()
    except ValueError:
        return p.as_posix()


def default_css_sources() -> list[tuple[str, Path]]:
    """时间机检查的默认扫描范围：入口 globals.css + styles/**/*.css（按路径排序）。"""
    sources: list[tuple[str, Path]] = []
    if DEFAULT_GLOBALS.exists():
        sources.append((_label(DEFAULT_GLOBALS), DEFAULT_GLOBALS))
    if DEFAULT_CSS_DIR.is_dir():
        for p in sorted(DEFAULT_CSS_DIR.rglob("*.css")):
            sources.append((_label(p), p))
    return sources


# ---------- CSS 解析 ----------

def parse_tokens(text: str) -> dict:
    """tokens.css → :root 令牌表（v3 单主题，无 [data-theme] 覆盖块）。剥注释后提取声明。"""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    decl = r"--[\w-]+\s*:\s*[^;{}]+;"
    root = {}
    m = re.search(r":root\s*\{([^{}]*)\}", text)
    if m:
        for mm in re.finditer(decl, m.group(1)):
            name, _, value = mm.group(0).partition(":")
            root[name.strip()] = value.rstrip(";").strip()
    return root


def resolve(name: str, table: dict, depth: int = 0) -> str | None:
    """递归解 var(--x[, fallback]) 链；解不出时回落 fallback 字面量。"""
    if depth > 8 or name not in table:
        return None
    value = table[name]
    m = re.fullmatch(r"var\(\s*(--[\w-]+)\s*(?:,\s*([^()]+?)\s*)?\)", value)
    if not m:
        return value
    resolved = resolve(m.group(1), table, depth + 1)
    return resolved if resolved is not None else (m.group(2).strip() if m.group(2) else None)


# ---------- 颜色与对比度 ----------

def parse_color(value: str | None) -> tuple[float, float, float, float] | None:
    """hex / rgb() / rgba() → (r, g, b, a)，均为 0-1。非纯色（渐变等）返回 None。"""
    if not value:
        return None
    value = value.strip()
    m = re.fullmatch(r"#([0-9a-fA-F]{3,8})", value)
    if m:
        h = m.group(1)
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        if len(h) == 8:
            return (*(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)), int(h[6:8], 16) / 255)
        if len(h) == 6:
            return (*(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)), 1.0)
        return None
    m = re.fullmatch(r"rgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)\s*(?:[,/]\s*([\d.]+%?))?\s*\)", value)
    if m:
        a = m.group(4)
        alpha = (float(a[:-1]) / 100 if a and a.endswith("%") else float(a)) if a else 1.0
        return (float(m.group(1)) / 255, float(m.group(2)) / 255, float(m.group(3)) / 255, alpha)
    return None


def _lin(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def luminance(rgb: tuple[float, float, float, float], bg: tuple[float, float, float, float] | None) -> float:
    """相对亮度；前景带 alpha 时合成到 bg 上（bg 缺省按白底）。"""
    r, g, b, a = rgb
    if a < 1.0:
        br, bgc, bb, _ = bg if bg else (1.0, 1.0, 1.0, 1.0)
        r, g, b = r * a + br * (1 - a), g * a + bgc * (1 - a), b * a + bb * (1 - a)
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast(fg: tuple, bg: tuple) -> float:
    lf, lb = luminance(fg, bg), luminance(bg, None)
    hi, lo = max(lf, lb), min(lf, lb)
    return (hi + 0.05) / (lo + 0.05)


# ---------- 审计 ----------

def _iter_css_rules(text: str):
    """遍历叶子规则 → (selector, body)：先剥注释；@media/@supports 等嵌套块下钻，
    所以媒体查询里的覆盖规则同样被扫到。"""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    i, n = 0, len(text)
    while i < n:
        b = text.find("{", i)
        if b < 0:
            return
        selector = text[i:b].rsplit(";", 1)[-1].strip()   # 跳过 @import …; 之类的前导语句
        depth, j = 1, b + 1
        while j < n and depth:
            depth += {"{": 1, "}": -1}.get(text[j], 0)
            j += 1
        body = text[b + 1:j - 1]
        if selector.startswith("@") and "{" in body:
            yield from _iter_css_rules(body)
        else:
            yield selector, body
        i = j


def _tm_declarations(css_text: str, source: str) -> dict[str, list[tuple[str, str, str]]]:
    """时间机文字选择器的全部 color 声明：{选择器: [(来源文件, 完整选择器文本, color 值), …]}。"""
    out = {sel: [] for sel, _ in TM_TEXT_SELECTORS}
    for selector, body in _iter_css_rules(css_text):
        for sel in out:
            if not re.search(re.escape(sel) + r"(?![\w-])", selector):
                continue
            for decl in body.split(";"):
                name, _, value = decl.partition(":")
                if name.strip().lower() == "color" and value.strip():
                    out[sel].append((source, selector, value.strip()))
    return out


def audit_tm_text(sources: list[tuple[str, Path]], root: dict) -> tuple[list[str], int, int]:
    """时间机文字检查：.tm-year/.tm-stats 的全部 color 声明，引用令牌 ∈ 白名单，
    且对 --surface 底比值 ≥4.5。返回 (报告行, FAIL 数, WARN 数)。"""
    lines: list[str] = []
    fails = warns = 0
    decls: dict[str, list[tuple[str, str, str]]] = {sel: [] for sel, _ in TM_TEXT_SELECTORS}
    for source, path in sources:
        for sel, found in _tm_declarations(path.read_text(encoding="utf-8"), source).items():
            decls[sel].extend(found)
    for sel, purpose in TM_TEXT_SELECTORS:
        found = decls[sel]
        if not found:
            lines.append(f"| `{sel}` | {TM_BG_TOKEN} | 未找到 color 声明 | ❌ FAIL | {purpose} |")
            fails += 1
            continue
        for i, (source, selector, color) in enumerate(found, 1):
            where = f"（`{source}`）" if len(found) == 1 else f"（第{i}处 `{source}`）"
            refs = set(re.findall(r"var\(\s*(--[\w-]+)", color or ""))
            if not refs or not refs.issubset(TM_ALLOWED_VARS):
                lines.append(f"| `{sel}`{where} | {TM_BG_TOKEN} | color={color} "
                             f"引用 {sorted(refs - TM_ALLOWED_VARS) or '非常量'}"
                             f"（只允许 {sorted(TM_ALLOWED_VARS)}） | ❌ FAIL | {purpose} |")
                fails += 1
                continue
            fg = parse_color(resolve(next(iter(refs)), root))
            bg = parse_color(resolve(TM_BG_TOKEN, root))
            if fg is None or bg is None:
                lines.append(f"| `{sel}`{where} | {TM_BG_TOKEN} | color={color} "
                             f"比值无法解析 | ❌ FAIL | {purpose} |")
                fails += 1
                continue
            r = contrast(fg, bg)
            if r < TM_MIN_RATIO:
                lines.append(f"| `{sel}`{where} | {TM_BG_TOKEN} | color={color} → "
                             f"{r:.2f}:1（<{TM_MIN_RATIO}） | ❌ FAIL | {purpose} |")
                fails += 1
            else:
                lines.append(f"| `{sel}`{where} | {TM_BG_TOKEN} | color={color} → "
                             f"{r:.2f}:1 | ✅ PASS | {purpose} |")
    return lines, fails, warns


def audit(tokens_path: Path, sources: list[tuple[str, Path]]) -> tuple[str, int]:
    """返回 (报告全文, FAIL 计数)。sources = 时间机文字检查的 (标签, 路径) 列表。"""
    root = parse_tokens(tokens_path.read_text(encoding="utf-8"))
    lines = [
        "# 主题对比度审计（自动生成，请勿手改）",
        "",
        f"- 生成时间：{datetime.now(timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M +08')}",
        f"- 取值源：{tokens_path.relative_to(ROOT).as_posix()}",
        ("- 门禁：核心文字对 FAIL <3.0（拦截）；弱化文字对 WARN <4.5（记录不拦截）；"
         f"时间机文字：只允许 {sorted(TM_ALLOWED_VARS)} 且对 {TM_BG_TOKEN} 比值 ≥{TM_MIN_RATIO}"),
        "",
    ]
    fail_total, warn_total = 0, 0
    lines.append("## classic（单一主题）")
    lines.append("")
    lines.append("| 前景 | 背景 | 对比度 | 结论 | 用途 |")
    lines.append("|---|---|---|---|---|")
    fail_n = warn_n = 0
    pairs = [(f, b, "核心", p) for f, b, p in CORE_PAIRS] + \
            [(f, b, "弱化", p) for f, b, p in SOFT_PAIRS]
    for fg_name, bg_name, kind, purpose in pairs:
        fg, bg = resolve(fg_name, root), resolve(bg_name, root)
        fg_c, bg_c = parse_color(fg), parse_color(bg)
        if fg_c is None or bg_c is None:
            lines.append(f"| {fg_name} | {bg_name} | N/A | SKIP | 取值非纯色（{fg} / {bg}） |")
            continue
        ratio = contrast(fg_c, bg_c)
        if kind == "核心" and ratio < 3.0:
            verdict, fail_n = "❌ FAIL", fail_n + 1
        elif ratio < 4.5:
            verdict, warn_n = "⚠️ WARN", warn_n + 1
        else:
            verdict = "✅ PASS"
        lines.append(f"| {fg_name} | {bg_name} | {ratio:.2f}:1 | {verdict} | {purpose} |")
    lines.append("")
    lines.append(f"小计：FAIL={fail_n} · WARN={warn_n} · PASS={len(pairs) - fail_n - warn_n}")
    lines.append("")
    fail_total, warn_total = fail_total + fail_n, warn_total + warn_n
    # 时间机文字检查（B2 延续项）：白名单 + 全部声明 + 对深底比值门禁
    tm_fail = tm_warn = 0
    if sources:
        scope = sources[0][0] if len(sources) == 1 else "web/app/globals.css + web/app/styles/**/*.css"
        lines.append(f"## 时间机文字（{scope} · B2 检查项）")
        lines.append("")
        lines.append("| 选择器 | 所在背景 | color（比值） | 结论 | 用途 |")
        lines.append("|---|---|---|---|---|")
        tm_lines, tm_fail, tm_warn = audit_tm_text(sources, root)
        lines.extend(tm_lines)
        lines.append("")
        lines.append(f"小计：FAIL={tm_fail} · WARN={tm_warn}（时间机文字，"
                     f"{len(TM_TEXT_SELECTORS)} 个选择器的全部 color 声明；扫描 {len(sources)} 个文件）")
        lines.append("")
    else:
        lines.append("## 时间机文字（B2 检查项）")
        lines.append("")
        lines.append(f"❌ FAIL：找不到扫描范围（{DEFAULT_GLOBALS} / {DEFAULT_CSS_DIR}），检查项无法执行")
        lines.append("")
        tm_fail = 1
    fail_total += tm_fail
    warn_total += tm_warn
    if fail_total == 0:
        verdict = "✅ 门禁通过"
    else:
        parts: list[str] = []
        if fail_total - tm_fail:
            parts.append(f"核心文字对 FAIL={fail_total - tm_fail}")
        if tm_fail:
            parts.append(f"时间机文字 FAIL={tm_fail}")
        verdict = "❌ 门禁拦截（" + " · ".join(parts) + "）"
    lines.append("== 汇总 ==")
    lines.append("")
    lines.append(f"FAIL={fail_total} · WARN={warn_total} → {verdict}")
    return "\n".join(lines) + "\n", fail_total


def main() -> int:
    ap = argparse.ArgumentParser(description="主题对比度门禁（WCAG，校验 tokens.css）")
    ap.add_argument("--tokens", type=Path, default=DEFAULT_TOKENS, help="tokens.css 路径")
    ap.add_argument("--globals", type=Path, default=None,
                    help="时间机检查只扫这一个 CSS 文件（默认扫 globals.css + web/app/styles/**/*.css）")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help="报告输出路径，- 表示仅 stdout")
    args = ap.parse_args()

    if not args.tokens.exists():
        print(f"[contrast] tokens 不存在：{args.tokens}", file=sys.stderr)
        return 1
    sources = [(_label(args.globals), args.globals)] if args.globals else default_css_sources()
    report, fails = audit(args.tokens, sources)

    if args.out == Path("-"):
        print(report, end="")
    else:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(report, encoding="utf-8")
        print(f"[contrast] -> {args.out}")
    print(f"[contrast] FAIL={fails} · {'PASS' if fails == 0 else 'GATE BLOCKED'}")
    return 0 if fails == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
