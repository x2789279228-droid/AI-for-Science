# Meridian 设计令牌标准 v3.0

> 全部 UI 的唯一取值依据。定义于 `web/app/tokens.css`，组件样式**只准引用 Semantic /
> Component 层**，禁止写死色值、字号、行高、圆角。新增 token 必须先改本文档再改代码。
>
> **v3.0 变更（v4 清言式设计系统，2026-12-02）**：取值基准改为 chatglm.cn 实测
> （1440×900 计算样式 + 样式源规则）。锌灰阶 → 带蓝调的墨灰阶（`--gray-*` 全部重定值：
> 主文字 `#1a2029`、次级 `#4f5866`、三级 `#656f7e`、四级 `#b0b7c0`；三级初版照搬参考站
> `#838a95`，实测仅 3.48:1 不过 AA，按用户决定加深到白底 5.1:1、侧栏渐变下端 4.7:1）；新增透明填充原阶
> `--fill-4/6/8/12/16` 与悬停阶梯 `--hover-1..5`、用户气泡 `--bubble`、首页底 `--bg-home`、
> 侧栏右边线 `--sidebar-line`、四级文字 `--ink-4`、弱边 `--line-soft`、链接色 `--link`、
> 按钮组 `--btn-primary/secondary-*`、反色面 `--inverse-*`、停止钮底 `--stop-bg`、
> 状态点 `--ok/--warn/--danger-dot`；`--sidebar-bg` 改为纵向渐变（v2 为死值，侧栏实为纯白）。
> **字号与行高成对**（`--text-*` / `--lh-*`）：新增 15/27 输入、16/27 正文、18/30、
> 20/30、32/46；`--text-xl` 降为 `--text-h3` 别名；字重收敛为 `--weight-regular/medium/
> semibold`（400/500/600，全站无 700）。间距补 2/6/10/28/40/48；圆角重定
> 4/8/12/16/20/24/999；新增 `--shadow-composer`、控件尺寸 `--ctl-*`、图标 `--icon-*`、
> 层级 `--z-*`、对话列 `--chat-col 896`（`--content-w` 指向它）；`--sidebar-w 240→260`、
> 收起轨 56。删除 `--glow(-soft)`、`--hl-border`、`--grad-brand(-soft)`、
> `--text-2xl/--text-3xl`。
> 样式架构同步拆分：`globals.css` 仅作入口，`@import`
> `web/app/styles/{base,ui,shell,chat,markdown}.css` 与 `styles/pages/*.css`；
> 对比度门禁的时间机文字检查改为扫描 `globals.css + styles/**/*.css`。

## 分层结构

```
Primitive（原始阶：gray 墨灰 / blue 品牌蓝 / fill 透明填充 / overlay 遮罩）
   └── Semantic（语义层：--bg / --ink / --accent …）  ← 组件唯一取色层
          └── Component（排版/尺寸/布局层：--text-* / --space-* / --radius-* / --sidebar-w …）
```

## 1. Primitive

### 墨灰阶（带蓝调的中性阶，非纯锌灰）

| Token | 值 | | Token | 值 |
|---|---|---|---|---|
| `--gray-0` | `#ffffff` | | `--gray-600` | `#b0b7c0` |
| `--gray-25` | `#fbfbfc` | | `--gray-700` | `#656f7e` |
| `--gray-50` | `#fafaf8` | | `--gray-800` | `#5f6978` |
| `--gray-100` | `#f6f7f9` | | `--gray-900` | `#4f5866` |
| `--gray-200` | `#f4f5f7` | | `--gray-950` | `#1a2029` |
| `--gray-300` | `#eeeeee` | | | |
| `--gray-400` | `#e5e5e5` | | | |
| `--gray-500` | `#d3d7dd` | | | |

### 透明填充原阶

`--fill-4/6/8/12/16` = `rgba(79,88,102,.04/.06/.08/.12/.16)`：悬停与气泡的底色，
叠在任何底色上都能自适应，是「界面几乎全中性色」的基础。

### 品牌蓝阶（沿用 v2）

