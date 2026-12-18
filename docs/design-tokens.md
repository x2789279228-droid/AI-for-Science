# Meridian 设计令牌标准 v4.0

> 全部 UI 的唯一取值依据。定义于 `web/app/tokens.css`，组件样式**只准引用令牌**，
> 禁止写死色值、字号、行高、圆角。新增 token 必须先改本文档再改代码。
>
> **v4.0 变更（月面设计系统 · 方向 C，2026-12-05）**：取值基准改为 Kimi 网页版实测
> （2026-12-04，样式表令牌 + 1440×900 计算样式）。整套颜色换成「黑 / 白 + 透明度」，
> 墨灰阶 `--gray-*`、品牌蓝阶 `--blue-*` 与旧填充 `--fill-4/6/8/12/16` 全部下线。
> **回到双主题**：`<html data-theme="light|dark">` 切换「月之亮面 / 月之暗面」，
> 主题层同名令牌两套取值，别名层与组件层只写一次。字号 / 行高重定（见 §3），
> 字标字体 Space Grotesk → Newsreader Italic 500，界面字体改走系统字体栈。
> 规格来源：`原型/方向C-月面/Meridian-方向C-月面.html`、`design-system/meridian-v5-c.md`；
> 落地记录见 `docs/前端重构方案-v5.md`。

## 分层结构

```
主题层（:root, [data-theme="light"] 与 [data-theme="dark"]，同名令牌两套取值）
   └── 别名层（v3 旧名 → 月面令牌：--bg / --hover-1..5 / --btn-* / --inverse-* …）
          └── 组件层（与主题无关：字体 / 字号 / 间距 / 圆角 / 尺寸 / 层级 / 动效）
```

三个块都在 `<html>` 上生效，别名层里的 `var()` 会按当前主题解析；新规则直接用主题层
名字，别名层只为存量引用保留。

## 1. 主题层

亮面 = 纸，暗面 = 夜。透明色先压在该层的面上，所以文字落在任何一层底色上都自动调和。

### 底色与面

| Token | 月之亮面 | 月之暗面 | 用途 |
|---|---|---|---|
| `--ground` | `#fbfaf9` | `#181817` | 页面 / 侧栏底 |
| `--surface` | `#ffffff` | `#121212` | 主区 / 卡片底 |
| `--raised` | `#ffffff` | `#1f1f1f` | 浮起面：输入框 / 文档页 / 抽屉 |
| `--surface-2` | `#f5f5f5` | `#1f1f1f` | 次级面：气泡 / 输入 / 代码块 |
| `--surface-3` | `#ffffff` | `#292929` | 菜单 / 弹层底 |
| `--surface-4` | `#ffffff` | `#4d4d4d` | 四级面 |

### 文字

| Token | 月之亮面 | 月之暗面 | 用途 |
|---|---|---|---|
| `--ink` | 黑 90% | 白 84% | 主文字 |
| `--ink-hover` | 黑 78% | 白 94% | 主按钮悬停 |
| `--ink-2` | 黑 66% | 白 62% | 次级文字 |
| `--ink-3` | 黑 56% | 白 50% | 三级文字：节标题 / 占位 |
| `--ink-4` | 黑 45% | 白 42% | 禁用文字 / 弱图标 |
| `--ink-5` | 黑 30% | 白 26% | 法务脚注（不作正文） |

### 透明填充 / 边线

| Token | 月之亮面 | 月之暗面 | 用途 |
|---|---|---|---|
| `--fill-1` / `--fill-2` / `--fill-2h` | 黑 3% / 5% / 8% | 白 5% / 10% / 14% | 悬停 / 选中 / 次按钮悬停 |
| `--fill-3` / `--fill-4` | 黑 15% / 25% | 白 18% / 25% | 禁用发送键 / 引用竖线 / 开关轨道 |
| `--line` | 黑 13% | 白 12% | 分隔线 |
| `--line-soft` | 黑 9% | 白 6% | 输入框描边 |
| `--line-strong` | 黑 45% | 白 45% | 控件强边线 / 聚焦边 |

