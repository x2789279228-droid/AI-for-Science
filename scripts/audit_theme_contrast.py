#!/usr/bin/env python
"""主题对比度门禁（v5 双主题版，design-tokens.md 使用规则 8）：校验核心语义色对的
WCAG 对比度，产出 docs/acceptance/latest-verify/contrast.log。

用法（系统 Python 均可，仅用标准库）：
  python scripts/audit_theme_contrast.py                 # 默认源/输出
  python scripts/audit_theme_contrast.py --out -         # 仅打印到 stdout
  python scripts/audit_theme_contrast.py --globals path  # 时间机检查只扫单个文件

令牌布局（v4.0「月面」）：tokens.css 有三个块——
  :root, [data-theme="light"]  亮面主题层
  [data-theme="dark"]          暗面主题层（与亮面同名令牌）
  :root                        别名层（v3 旧名 → 月面令牌）+ 与主题无关的组件层
每个主题的令牌表 = 别名层 ∪ 该主题层，两套各审一遍。

门禁语义（退出码 0/1）：
  FAIL  <4.5  核心文字对（主 / 次 / 三级文字压在纸、面、次级面、菜单面上；链接与引用芯片；
              状态徽章文字；主按钮与危险按钮文字；Toast）→ 拦截
  FAIL  <3.0  非文字对（控件强边线、强调蓝）→ 拦截
  WARN  <4.5  占位 / 禁用 / 法务脚注文字对（WCAG 豁免，漂移需可见）→ 记录不拦截
  背景可写 over(--x, --y)：透明色先压在 y 上再算（徽章底、引用芯片底都这么来）。
  时间机文字：.tm-year/.tm-stats 的全部 color 声明（含伪类/@media 内覆盖）必须
  可解析为纯色，引用令牌 ∈ {--ink, --ink-2, --ink-3}，且对时间机底色 --surface
  的比值 ≥4.5（<4.5 拦截）；两套主题各查一遍。
  扫描范围：globals.css 只是 @import 入口，样式按层拆在 web/app/styles/，
  默认扫 globals.css + styles/**/*.css（时间机规则现住 pages/graph.css）。

改主题层取值后必须复跑；退出码非 0 不得合入。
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

THEMES = [("light", "月之亮面"), ("dark", "月之暗面")]
CORE_MIN = 4.5      # 核心文字对：WCAG AA 正文
UI_MIN = 3.0        # 非文字对：控件边线 / 图表色（WCAG 1.4.11）

# 核心文字对：FAIL <4.5 拦截（清单与方向 C 样稿的断言一致，见 docs/前端重构方案-v5.md）
CORE_PAIRS = [
    ("--ink", "--ground", "主文字 / 侧栏"),
    ("--ink", "--surface", "主文字 / 卡片"),
    ("--ink", "--surface-2", "气泡内文字"),
    ("--ink", "--surface-3", "菜单项"),
    ("--ink-2", "--surface", "次级文字 / 卡片"),
    ("--ink-2", "--ground", "侧栏次级"),
    ("--ink-2", "--surface-2", "输入框工具条"),
    ("--ink-3", "--surface", "三级文字（节标题 / 占位）"),
    ("--ink-3", "--ground", "侧栏节标题"),
    ("--ink-3", "--surface-2", "气泡内三级"),
    ("--ink-3", "--surface-3", "菜单内三级"),
    ("--link", "--surface", "链接"),
    ("--link", "over(--fill-2, --surface)", "引用芯片文字"),
    ("--ok", "over(--ok-soft, --surface)", "成功徽章文字"),
    ("--warn", "over(--warn-soft, --surface)", "警告徽章文字"),
    ("--danger", "over(--danger-soft, --surface)", "失败徽章文字"),
    ("--on-danger", "--danger-strong", "危险按钮文字"),
    ("--surface", "over(--ink, --surface)", "主按钮文字"),
    ("--toast-fg", "--toast", "Toast 文字"),
    ("--claim-absent", "--surface", "absent 中性徽章"),
]
# 弱化文字对：仅 WARN 记录（占位 / 禁用 / 法务脚注 WCAG 豁免，但漂移需可见）
SOFT_PAIRS = [
    ("--ink-4", "--surface", "占位 / 禁用文字"),
    ("--ink-4", "--surface-2", "输入框占位"),
    ("--ink-5", "--surface", "法务脚注（不作正文）"),
]
# 非文字对：FAIL <3.0 拦截（控件边线与图表色要看得见，不要求 AA）
UI_PAIRS = [
    ("--line-strong", "--surface", "控件强边线 / 卡片"),
    ("--line-strong", "--ground", "控件强边线 / 侧栏"),
    ("--line-strong", "--surface-2", "控件强边线 / 输入底"),
    ("--line-strong", "--surface-3", "控件强边线 / 菜单底"),
    ("--accent", "--surface", "强调蓝（选区 / 光点 / 图表）"),
]
# 时间机白名单：主 / 次 / 三级文字（坐在 --surface 面上的工具条）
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

_DECL = re.compile(r"--[\w-]+\s*:\s*[^;{}]+;")


def _decls(body: str) -> dict:
    out = {}
    for mm in _DECL.finditer(body):
        name, _, value = mm.group(0).partition(":")
        out[name.strip()] = value.rstrip(";").strip()
    return out


def parse_tokens(text: str) -> dict[str, dict]:
    """tokens.css → {主题: 令牌表}。三个顶层块按选择器归类：含 data-theme="light" 的是亮面，
    含 data-theme="dark" 的是暗面，纯 :root 是别名 / 组件层；主题表 = 别名层 ∪ 该主题层。"""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    layers: dict[str, dict] = {"light": {}, "dark": {}, "base": {}}
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", text):
        selector, body = m.group(1).strip(), m.group(2)
        if 'data-theme="light"' in selector:
            layers["light"].update(_decls(body))
        elif 'data-theme="dark"' in selector:
            layers["dark"].update(_decls(body))
        elif re.fullmatch(r":root", selector):
            layers["base"].update(_decls(body))
    return {theme: {**layers["base"], **layers[theme]} for theme, _ in THEMES}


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


def color_of(spec: str, table: dict) -> tuple[float, float, float, float] | None:
    """色样 → 不透明颜色。`over(--x, --y)` 表示透明色 x 先压在 y 上（y 也可再嵌一层 over）。"""
    m = re.fullmatch(r"over\(\s*(--[\w-]+)\s*,\s*(.+)\s*\)", spec)
    if not m:
        return parse_color(resolve(spec, table))
    top, base = color_of(m.group(1), table), color_of(m.group(2), table)
    if top is None or base is None:
        return None
    a = top[3]
    return (top[0] * a + base[0] * (1 - a), top[1] * a + base[1] * (1 - a),
            top[2] * a + base[2] * (1 - a), 1.0)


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
    """时间机文字检查（一个主题）：.tm-year/.tm-stats 的全部 color 声明，引用令牌 ∈ 白名单，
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


