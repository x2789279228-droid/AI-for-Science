# Meridian 科研助手 Agent · 测试文档中心

> 建立日期：2026-12-19 ｜ 维护公约：**所有测试数字由脚本从日志生成，禁止手写**（与仓库根 README 的 EVIDENCE 公约一致）
> 用例编号前缀：`TC-`；编号规则见 [02-测试用例/00-用例规范.md](02-测试用例/00-用例规范.md)

## 三件套导航

| 文档 | 内容 | 状态 |
|---|---|---|
| [01-测试计划.md](01-测试计划.md) | 测试目的、被测对象、分层策略、**各阶段必要测试与进出场准则**、环境与数据、缺陷管理、排期、准出标准 | v1（2026-12-19）＋ §十二 夜间补测轮（2026-12-26 / 27）＋ 阶段 4（2026-12-27 08:01 起：提交 / 加固 / 重译 / 完善缺陷 / 完善数据库 / 重跑）＋ 终验结果（2026-12-27 09:28:04 封存） |
| [02-测试用例/](02-测试用例/) | TC-01 ~ TC-14 共 14 个分册（条数见 `build_test_report.py --stats`），每条用例带编号 / 前置 / 步骤 / 预期 / 自动化锚点 / 最近结果 | v1.5（2026-12-27：夜间补测轮新增 + 终验回填 + 阶段 4 补挂 D1–D5 / 重译 / 迁移 / 全局出网拦截锚点；条数见 `--stats`，380 条 / 通过 373 / 孤儿 1（已由 `--backfill` 统一回填）） |
| [03-测试报告/](03-测试报告/) | 按轮次的测试报告，数字段由 `scripts/build_test_report.py` 渲染并自带出处声明 | 按轮次追加；本轮结果见回填后的用例库与 `docs/acceptance/latest-verify/summary.md` |
| [03-缺陷与登记事项.md](03-缺陷与登记事项.md) | 夜间补测轮的缺陷与登记事项：A 已修缺陷（含误报更正）/ B 测试基础设施修复（9 条）/ C 只登记未改（阶段 4 已修 C9、C12，其余 10 条）/ D 在途功能缺陷与处置（D1–D5 已修）/ E 环境与数据观察（9 条）/ F 数据库迁移风险与处置（F1–F5 已修、F6 只登记）/ G e2e 隔离演练硬性规定 / H 阶段 4 收口事项（H1–H2 已修、H3 即 D5） | 2026-12-27（本轮；含阶段 4 收口） |

### 本轮导航（夜间补测 2026-12-26 / 27）

- **计划**：`01-测试计划.md` §二 把「原生 Function Calling」移出不在范围（已实装）、§三 单元条数改引 latest-verify/summary.md、§六 覆盖率注明本机 85 / CI 82 差异，文末新增 §十二「夜间补测轮」（起因 / 9 个子 agent 分工 / 验收口径，不写结果数字）。
- **用例库**：TC-02 新增 Function Calling 用例组（工具 schema、参数转换、端点不支持 tools 回退 legacy JSON、外部工具开关、按 Agent 工具白名单）；TC-09 / TC-14 的过期结果按 12-26 证据更新；TC-MEM-E002 维持 12-21 干净种子复跑结果（见 `test-round-20261221/eval-memory-clean/`）。
- **口径文档**：`docs/api.md`「翻译与导出」补 `src_hash` 新鲜度口径（`/translation`、导出、`translate_block` 同口径）；新建 `docs/译文缓存新鲜度.md`、`docs/阅读器-行内公式链路.md`。
- **缺陷与登记**：新建 [03-缺陷与登记事项.md](03-缺陷与登记事项.md)（来源：总指挥官逐条复核的登记清单，2026-12-27 02:15 订正版；含 A 已修缺陷与 A14 误报更正、B 测试基础设施修复、C 只登记未改、F 数据库迁移代码风险登记与 G e2e 本机隔离演练硬性规定）；`TC-SYS-D001` 改「待重跑」；用例库同步第三波测试文件（迁移/建表一致性、`prepare_chat` 契约、引用数默认值、七个页面层测试、图标组件）与 e2e 71/72。
- **终验结果（2026-12-27 03:57 封存）**：见 `01-测试计划.md` §十二「终验结果」事实表（每项带基线「2026-12-26 22:45 全量串行实测」与出处日志；数字不写入根 README 的 EVIDENCE 块）。
- **缺陷册终验收口**：`03-缺陷与登记事项.md` 新增 B7–B9（AnyIO worker 误伤修正 / 既有测试经应用代码真实出网 / 续跑思考态复位回归）、C12（元数据抓取真实出网，建议 `conftest.py` 全局拦截，待用户拍板）、E9（`insights/common.py` 覆盖率波动来自真实网络）。
- **用例库终验**：补挂 `api/tests/test_insights_citation_cache.py`（`TC-GRP-F027`）并机械回填（`pytest-ra.log` / `vitest.log` / `playwright.log` 三类证据）；条数见 `--stats`（375 条、孤儿 1）。
- **阶段 4（2026-12-27 08:01 起：提交 / 加固 / 重译 / 完善缺陷 / 完善数据库 / 重跑）**：见 `01-测试计划.md` §十二「阶段 4」六小节（每节「做了什么 / 证据在哪 / 怎么复现」）与「终验结果」；分支 `night-tests-20261227` 提交清单、逐提交点干净检出验证、全局出网拦截设计 / 28 条用例处置 / 探针复核、重译 226 行结果与备份、D1–D5 修法与回归、F1–F5 修法与真实库副本复核、最终门禁结果与「阶段 4 测试规模」表（新增 4 个测试文件，前端无新增）。
- **缺陷册阶段 4 收口**：D1–D5 已修复（A1-g / A1-j；含 b190 校验正确拦截说明）、F1–F5 已修复（A3-e；67 表行数一致 / integrity ok / 稳态 100ms）、C 表 C9 / C12 已修复留痕、B8 补全局拦截收口、E1 已处置（重译 226 行 = 225 中文 + 1 正确拦截保留英文回退，体检 939 / fresh 939 / stale 0 / orphan 0，真实 LLM 234 次，备份 `scholar-before-retranslate-20261227-085034.db`）、新增 H 表（H1 `test_verify_goldset.py` 语料依赖、H2 全量 59 次真实外部请求、H3 即 D5）。
- **用例库阶段 4**：新增 `TC-RDR-F038`（D5 占位符还原）、`TC-RDR-F039`（重译工具）、`TC-SYS-R020`（迁移风险回归）、`TC-SYS-D019`（全局出网拦截自检）、`TC-SYS-D020`（语料缺失跳过）；更新 `TC-RDR-F017`（Pandoc 行内规则）、`TC-RDR-F018`（`--paper` 保护与退出码 2）、`TC-LIB-F023`（空公式块过滤）、`TC-SYS-R019`（FTS 一次性重新同步）；条数见 `--stats`（380 条 / 通过 373 / 孤儿 1（已由 `--backfill` 统一回填））。
- **数字**：全部由脚本按日志回填；结果见回填后的用例库与 `docs/acceptance/latest-verify/summary.md`（阶段 4 封存时间 `2026-12-27 09:28:04`；用例库 380 条 / 通过 373 / 孤儿 1（已由 `--backfill` 统一回填））。

