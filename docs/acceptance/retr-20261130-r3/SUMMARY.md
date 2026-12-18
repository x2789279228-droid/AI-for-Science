# 收尾轮 · 验收纪要（retr-20261130-r3）

> 来源：对复检轮（`retr-20261129-r2`）的再次外审剩余项——中 2 项、低若干项，本轮全部处理。
> 分支 `feat/time-ecosystem`，基于 `1ec4b31`；实施日期 2026-11-30。
> 运行环境：本机 `.env`（方舟 doubao-embedding-vision / 智谱 rerank / doubao-seed-2.1-lite），开发库 `data/scholar.db`。

## 一、逐项处理

| # | 级别 | 问题 | 处理 | 证据 |
|---|---|---|---|---|
| 1 | 中 | A/B 产物是手工标注的，记录却写「产物重推」；证据不能由代码复现 | 用 HEAD 代码重跑 A/B，产物落本目录；r2 纪要追加勘误 | `rerank_ab.json` / `rerank_ab.log`；产物中不存在任何手工键；数字与 r2 记录引用值一致（见 §三） |
| 2 | 中 | A/B 重试逻辑读到残留的旧错误 → 无谓退避 + 错误归因 | 每次调用前清空 `_RERANK_LAST_ERROR`；无错误信息的失败按非瞬时处理、不重试 | `test_ab_stale_error_without_new_error_is_not_retried` |
| 3 | 低 | 基准/A-B 脚本的缓存提示仍只写 120 秒 | 三个脚本统一：年份/图谱 300s、矩阵 120s、引用含金量 600s | `bench_retrieval.py` / `eval_rerank_ab.py` / `reimport_refs_from_docir.py` 结束提示 |
| 4 | 低 | 记录引用「0.03 采纳线」，开关判定代码里没有这条规则 | `decide_switches` 增加 `min_gain`（默认 0.03，`--switch-min-gain` 可调）；生效 = MRR 绝对提升 ≥ 门槛 **且** 配对显著；判定结果写入 `mrr_gain` / `min_gain` | `test_switch_needs_min_gain_and_significance`；r3 产物 `switch_min_gain` 与各开关字段 |
| 5 | 低 | `freshness_for → _citation_graph` 逐篇查询（N+1）未处理，提交说明却写「全数修复」 | references 改为一次 IN 查询（400 篇一块）；r2 纪要追加勘误 | `test_citation_graph_reads_references_once`（含与原逐篇实现逐行对照，顺序一致） |
| 6 | 低 | 归档的 `contrast.log` 是旧格式 | 按新门禁重新生成（含最差皮肤比值） | `docs/acceptance/latest-verify/contrast.log` |
| 7 | 低 | 对比度检查只看选择器首次出现；伪类、分组、同一规则第二个 `color` 可绕过；失败信息笼统 | 重写 CSS 解析：下钻 `@media`、识别伪类/分组/`标签.类` 选择器、逐条检查同一规则内多个 `color`、属性名大小写不敏感；失败信息按「核心文字对 / 时间机文字」分类；时间机 WARN 计入汇总 | `test_contrast_gate.py` 10 用例（5 种绕过手法全部拦截、近似类名 `.tm-year-old` 不误报）；反向验证 FAIL=2 |
| 8 | 低 | e2e ㉓ 的平面模式断言不会失败；「入库年论文恒显」「简报时效行」无自动化 | ㉓ 重写：3D 实际可见星数 = 统计数；平面实际渲染节点数 = 按接口数据**独立**推算；播放超时余量按 `(max−min+2)×420ms` 修正。新增 ㉕：简报时效行四种文案形态。新增 `web/lib/__tests__/tm-stats.test.ts`（Node 内置运行器，零依赖） | e2e 25/25；`node --test` 4/4 |
| 9 | 低 | 旧载荷（无 `n_papers_undated`）显示「依据 0 篇有年份的论文」 | 无该键且无年份时按 `n_papers` 计为「年份未知」 | ㉕ 第 4 条断言 |
| 10 | 低 | 重建脚本退出码恒 0、dry-run 无计数、注释过时、idx 类型不一致会重生成 id | 失败退出码 1（dry-run 与 apply 同口径）；dry-run 给出 更新/插入/删除 预览；读库与预览纳入逐篇保护；idx 归一为整数 | `test_reimport_refs.py` +3（预览不落库 / 预览失败退出码 / 字符串 idx 保 id）；真实库 dry-run：两篇预览 更新 991 / 34 行、插入 0、删除 0（**未 apply**） |
| 11 | 低 | 其余 | 测试死代码清理；两个重试用例经 monkeypatch 设初值（结束后自动还原）；回填脚本改为写入成功后计数；`nodes.py` 与 `EvidenceTimeBand` 注释修正；README 的 A/B 段改引 r3 产物并补单测命令 | — |