def audit_pairs(root: dict) -> tuple[list[str], int, int, dict[str, int]]:
    """一个主题的色对检查。返回 (报告行, FAIL 数, WARN 数, 各类 FAIL 数)。"""
    lines = ["| 前景 | 背景 | 对比度 | 结论 | 用途 |", "|---|---|---|---|---|"]
    fails = warns = passed = 0
    by_kind = {"核心文字对": 0, "非文字": 0}
    pairs = [(f, b, CORE_MIN, "核心文字对", p) for f, b, p in CORE_PAIRS] + \
            [(f, b, 0.0, "弱化", p) for f, b, p in SOFT_PAIRS] + \
            [(f, b, UI_MIN, "非文字", p) for f, b, p in UI_PAIRS]
    for fg_name, bg_name, floor, kind, purpose in pairs:
        fg_c, bg_c = color_of(fg_name, root), color_of(bg_name, root)
        if fg_c is None or bg_c is None:
            lines.append(f"| `{fg_name}` | `{bg_name}` | N/A | SKIP | 取值非纯色 |")
            continue
        ratio = contrast(fg_c, bg_c)
        if floor and ratio < floor:
            verdict, fails = "❌ FAIL", fails + 1
            by_kind[kind] += 1
        elif kind != "非文字" and ratio < CORE_MIN:   # 非文字对只看 3.0 线
            verdict, warns = "⚠️ WARN", warns + 1
        else:
            verdict, passed = "✅ PASS", passed + 1
        lines.append(f"| `{fg_name}` | `{bg_name}` | {ratio:.2f}:1 | {verdict} | {purpose} |")
    lines.append("")
    lines.append(f"小计：FAIL={fails} · WARN={warns} · PASS={passed}")
    return lines, fails, warns, by_kind


