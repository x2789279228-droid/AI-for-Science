#!/usr/bin/env python
"""皮肤对比度门禁（v1.6，design-tokens.md 使用规则 8）：逐肤校验核心语义色对的
WCAG 对比度，产出 docs/acceptance/latest-verify/contrast.log。

用法（系统 Python 均可，仅用标准库）：
  python scripts/audit_theme_contrast.py                 # 默认源/输出
  python scripts/audit_theme_contrast.py --out -         # 仅打印到 stdout

门禁语义（退出码 0/1）：
  FAIL  <3.0  核心文字对（--ink/--bg、--ink/--surface、--ink-2/--surface、
              --accent/--accent-contrast、--accent/--surface）→ 拦截
  WARN  <4.5  弱化/占位文字对（--ink-3 系、--claim-absent，WCAG 豁免弱化文字）→ 记录不拦截
  PASS  >=4.5
  时间机文字：.tm-year/.tm-stats（星图时间机文字，评审整改 B2）的全部 color 声明
  （含伪类/分组选择器与 @media 内的覆盖）只允许引用 --stage-ring/--stage-seal，
  且逐皮肤对 --stage-bg 的比值 ≥3.0——这对文字坐在 --stage-bg 舞台上，--ink-2 在
  classic/riso 仅 ~2.4:1 不可读；引用其他令牌或比值 <3.0 → FAIL，<4.5 → WARN。

改 Semantic 取值或新增皮肤后必须复跑；退出码非 0 不得合入。
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]          # scholar-agent/
DEFAULT_TOKENS = ROOT / "web" / "app" / "tokens.css"
DEFAULT_GLOBALS = ROOT / "web" / "app" / "globals.css"
DEFAULT_OUT = ROOT / "docs" / "acceptance" / "latest-verify" / "contrast.log"

# 核心文字对：FAIL <3.0 拦截（4.5:1 为 WCAG AA 正文标准，此处门禁线取 3.0，
# 现状基线达标即过，收严留待赛后）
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
THEMES = ["classic", "riso", "majorelle", "wuxia"]   # 与 web/lib/theme-registry.ts 同步

# 舞台令牌对（v1.7 子午星图）：金环/证章在夜空舞台上需可辨（design-tokens.md §舞台令牌）
# 轨道线与星表标签是舞台上的"文字级"元素——按核心对 3.0 门禁
STAGE_PAIRS = [
    ("--stage-ring", "--stage-bg", "金环与轨道线/夜空舞台"),
    ("--stage-seal", "--stage-bg", "证章朱砂/夜空舞台"),
]
# 光晕是 0.4 alpha 的装饰辉光（WCAG 非文字）——仅 WARN 可见性记录
STAGE_SOFT_PAIRS = [
    ("--stage-glow", "--stage-bg", "鎏金光晕（0.4 alpha 装饰）/夜空舞台"),
]

# 时间机文字（评审整改 B2 + 复检低10）：globals.css 里这两类的 color 只允许舞台令牌，
# 且逐皮肤解析实际比值——白名单里的 --stage-seal 在 classic 只有 3.16:1（≥3.0 门禁
# 但为 WARN 级），结构性白名单必须配比值门禁才可信；检查扫描选择器的**全部出现点**
# （含媒体查询内的后续覆盖），任何一处违例即 FAIL。
TM_TEXT_SELECTORS = [
    (".tm-year", "时间机年份数字"),
    (".tm-stats", "时间机统计行"),
]
TM_ALLOWED_VARS = {"--stage-ring", "--stage-seal"}


# ---------- CSS 解析 ----------

def parse_tokens(text: str) -> tuple[dict, dict[str, dict]]:
    """tokens.css → (:root 令牌表, {主题: 覆盖表})。剥注释后按块提取声明。"""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    decl = r"--[\w-]+\s*:\s*[^;{}]+;"

    def _parse_block(body: str) -> dict:
        out = {}
        for m in re.finditer(decl, body):
            name, _, value = m.group(0).partition(":")
            out[name.strip()] = value.rstrip(";").strip()
        return out

    root = {}
    m = re.search(r":root\s*\{([^{}]*)\}", text)
    if m:
        root = _parse_block(m.group(1))
    themes = {}
    for m in re.finditer(r'\[data-theme="([\w-]+)"\]\s*\{([^{}]*)\}', text):
        themes[m.group(1)] = _parse_block(m.group(2))
    # classic 覆盖块：`:root:not([data-theme])`（v1.7 舞台令牌等，仅 classic 生效）
    m = re.search(r":root:not\(\[data-theme\]\)\s*\{([^{}]*)\}", text)
    if m:
        themes["classic"] = {**themes.get("classic", {}), **_parse_block(m.group(1))}
    return root, themes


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


# ---------- 逐肤审计 ----------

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


def _tm_declarations(css_text: str) -> dict[str, list[tuple[str, str]]]:
    """时间机文字选择器的全部 color 声明：{选择器: [(完整选择器文本, color 值), …]}。

    命中规则：选择器列表里任一处出现该类名的孤立类记号——`.tm-year`、`span.tm-year`、
    `.tm-year:hover`、`.tm-year, .x` 都算；同一条规则里写多个 color 也逐个列出
    （后者覆盖前者，只看第一个会漏掉实际生效的覆盖值）。"""
    out = {sel: [] for sel, _ in TM_TEXT_SELECTORS}
    for selector, body in _iter_css_rules(css_text):
        for sel, found in out.items():
            # 类记号 = 点号 + 类名 + 非标识符边界：`.tm-year`、`span.tm-year`、`.tm-year:hover`
            # 都命中；`.tm-year-old` 不命中（点号前不设限制——`span.tm-year` 是合法写法）
            if not re.search(re.escape(sel) + r"(?![\w-])", selector):
                continue
            for decl in body.split(";"):
                name, _, value = decl.partition(":")
                # CSS 属性名大小写不敏感：`COLOR :` 与 `color:` 同义
                if name.strip().lower() == "color" and value.strip():
                    found.append((selector, value.strip()))
    return out


def audit_tm_text(css_text: str, root: dict, theme_blocks: dict[str, dict]) -> tuple[list[str], int, int]:
    """时间机文字检查（B2 + 复检低10）：.tm-year/.tm-stats 的**全部** color 声明
    （含伪类/分组选择器与媒体查询里的覆盖），引用令牌 ∈ 白名单，且逐皮肤对 --stage-bg
    的比值 ≥3.0（<4.5 记 WARN 不拦截）。返回 (报告行, FAIL 数, WARN 数)。"""
    lines: list[str] = []
    fails = warns = 0
    decls = _tm_declarations(css_text)
    for sel, purpose in TM_TEXT_SELECTORS:
        found = decls[sel]
        if not found:
            lines.append(f"| `{sel}` | --stage-bg | 未找到 color 声明 | ❌ FAIL | {purpose} |")
            fails += 1
            continue
        for i, (selector, color) in enumerate(found, 1):
            where = "" if selector == sel else f"（`{selector}`）"
            if len(found) > 1:
                where = f"（第{i}处{' `' + selector + '`' if selector != sel else ''}）"
            refs = set(re.findall(r"var\(\s*(--[\w-]+)", color or ""))
            if not refs or not refs.issubset(TM_ALLOWED_VARS):
                lines.append(f"| `{sel}`{where} | --stage-bg | color={color} "
                             f"引用 {sorted(refs - TM_ALLOWED_VARS) or '非常量'}"
                             f"（只允许 {sorted(TM_ALLOWED_VARS)}） | ❌ FAIL | {purpose} |")
                fails += 1
                continue
            # 逐皮肤解析实际比值，取最差皮肤判门禁
            worst: tuple[str, float] | None = None
            for theme in THEMES:
                table = dict(root)
                table.update(theme_blocks.get(theme, {}))
                fg = parse_color(resolve(next(iter(refs)), table))
                bg = parse_color(resolve("--stage-bg", table))
                if fg is None or bg is None:
                    continue
                r = contrast(fg, bg)
                if worst is None or r < worst[1]:
                    worst = (theme, r)
            if worst is None:
                lines.append(f"| `{sel}`{where} | --stage-bg | color={color} "
                             f"比值无法解析 | ❌ FAIL | {purpose} |")
                fails += 1
            elif worst[1] < 3.0:
                lines.append(f"| `{sel}`{where} | --stage-bg | color={color} → 最差皮肤 "
                             f"{worst[0]} {worst[1]:.2f}:1（<3.0） | ❌ FAIL | {purpose} |")
                fails += 1
            elif worst[1] < 4.5:
                lines.append(f"| `{sel}`{where} | --stage-bg | color={color} → 最差皮肤 "
                             f"{worst[0]} {worst[1]:.2f}:1 | ⚠️ WARN | {purpose} |")
                warns += 1
            else:
                lines.append(f"| `{sel}`{where} | --stage-bg | color={color} → 最差皮肤 "
                             f"{worst[0]} {worst[1]:.2f}:1 | ✅ PASS | {purpose} |")
    return lines, fails, warns


def audit(tokens_path: Path, globals_path: Path) -> tuple[str, int]:
    """返回 (报告全文, FAIL 计数)。"""
    root, theme_blocks = parse_tokens(tokens_path.read_text(encoding="utf-8"))
    lines = [
        "# 皮肤对比度审计（自动生成，请勿手改）",
        "",
        f"- 生成时间：{datetime.now(timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M +08')}",
        f"- 取值源：{tokens_path.relative_to(ROOT).as_posix()}",
        ("- 门禁：核心文字对 FAIL <3.0（拦截）；弱化文字对 WARN <4.5（记录不拦截）；"
         "时间机文字：只允许 --stage-ring/--stage-seal 且逐皮肤比值 ≥3.0（<4.5 记 WARN）"),
        "",
    ]
    fail_total, warn_total = 0, 0
    for theme in THEMES:
        table = dict(root)
        table.update(theme_blocks.get(theme, {}))
        lines.append(f"## {theme}")
        lines.append("")
        lines.append("| 前景 | 背景 | 对比度 | 结论 | 用途 |")
        lines.append("|---|---|---|---|---|")
        fail_n = warn_n = 0
        pairs = [(f, b, "核心") + (p,) for f, b, p in CORE_PAIRS] + \
                [(f, b, "弱化") + (p,) for f, b, p in SOFT_PAIRS] + \
                [(f, b, "核心") + (p,) for f, b, p in STAGE_PAIRS] + \
                [(f, b, "弱化") + (p,) for f, b, p in STAGE_SOFT_PAIRS]
        for fg_name, bg_name, kind, purpose in pairs:
            fg, bg = resolve(fg_name, table), resolve(bg_name, table)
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
    core_fail = fail_total   # 令牌色对的 FAIL（时间机文字的 FAIL 单列，失败信息按类别陈述）
    # 时间机文字检查（评审整改 B2 + 复检低10）：白名单 + 全部声明 + 逐皮肤比值门禁
    tm_fail = tm_warn = 0
    if globals_path.exists():
        lines.append("## 时间机文字（globals.css · B2 检查项）")
        lines.append("")
        lines.append("| 选择器 | 所在背景 | color（最差皮肤比值） | 结论 | 用途 |")
        lines.append("|---|---|---|---|---|")
        tm_lines, tm_fail, tm_warn = audit_tm_text(globals_path.read_text(encoding="utf-8"),
                                                   root, theme_blocks)
        lines.extend(tm_lines)
        lines.append("")
        lines.append(f"小计：FAIL={tm_fail} · WARN={tm_warn}（时间机文字，"
                     f"{len(TM_TEXT_SELECTORS)} 个选择器的全部 color 声明）")
        lines.append("")
    else:
        lines.append("## 时间机文字（globals.css · B2 检查项）")
        lines.append("")
        lines.append(f"❌ FAIL：找不到 {globals_path}，检查项无法执行")
        lines.append("")
        tm_fail = 1
    fail_total += tm_fail
    warn_total += tm_warn
    if fail_total == 0:
        verdict = "✅ 门禁通过"
    else:
        parts: list[str] = []
        if core_fail:
            parts.append(f"核心文字对 FAIL={core_fail}")
        if tm_fail:
            parts.append(f"时间机文字 FAIL={tm_fail}")
        verdict = "❌ 门禁拦截（" + " · ".join(parts) + "）"
    lines.append("== 汇总 ==")
    lines.append("")
    lines.append(f"FAIL={fail_total} · WARN={warn_total} → {verdict}")
    return "\n".join(lines) + "\n", fail_total


def main() -> int:
    ap = argparse.ArgumentParser(description="皮肤对比度门禁（WCAG，逐肤校验 tokens.css）")
    ap.add_argument("--tokens", type=Path, default=DEFAULT_TOKENS, help="tokens.css 路径")
    ap.add_argument("--globals", type=Path, default=DEFAULT_GLOBALS,
                    help="globals.css 路径（时间机文字 B2 检查项）")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help="报告输出路径，- 表示仅 stdout")
    args = ap.parse_args()

    if not args.tokens.exists():
        print(f"[contrast] tokens 不存在：{args.tokens}", file=sys.stderr)
        return 1
    report, fails = audit(args.tokens, args.globals)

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
