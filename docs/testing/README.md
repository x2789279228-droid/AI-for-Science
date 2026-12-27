# Meridian 科研助手 Agent · 测试文档中心

> 建立日期：2026-12-19 ｜ 更新日期：2026-12-27 ｜ 维护公约：**所有测试数字由脚本从日志生成，禁止手写**（与仓库根 README 的 EVIDENCE 公约一致）
> 用例编号前缀：`TC-`；编号规则见 [02-测试用例/00-用例规范.md](02-测试用例/00-用例规范.md)

## 评审速览

- 测试计划：[01-测试计划.md](01-测试计划.md)（文首「国赛提交版速览」＋ §十二 夜间补测与阶段 4 记录、终验结果）
- 用例库：[02-测试用例/](02-测试用例/)（TC-01 ~ TC-14；条数见 `scripts/build_test_report.py --stats`）
- 最新报告：[03-测试报告/测试报告-2026-12-27-夜间补测与阶段4终验.md](03-测试报告/测试报告-2026-12-27-夜间补测与阶段4终验.md)
- 缺陷册：[03-缺陷与登记事项.md](03-缺陷与登记事项.md)
- 自动生成的门禁快照：[docs/acceptance/latest-verify/summary.md](../acceptance/latest-verify/summary.md)（唯一可引用的门禁数字源；`seal.json` 同目录）

## 三件套导航

| 文档 | 内容 | 状态 |
|---|---|---|
| [01-测试计划.md](01-测试计划.md) | 测试目的、被测对象、分层策略、**各阶段必要测试与进出场准则**、环境与数据、缺陷管理、排期、准出标准；文首「国赛提交版速览」 | v1（2026-12-19）＋ 国赛提交版速览（2026-12-27）＋ §十二 夜间补测轮（2026-12-26 / 27）＋ 阶段 4（2026-12-27 08:01 起）＋ 终验结果（2026-12-27 09:28:04 封存） |
| [02-测试用例/](02-测试用例/) | TC-01 ~ TC-14 共 14 个分册（条数见 `build_test_report.py --stats`），每条用例带编号 / 前置 / 步骤 / 预期 / 自动化锚点 / 最近结果 | v1.6（2026-12-27 国赛提交版：夜间补测轮新增 + 终验回填 + 阶段 4 补挂 D1–D5 / 重译 / 迁移 / 全局出网拦截锚点 + 孤儿测试文件补挂 + D001/D005 锚点；条数见 `--stats`：380 条 / 通过 374 / 孤儿 0；2026-12-27 同步判卷器激活口径 TC-EVAL-E007 / E008） |
| [03-测试报告/](03-测试报告/) | 按轮次的测试报告，数字段由 `scripts/build_test_report.py` 渲染并自带出处声明 | 2026-12-27：本轮报告已入库——[测试报告-2026-12-27-夜间补测与阶段4终验.md](03-测试报告/测试报告-2026-12-27-夜间补测与阶段4终验.md)（TR-20261227-NIGHT4，数字块通过 `--check`）；历史：[测试报告-2026-12-19-分级索引S5.md](03-测试报告/测试报告-2026-12-19-分级索引S5.md) |
| [03-缺陷与登记事项.md](03-缺陷与登记事项.md) | 夜间补测轮的缺陷与登记事项：A 已修缺陷（含误报更正）/ B 测试基础设施修复（9 条）/ C 只登记未改（阶段 4 已修 C9、C12，其余 10 条）/ D 在途功能缺陷与处置（D1–D5 已修）/ E 环境与数据观察（9 条）/ F 数据库迁移风险与处置（F1–F5 已修、F6 只登记）/ G e2e 隔离演练硬性规定 / H 阶段 4 收口事项（H1–H2 已修、H3 即 D5） | 2026-12-27（本轮；含阶段 4 收口） |

### 本轮导航（夜间补测 2026-12-26 / 27 · 阶段 4 收口）

