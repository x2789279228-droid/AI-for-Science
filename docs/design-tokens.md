# Meridian 设计令牌标准 v2.0

> 全部 UI 的唯一取值依据。定义于 `web/app/tokens.css`，组件样式**只准引用 Semantic /
> Component 层**，禁止写死色值、字号、圆角。新增 token 必须先改本文档再改代码。
>
> **v2.0 变更（v3 对话优先重构，2026-12-02）**：四皮肤体系（classic/riso/majorelle/
> wuxia）整体下线，单一浅色「锌灰 + 品牌蓝」主题；`--gray-*` 重定值为锌灰（原偏蓝
> 灰阶弃用）；删除 `--riso-*/--maj-*/--wx-*` 原始阶、`--stage-*/--stamp-*/--island-*`
> 组件组、4 个纹理 data-uri、衬线展示体（`--font-serif-*/--font-display-cn/en`）；
> 新增 `--sidebar-bg/--surface-3/--ring/--radius-xl|2xl/--dur(--slow)/--dur-fast=120ms/
> --content-w 765/--page-w 1080/--text-3xl 28`；`--sidebar-w 248→240`；
> `--ease-spring` 退化为 `--ease-out` 别名（兼容期，消费方清零后删除）。
> 画布色板收敛为 `web/lib/canvas-palette.ts` 单一常量板（原 classic 值，
> G6/ECharts/Mermaid 共用）；对比度门禁改单主题（`scripts/audit_theme_contrast.py`）。

## 分层结构

```
Primitive（原始阶：gray 锌灰 / blue 品牌蓝）
   └── Semantic（语义层：--bg / --ink / --accent …）  ← 组件唯一取色层
          └── Component（组件/布局层：--sidebar-w / --radius-md …）
```

## 1. Primitive

### 中性锌灰阶

| Token | 值 | | Token | 值 |
|---|---|---|---|---|
| `--gray-0` | `#ffffff` | | `--gray-400` | `#a1a1aa` |
| `--gray-25` | `#fafafa` | | `--gray-500` | `#71717a` |
| `--gray-50` | `#f7f7f8` | | `--gray-600` | `#52525b` |
| `--gray-100` | `#f2f2f3` | | `--gray-700` | `#3f3f46` |
| `--gray-200` | `#e6e6e8` | | `--gray-800` | `#27272a` |
| `--gray-300` | `#d4d4d8` | | `--gray-900` | `#18181b` |
| | | | `--gray-950` | `#0f0f10` |

### 品牌蓝阶

| Token | 值 | | Token | 值 |
|---|---|---|---|---|
| `--blue-50` | `#eef3ff` | | `--blue-400` | `#6f93f8` |
| `--blue-100` | `#e0eaff` | | `--blue-500` | `#4a6ff2` |
| `--blue-200` | `#c2d3fe` | | `--blue-600` | `#2456e6` ← 主品牌 |
| `--blue-300` | `#9ab5fc` | | `--blue-700` | `#1d43b8` |

### 中性收敛层（遮罩/选区/DiffLens，保留自 v1.3）

`--overlay(-soft/-heavy)` 锌黑 0.40/0.28/0.55 · `--sel` 蓝 0.25 ·
`--diff-add(-ink)` / `--hl-insert/replace/delete` 三态高亮。

## 2. Semantic（组件唯一取色层）

| Token | 指向 | 用途 |
|---|---|---|
| `--bg` | `--gray-0` | 主区背景（白） |
| `--sidebar-bg` | `--gray-50` | 侧栏背景（浅灰，v2.0 新增） |
| `--surface` / `--surface-2` / `--surface-3` | gray-0 / 100 / 200 | 卡片浮层 / 悬停与 composer 填充 / 更深嵌套 |
| `--ink` / `--ink-2` / `--ink-3` | gray-900 / 500 / 400 | 主 / 次 / 弱文字 |
| `--line` / `--line-strong` | gray-200 / 300 | 常规边 / 控件边 |
| `--accent(-hover/-soft/-border/-contrast)` | blue-600/700/50/200/#fff | 主按钮、链接、激活 |
| `--hl-border` | `--blue-400` | 装饰强调边 |
| `--grad-brand(-soft)` | 蓝 600→500 | 品牌渐变（顶栏发丝线） |
| `--glow(-soft)` / `--ring` | 蓝 0.28 / 0.12 / 4px 柔环 | 聚焦与轻发光 |
| `--ok(-soft)` / `--warn(-soft)` / `--danger(-soft)` | 同 v1 | 状态三色 |
| `--claim-ok/check/bad/absent` | ok/warn/danger/gray-500 | ClaimTrace 四态 |

## 3. Component / Layout

| 类别 | Token | 值 |
|---|---|---|
| 布局 | `--sidebar-w` / `--sidebar-collapsed-w` / `--topbar-h` | `240 / 56 / 56px` |
| 布局 | `--content-w` / `--page-w`（v2.0 新增） | `765 / 1080px` |
| 圆角 | `--radius-sm/md/lg/xl/2xl/full` | `6 / 10 / 14 / 16 / 24 / 999px` |
| 阴影 | `--shadow-sm/md/lg` | 锌黑系（v2.0 减淡） |
| 动效 | `--ease-out`、`--dur-fast/--dur/--dur-slow` | `cubic-bezier(.2,.8,.2,1)`、`0.12/0.15/0.22s` |
| 字号 | `--text-xs…2xl`、`--text-3xl`、`--text-h1` | `12/13/14/15/17/20/28px`、`26px` |
| 间距 | `--space-1…6, 8` | `4/8/12/16/20/24/32px` |
| 字体 | `--font`（系统栈）/ `--font-display`（Space Grotesk，词标）/ `--font-mono`·`--font-data`（JetBrains Mono） | 自托管子集，`scripts/subset-fonts.py` |

## 使用规则

1. **只引用 Semantic 层取色**：`color: var(--ink-2)` ✅；`#667` ❌
2. **间距/圆角/字号用 Component 层**，不出现 magic number（1px 边、2px 微调除外）
3. **状态色语义**：已验证 `--ok`、未验证/降级 `--warn`、异常 `--danger`、
   absent 用 `--claim-absent`（中性灰，≠红）
4. **深色模式预留**：只需覆盖 Semantic 层（Primitive 不动），组件零改动——本次未实现
5. 新增 token：先改本文档 → 再改 `tokens.css` → PR 说明用途
6. **画布例外**：G6 / ECharts / Mermaid 不走 CSS 变量，统一取
   `web/lib/canvas-palette.ts` 的 `CANVAS`（常量单板）；`canvasTheme(theme)` 兼容旧
   签名忽略参数；Mermaid 固定 `default` 主题
7. **对比度门禁**：`scripts/audit_theme_contrast.py` 单主题校验——核心文字对 5 组
   FAIL <3.0 拦截、弱化对 3 组 WARN <4.5、时间机文字（`.tm-year/.tm-stats`）只允许
   白阶 {gray-0/25/50, ink} 且对 `--ink` 比值 ≥3.0；产出
   `docs/acceptance/latest-verify/contrast.log`，退出码非 0 不得合入
8. **皮肤已下线**：`data-theme` 机制、`?theme=` 通道、外观面板均已移除；
   `tokens.css` 不再含任何 `[data-theme]` 块（`layout.tsx` 防闪烁脚本同步删除）