### 强调 / 链接 / 状态 / 浮层

| Token | 月之亮面 | 月之暗面 | 用途 |
|---|---|---|---|
| `--accent` / `--accent-soft` / `--accent-border` | `#1783ff` / 蓝 10% / 蓝 30% | `#1a88ff` / 蓝 15% / 蓝 45% | **仅**选区、运行光点、图表、浅蓝引用芯片 |
| `--link` / `--link-hover` | `#3061a0` / `#244c7e` | `#7f98b8` / `#a3b9d4` | 正文链接 |
| `--sel` | 蓝 20% | 蓝 30% | 选区 |
| `--danger-dot` / `--danger-text` / `--danger-soft` | `#ff3849` / `#c8202d` / 红 10% | `#ff4756` / `#ff6b75` / 红 12% | 异常：圆点 / 文字 / 浅底 |
| `--danger-strong` / `--on-danger` | `#d71f30` / `#ffffff` | `#ff4756` / `#121212` | 危险按钮底 / 其上的文字 |
| `--ok-dot` / `--ok-text` / `--ok-soft` | `#16c456` / `#0b7a3b` / 绿 10% | `#16c456` / `#4ade80` / 绿 12% | 已验证 |
| `--warn-dot` / `--warn-text` / `--warn-soft` | `#ff9500` / `#9a5800` / 橙 10% | `#ff9f0a` / `#ffb04d` / 橙 12% | 未验证 / 降级 |
| `--toast` / `--toast-fg` | `#2b2b2b` / `#ffffff` | `#404040` / 白 90% | Toast 等深底 |
| `--overlay` / `-soft` / `-heavy` | 黑 40% / 20% / 55% | 黑 60% / 40% / 70% | 遮罩 |
| `--diff-add` / `--diff-add-ink` / `--hl-insert/replace/delete` | `#2e8b57` / `#236b44` / 三色浅底 | `#4ade80` / 同左 / 三色透明底 | DiffLens |
| `--moon-base` / `--moon-crater` / `--moon-limb` | 墨 3.5% / 5% / 7% | 白 4.5% / 墨 22% / 白 9% | 首页月面 |
| `--viz-1…6` | 蓝 / 紫 / 绿 / 橙 / 黄 / 灰 | 各提亮一档 | 图表配色 |
| `--shadow-seg` / `--pop` / `--composer` / `--dialog` | 浅阴影 | 各加深 | 分段控件 / 浮层 / 输入框 / 对话框 |
| `--scrollbar-thumb` / `-hover` | 黑 20% / 36% | 白 22% / 36% | 滚动条 |

### 与 Kimi 原值的差别（都是为可读性上调）

| 项 | Kimi 原值 | Meridian | 原因 |
|---|---|---|---|
| 三级文字 | 黑 45% / 白 42% | 黑 56% / 白 50% | 节标题、占位会出现在正文旁边，要过 AA |
| 链接 | KMBlue `#1783ff` | Kimi 自己的 LinkBlue，暗面再提亮 | 暗面落在引用芯片底上也要够 |
| 次级文字 | 黑 60% / 白 56% | 黑 66% / 白 62% | 占位提到三级之后，次级要再深一档 |
| 危险按钮 | `#ff3849` 配白字 | 亮面 `#d71f30` | 按钮文字 14px，要过 AA |
| 引用芯片 | 输入框内引用节点高 22px | 高 24px | 点按目标不小于 24 × 24 |

## 2. 别名层（v3 旧名 → 月面令牌，只为存量引用保留）