- **计划**：`01-测试计划.md` 文首新增「国赛提交版速览」（测试分层 × 工具 × 命令 × 证据文件 × 结果口径）；§十二 记录夜间补测 9 个子 agent 分工与阶段 4 六小节（提交 / 加固 / 重译 / 完善缺陷 / 完善数据库 / 重跑）及终验结果（2026-12-27 09:28:04 封存）；§二 代码基线更新（阶段 4 收口时为 `main @ dac244b5`，其后在途三提交并入，现行基线 `d8495bdc`，尚未推送）。
- **用例库**：TC-02 新增 Function Calling 用例组（工具 schema、参数转换、端点不支持 tools 回退 legacy JSON、外部工具开关、按 Agent 工具白名单）；阶段 4 新增 5 条用例并补挂锚点（`TC-RDR-F038` / `TC-RDR-F039` / `TC-SYS-R020` / `TC-SYS-D019` / `TC-SYS-D020`），更新 `TC-RDR-F017` / `F018`、`TC-LIB-F023`、`TC-SYS-R019`；孤儿测试文件 `test_reader_math_pipeline.py` 已补挂 TC-03 覆盖文件补充；`TC-SYS-D001` / `TC-SYS-D005` 补 `script:` 锚点（结果列保持「待重跑」「待下次推送后核对」）。条数见 `--stats`（380 条 / 通过 374 / 孤儿 0；`--stats` 退出码 0「锚点覆盖完整」）。
- **口径文档**：`docs/api.md`「翻译与导出」补 `src_hash` 新鲜度口径（`/translation`、导出、`translate_block` 同口径）；`docs/译文缓存新鲜度.md`、`docs/阅读器-行内公式链路.md`。
- **缺陷与登记**：见 [03-缺陷与登记事项.md](03-缺陷与登记事项.md)（A 已修缺陷 + A14 误报更正 / B 测试基础设施修复 / C 只登记未改 / D 在途功能缺陷 D1–D5 / E 环境与数据观察 / F 数据库迁移风险 F1–F5 / G e2e 本机隔离演练硬性规定 / H 阶段 4 收口事项 H1–H2）。
- **最新报告**：[测试报告-2026-12-27-夜间补测与阶段4终验.md](03-测试报告/测试报告-2026-12-27-夜间补测与阶段4终验.md)（TR-20261227-NIGHT4）：范围与目标、环境、执行统计（数字块由 `scripts/build_test_report.py` 从 `docs/acceptance/latest-verify/` 封存日志渲染并自带出处声明）、通过率与分布、缺陷统计、本轮新增测试与用例锚点、遗留风险与登记事项、结论、复现命令；一次性人工核验项（roundrobin / 串行覆盖率 / 探针 / 回归有效性 / 官方密闭重跑 / 重译 / 真实库副本）在「说明」段落注明出处；§十 记录证据封存之后入库的三个提交（`9fb25874` / `f4d7feae` / `d8495bdc`）各自的干净检出验证（原始记录在 `docs/acceptance/inflight-20261227/`）。
- **终验结果（2026-12-27 09:28:04 封存）**：见 `01-测试计划.md` §十二「终验结果」事实表（每项带基线「2026-12-26 22:45 全量串行实测」与出处；数字不写入根 README 的 EVIDENCE 块）与 `docs/acceptance/latest-verify/summary.md`。
- **阶段 4**：`night-tests-20261227` 分支 5 个提交（10:17 按用户授权快进并入 `main`，当时 `main @ dac244b5`，未推送）；逐提交点干净检出验证、全局出网拦截（真实外部请求 0 次）、重译 226 行（225 中文 + 1 正确拦截英文回退）、D1–D5 / F1–F5 修复与真实库副本复核、最终门禁重跑与「阶段 4 测试规模」表（新增 4 个测试文件，前端无新增），见 `01-测试计划.md` §十二「阶段 4」。
- **数字**：全部由脚本按日志回填；结果见回填后的用例库与 `docs/acceptance/latest-verify/summary.md`（阶段 4 封存时间 `2026-12-27 09:28:04`；用例库 380 条 / 通过 374 / 孤儿 0）。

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
> 过时 = 数字与现行口径不可比或描述的对象已不存在。

### docs/acceptance/（验收与评测留底）

| 文档 / 目录 | 日期 | 状态 | 说明 |
|---|---|---|---|
| `eval-spec.md` | 12-13 | **现行** | 评测口径 v2（指标、阈值、档位），本测试计划的直接引用源 |
| `eval-baseline/baseline.json` | 12-13 | **现行** | 冻结基线 |
| `eval-calibration/` | 12-13 / 12-26 | **现行** | κ 校准（激活判定以 `activation.json` 为准：2026-12-26 `judge_in_gates=true`，κ 0.69、人工标注 60 条） |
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
| `time-base / time-baseline-off / time-final / time-final2` | 11-29 | 过时 | 模块七检索级开关对照（历史存档） |
| `round9-20261121-r1~r6 / r8 / r10-sample2` | 11-21~23 | 过时 | 迭代过程存档 |
| `v3-shell / redesign-v4 / internal-refactor` | 12-02~04 | 过时 | 已被 v5 取代的视觉验收 |
| `uvicorn.log` | 12-01 | 过时 | 运行日志（已被 .gitignore 忽略） |

### 仓库外历史资料（不入库，略）

省赛阶段的测试补充执行手册、解析矩阵实测档案与旧版提交资料位于仓库外，仅作历史留档，不入库、不作为本仓库测试口径依据。现行口径一律以本仓库 `docs/testing/` 三件套、[docs/acceptance/latest-verify/summary.md](../acceptance/latest-verify/summary.md) 与 `docs/acceptance/` 内证据为准。

## 追溯矩阵

> 由 `scripts/build_test_report.py --matrix` 从 `02-测试用例/` 的分册表格生成，见 [README-MATRIX.md](README-MATRIX.md)，本文件不手写条目。
> 覆盖方向：评分表考察点 → 功能点 → 用例（TC-xx）→ 自动化锚点 → 日志证据（结果列由 `--backfill` 写入）。
