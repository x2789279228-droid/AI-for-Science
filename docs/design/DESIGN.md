# Meridian 设计系统规范（DESIGN.md）

| 项 | 内容 |
|---|---|
| 用途 | Meridian 前端设计令牌与组件规范的**单一源文件**：颜色、字体、间距、圆角、阴影、层级、动效、布局尺寸与组件规格，一页查全 |
| 读者 | 前端开发、文档/答辩作者、评审；需要核对界面取值或改主题的人 |
| 更新日期 | 2026-12-27 |
| 对应代码版本 | `main @ d8495bdc`（2026-12-27；代码与 CI 的最后一次提交，其后仅文档提交） |

> 结论先行：**代码里的 `web/app/tokens.css` 是事实源**，本文件与它逐项同步；
> 组件样式只引用令牌，不写死色值 / 字号 / 行高 / 圆角。令牌的来历与取舍见
> [docs/design-tokens.md](../design-tokens.md)（v4.0 标准）与
> [docs/前端重构方案-v5.md](../前端重构方案-v5.md)（as-implemented 记录）；
> 交互与页面规格见 [01-UI交互设计规范.md](./01-UI交互设计规范.md) 与
> [02-关键页面与交互流程.md](./02-关键页面与交互流程.md)；组件 Props 见
> [03-组件文档.md](./03-组件文档.md)。

---

## 1. 令牌的事实源与修改流程

### 1.1 唯一事实源

