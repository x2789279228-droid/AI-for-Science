# 纵向拓展修复三轮 · 交接（HANDOFF-round3）

> 接二轮（`HANDOFF-round2.md`，收尾提交 `fb5f9ca5`）。三轮从 12-25 17:5x 做到收口。数字看 `SUMMARY-round3.md`（脚本渲染）；一轮 / 二轮的数字在 `SUMMARY.md` / `SUMMARY-round2.md`。

## 1. 一句话结论

**三轮把工作区里半成品状态的 V7 表格定位第三轮收口并提交（`284bac2`），补做了阶段 5 剩下的 O1 / O2 / O3 三个可选项（`2e26d2d2` / `765ed4cc` / `5a50013c`），并跑了一轮完整验证：全量 pytest 1548 passed / 4 skipped / 0 failed（不含需 `data-real` 的 test_verify_goldset 6 个，另跑 6 passed），ruff / tsc 全过，vitest 34 files / 245 tests，e2e 56 passed / 0 failed / 0 skipped（4.2 分钟，含 #58/#59 两条新增）。** V7 的留出集数字（27→27、29→30、27→32）是第三轮看了未命中项后调出来的开发集数字，G2 无偏数字仍是第二轮定稿时的 23/32 = 0.719（方针线 ≥0.90，缺口保留）。

- 分支：`fix/vertical-round1-20261225`（沿用一 / 二轮的分支）；未合并进主线、未 push、未 rebase。
- 提交清单：`git log --oneline fb5f9ca5..HEAD`
  - `284bac2` V7 表格定位第三轮：列强词优先 / 数据列择优 / 词形去重 / 主体词总长破平 / 单数字主体 + 同义词补充 + 7 条新测试（走 6 项变异检查）
  - `2e26d2d2` O2 阅读器译文保真「待核对」小标（SSE `t_delta` 带 fidelity 字段 + 双语 / 悬停 / 导出三处展示）
  - `765ed4cc` O1 V6 写作页前端（提纲确认 → 起草 → 每节状态与覆盖 → 导出 MD）
  - `5a50013c` O3 V1 轻量契约（translation / memory_brief 两类产物 seal，不套 claim 结构）
  - `99859148` 文档与实测产物收口：README / docs/api.md 补 O1–O3、`SUMMARY-round3.md`、`R1_checks_round3`、`e2e_result_round3` / 日志、`pytest_round3.log`、本文件；`9938f8ad` 更正 O3 单测计数（test_verification_bus 6→11，+5 非 +6）。
- 金标是模型标注（非人工）；本轮没有新建金标。

## 2. 修前 / 修后对照

数字只引用 `docs/acceptance/vfix-round1-20261225/` 下的 JSON，路径相对于该目录。

| 指标 | 三轮前 | 三轮后 | 来源 |
|---|---|---|---|
| G2 开发集 32 条行列全对 | 27/32（0.844） | 27/32（0.844） | `g2_cell_anchor/eval_cell_anchor{_round2,_round3}.json` |
| G2 留出集 1 行列全对 | 27/32 | 27/32 | `g2_cell_anchor/eval_holdout_round3.json` |
| G2 留出集 2 行列全对 | 29/32 | 30/32（0.938） | 同上 |
| G2 留出集 3 行列全对 | 27/32 | **32/32（1.0）** | 同上 |
| G2 无偏（第三批冻结时，31284077） | 23/32（0.719） | 不变（无偏数字看冻结时） | `g2_cell_anchor/holdout3/eval_holdout3.json` |
| 全量 pytest | 1540 passed / 4 skipped | 1548 passed / 4 skipped（另加 test_verify_goldset 6 passed） | `pytest_round3.log`、`R1_checks_round3.txt` |
| vitest | 32 files / 234 tests | 34 files / 245 tests | `R1_checks_round3.txt` |
| e2e | 54 passed / 0 failed / 0 skipped | **56 passed / 0 failed / 0 skipped**（4.2 分钟，含新增 #58/#59） | `e2e/e2e_result_round3.json` |
| 新增单测 | — | Python +14（V7 7 + O2 2 + O3 5）；vitest +11（O2 6 + O1 5）；e2e +2（#58、#59） | 见 §3 |
| O2 阅读器「待核对」小标 | 无 | 只在 fidelity_ok=false 时出现；旧行 null 不显示 | `vertical.spec.ts` #58 |
| O1 V6 写作页 | 无 | 提纲 → 确认起草 / 续跑 → 每节状态与覆盖 → 导出 MD | `vertical.spec.ts` #59 |
| O3 translation / memory_brief 轻量契约 | 未接 | 每块译文 / 每次简报一行 artifacts（claims=[]） | `tests/test_verification_bus.py` |