def audit(tokens_path: Path, sources: list[tuple[str, Path]]) -> tuple[str, int]:
    """返回 (报告全文, FAIL 计数)。sources = 时间机文字检查的 (标签, 路径) 列表。"""
    tables = parse_tokens(tokens_path.read_text(encoding="utf-8"))
    lines = [
        "# 主题对比度审计（自动生成，请勿手改）",
        "",
        f"- 生成时间：{datetime.now(timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M +08')}",
        f"- 取值源：{tokens_path.relative_to(ROOT).as_posix()}（亮面 / 暗面两个主题层 + 别名层）",
        (f"- 门禁：核心文字对 FAIL <{CORE_MIN}（拦截）；非文字对 FAIL <{UI_MIN}（拦截）；"
         f"弱化文字对 WARN <{CORE_MIN}（记录不拦截）；"
         f"时间机文字：只允许 {sorted(TM_ALLOWED_VARS)} 且对 {TM_BG_TOKEN} 比值 ≥{TM_MIN_RATIO}"),
        "",
    ]
    fail_total, warn_total = 0, 0
    # 汇总行按类别陈述失败（只有时间机文字失败时不得笼统写成「核心文字对 FAIL」）；
    # 没有失败的类别不出现在括号里
    by_cat = {"核心文字对": 0, "非文字": 0, "时间机文字": 0}
    for theme, title in THEMES:
        if not tables[theme]:
            lines += [f"## classic（{title}）", "", f"❌ FAIL：tokens.css 里找不到 `{theme}` 主题层", ""]
            fail_total += 1
            by_cat["核心文字对"] += 1
            continue
        lines += [f"## classic（{title}）", ""]
        block, f_n, w_n, kinds = audit_pairs(tables[theme])
        lines += block + [""]
        fail_total, warn_total = fail_total + f_n, warn_total + w_n
        for k, v in kinds.items():
            by_cat[k] += v
    # 时间机文字检查（B2 延续项）：两套主题各查一遍
    if sources:
        scope = sources[0][0] if len(sources) == 1 else "web/app/globals.css + web/app/styles/**/*.css"
        lines += [f"## 时间机文字（{scope} · B2 检查项）", "",
                  "| 选择器 | 所在背景 | color（比值） | 结论 | 用途 |", "|---|---|---|---|---|"]
        for theme, title in THEMES:
            lines.append(f"| **{title}** | | | | |")
            tm_lines, tm_fail, _ = audit_tm_text(sources, tables[theme])
            lines.extend(tm_lines)
            fail_total += tm_fail
            by_cat["时间机文字"] += tm_fail
        lines += ["", f"（{len(TM_TEXT_SELECTORS)} 个选择器的全部 color 声明 × {len(THEMES)} 套主题；"
                      f"扫描 {len(sources)} 个文件）", ""]
    else:
        lines += ["## 时间机文字（B2 检查项）", "",
                  f"❌ FAIL：找不到扫描范围（{DEFAULT_GLOBALS} / {DEFAULT_CSS_DIR}），检查项无法执行", ""]
        fail_total += 1
        by_cat["时间机文字"] += 1
    named = " · ".join(f"{k} FAIL={v}" for k, v in by_cat.items() if v)
    summary = f"FAIL={fail_total} · WARN={warn_total}"
    if named:
        summary += f"（{named}）"
    lines += ["== 汇总 ==", "", summary + (" → ✅ 门禁通过" if fail_total == 0 else " → ❌ 门禁拦截")]
    return "\n".join(lines) + "\n", fail_total


def main() -> int:
    ap = argparse.ArgumentParser(description="主题对比度门禁（WCAG，校验 tokens.css 的两套主题）")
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