| Token | 指向 |
|---|---|
| `--bg` / `--bg-home` / `--sidebar-bg` / `--sidebar-line` | `--surface` / `--surface` / `--ground` / `--line` |
| `--bubble` / `--surface-3` | `--surface-2`（`--surface-3` 已是主题层的菜单面） |
| `--hover-1…5` | `--fill-1 / 2 / 2h / 3 / 4` |
| `--ok` / `--warn` / `--danger` | `--ok-text` / `--warn-text` / `--danger-text`（圆点用 `-*-dot`） |
| `--claim-ok/check/bad/absent` | `--ok` / `--warn` / `--danger` / `--ink-2` |
| `--btn-primary-bg/-fg/-hover` | `--ink` / `--surface` / `--ink-hover` |
| `--btn-secondary-bg/-fg/-border` | `--surface` / `--ink` / `--line-strong` |
| `--inverse-bg/-fg` / `-fg-2` / `-line` / `-ok` / `-err` | `--toast` / `--toast-fg` / 白 70% / 白 25% / `#7ee2a8` / `#ff9a94` |
| `--stop-bg` / `--ring` / `--shadow-sm/md/lg` | `--ink` / `0 0 0 3px var(--fill-2)` / `--shadow-seg/pop/dialog` |

## 3. 组件层（与主题无关）

| 类别 | Token | 值 |
|---|---|---|
| 布局 | `--sidebar-w` / `--sidebar-collapsed-w` / `--topbar-h` | `240 / 56 / 44px` |
| 布局 | `--chat-col`（`--content-w` 指向它）/ `--composer-w` / `--page-w` | `800 / 768 / 1080px` |
| 排版 | `--text-xs/sm/md/b1/lg/body` + 对应 `--lh-*` | `12/18 · 14/20 · 14/20 · 15/22 · 16/24 · 16/26` |
| 排版 | `--text-h4/h3/h2/h1/t1` + 对应 `--lh-*` | `16/26 · 18/28 · 20/32 · 22/36 · 18/26` |
| 排版 | `--text-hero` / `--text-hero-sm` + 对应 `--lh-*` | `72/82`（首页字标）/ `56/66`（手机） |
| 排版 | `--text-mono` | `0.92em`：行内等宽（`.mono`）随上下文缩一档，基线对齐更稳；原为 `base.css` 内的字号字面量，收编后「样式层字号字面量 0」重新成立 |
| 行高 | `--lh-code` / `--lh-relaxed` / `--lh-loose` | `22px`（代码块，配 14px）/ `24px`（14px 长段落）/ `28px`（可折叠标题行） |
| 字重 | `--weight-regular/medium/semibold` | `400 / 500 / 600`（无 700） |
| 圆角 | `--radius-xs/5/6/sm/btn/md/lg/xl/2xl/full` | `4 / 5 / 6 / 8 / 10 / 12 / 16 / 20 / 24 / 999px` |
| 间距 | `--space-05/1/15/2/25/3/14/4/5/6/7/8/10/12` | `2/4/6/8/10/12/14/16/20/24/28/32/40/48px` |
| 控件 | `--ctl-xs/sm/-/lg`、`--avatar` | `24 / 26 / 32 / 36px`、`28px` |
| 图标 | `--icon-sm/-/lg` | `16 / 18 / 20px`（图标族：24 网格、描边 1.8，≤16px 时 2） |
| 层级 | `--z-sticky/dropdown/drawer/modal/toast` | `10 / 100 / 200 / 300 / 400` |
| 动效 | `--ease-out`、`--dur-fast/--dur/--dur-slow` | `cubic-bezier(.4,0,.2,1)`、`0.15/0.2/0.5s` |
| 字体 | `--font` / `--font-mark` / `--font-mono`·`--font-data` | 系统字体栈（`-apple-system` … `Segoe UI` … `PingFang SC` / `Microsoft YaHei`）/ Newsreader Italic 500（**仅品牌字标**）/ JetBrains Mono；自托管子集 `web/scripts/subset-fonts.py`，许可 `web/public/fonts/OFL-*.txt` |

## 使用规则

1. **只引用令牌取色**：`color: var(--ink-2)` ✅；`#667` ❌。深底（Toast）上的文字走
   `--inverse-*`，不写 `#fff`。新规则直接用主题层名字（`--fill-2`、`--ink-3`…），
   别名层只为存量引用保留，不要再新增别名