| 层 | 文件 | 说明 |
|---|---|---|
| 令牌定义 | `web/app/tokens.css` | v4.0「月面」三层结构：主题层（亮 / 暗两个完整块）→ 别名层（v3 旧名 → 月面令牌）→ 组件层（与主题无关，只写一次） |
| 样式入口 | `web/app/globals.css` | 只做 `@import`，顺序：tokens → base → ui → shell → chat → markdown → pages/* |
| 样式分层 | `web/app/styles/base.css`（重置 / 字体 / 主题切换 / 滚动条 / 焦点 / 工具类）、`ui.css`（通用组件）、`shell.css`（应用骨架）、`chat.css`（对话页）、`markdown.css`（回答正文）、`pages/*.css`（内页 11 个文件） | 同一选择器只在一处定义；`!important` 仅允许出现在 `base.css` 的 reduced-motion 块 |
| 画布取色 | `web/lib/canvas-palette.ts` | G6 / ECharts / Mermaid 读不到 CSS 变量；`canvasTheme(theme)` 返回亮 / 暗两套常量，`CANVAS_TOKENS` 逐项对照 `tokens.css`，由 `web/lib/__tests__/canvas-palette.test.ts` 守住同步 |
| 主题机制 | `web/lib/theme.ts` | `<html data-theme="light\|dark">` 是唯一开关；`THEME_INIT` 首屏前定主题；`revealTheme` 圆形揭示 |
| 门禁 | `scripts/audit_theme_contrast.py` | 双主题对比度 + 时间机文字白名单，输出 `docs/acceptance/latest-verify/contrast.log` |

同源说明文档：`docs/design-tokens.md`（令牌标准 v4.0，含取值基准与使用规则 1–10）。
本文件是「组件规范 + 令牌总表」的单一入口；两份文档与 `tokens.css` 冲突时，**以 `tokens.css` 为准**并当日修正文档。

### 1.2 修改令牌的流程（照 `docs/design-tokens.md` 使用规则 6 与门禁脚本）

1. 先改文档（`docs/design-tokens.md` + 本文件），写清用途与亮 / 暗两值；
2. 再改 `web/app/tokens.css`（新增颜色令牌必须同时给亮 / 暗两值）；
3. 在 `scripts/audit_theme_contrast.py` 的 `CORE_PAIRS` / `SOFT_PAIRS` / `UI_PAIRS` 登记新色对（或说明为何不需登记）；
4. 若改的是画布用色，同步 `web/lib/canvas-palette.ts`（否则 `canvas-palette.test.ts` 转红）；
5. 复跑 `make contrast`（等价 `python scripts/audit_theme_contrast.py`），**退出码非 0 不得合入**；
6. 目检亮 / 暗两面（截图目录 `docs/acceptance/redesign-v5/`），并跑相关 e2e（`theme.spec.ts` ㊱–㊶）。

---

## 2. 主题层：月之亮面 / 月之暗面（逐变量）

`tokens.css` 中 `:root, [data-theme="light"]` 与 `[data-theme="dark"]` 各含 62 个同名令牌，两套取值。
颜色一律是「黑 / 白 + 透明度」或主题层实色；透明色先压在该层底色上，自动调和。

### 2.1 底色与面（6）

| 令牌 | 月之亮面（light） | 月之暗面（dark） | 用途（CSS 注释原文） |
|---|---|---|---|
| `--ground` | `#fbfaf9` | `#181817` | 页面 / 侧栏底：纸 |
| `--surface` | `#ffffff` | `#121212` | 主区 / 卡片底 |
| `--raised` | `#ffffff` | `#1f1f1f` | 浮起面：输入框 / 文档页 / 回到底部 / 抽屉 |
| `--surface-2` | `#f5f5f5` | `#1f1f1f` | 次级面：气泡 / 输入 / 代码块 |
| `--surface-3` | `#ffffff` | `#292929` | 菜单 / 弹层底 |
| `--surface-4` | `#ffffff` | `#4d4d4d` | 四级面 |

### 2.2 文字（6）

| 令牌 | 月之亮面 | 月之暗面 | 用途 |
|---|---|---|---|
| `--ink` | `rgba(0, 0, 0, 0.9)` | `rgba(255, 255, 255, 0.84)` | 主文字 |
| `--ink-hover` | `rgba(0, 0, 0, 0.78)` | `rgba(255, 255, 255, 0.94)` | 主按钮悬停 |
| `--ink-2` | `rgba(0, 0, 0, 0.66)` | `rgba(255, 255, 255, 0.62)` | 次级文字 |
| `--ink-3` | `rgba(0, 0, 0, 0.56)` | `rgba(255, 255, 255, 0.5)` | 三级文字：节标题 / 占位 / 元信息 |
| `--ink-4` | `rgba(0, 0, 0, 0.45)` | `rgba(255, 255, 255, 0.42)` | 禁用文字 / 弱图标（门禁 WARN 档） |
| `--ink-5` | `rgba(0, 0, 0, 0.3)` | `rgba(255, 255, 255, 0.26)` | 法务脚注（不作正文；门禁 WARN 档） |

### 2.3 透明填充（5）

| 令牌 | 月之亮面 | 月之暗面 | 用途 |
|---|---|---|---|
| `--fill-1` | `rgba(0, 0, 0, 0.03)` | `rgba(255, 255, 255, 0.05)` | 悬停填充 / 表头底 / 托盘底 |
| `--fill-2` | `rgba(0, 0, 0, 0.05)` | `rgba(255, 255, 255, 0.1)` | 选中填充 / 聚焦柔环色 |
| `--fill-2h` | `rgba(0, 0, 0, 0.08)` | `rgba(255, 255, 255, 0.14)` | 次级按钮悬停 |
| `--fill-3` | `rgba(0, 0, 0, 0.15)` | `rgba(255, 255, 255, 0.18)` | 禁用发送键 / 引用竖线 / 开关轨道 |
| `--fill-4` | `rgba(0, 0, 0, 0.25)` | `rgba(255, 255, 255, 0.25)` | 芯片悬停 / 强填充 |

### 2.4 边线（3）

| 令牌 | 月之亮面 | 月之暗面 | 用途 |
|---|---|---|---|
| `--line` | `rgba(0, 0, 0, 0.13)` | `rgba(255, 255, 255, 0.12)` | 分隔线 / 卡片边 / 菜单内描边 |
| `--line-soft` | `rgba(0, 0, 0, 0.09)` | `rgba(255, 255, 255, 0.06)` | 输入框描边 / 弱分隔 |
| `--line-strong` | `rgba(0, 0, 0, 0.45)` | `rgba(255, 255, 255, 0.45)` | 控件强边线 / 聚焦边（门禁 ≥3.0） |

### 2.5 强调 / 链接 / 选区（6）

| 令牌 | 月之亮面 | 月之暗面 | 用途 |
|---|---|---|---|
| `--accent` | `#1783ff` | `#1a88ff` | **仅**选区 / 运行光点 / 图表 / 浅蓝引用芯片（门禁 ≥3.0） |
| `--accent-soft` | `rgba(23, 131, 255, 0.1)` | `rgba(26, 136, 255, 0.15)` | 浅蓝芯片底 |
| `--accent-border` | `rgba(23, 131, 255, 0.3)` | `rgba(26, 136, 255, 0.45)` | 浅蓝芯片边 |
| `--link` | `#3061a0` | `#7f98b8` | 正文链接 / 引用芯片文字 |
| `--link-hover` | `#244c7e` | `#a3b9d4` | 链接悬停 |
| `--sel` | `rgba(23, 131, 255, 0.2)` | `rgba(26, 136, 255, 0.3)` | 文本选区 / 记忆深链高亮底 |

### 2.6 状态（9）

| 令牌 | 月之亮面 | 月之暗面 | 用途 |
|---|---|---|---|
| `--danger-dot` | `#ff3849` | `#ff4756` | 异常圆点 |
| `--danger-text` | `#c8202d` | `#ff6b75` | 异常文字 |
| `--danger-soft` | `rgba(255, 56, 73, 0.1)` | `rgba(255, 71, 86, 0.12)` | 异常浅底 / 失败徽章底 |
| `--danger-strong` | `#d71f30` | `#ff4756` | 危险按钮底 |
| `--on-danger` | `#ffffff` | `#121212` | 危险按钮上的文字 |
| `--ok-dot` | `#16c456` | `#16c456` | 成功 / 已验证圆点 |
| `--ok-text` | `#0b7a3b` | `#4ade80` | 成功 / 已验证文字 |
| `--ok-soft` | `rgba(22, 196, 86, 0.1)` | `rgba(22, 196, 86, 0.12)` | 成功浅底 |
| `--warn-dot` | `#ff9500` | `#ff9f0a` | 警告 / 降级圆点 |
| `--warn-text` | `#9a5800` | `#ffb04d` | 警告 / 未验证文字 |
| `--warn-soft` | `rgba(255, 149, 0, 0.1)` | `rgba(255, 159, 10, 0.12)` | 警告浅底 / 提示条底 |

> 上表 11 行覆盖 3 组状态色（danger 5 个 + ok 3 个 + warn 3 个）。圆点用饱和 `-dot`，文字用加深 `-text`。

### 2.7 浮层 / Toast / 遮罩（5）

| 令牌 | 月之亮面 | 月之暗面 | 用途 |
|---|---|---|---|
| `--toast` | `#2b2b2b` | `#404040` | Toast / 反色底 |
| `--toast-fg` | `#ffffff` | `rgba(255, 255, 255, 0.9)` | Toast 文字 |
| `--overlay` | `rgba(0, 0, 0, 0.4)` | `rgba(0, 0, 0, 0.6)` | 抽屉 / 对话框遮罩 |
| `--overlay-soft` | `rgba(0, 0, 0, 0.2)` | `rgba(0, 0, 0, 0.4)` | 轻遮罩 |
| `--overlay-heavy` | `rgba(0, 0, 0, 0.55)` | `rgba(0, 0, 0, 0.7)` | 原文溯源 / 会话回放浮层遮罩 |

### 2.8 DiffLens 三色（5）

| 令牌 | 月之亮面 | 月之暗面 | 用途 |
|---|---|---|---|
| `--diff-add` | `#2e8b57` | `#4ade80` | DiffLens 新增色 |
| `--diff-add-ink` | `#236b44` | `#4ade80` | DiffLens 新增文字 |
| `--hl-insert` | `#d3f5ce` | `rgba(22, 196, 86, 0.18)` | 插入高亮底 |
| `--hl-replace` | `#ffe89e` | `rgba(255, 159, 10, 0.2)` | 替换高亮底 |
| `--hl-delete` | `#ffd2d2` | `rgba(255, 71, 86, 0.18)` | 删除高亮底 |

### 2.9 首页月面（3）

| 令牌 | 月之亮面 | 月之暗面 | 用途 |
|---|---|---|---|
| `--moon-base` | `rgba(0, 0, 0, 0.035)` | `rgba(255, 255, 255, 0.045)` | 首页月面底 |
| `--moon-crater` | `rgba(0, 0, 0, 0.05)` | `rgba(0, 0, 0, 0.22)` | 环形山 |
| `--moon-limb` | `rgba(0, 0, 0, 0.07)` | `rgba(255, 255, 255, 0.09)` | 晨昏线 |

### 2.10 阴影（4，随主题换深浅）

| 令牌 | 月之亮面 | 月之暗面 | 用途 |
|---|---|---|---|
| `--shadow-seg` | `0 1px 3px rgba(0, 0, 0, 0.08)` | `0 1px 3px rgba(0, 0, 0, 0.4)` | 分段控件选中钮 |
| `--shadow-pop` | `0 4px 16px rgba(0, 0, 0, 0.1)` | `0 4px 16px rgba(0, 0, 0, 0.4)` | 菜单 / 抽屉 / 浮层 |
| `--shadow-composer` | `0 4px 12px rgba(0, 0, 0, 0.03), 0 5px 16px -4px rgba(0, 0, 0, 0.07)` | `0 4px 12px rgba(0, 0, 0, 0.2), 0 5px 16px -4px rgba(0, 0, 0, 0.3)` | 首页 / 对话输入框 |
| `--shadow-dialog` | `0 24px 64px rgba(0, 0, 0, 0.18)` | `0 24px 64px rgba(0, 0, 0, 0.6)` | 对话框 / 原文浮层 |

### 2.11 滚动条与图表色（8）

| 令牌 | 月之亮面 | 月之暗面 | 用途 |
|---|---|---|---|
| `--scrollbar-thumb` | `rgba(0, 0, 0, 0.2)` | `rgba(255, 255, 255, 0.22)` | 滚动条滑块 |
| `--scrollbar-thumb-hover` | `rgba(0, 0, 0, 0.36)` | `rgba(255, 255, 255, 0.36)` | 滚动条滑块悬停 |
| `--viz-1` | `#1783ff` | `#1a88ff` | 图表色 1（蓝） |
| `--viz-2` | `#985ffb` | `#a16bff` | 图表色 2（紫） |
| `--viz-3` | `#16c456` | `#16c456` | 图表色 3（绿） |
| `--viz-4` | `#ff9500` | `#ff9f0a` | 图表色 4（橙） |
| `--viz-5` | `#ffd230` | `#ffd230` | 图表色 5（黄） |
| `--viz-6` | `#8a8a8a` | `#9a9a9a` | 图表色 6（灰） |

---

## 3. 别名层（v3 旧名 → 月面令牌；只为存量引用保留，不再新增）

| 旧名 | 指向 | 旧名 | 指向 |
|---|---|---|---|
| `--bg` / `--bg-home` | `--surface` | `--sidebar-bg` | `--ground` |
| `--sidebar-line` | `--line` | `--bubble` | `--surface-2` |
| `--hover-1/2/3/4/5` | `--fill-1 / 2 / 2h / 3 / 4` | `--ok / --warn / --danger` | `--ok-text / --warn-text / --danger-text` |
| `--claim-ok` | `--ok` | `--claim-check` | `--warn` |
| `--claim-bad` | `--danger` | `--claim-absent` | `--ink-2`（absent 中性灰，≠ 红） |
| `--btn-primary-bg / -fg / -hover` | `--ink / --surface / --ink-hover` | `--btn-secondary-bg / -fg / -border` | `--surface / --ink / --line-strong` |
| `--inverse-bg / -fg` | `--toast / --toast-fg` | `--inverse-fg-2` | `rgba(255, 255, 255, 0.7)` |
| `--inverse-line` | `rgba(255, 255, 255, 0.25)` | `--inverse-ok / --inverse-err` | `#7ee2a8 / #ff9a94` |
| `--stop-bg` | `--ink` | `--ring` | `0 0 0 3px var(--fill-2)` |
| `--shadow-sm / -md / -lg` | `--shadow-seg / -pop / -dialog` | | |

---

## 4. 字体与排版（组件层，与主题无关）

### 4.1 字体栈

| 令牌 | 值 | 用途 |
|---|---|---|
| `--font` | `-apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, Roboto, "Noto Sans", Ubuntu, Cantarell, "Fira Sans", "Droid Sans", "Helvetica Neue", Arial, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "微软雅黑", "Noto Sans SC", sans-serif` | 全站界面字体（系统栈，零网络字体依赖） |
| `--font-mark` | `"Newsreader", Georgia, "Times New Roman", serif` | **仅品牌字标**（斜体 500；自托管子集 `web/public/fonts/Newsreader-Italic-500.woff2`，7 个字形，OFL 1.1） |
| `--font-mono` | `"JetBrains Mono", ui-monospace, "SF Mono", Menlo, Consolas, monospace` | 等宽（代码 / ID / 数值；自托管 `JetBrainsMono-var.woff2`，OFL 1.1） |
| `--font-data` | `var(--font-mono)` | 数据类数字 |

### 4.2 字号阶梯与行高（成对使用）

| 令牌 | 字号 | 行高 | 用途（CSS 注释） |
|---|---|---|---|
| `--text-xs` | 12px | `--lh-xs` 18px | 说明 / 页脚 / 快捷键 / 徽章 |
| `--text-sm` | 14px | `--lh-sm` 20px | 小控件（与 md 同号，保留名字供存量引用） |
| `--text-md` | 14px | `--lh-md` 20px | 界面文字：导航 / 按钮 / 表格 |
| `--text-b1` | 15px | `--lh-b1` 22px | 紧凑正文 / 思考流 |
| `--text-lg` | 16px | `--lh-lg` 24px | 输入框 / 内页小标题 / 顶栏标题 |
| `--text-body` | 16px | `--lh-body` 26px | 对话正文 / 用户气泡 |
| `--text-h4` | 16px | `--lh-h4` 26px | Markdown H4 / 浮层标题 |
| `--text-h3` | 18px | `--lh-h3` 28px | Markdown H3 / 节标题 |
| `--text-h2` | 20px | `--lh-h2` 32px | Markdown H2 |
| `--text-h1` | 22px | `--lh-h1` 36px | Markdown H1 / 统计数值 |
| `--text-t1` | 18px | `--lh-t1` 26px | 页面标题（`h1` / 对话框标题） |
| `--text-hero` | 72px | `--lh-hero` 82px | 首页字标（桌面） |
| `--text-hero-sm` | 56px | `--lh-hero-sm` 66px | 首页字标（手机 ≤700px） |
| `--text-mono` | 0.92em | — | 行内等宽（`.mono`）随上下文缩一档 |
| — | 14px | `--lh-code` 22px | 代码块 |
| — | 14px | `--lh-relaxed` 24px | 14px 的长段落 |
| — | — | `--lh-loose` 28px | 可折叠标题行 |
| `--weight-regular` | 400 | | 正文 |
| `--weight-medium` | 500 | | 按钮 / 导航 / 强调 |
| `--weight-semibold` | 600 | | 标题（无 700） |

> 字重只有 400 / 500 / 600 三档；标题与正文的字号 / 行高必须成对引用 `--text-*` 与 `--lh-*`。

---

## 5. 间距阶梯（2px 网格，4px 为主刻度）

| 令牌 | 值 | 令牌 | 值 | 令牌 | 值 |
|---|---|---|---|---|---|
| `--space-05` | 2px | `--space-1` | 4px | `--space-15` | 6px |
| `--space-2` | 8px | `--space-25` | 10px | `--space-3` | 12px |
| `--space-14` | 14px | `--space-4` | 16px | `--space-5` | 20px |
| `--space-6` | 24px | `--space-7` | 28px | `--space-8` | 32px |
| `--space-10` | 40px | `--space-12` | 48px | | |

---

## 6. 圆角

| 令牌 | 值 | 典型用途 |
|---|---|---|
| `--radius-xs` | 4px | 徽章 / 芯片 / `.kbd` / 表头角 |
| `--radius-5` | 5px | 预留细调档 |
| `--radius-6` | 6px | 行内代码 / 引用芯片 |
| `--radius-sm` | 8px | 小按钮 / 图标方角 / 分段按钮 / 消息操作钮 |
| `--radius-btn` | 10px | 标准按钮 / 导航项 / 菜单项 |
| `--radius-md` | 12px | 用户气泡 / 对话框内卡片 / 输入框（.input）/ 表格 / Toast / 浮层提示 |
| `--radius-lg` | 16px | 卡片 / 菜单 / 空态图标容器 / 抽屉（Trace） |
| `--radius-xl` | 20px | 输入框托盘底角 / 空态胶囊 |
| `--radius-2xl` | 24px | 对话输入框（.dock-box）/ 对话框（.ui-dialog）/ 原文浮层 |
| `--radius-full` | 999px | 图标钮 / 胶囊 / 圆形按钮 / 进度条 / 圆点 |

---

## 7. 尺寸

| 令牌 | 值 | 用途 |
|---|---|---|
| `--icon-sm` | 16px | 小图标 |
| `--icon` | 18px | 标准图标（导航 / 按钮内） |
| `--icon-lg` | 20px | 大图标（月相钮 / 发送钮内） |
| `--ctl-xs` | 24px | 消息操作行 / 代码块复制钮 / 引用芯片最小边 |
| `--ctl-sm` | 26px | 小图标钮 / 顶栏方角钮 / 小按钮 |
| `--ctl` | 32px | 标准图标钮 / 标准按钮行高 |
| `--ctl-lg` | 36px | 导航行 / 圆形图标钮（.icon-btn.outline）/ 内页输入框 / 托盘按钮 / 胶囊按钮 |
| `--avatar` | 28px | 侧栏头像圆 |

---

## 8. 布局尺寸（到 CSS 核实过的实际值）

| 令牌 / 类 | 值 | 出处 |
|---|---|---|
| `--sidebar-w` | 240px | `tokens.css`；`.sidebar` 宽 |
| `--sidebar-collapsed-w` | 56px | `tokens.css`；`.app.nav-collapsed .sidebar` |
| `--topbar-h` | 44px | `tokens.css`；`.topbar`、`.side-head`、`.trace-drawer-head` 高 |
| `--chat-col`（`--content-w` 指向它） | 800px | `.msgs-inner` 最大宽（对话内容列） |
| `--composer-w` | 768px | `.dock` 最大宽（输入框） |
| `--page-w` | 1080px | `.page-inner` 最大宽（内页内容） |
| 阅读器内容宽 | 1440px（普通）/ 1680px（沉浸） | `reader.css`：`.page-inner.rd-page-inner` 与 `.app.immersive .page-inner.rd-page-inner` |
| 记忆页内容宽 | 1180px | `memory.css`：`.mm-inner` |
| 图谱画布高 | `max(560px, calc(100dvh - 44px - 180px))`；沉浸 `calc(100dvh - 44px - 32px)` | `graph.css`：`.graph-canvas-card` / `.gp-immersive`；e2e ⑬ 断言 ≥560px |
| 阅读器三栏 | `220px minmax(0,1fr)`；右栏开 `220px minmax(0,1fr) 260px`；≤1360px `200/1fr/240`；≤1200px 右栏隐藏 → `200/1fr`；≤1024px 单栏 | `reader.css` `.rd-layout` + `@media` |
| Trace 抽屉 | 宽 380px，距边 12px；宽屏（≥1280px）`.chat-shell.with-trace .chat-main` 让位 `380px + 24px` | `chat.css` |
| 抽屉（通用 / 图谱） | `min(420px, 92vw)`（ui.css `.drawer`）；图谱 `min(340px, 92vw)`（graph.css `.gp-drawer`） | `ui.css` / `graph.css` |
| 对话框 | 宽 `min(440px, calc(100vw - 32px))`、内边距 24、圆角 24 | `ui.css` `.ui-dialog` |
| 阅读器单页选中 / 嵌入 PDF 画布 | 父容器内容宽（`useFitWidth` 自适应） | `features/reader/useFitWidth` |
| 首页 hero 顶部留白 | `clamp(108px, 17vh, 152px)`；手机 `clamp(72px, 12vh, 96px)` | `chat.css` |
| 首页月面图 | 320×320（手机 260×260） | `brand.tsx` / `chat.css` |
| 阅读器 PDF↔译文左栏占比 | 默认 60%，可选 50 / 60 / 70%（`rd-pdf-bi-ratio-{50,60,70}`，localStorage `rd-pdf-bi-ratio`） | `Panes.tsx` / `reader.css` |
| Copilot 图表盒 | 宽 100%，高 360px | `copilot.css` `.cp-chart-box` |

---

## 9. 层级（z-index）

| 令牌 | 值 | 用途 |
|---|---|---|
| `--z-sticky` | 10 | 粘性表头 / 回到底部 / 选文上限提示（`.msg-jump` / `.chat-cap-hint` / `.rd-pane-head`） |
| `--z-dropdown` | 100 | 菜单 / 下拉 / `more-pop` / 划词浮窗（`.rd-pop`）；点外遮罩 `calc(var(--z-dropdown) - 1)` |
| `--z-drawer` | 200 | 抽屉遮罩 `.drawer-mask` / Trace 抽屉 / 沉浸退出钮；抽屉本体 `calc(var(--z-drawer) + 1)`；沉浸目录 `calc(var(--z-drawer) + 1)` |
| `--z-modal` | 300 | 对话框遮罩 `.ui-overlay` / 原文浮层 `.ev-overlay`；`.ui-dialog` 为 `calc(var(--z-modal) + 1)` |
| `--z-toast` | 400 | Toast（顶部居中）/ `.skip-link:focus` |

---

## 10. 动效（克制：仅透明度 / 背景 / 位移）

| 令牌 | 值 | 用途 |
|---|---|---|
| `--ease-out` | `cubic-bezier(0.4, 0, 0.2, 1)` | 全站统一缓动 |
| `--dur-fast` | `0.15s` | 悬停 / 菜单项 / 会话行 |
| `--dur` | `0.2s` | 按钮 / 输入 / 菜单入场 / 主题按钮 |
| `--dur-slow` | `0.5s` | 卡片入场 / 侧栏折叠 / 抽屉滑入 / 对话框 / Toast 入场 / 进度条 |

| 具名动画（`base.css` / `ui.css` / `chat.css`） | 规格 |
|---|---|
| `cardIn`（`.card-in`） | `opacity 0 → 1` + `translateY(4px) → none`，`--dur-slow`，延迟 `min(calc(var(--i, 0) * 40ms), 240ms)`（封顶 240ms） |
| `menuIn`（`.menu` / `.more-pop`） | `opacity 0 → 1` + `translateY(-4px) → none`，`--dur` |
| `fadeIn`（`.drawer-mask` / `.ui-overlay` / `.ev-overlay`） | `opacity 0 → 1`，`--dur` |
| `dialogIn`（`.ui-dialog`） | `--dur-slow`，位移 8px 淡入 |
| `toastIn`（`.toast`） | `--dur-slow`，`translate(-50%, -8px) → (-50%, 0)` |
| `toastSpin`（`.toast-spinner`） | 0.9s linear 旋转 |
| `bboxPulse`（`.rd-anchor`，定义在 `PdfAnchored.tsx`） | 1.6s ease-in-out ×3 脉冲（e2e ⑥ 以 `bboxPulse` 定位红框） |
| `thinkShimmer`（`.think-title.running`） | 2.8s linear 无限流光 |
| `tl-pulse`（`.chat-running::before` / `.tl-dot.tl-running`） | 1.2s ease-in-out 呼吸 |
| `cursor-blink`（`.type-cursor`） | 0.9s steps(1) 闪烁 |
| `view-transition` 圆形揭示 | `clip-path: circle(0 → r)`，620ms，`cubic-bezier(.4,0,.2,1)`，由 `lib/theme.ts` 的 `revealTheme` 驱动；`prefers-reduced-motion: reduce` 时直接切换 |
| 全局 reduced-motion 降级 | `base.css`：`animation-duration / transition-duration: 0.01ms !important`，`animation-delay / transition-delay: 0s` |

---

## 11. 对比度门禁口径

脚本：`scripts/audit_theme_contrast.py`（仅标准库）；`Makefile` 目标 `contrast` → `python scripts/audit_theme_contrast.py`；输出 `docs/acceptance/latest-verify/contrast.log`。

| 规则 | 口径 |
|---|---|
| 主题拆解 | `tokens.css` 三个顶层块：亮面主题层、暗面主题层、别名 + 组件层；每个主题的令牌表 = 别名层 ∪ 该主题层，两套各审一遍 |
| 核心文字对 `CORE_PAIRS`（20 组） | FAIL < **4.5** 拦截：主 / 次 / 三级文字压在 `--ground` / `--surface` / `--surface-2` / `--surface-3`；`--link`；引用芯片 `--link` on `over(--fill-2, --surface)`；`--ok / --warn / --danger` 徽章文字 on 各自 `-soft` 叠 `--surface`；`--on-danger` on `--danger-strong`；主按钮 `--surface` on `over(--ink, --surface)`；`--toast-fg` on `--toast`；`--claim-absent` on `--surface` |
| 弱化文字对 `SOFT_PAIRS`（3 组） | 仅 **WARN** 记录、不拦截（<4.5）：`--ink-4` on `--surface` / `--surface-2`（占位 / 禁用）、`--ink-5` on `--surface`（法务脚注） |
| 非文字对 `UI_PAIRS`（5 组） | FAIL < **3.0** 拦截（WCAG 1.4.11）：`--line-strong` on `--surface / --ground / --surface-2 / --surface-3`；`--accent` on `--surface` |
| 时间机文字白名单 | 扫描 `web/app/globals.css` + `web/app/styles/**/*.css` 中 `.tm-year` / `.tm-stats` 的全部 `color` 声明：只允许引用 `{--ink, --ink-2, --ink-3}`（`TM_ALLOWED_VARS`），且对 `--surface` 比值 ≥ **4.5**（`TM_MIN_RATIO`）；两套主题各查一遍 |
| 退出码 | 0 通过 / 1 拦截；`--out -` 仅打印；`--globals <file>` 只扫单个文件 |
| 透明色合成 | `over(--x, --y)` 表示透明色 x 先压在 y 上再算对比度（徽章底、引用芯片底） |

**封存结果**（`docs/acceptance/latest-verify/contrast.log`，生成 2026-12-27 08:50）：
两套主题各 FAIL=0 · WARN=3 · PASS=25；时间机文字 4 项全 PASS；**汇总 FAIL=0 · WARN=6 → 门禁通过**。

---

## 12. 组件规范

> 类名与取值均来自 `web/app/styles/ui.css` / `shell.css` / `chat.css` / `markdown.css` / `pages/graph.css`；
> 组件 Props 与无障碍细节在 [03-组件文档.md](./03-组件文档.md)。

### 12.1 按钮

| 变体（类） | 规格 | 状态 | 令牌引用 |
|---|---|---|---|
| 标准按钮 `.btn`（主按钮 / 墨底） | 高 32（`--ctl`）、最小宽 62、左右内边距 10、圆角 10（`--radius-btn`）、14/20 · 500、图标 18 | hover `--btn-primary-hover`（`--ink-hover`）；disabled 底 `--fill-3` 字 `--ink-4`；focus-visible 全局 2px `--ink` 描边 + 2px 偏移 | `--btn-primary-bg/-fg/-hover`（= `--ink` / `--surface` / `--ink-hover`） |
| `.btn.ghost`（描边次按钮） | 同 `.btn`；1px 边 | hover 底 `--hover-1` | `--btn-secondary-bg/-fg/-border`（= `--surface` / `--ink` / `--line-strong`） |
| `.btn.danger`（危险按钮） | 同 `.btn`；实心底 | hover 底 `--danger-text` | `--danger-strong` / `--on-danger` |
| `.btn.sm`（小按钮） | 高 26（`--ctl-sm`）、最小宽 52、左右内边距 8、圆角 8（`--radius-sm`）、12/18、图标 16 | 继承 `.btn` 状态 | `--ctl-sm` / `--radius-sm` / `--text-xs` |
| `.mini-btn`（列表行内操作） | 高 26、左右内边距 8、圆角 8、1px `--line` 边、底 `--surface`、12/18 · 500 | hover `--hover-1`；disabled opacity .5；`.on` 底 `--hover-2` + 边 `--line-strong`；`.danger` 字 `--danger`，hover 底 `--danger-soft` | `--line` / `--surface` / `--hover-1/2` |
| `.icon-btn`（圆形图标钮） | 32×32（`--ctl`）、内边距 2、圆角 999、无底无边、图标 `--ink` | hover `--hover-1`；`:active` / `.on` 底 `--hover-2`；disabled opacity .3 + pointer-events none | `--ctl` / `--radius-full` / `--hover-1/2` |
| `.icon-btn.sm` | 26×26、圆角 8、字色 `--ink-2` | hover 字 `--ink` + 底 `--hover-1` | `--ctl-sm` |
| `.icon-btn.xs` | 24×24、内边距 0、字色 `--ink-2` | hover 字 `--ink` + 底 `--hover-1` | `--ctl-xs` |
| `.icon-btn.outline` | 36×36、底 `--raised`、1px `--line` 边、`--shadow-pop` | hover 底 `--raised`（不变） | `--ctl-lg` / `--raised` |
| `.pill-btn`（胶囊按钮） | 高 36、左 10 右 12、圆角 999、1px `--line` 边、底 `--surface`、14/20 | hover 底 `--hover-1`；`.on` / `aria-pressed="true"` 墨底面色字（`--ink` / `--surface`） | `--line` / `--hover-1` |
| `.send-btn`（发送 / 停止，chat.css） | 36 圆、墨底面色字、内嵌 20px 图标 | hover `--btn-primary-hover`；active `scale(0.96)`；disabled 底 `--fill-3` 字 `--surface`；busy 时换 `.stop`（`Stop` 图标） | `--ctl-lg` / `--btn-primary-*` |
| `.theme-btn`（月相钮，base.css） | 36×36 圆、透明底、`--ink`；SVG `.moon` 内 `.moon-sh` 遮罩圆 | 亮面 `.moon-sh` `translate(15px,-15px)`（满月）；暗面 `translate(3px,-3px)`（残月），`--dur-slow` 过渡；hover `--fill-1` | `--ctl-lg` / `--ink` / `--fill-1` |

### 12.2 输入框 / Composer

| 部件（类） | 规格 | 状态 | 令牌引用 |
|---|---|---|---|
| 通用输入 `.input` | 高 36（`--ctl-lg`）、左右内边距 12、圆角 12、1px `--line-soft` 边、底 `--surface-2`、14/20；`.input.lg` 高 44；`.input-sm` 高 26、14/20；`textarea.input` 最小高 88、上下内边距 10、行高 24、可纵向拉伸 | placeholder `--ink-3`；hover 边 `--line`；focus 边 `--line-strong` + 底 `--surface`；`@media (pointer: coarse)` 字号提到 16/24 | `--surface-2` / `--line-soft` / `--line-strong` |
| Composer 外框 `.dock`（chat.css） | 宽 100%、最大宽 768（`--composer-w`）、居中 | — | `--composer-w` |
| 输入框盒 `.dock-box` | 1px `--line-soft` 边、圆角 24（`--radius-2xl`）、底 `--raised`（`--surface-2` 暗面）、`--shadow-composer` | `:focus-within` 边 `--line-strong` + 柔环 `--ring`（`0 0 0 3px var(--fill-2)`） | `--raised` / `--shadow-composer` |
| 文本域 `.dock-input` | 最小高 68、最大高 220（组件内联高度自适应上限 220）、内边距 12/16/8、16/24、无边框无 outline、`--ink` | placeholder `--ink-3`；busy / loading 时禁用并换占位文案 | `--text-lg` / `--lh-lg` |
| 工具行 `.dock-tools` | 高 44、右对齐、gap 4、内边距 0 8 8 | — | `--space-2` |
| 思考档位 `.think-seg` | 高 36、圆角 999、底 `--hover-1`、内边距 2、图标 `Spark` 15px + 3 个按钮（自动 / 关闭 / 深度）；按钮高 32、圆角 999、左右内边距 8、字号 14、`line-height: 1` | 按钮 hover 字 `--ink`；`.on` 墨底面色字（`--btn-primary-bg/-fg`）；`aria-pressed` 与 `.on` 同步 | `--ctl-lg` / `--hover-1` |
| 发送 / 停止 | `.send-btn`（见 12.1）；无已解析文献 / 空输入 / busy / 加载中时禁用 | — | — |
| 托盘 `.dock-tray` | 宽 `calc(100% - 40px)`、高 48、左右内边距 8、上 6、圆角底 20、底 `--hover-1`；内含范围胶囊（`Library` 18 + 文案 + `ChevronDown` 14）与 Agent 下拉 | 按钮 hover 或 `aria-expanded="true"` 时底 `--hover-2` 字 `--ink` | `--radius-xl` / `--hover-1` |
| 范围弹层 `.menu.up.scope-pop` | 最小宽 260、最大宽 320、最大高 320、可滚；首页 `.chat-home` 改为向下展开；每项 `.scope-item` 高 36、勾选框 `accent-color: var(--ink)` | Esc / 点击外部关闭 | `.menu` 规格（见 12.7） |

### 12.3 卡片

| 类 | 规格 | 状态 | 令牌引用 |
|---|---|---|---|
| `.card` | 底 `--surface`、1px `--line` 边、圆角 16（`--radius-lg`）、内边距 20、下外边距 16；`h2` 为 14/20 · 600、下边距 12 | — | `--surface` / `--line` / `--radius-lg` / `--space-5` |
| `.card-lift` | 边色过渡 | hover 边 `--line-strong` | `--line-strong` |
| `.card-in` | 入场 `cardIn`（见 §10）；延迟按 `--i` 递增、封顶 240ms | reduced-motion 下归零 | `--dur-slow` |
| `.artifact-card`（chat.css，回答附属卡） | 上外边距 12、内边距 12/16、1px `--line` 边、圆角 12、14/20 `--ink-2`；`.artifact-title b` 为 `--ink` 500 | — | `--line` / `--radius-md` |
| `.brief-card`（研究简报卡） | 下外边距 24、内边距 8/16、底 `--surface`、1px `--line` 边、圆角 16；头部 `.brief-head` 最小高 32 | 展开态 `.open` 下内边距 16 + 箭头旋转 90° | `--radius-lg` |
| `.paper-meta-card`（阅读器信息卡） | 由 `reader.css` 定义（复用 `.card` 基元） | — | — |

### 12.4 侧栏（shell.css）

| 部件（类） | 规格 | 状态 | 令牌引用 |
|---|---|---|---|
| `.sidebar` | 宽 240（`--sidebar-w`）、底 `--sidebar-bg`（= `--ground`）、右 1px `--sidebar-line`（= `--line`）；宽度 / 透明度 / 位移过渡 `--dur-slow` | `.app.nav-collapsed` 宽 56（`--sidebar-collapsed-w`）；`.app.immersive` 宽 0、透明度 0、左移 16px、不可点 | `--sidebar-w` / `--sidebar-bg` / `--sidebar-line` |
| `.side-head` | 高 44（`--topbar-h`）、左内边距 12、右 8，印章 + 字标 + 折叠钮 | 收起态只剩印章按钮（点击展开） | `--topbar-h` |
| `.side-scroll` | `flex:1`、纵向滚动、左右内边距 8、下 12；底部 16px 渐隐遮罩 | — | `--space-2` / `--space-3` |
| `.side-group` | 纵向 flex、gap 1px、下内边距 4 | — | `--space-1` |
| `.side-item`（导航项，`<Link>`） | 高 36（`--ctl-lg`）、左右内边距 8、圆角 10（`--radius-btn`）、15px 图标（代码用 `size={18}`）、14/20、字 `--ink` | hover 底 `--hover-1`；`.active` 底 `--hover-2` + 500；`aria-current="page"`；快捷键提示 `.kbd` 悬停显现；收起态 36×36 仅图标 | `--ctl-lg` / `--radius-btn` / `--hover-1/2` |
| `.side-section` | 上内边距 16；节标题 `.side-section-head` 高 28、左右内边距 6、字 `--ink-3` 14/20；右侧计数 12/18 等宽 | — | `--space-4` / `--space-7` / `--ink-3` |
| `.side-paper`（文献树条目） | 上下内边距 6、左右 8、圆角 10；标题 14/20 省略；版本芯片 `.paper-ver` 12/18 `--font-data`、底 `--hover-2`、圆角 4 | hover 底 `--hover-1`；`.active` 底 `--hover-2` | `--hover-1/2` |
| `.side-foot` | 内边距 8、gap 8；模式分段 `.seg.mode-switch`（专业模式 / 普通模式，两钮等分）；身份行 `.side-profile` 高 36（头像 28 + 「Meridian」+ 状态点 6px + 状态文字 12/18）+ 月相钮 | 状态点 `.dot-ok`（`--ok-dot`）/ `.dot-warn`（`--warn-dot`）；收起态模式切换退化为单个图标钮 | `--avatar` / `--ok-dot` / `--warn-dot` |

### 12.5 对话框（`.ui-dialog`，Radix Dialog）

| 部件 | 规格 | 令牌引用 |
|---|---|---|
| 遮罩 `.ui-overlay` | `position: fixed; inset: 0`、`z-index: 300`（`--z-modal`）、底 `--overlay`、`fadeIn` | `--overlay` / `--z-modal` |
| 内容 `.ui-dialog` | 居中 fixed、宽 `min(440px, calc(100vw - 32px))`、`z-index: 301`、底 `--surface-3`、圆角 24、`--shadow-dialog`、内边距 24、`dialogIn` 入场 | `--surface-3` / `--radius-2xl` / `--shadow-dialog` |
| 标题 `.ui-dialog-title` | 18/26 · 600 `--ink` | `--text-t1` |
| 描述 `.ui-dialog-desc` | 上 8、14/22 `--ink-2` | `--ink-2` |
| 动作行 `.ui-dialog-acts` | 右对齐、gap 8、上 24；取消为 `.btn.ghost`，确认为 `.btn`（`danger` 时 `.btn.danger`） | `--btn-*` |
| 焦点 / 键盘 | Radix 提供焦点圈定、Esc 关闭、`role="dialog"`、`aria-modal`；组件文档见 03 §2.7 | — |

### 12.6 Toast

| 部件（类） | 规格 | 令牌引用 |
|---|---|---|
| `.toast` | `position: fixed; top: 16px; left: 50%; translateX(-50%)`、`z-index: 400`（`--z-toast`）、`min-height: 40px`、最大宽 `min(560px, calc(100vw - 32px))`、内边距 8/16、圆角 12、底 `--inverse-bg`（= `--toast`）、字 `--inverse-fg`（= `--toast-fg`）、14/20、`--shadow-pop`、`toastIn` 入场、`pointer-events: none` | `--toast` / `--toast-fg` / `--radius-md` / `--z-toast` |
| `.toast-icon` | 16px；`.ok` 色 `--inverse-ok`（`#7ee2a8`）；`.err` 色 `--inverse-err`（`#ff9a94`） | `--inverse-ok` / `--inverse-err` |
| `.toast-title` / `.toast-detail` | 标题 500；说明 `--inverse-fg-2`（白 70%） | `--inverse-fg-2` |
| `.toast-spinner` | 14×14 圆环、2px 边 `--inverse-line`（白 25%）+ 顶边 `--inverse-fg`、0.9s 旋转 | `--inverse-line` |
| 读屏 | 视觉层 `aria-hidden="true"`；常驻 `.sr-only` live region：error 用 `role="alert"`，其余 `role="status"` `aria-live="polite"` | — |
| 事件语义 | progress 不自动收起（`ttl=0`，由调用方以终态替换）；success / error / info 默认 `ttl=3200ms`；同 key 的连续 progress 原位更新不重建（`web/lib/island.tsx`） | — |