## 3. 本计划每一条验收标准的判定

### 阶段 5 可选项（三轮做的）

| 编号 | 产物 | 判定 | 证据 |
|---|---|---|---|
| O1 | V6 写作页前端：提纲确认 → 起草 → 每节状态与覆盖 → 导出 MD | **达标** | `web/app/copilot/page.tsx`（`data-testid=writing-v6` / `writing-plan` / `writing-confirm-draft` / `writing-resume` / `writing-section`）· `web/features/copilot/useWritingV6.ts` · `use-writing-v6.test.ts` 5 例 · `vertical.spec.ts` #59（拦桩走完整流程并拿到 `draft.md` 下载） |
| O2 | V9 阅读器「待核对」小标（读 translation 接口 `fidelity_ok`） | **达标** | `api/app/translate.py`（`on_fidelity` / `_fidelity_from_row`）· `translate_routes.py`（`t_delta` 带字段）· `web/features/reader/fidelity.ts` · `Panes.tsx` / `Overlays.tsx` / `export-doc.ts`（三处展示 + 导出报告）· `test_translate_fidelity.py` +2 · `fidelity.test.ts` 4 例 · `use-reader-translate.test.ts` +1 · `pure.test.ts` +1 · `vertical.spec.ts` #58（只给 `fidelity_ok=false` 的块出小标） |
| O3 | V1 轻量契约：translation / memory_brief 两类产物 seal（保真标志 / M# 引用，不套 claim） | **达标** | `api/app/verification/light.py` · `translate.py`（每块 seal + `stats.artifact_ids`）· `memory_routes.py` / `services/chat.py`（简报 seal + `artifact_id`）· `test_verification_bus.py` +5（含真实路径每块一行 / brief 路由一行 / 确定性 / 不写 claims 表）· 契约金样 `import_surface.json` +1 行（`app.verification.light`，n_imports 85→86） |
| O4 | V4 收尾（二轮已做） | **达标（二轮）** | 提交 `1fc6afee` |

### 三轮 V7 表格定位的判定

- 留出集 2：29 → 30/32；留出集 3：27 → 32/32；留出集 1 维持 27/32；开发集维持 27/32 → **开发集数字，不是无偏数字**（三批留出集都被当开发集看过）。
- 无偏数字仍然是第二轮定稿时在第三批留出集上的 23/32 = 0.719（方针线 ≥0.90，**未达，缺口保留**）。本轮没有声称过线，也不该按 32/32 判达标。
- 机制：列打分「强词优先」（整列名恰是特征词 3 / 词根全覆盖 2 / 子串 1；同列同词形变化去重；嵌套列名不参评）；同分时数据更像量值的列优先；列名或列名 token 与特征词逐字相同优先（「# Trainable」的 token trainable 对「可训练」）；行打分加第二路「命中主体词总长」破平；主体词允许单个数字（「Rank r=4」的行标签 4）；同义词表补 训练/可训练 与 行标签 额外数据/替换/破坏/片段。
- 测试：`tests/test_table_cell_anchor.py` 37 → 44（7 条新用例）；6 项变异检查（删数据列择优 / 删同词形去重 / 删逐字 token 判定 / 删嵌套候选剔除 / 删行命中总长破平 / 删单数字主体）全部各自有测试变红。
- 注意：第三轮中途的 tie-break 改动曾把留出集 3 的 `hu10`（BitFit 可训练参数量）从对改错——已于同一提交内修正（`# Trainable` 的 token 逐字相同判定），修回 32/32。

### 静态检查与单测 → **达标**