2. **间距 / 圆角 / 字号用组件层**，不出现 magic number（1px 边、2px 微调除外）；
   **字号与行高成对**（`font-size: var(--text-md); line-height: var(--lh-md)`），
   字重只用 `--weight-regular/medium/semibold`
3. **状态色语义**：已验证 `--ok`、未验证 / 降级 `--warn`、异常 `--danger`，
   absent 用 `--claim-absent`（中性灰，≠ 红）；圆点用 `--ok-dot` 等饱和色，文字用
   `--ok-text` 等加深色
4. **全站单色**：强调蓝 `--accent` 只落选区、运行光点、图表；链接用 `--link`；
   激活态、聚焦环、进度条、滑块、`accent-color` 一律用墨色（`--ink`）或填充
   （`--fill-*`）；主按钮 = 墨底 + 面色字（`--btn-primary-*`）
5. **双主题**：颜色一律写成「黑 / 白 + 透明度」或主题层里的实色，由主题层给两套取值；
   不要写死合成后的灰色（`#8c8c8c` ❌）。新增颜色令牌必须同时给出亮 / 暗两值，
   并在 `scripts/audit_theme_contrast.py` 的色对清单里登记
6. 新增 token：先改本文档 → 再改 `tokens.css` → PR 说明用途
7. **画布例外**：G6 / ECharts / Mermaid 读不到 CSS 变量，统一取
   `web/lib/canvas-palette.ts`：`canvasTheme(theme)` 返回亮 / 暗两套常量，
   `mermaidConfig(theme)` 给 Mermaid 的 base 主题变量；每个取值对应哪个令牌见同文件的
   `CANVAS_TOKENS`，由 `web/lib/__tests__/canvas-palette.test.ts` 逐项守住同步。
   取色方把 `useShell().theme` 传进去，并把主题加进建图 `useEffect` 的依赖——G6 不支持
   原地换色，换面即重建。**G6 5.1 注意**：元素样式合并顺序是「主题 → 数据级 `style` →
   图配置 `node.style`」，随节点变化的 fill / stroke / lineWidth 写数据级
8. **对比度门禁**：`scripts/audit_theme_contrast.py` 双主题校验——核心文字对 20 组
   FAIL <4.5 拦截、非文字对 5 组 FAIL <3.0 拦截、弱化对 3 组 WARN <4.5 记录；时间机文字
   （`.tm-year/.tm-stats`）的 `color` 只允许 `--ink / --ink-2 / --ink-3` 且对 `--surface`
   比值 ≥4.5；两套主题各查一遍。扫描范围 `web/app/globals.css` +
   `web/app/styles/**/*.css`（`--globals <file>` 可只扫单文件）；产出
   `docs/acceptance/latest-verify/contrast.log`，退出码非 0 不得合入。
   v5 最终代码：FAIL=0 · WARN=6（两套各 3 组弱化文字对）
9. **主题机制**：`web/lib/theme.ts` 是唯一入口——`THEME_INIT` 在首屏前按存储偏好
   （`meridian:theme`）或系统设置写好 `<html data-theme>`，没有偏好时跟随系统；
   组件经 `useShell()` 取 `theme` / `toggleTheme(origin)`，切换以触发控件为圆心做
   620ms 圆形揭示（View Transitions API；系统要求减少动态效果或浏览器不支持时直接切换）。
   不要在别处直接写 `data-theme`；可访问名称等属性不要随主题变化（服务端不知道当前是哪一面）
10. **样式组织**：`globals.css` 只是 `@import` 入口；新样式写进对应分层文件
    （`base` 重置、字体与主题切换 / `ui` 基元 / `shell` 外壳 / `chat` 对话 /
    `markdown` 正文 / `pages/*` 内页）；同一选择器只在一处定义；`!important` 仅允许
    出现在 `base.css` 的 reduced-motion 块