| Token | 值 | | Token | 值 |
|---|---|---|---|---|
| `--blue-50` | `#eef3ff` | | `--blue-400` | `#6f93f8` |
| `--blue-100` | `#e0eaff` | | `--blue-500` | `#4a6ff2` |
| `--blue-200` | `#c2d3fe` | | `--blue-600` | `#2456e6` ← 主品牌 |
| `--blue-300` | `#9ab5fc` | | `--blue-700` | `#1d43b8` |

### 遮罩 / 选区 / DiffLens

`--overlay(-soft/-heavy)` 墨黑 0.30/0.20/0.55 · `--sel` 蓝 0.25 ·
`--diff-add(-ink)` / `--hl-insert/replace/delete` 三态高亮。

## 2. Semantic（组件唯一取色层）

| Token | 指向 | 用途 |
|---|---|---|
| `--bg` / `--bg-home` | gray-0 / gray-50 | 主区底（白）/ 首页空态底（暖白） |
| `--sidebar-bg` / `--sidebar-line` | gray-25 → gray-200 纵向渐变 / gray-300 | 侧栏背景 / 右边线 |
| `--surface` / `--surface-2` / `--surface-3` | gray-0 / 100 / fill-8 | 卡片浮层 / 嵌套填充 / 更深嵌套 |
| `--bubble` | `--fill-8` | 用户气泡 |
| `--ink` / `--ink-2` / `--ink-3` / `--ink-4` | gray-950 / 900 / 700 / 600 | 主 / 次 / 说明·时间·弱图标 / 占位·禁用·页脚 |
| `--line` / `--line-soft` / `--line-strong` | gray-400 / 300 / 500 | 常规边 / 弱边 / 控件边 |
| `--hover-1…5` | fill-4 / 6 / 8 / 12 / 16 | 悬停阶梯（默认用 `--hover-3`） |
| `--accent(-hover/-soft/-border/-contrast)` | blue-600/700/50/200/#fff | **仅**链接、激活图标、开启态 |
| `--link` | `#0b58cf` | 正文链接（Markdown 内） |
| `--btn-primary-bg/-fg/-hover` | gray-950 / gray-0 / `rgba(26,32,41,.80)` | 主按钮：墨黑胶囊（中性，不用品牌色） |
| `--btn-secondary-bg/-fg/-border` | gray-0 / gray-950 / gray-500 | 次按钮：白底描边 |
| `--inverse-bg/-fg/-fg-2/-line` | `rgba(26,32,41,.96)` / gray-0 / 白 .70 / 白 .25 | 反色面：toast 等深底上的文字、分隔、spinner |
| `--inverse-ok` / `--inverse-err` | `#7ee2a8` / `#ff9a94` | 深底上的成功 / 错误图标（状态色提亮版） |
| `--stop-bg` | `rgba(73,179,252,.20)` | 停止生成钮底（浅蓝，区别于墨黑主按钮） |
| `--ring` | 蓝 0.10 的 3px 柔环 | 聚焦 |
| `--ok(-soft/-dot)` / `--warn(-soft/-dot)` / `--danger(-soft/-dot)` | `#067647` / `#b25e09` / `#d92d20` 及其浅底、状态点 | 状态三色 |
| `--claim-ok/check/bad/absent` | ok/warn/danger/gray-800 | ClaimTrace 四态 |

## 3. Component / Layout