- ruff：`All checks passed!`（`ruff check app scripts tests`）
- tsc：`exit 0`
- vitest：34 files / 245 tests（二轮 32 / 234，+11：O2 4+1+1 = 6，O1 5）
- 全量 pytest：**1548 passed / 4 skipped / 0 failed**（339.48s，日志 `pytest_round3.log`；排除需 `data-real` 的 `test_verify_goldset.py`）；补跑 `test_verify_goldset.py`（临时拷入 `data-real/docir` 后）**6 passed**。合计 1554 passed / 4 skipped。4 个 skip 是设 `SCHOLAR_ENGINE_TESTS=1` 才跑的密闭自证。
- 契约金样：`import_surface.json` +1 行 `app.verification.light`（n_imports 85 → 86），`GOLDEN_REGEN=1` 再生后人工 diff 过；其余金样未动。
- 金标静态自检：`scripts/verify_goldset_vfix.py` 全部通过。

### e2e（R2）→ **达标**

- 全量 e2e：**56 passed / 0 failed / 0 skipped**（4.2 分钟，`e2e/e2e_result_round3.json` / `e2e/e2e_final_round3.log`）。逐文件：preflight 1、acceptance 31、pages 5、supplement 8、theme 6、vertical 5（含新增 #58 O2、#59 O1）。
- 本轮新增：`vertical.spec.ts` #58（阅读器译文保真「待核对」小标：只给 fidelity_ok=false 的块显示、true/null 不显示）、#59（V6 写作页：提纲 → 确认起草 → 每节状态与覆盖 → 导出 MD 并拿到 `draft.md` 下载）。
- 过程中如实记录：第一次全量跑时隔离后端（8117）没加载主仓库 `.env` → `llm=false` → #57（真实后端 eval_run）按设计跳过（55 passed / 1 skipped）；改为 Python 子进程注入 `.env` 环境变量（不落盘）重启 8117 后重跑 #57 通过（1.7 分钟），再跑全量得 56 passed。
- 环境：隔离后端 8117（`D:/传智杯/_vfix_tmp/e2e_data`，主仓库开发库的 SQLite 备份副本）+ 前端 3005（`NEXT_PUBLIC_API_BASE=127.0.0.1:8117`）；8100 是另一会话（`D:/meridian/api`）的实例，全程未触碰。

## 4. 没做完的和原因

1. **G2 无偏数字仍未达 ≥0.90**（0.719）。三轮在留出集上的提升是开发集数字；规则法到顶的判断不变，过线要换方法（语义层选格）。
2. **O1–O3 只做了前端与契约面，没有真跑 LLM 数字**：O1 的 V6 写作页在拦桩 e2e 中走完整流程；本轮没有在真实 LLM 上重跑 V6 起草 / 记忆简报 / 译文全文。O3 的 translation / memory_brief seal 在单测真实路径验证，没有在真实全量轮上统计 artifacts 行数。
3. **O1 的写作页没有做「断点续跑」之外的覆盖指标扩展**，也没有在页面上直接展示每节 claims 明细（只显示 coverage 计数）。
4. **O2 只做了阅读器小标与导出报告**，没有在阅读器补「句级对齐」交互（方针 V9 句级悬停 / 点击联动的部分不在本轮必做）。
5. **未跑 R0 / R3 / R4 真跑**：本轮没有需要 LLM 的评测项（阶段 5 三项是前端与契约）；二轮的 R0/R3/R4 数字仍有效，未重跑。

## 5. 替你做的决定