## 报告脚本与证据生成

```bash
# 校验测试报告：数字块按报告内的出处声明（<!-- evidence: ... -->）取日志逐数字核对，
# 再查 P0/P1 锚点或手工执行记录、锚点文件是否存在。缺声明 / 缺日志一律 FAIL，不静默跳过。
python scripts/build_test_report.py --report docs/testing/03-测试报告/<报告>.md --check
# 用例「最近结果」回填：每条自动化锚点按日志证据判定（证据层 scripts/test_evidence.py）；--dry-run 只打印
#   完整证据参数（指向单轮验收与专项补做的归档）见 docs/acceptance/test-round-20261221/backfill_args.sh
python scripts/build_test_report.py --backfill [--dry-run] --pytest-log ... --e2e-log ... --official-log ... --eval-json ...
# 用例统计：结果分布、结果 × 优先级表（报告里的统计表由此生成）、失败与未执行清单、孤儿测试文件（含 tests/contract）
python scripts/build_test_report.py --stats
# 模块级覆盖率清单（低于 85% 的模块，供报告列明例外）
python scripts/build_test_report.py --cov-modules --pytest-serial-log <带覆盖率表的 pytest 日志>
# README EVIDENCE 块与 latest-verify/summary.md（仓库既有机制，仍由它生成）
cd api && uv run python scripts/write_evidence.py
# 一键验收（S5 起支持全门禁严格串行 + 内存护栏）
python scripts/accept_round.py --suite serial-all
```

## 全部测试相关文档的状态表

> 现行 = 结论可用于当前口径；半过时 = 结论有效但引用的代码路径/行号已漂移；
> 过时 = 数字与现行口径不可比或描述的对象已不存在。处置决定见 `测试docx/测试补充计划-执行文档-2026-12-19.md` §6。

### docs/acceptance/（验收与评测留底）