| 类别 | Token | 值 |
|---|---|---|
| 布局 | `--sidebar-w` / `--sidebar-collapsed-w` / `--topbar-h` | `260 / 56 / 56px` |
| 布局 | `--chat-col`（`--content-w` 指向它）/ `--page-w` | `896 / 1080px` |
| 排版 | `--text-xs/sm/md/lg/body` + `--lh-xs/sm/md/lg/body` | `12/16 · 13/20 · 14/20 · 15/27 · 16/27` |
| 排版 | `--text-h4/h3/h2/h1/hero` + 对应 `--lh-*` | `16/27 · 18/30 · 20/30 · 24/32 · 32/46` |
| 行高 | `--lh-relaxed` / `--lh-loose` | `24px`（配 14px 的长段落，内页说明文字）/ `28px`（14px 的可折叠标题行：深度思考、手风琴表头） |
| 字重 | `--weight-regular/medium/semibold` | `400 / 500 / 600`（无 700） |
| 圆角 | `--radius-xs/sm/md/lg/xl/2xl/full` | `4 / 8 / 12 / 16 / 20 / 24 / 999px` |
| 阴影 | `--shadow-sm/md/lg/composer` | 墨黑系 `0 1px 2px .06` / `0 4px 8px .08` / `0 22px 44px .08` / 输入框双层柔影 |
| 间距 | `--space-05/1/15/2/25/3/4/5/6/7/8/10/12` | `2/4/6/8/10/12/16/20/24/28/32/40/48px` |
| 控件 | `--ctl-xs/sm/-/lg`、`--avatar` | `24 / 28 / 32 / 36px`、`32px` |
| 图标 | `--icon-sm/-/lg` | `14 / 16 / 20px` |
| 层级 | `--z-sticky/dropdown/drawer/modal/toast` | `10 / 100 / 200 / 300 / 400` |
| 动效 | `--ease-out`、`--dur-fast/--dur/--dur-slow` | `cubic-bezier(.2,.8,.2,1)`、`0.12/0.15/0.2s` |
| 字体 | `--font` / `--font-display` / `--font-mono`·`--font-data` | `"PingFang SC", Arial, "Microsoft YaHei", …` / Space Grotesk（**仅品牌字标**）/ JetBrains Mono；自托管子集 `scripts/subset-fonts.py` |
| 兼容别名 | —— | 原有的 `--text-xl`、`--dur-base`、`--ease-spring` 三个旧名别名在阶段二消费方清零后已删除（2026-12-03） |

## 使用规则

1. **只引用 Semantic 层取色**：`color: var(--ink-2)` ✅；`#667` ❌。深底上的白字走
   `--inverse-*`，不写 `#fff`
2. **间距/圆角/字号用 Component 层**，不出现 magic number（1px 边、2px 微调除外）；
   **字号与行高成对**（`font-size: var(--text-md); line-height: var(--lh-md)`），
   字重只用 `--weight-regular/medium/semibold`
3. **状态色语义**：已验证 `--ok`、未验证/降级 `--warn`、异常 `--danger`、
   absent 用 `--claim-absent`（中性灰，≠红）
4. **强调色克制**：品牌蓝只落链接（`--link`/`--accent`）、激活图标、开启态；
   主按钮用 `--btn-primary-*` 墨黑胶囊；界面其余部分保持中性墨灰
5. **深色模式预留**：只需覆盖 Semantic 层（Primitive 不动），组件零改动——本次未实现
6. 新增 token：先改本文档 → 再改 `tokens.css` → PR 说明用途
7. **画布例外**：G6 / ECharts / Mermaid 不走 CSS 变量，统一取
   `web/lib/canvas-palette.ts` 的 `CANVAS`（常量单板）；`canvasTheme(theme)` 兼容旧
   签名忽略参数；Mermaid 固定 `default` 主题；浅色画布内的小图（记忆因果图）另取
   `surface` / `ink` 画白底节点。**G6 5.1 注意**：元素样式合并顺序是「主题 → 数据级
   `style` → 图配置 `node.style`」，图配置里的 `fill` 会盖掉节点自带的 `fill`——随节点
   变化的 fill / stroke / lineWidth 写数据级，图配置只放共用标签样式
8. **对比度门禁**：`scripts/audit_theme_contrast.py` 单主题校验——核心文字对 5 组
   FAIL <3.0 拦截、弱化对 3 组 WARN <4.5、时间机文字（`.tm-year/.tm-stats`）的 `color`
   只允许 `--ink / --ink-2 / --ink-3` 且对 `--surface` 比值 ≥4.5；扫描范围为
   `web/app/globals.css` + `web/app/styles/**/*.css`（`--globals <file>` 可只扫单文件）；
   产出 `docs/acceptance/latest-verify/contrast.log`，退出码非 0 不得合入。
   v4 最终代码：FAIL=0 · WARN=0
9. **皮肤已下线**：`data-theme` 机制、`?theme=` 通道、外观面板均已移除；
   `tokens.css` 不含任何 `[data-theme]` 块
10. **样式组织**：`globals.css` 只是 `@import` 入口；新样式写进对应分层文件
    （`base` 重置与字体 / `ui` 基元 / `shell` 外壳 / `chat` 对话 / `markdown` 正文 /
    `pages/*` 内页）；同一选择器只在一处定义；`!important` 仅允许出现在 `base.css`
    的 reduced-motion 块