## 二、门禁（本轮实测）

| 门禁 | 结果 |
|---|---|
| `pytest -q` | **635 passed / 1 skipped**（较 r2 的 618 +17：reimport 3、重试与开关判定 3、引用查询 1、对比度门禁 10） |
| `ruff` | All checks passed（`app` / `tests` + 5 个 api 脚本 + `scripts/audit_theme_contrast.py`） |
| web `tsc --noEmit` | 0 错误 |
| web `eslint` | 0 错误 / 2 警告（既有：`layout.tsx` no-css-tags、`DynamicIsland.tsx` exhaustive-deps） |
| 前端单测 | `node --test lib/__tests__/tm-stats.test.ts` → 4/4 |
| 对比度门禁 | 四皮肤 FAIL=0（含时间机文字检查项）；反向验证（临时副本改回 `--ink-2`）→ FAIL=2 拦截 |
| e2e | **25/25**（2.0 分钟）；API 重启后 ⑤ ⑬ ㉑ ㉓ ㉕ 复跑 5/5 |
| 生产构建 | `NEXT_DIST_DIR=.next-prod` 构建通过 |
| 数据一致性 | references 有年份 1986 条、存值与规则不一致 0；图谱 53 条边全部带 `year`；`cited_by_newer` 合计 32 = 图谱「引用方更晚」边数 32 |
| 运行服务 | API 于 11:50:43 重启（晚于最后一次后端源码修改 11:27），加载本轮代码 |

## 三、A/B 重跑（由代码生成，`--depth 10`，55 题）

| 项 | r3 实测 | 与 r2 记录对照 |
|---|---|---|
| 现模型 vs 不重排对照 | 胜/负/平 5/6/44 · 符号检验 p=1.0 · RR 差均值 −0.0024（95% CI [−0.071, 0.0662]） | 一致 |
| 重排型号决策 | 保留现模型（`rerank-pro` 探测不可用，如实入册） | 一致 |
| `rerank_doc_context` | 最优候选 MRR +0.003 < 0.03，配对 5/4/46 p=1.0 → 不启用 | 一致（此前无门槛字段） |
| `rerank_doc_chars` | 无候选满足「MRR 严格提升且 r@5 / strict@5 不降」→ 不启用 | 一致 |
| `summary_rrf_weight` | 最优档 0.25：MRR +0.012 < 0.03，**配对 55 题 2/0/53、p=0.5** → 不启用 | r2 为空样本（n=0），本轮为完整配对证据 |
| 失败数 | 全部配置 fail=0 | 一致 |

## 四、说明

- **未改数据**：本轮对 `references` 等表无写入；重建脚本只在真实库上做过 dry-run。
- **`web/public/tw.css` 未纳入变更**：构建会按 `--minify` 重新生成，与已提交的未压缩版本规则等价（89 个规则块一致，差别仅为压缩与 `width >=` → `min-width:` 一类语法缩写）。已提交版本由何时的何种调用产生未查证，按原样保留。
- **`web/tsconfig.json` 新增 `allowImportingTsExtensions`**：单测需要用 `.ts` 扩展名导入被测模块（Node ESM 要求显式扩展名）；`noEmit` 下合法，生产构建已验证通过。
- **登记备查（既有行为，未改）**：`computeWindowStats` 与 `StarMap3D` 里「背景星已是论文星则不重复计」的判断用 `ref:${k}` 去查论文 id 集合，两边键前缀不同，该判断实际不生效。两处行为一致，不影响统计与画面的一致性；若某篇库内论文同时被 ≥2 篇库内论文引用，会既以论文星、又以背景星出现。
- **提交**：本轮改动按「后端 / 对比度门禁 / 前端 / 文档」四个提交入库（分支 `feat/time-ecosystem`，未推送）；
  证据快照（`web/lib/evidence.ts` 与 `latest-verify/`）在代码提交**之后**重新跑门禁生成，单独提交——
  快照里的提交哈希因此对应被测代码，而不是未提交的工作区。