| 文档 / 目录 | 日期 | 状态 | 说明 |
|---|---|---|---|
| `eval-spec.md` | 12-13 | **现行** | 评测口径 v2（指标、阈值、档位），本测试计划的直接引用源 |
| `eval-baseline/baseline.json` | 12-13 | **现行** | 冻结基线 |
| `eval-calibration/` | 12-13 / 12-26 | **现行** | κ 校准（激活判定以 `activation.json` 为准；工作区有 12-26 在途更新、尚未提交） |
| `full-20261213/` | 12-13 | 现行 | 上一代基线的全量评测（18/20） |
| `eval-20261226-r1/` | 12-26 | **现行** | 最新全量诚实评测（`profile full`，`full-auto/eval_gold.json`，23/23 gates）——与 `latest-verify/summary.md` 同源 |
| `latest-verify/summary.md` | 12-27 | **现行** | 自动生成的门禁快照（唯一可引用的门禁数字源；阶段 4 重封 `2026-12-27 09:28:04`） |
| `round-20261115/checklist.md` | 11-15 | 过时存档 | 旧 W1–W10 清单（已移出 latest-verify；最新数字只认 latest-verify/summary.md） |
| `tiered-index-s0/` | 12-18 ~ 19 | **现行** | 分级索引 S0–S5 全程留底；`serial-all-20261219-200057/` 为终轮串行门禁的汇总与各步日志 |
| `round9-20261219-ab/`、`parse-matrix-reverify-20261219/` | 12-19 ~ 20 | **现行** | 记忆 A/B 复跑、解析矩阵小场景复验的原始证据（驱动脚本随证据入库） |
| `test-round-20261220/` | 12-20 ~ 21 | **现行** | 单轮验收 `accept_round.py --suite serial-all` 两次尝试的完整日志；`attempt-010337/` 为一次全 PASS 的权威轮次（pytest `-rA`、e2e list reporter） |
| `test-round-20261221/` | 12-21 | **现行** | 轮次后专项补做：gitleaks 全历史扫描、git 钩子、时序 / 长文档金标、记忆消融（干净种子：`eval-memory-clean/` 不达预期 DEF-S5-11）、copilot 真模型、三项性能基线、兼容矩阵（Edge / Firefox / WebKit / 平板视口）、docker 形态起栈与冒烟；驱动脚本与回填参数随证据入库 |
| `vfix-round1-20261225/`、`vfix-round4-20261225/` | 12-25 / 26 | **现行** | 纵向拓展修复一轮 / 四轮（金标与评测产物、HANDOFF / SUMMARY；分支未提交口径见各 SUMMARY） |
| `vfix-round5-20261226/` | 12-26 | **现行** | 评审整改方案扣分点修复五轮：终轮门禁、eval 23/23 归档、全新克隆复验登记（HANDOFF §4，也是 TC-SYS-D001 的证据） |
| `wrapup-20261202/收尾清单.md` | 12-02 | 现行 | 深挖工程收口清单 |
| `eval-20261130-full1/` | 11-30 | 现行 | 阶段 0 全量评测（被 evidence.ts 引用） |
| `_bench/`、`redesign-v5/` | 12 月 | 现行 | 性能基准数字 / v5 视觉验收截图 |
| `round9-20261121-r7 / -r9 / -r10` | 11-21~23 | 结论有效 | 记忆消融 / A-B 定稿 / 复跑；早于后续四次大改，12-21 干净种子复跑见 `test-round-20261221/eval-memory-clean/`（不达预期 DEF-S5-11，即 TC-MEM-E002 现结果） |
| `chunk-context- / citation- / citation-intent- / deep-dig- / figure-formula- / media-probe-20261130` | 12-02 | 半过时 | 深挖阶段 1–3 验收；代码路径经 R0–R17 漂移 |
| `round1` ~ `round8-20261110` | 11-08~10 | 过时 | 早期八轮验收 |
| `eval-20261114(-r2/-r3)`、`eval-20261115-r1` | 11 月 | 过时 | v1 口径检索评测，与 v2 不可比 |
| `retr-20261129-r1/-r2`、`retr-20261130-r3` | 11-29~30 | 过时 | 旧口径 18/20 快照 |
| `time-base / time-baseline-off / time-final / time-final2` | 11-29 | 过时 | 模块七检索级开关对照（结论已进 `测试docx/00-总览`） |
| `round9-20261121-r1~r6 / r8 / r10-sample2` | 11-21~23 | 过时 | 迭代过程存档 |
| `v3-shell / redesign-v4 / internal-refactor` | 12-02~04 | 过时 | 已被 v5 取代的视觉验收 |
| `uvicorn.log` | 12-01 | 过时 | 运行日志（已被 .gitignore 忽略） |

### 仓库外（D:\传智杯 下）

| 文档 | 状态 | 说明 |
|---|---|---|
| `测试docx/00-总览-测试文档索引.md` | 现行 | 归集索引；新三件套的仓库外入口 |
| `测试docx/测试补充计划-执行文档-2026-12-19.md` | 现行 | 本轮测试补充的执行手册（P0–P7 步骤、判据、排期） |
| `测试docx/01~03/`（时间感知 A-B、解析场景矩阵、化学论文） | 结论有效 | 实测档案；解析矩阵需在分级索引后复验小场景 |
| `测试docx/04~06/` | 归档 | 历史轮次 / 单测复制件 / 旧日志 |
| `_archive/`（14 件） | 过时 | 11 月审计与方案 |
| `提交资料/作品介绍文档`、`techdoc` 第六章、`答辩演讲稿` | **数字过时** | 仍是 11-18 口径（pytest 342 / e2e 19 / κ 0.928）；同步动作见执行文档 P6-8 |

## 追溯矩阵

> 由 `scripts/build_test_report.py --matrix` 从 `02-测试用例/` 的分册表格生成，见 [README-MATRIX.md](README-MATRIX.md)，本文件不手写条目。
> 覆盖方向：评分表考察点 → 功能点 → 用例（TC-xx）→ 自动化锚点 → 日志证据（结果列由 `--backfill` 写入）。