### 12.7 菜单 / 芯片 / 徽标（`.menu` / `.chip` / `.badge`）

| 部件（类） | 规格 | 状态 | 令牌引用 |
|---|---|---|---|
| 菜单 `.menu` / `.more-pop` | 最小宽 200、内边距 8、纵向 flex、底 `--surface-3`、圆角 16、`--shadow-pop` + `inset 0 0 0 0.5px var(--line)`、`menuIn`；`.menu.up` 底距 6 / `.down` 顶距 6 / `.end` 右对齐 | 点外透明遮罩 `.menu-mask`（`z-index: calc(var(--z-dropdown) - 1)`）；`.menu-item` 高 36、圆角 10、hover `--hover-1`、`.sel` 底 `--hover-2` + 500、`.danger` 字 `--danger`（hover 底 `--danger-soft`）；`.menu-sep` 1px `--line` | `--surface-3` / `--shadow-pop` / `--line` |
| 芯片 `.chip` | 高 20、内边距 1/6、圆角 4、底 `--hover-2`、字 `--ink-2`、12/18；`.chip.accent` 底 `--accent-soft` 字 `--link`；`.chip.ok` 底 `--ok-soft` 字 `--ok`；`.chip.warn` 底 `--warn-soft` 字 `--warn`；`.chip.anchor-chip.clickable` 悬停底 `--hover-4` | — | `--radius-xs` / 主题状态色 |
| 徽标 `.badge` | 20 高、圆角 4、12/18；默认底 `--accent-soft` 字 `--link`；`.ok` / `.warn` / `.danger` / `.gray` 分别 `--ok-soft`+`--ok` / `--warn-soft`+`--warn` / `--danger-soft`+`--danger` / `--hover-2`+`--ink-2` | 列表里与图标（`Check` / `AlertCircle` 12px）同排 | `--radius-xs` |
| **ClaimTrace 四态数据色**（`--claim-*` 别名 + 各组件用法） | 语义：`supported` 已验证 → `--claim-ok`（= `--ok-text`，亮 `#0b7a3b` / 暗 `#4ade80`）；`needs_check` 需核对 → `--claim-check`（= `--warn-text`，亮 `#9a5800` / 暗 `#ffb04d`）；`unsupported` 未验证 → `--claim-bad`（= `--danger-text`，亮 `#c8202d` / 暗 `#ff6b75`）；`absent` 未涉及 → `--claim-absent`（= `--ink-2`，中性灰，≠ 红） | 回答内 `Claims` 块：supported `.badge.ok`、needs_check `.badge.warn`、absent `.badge.gray`、未验证 `.badge.warn` + `AlertCircle`；论断卡 `.claim.needs-check` 边 / 底 = `color-mix(--claim-check 35%/4%)`，`.claim.unverified` 用 `--claim-bad`，`.claim.absent` opacity .8；`/health` 四态条 `.hl-bg-ok / -warn / -danger / -absent`（`--ink-3`）；`/memory` FSM：提出 / 已被取代 `badge gray`，验证中 `badge warn`，已支持 `badge ok`，已推翻 `badge danger` | `--claim-ok/check/bad/absent`、`--ok-*`、`--warn-*`、`--danger-*` |
| `.kbd`（键帽） | 高 20、左右内边距 5、12/18、字 `--ink-2`、底 `--fill-1`、1px `--line` 边、圆角 4 | — | `--fill-1` / `--line` / `--radius-xs` |
| `.dot`（状态圆点） | 6×6 圆、默认 `--ink-3`；`.ok` `--ok-dot`、`.warn` `--warn-dot`、`.danger` `--danger-dot`、`.accent` `--accent` | 强调蓝只在这里、运行光点、选区、图表出现 | `--*-dot` / `--accent` |