1. **把工作区未提交的第三轮 V7 改动收口并提交**，而不是丢弃重来：它已在留出集 2/3 上有净增（+1 / +5），且 6 项变异检查都能变红；顺带修掉它引入的 `hu10` tie-break 回归。
2. **V7 留出集数字如实标为开发集数字**，不写「G2 过线」：三批都被当开发集看过，无偏数字只认第二轮定稿时的 23/32。
3. **O1 前端做成 `/copilot` 写作 Tab 内的新「V6 可验证写作」卡片**（不动既有 `useCopilot` 的「无幻觉论文框架」路径），避免回归既有测试；新 hook 独立 `useWritingV6.ts`。
4. **O2 的「待核对」只在 `fidelity_ok === false` 时显示**（旧行 null / 开关关不显示，不假装检查过）；SSE `t_delta` 字段只在服务端真算过时下发。
5. **O3 走新增 `verification/light.py` 而不是复用 `verify_artifact`**（轻量契约没有 claim 结构，claims=[]）；`POST /api/memory/brief` 与 chat 开场 `memory_brief` 都 seal；翻译每块 seal 并在 `stats.artifact_ids` 返回。
6. **e2e 隔离后端重新注入主仓库 `.env`**（值只进子进程环境，不落盘）：第一次全量 e2e 时因没注入导致 `llm=false`、#57 被跳过；注入后重启 8117、重跑 #57 通过，再跑全量 e2e。
7. **契约金样再生** `import_surface.json` 并人工 diff（只多 `app.verification.light` 一行）。
8. **e2e 全量跑两遍**：第一遍（`llm=false`）55 passed / 1 skipped (#57)，第二遍注入 `.env` 后 §3 表里的结果。两遍都留档。

## 6. 待同步到 eval-spec.md 的条目（本轮仍未编辑 eval-spec.md）

1. V7 表格定位第三轮数字：留出集 2 30/32、留出集 3 32/32（开发集数字）；G2 无偏仍是 23/32。
2. O2：SSE `t_delta` 带 `fidelity_ok` / `fidelity_warnings`（旧行 / 开关关不下发）；阅读器三处「待核对」小标；导出附保真报告。
3. O1：`/api/copilot/writing/plan` · `/draft` · `/resume` 前端流程与每节状态 / 覆盖展示；新增 API 桶导出 `planWriting` / `streamWritingDraft` / `getWritingDraft`。
4. O3：translation / memory_brief 轻量契约（`extra.translation` / `extra.memory_brief`，claims=[]）；`POST /api/memory/brief` 返回 `artifact_id`；`stats.artifact_ids`。
5. `import_surface.json` n_imports 85 → 86（`app.verification.light`）。
6. 二轮 HANDOFF §6 的 6 条仍待同步（本轮未动）。

## 7. 留下的风险

- **三批留出集都已不是留出集**：第二轮看留出集 1/2/3 调过一轮，第三轮又逐条看了未命中项；再要无偏数字需新论文建第四批。
- **e2e 第二遍（`llm=true`）里 #57 是真实 LLM 调用**：耗时 1.7 分钟；若网络/配额波动可能失败，二轮起就已知是这个形态。
- **O1 的写作页只是前端接线**：后端 V6 / V6 每节 seal 是二轮已有；本轮没有在真实 LLM 上重跑 V6。
- **O3 给翻译每块都 seal 一行 artifacts**：全量翻译（如 541 页书）会产生大量 artifacts 行；本轮只做了正确性与单测，没有做行数上限 / 保留策略（二轮前 agents 类产物也是每次一行）。如实登记。
- **e2e 第一次跑时 8100 端口是 `D:\meridian\api` 的另一会话实例**，与本 worktree 无关；本轮用 8117 隔离跑，全程未触碰 8100 / 3003。
- **收尾状态**：我启动的隔离后端（8117 / PID 39928）与前端（3005 / PID 34516）已按 PID 停掉；`D:/传智杯/_vfix_tmp` 里本轮临时目录与 worktree 里临时拷入的 `data-real/` 副本已清理；`data/` 下原空库 `scholar.db` 未被改动（测试在 `tests/_ses_*` 隔离目录）。10:25 起另一会话在主仓库的 `phase-d-*` 文件未触碰。

## 8. 需要你做的

1. **复核 V7 第三轮改动**：`284bac2`（列强词优先 / 数据列择优 / 词形去重 / 主体词总长破平 / 单数字主体），确认这些通用机制可以接受；G2 无偏仍 0.719，是否换语义层由你定。
2. **给定 `memory_conflict_detect` 的最终默认值**（二轮起就留给你的问题，本轮未改，仍默认关）。
3. **决定是否把分支合进主线**（分支 `fix/vertical-round1-20261225`，未合并、未 push）。
4. **复核本轮新增的 e2e #58 / #59**（阅读器「待核对」小标、V6 写作页流程）在真实 LLM 环境下的行为。
5. **复核 O2 / O3 的取舍**：O2 的「待核对」只在 `fidelity_ok=false` 显示；O3 的轻量契约 claims=[] 是否符合你对 translation / memory_brief 的期望。