### 12.8 分段控件

| 部件（类） | 规格 | 状态 | 令牌引用 |
|---|---|---|---|
| `.seg` | 行内 flex、2px 内边距、圆角 10、底 `--hover-1`、`overflow: hidden`；`.seg.full` 撑满、按钮 `flex: 1` | — | `--radius-btn` / `--hover-1` |
| `.seg > button` | 最小宽 28、高 28、左右内边距 12、圆角 8、无底无边、字 `--ink-2` 14/20 | hover 字 `--ink`；`.on` 底 `--surface` + 字 `--ink` + `--shadow-sm`（= `--shadow-seg`）；`aria-pressed` 与 `.on` 同步（阅读器三视图 / 翻译方向 / 侧栏模式 / Copilot 图表类型） | `--surface` / `--shadow-seg` / `--radius-sm` |
| `.think-seg` | 圆角胶囊版（见 12.2），按钮 `.on` 为墨底面色字 | 自动 / 关闭 / 深度 | `--btn-primary-*` |

### 12.9 时间机（`.time-machine.gp-tm`，`pages/graph.css`）

| 部件 | 规格 | 状态 | 令牌引用 |
|---|---|---|---|
| 工具条 `.time-machine` | 位于引用图画布卡顶部；flex 换行、gap 4/12、内边距 8/12、底 `--surface`、下 1px `--line-soft` 边 | — | `--surface` / `--line-soft` |
| 播放 / 重置钮 | `.icon-btn.sm.outline`（26×26、圆角 8、底 `--raised`、1px `--line`、`--shadow-pop`）；播放 / 暂停图标 14px，`data-testid="tm-play"` / `tm-reset` | `aria-pressed` 表示播放中；播放约 420ms/年推进上界 | `--ctl-sm` / `--raised` / `--shadow-pop` |
| 模式钮 | `.mini-btn`，`data-testid="tm-mode"`，文案「累计」/「区间」；`aria-pressed` | 累计 = 起点钉最早年；区间 = 保持窗宽平移；切模式即停止播放 | `--ctl-sm` |
| 年份滑块 | 原生 `input[type=range]` 自绘：宽 150px（≤1100px 110px）、高 14px；轨道 4px `--line-strong`；滑块 14px 圆、底 `--ink`；focus `--ring`；`data-testid="tm-min"` / `tm-max`，`aria-valuetext="YYYY 年"` | 拖任一滑块即停止播放；上下界互相钳制（min ≤ max） | `--line-strong` / `--ink` / `--ring` |
| 年份标签 `.tm-year` | 12/18、等宽数字、`--ink-3`、最小宽 34、右对齐（右端标签左对齐）；`data-testid="tm-min-label"` / `tm-max-label` | 门禁要求 `color` 只能引用 `--ink / --ink-2 / --ink-3` 且对 `--surface` ≥4.5（实测 `--ink-3`：亮 4.94 / 暗 5.32） | `--ink-3` |
| 统计行 `.tm-stats` | 12/18、等宽数字、`--ink-3`、`aria-live="polite"`、`data-testid="tm-stats"` | 默认全区间显示「全部年份 · N/M 星」；收窄后「lo–hi · 可见 N/M」 | `--ink-3` |

---

## 13. 诚实边界 / 已知限制

- **本仓库没有 Storybook**：组件行为规格由 Vitest 组件测试 + Playwright e2e 承载（口径见 [03-组件文档.md](./03-组件文档.md) §1）。
- 设计稿原型（`原型/方向C-月面`）与 `design-system/meridian*.md` 在仓库外，仓库内可核对的唯一事实源是 `web/app/tokens.css`；本文件全部取值抄自仓库内 CSS / TSX。
- v5 重构记录里「vitest 5 个文件 20 条」是 2026-12-05 当时的数字；当前封存口径为 vitest 1181 条 / 105 个文件（2026-12-27 09:28:04，见 `docs/acceptance/latest-verify/summary.md`），两者不是同一时点。
- 对比度门禁的 WARN 档（6 条 = 两套主题各 3 组弱化文字对）只记录不拦截，属设计取舍（占位 / 禁用 / 法务脚注）。
- 时间机滑块未做键盘方向键的自定义步进（原生 `input[type=range]` 自带方向键行为，但无额外约束）；`tm-min` 不应大于 `tm-max`（组件内已钳制）。
- 圆形揭示依赖 View Transitions API（Chromium 系支持）；其它浏览器按代码直接切换（`docs/前端重构方案-v5.md` §7）。
