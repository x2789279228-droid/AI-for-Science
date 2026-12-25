# 纵向拓展修复三轮 · SUMMARY（脚本渲染，数字不手写）

- 生成时间：2026-12-25 20:17:06
- 渲染器：`api/scripts/render_vfix_summary_round3.py`；一轮 / 二轮的数字在 `SUMMARY.md` / `SUMMARY-round2.md`
- 输入：`g2_cell_anchor/eval_cell_anchor_round3.json`、`g2_cell_anchor/eval_holdout_round3.json`（缺失如实标「未生成」）
- 金标是模型标注（非人工）

## 1. G2 表格格子定位（三轮修复）

| 集子 | 冻结（31284077，V7 定稿） | 二轮收口（fb5f9ca5） | 三轮（当前） | 未命中 |
|---|---|---|---|---|
| 开发集 32 条（看着调，不作指标） | — | 27/32（0.844） | 27/32（0.844） | ca02, ca22, ca25, ca30, ca31 |
| 留出集 1（32 条） | 27/32 | 27/32 | **27/32**（0.844） | ho03, ho18, ho19, ho26, ho30 |
| 留出集 2（32 条） | 29/32 | 29/32 | **30/32**（0.938） | ht04, ht15 |
| 留出集 3（32 条） | 27/32 | 27/32 | **32/32**（1.0） | — |

读法：三批留出集的标签是模型标注（非人工），且三批都已被当开发集看过（第二轮看留出集 1/2/3 调过一轮，第三轮又逐条看了未命中项），所以表里「三轮」列是**开发集数字**，不能当无偏数字。G2 的无偏数字仍是第二轮定稿时在第三批留出集上的 23/32 = 0.719（方针线 ≥0.90，未达，缺口保留）。第三轮修的是通用机制（列强词优先 / 数据列择优 / 词形去重 / 主体词总长破平 / 单数字主体），不是照抄条目：留出集 1 维持 27、留出集 2 升 1 条（ht05 温度缩放 T=2）、留出集 3 升 5 条（hu01/hu04/hu05/hu14/hu15/hu24——6 改 5 净增，hu10 因 tie-break 改动曾回归，已修回）。

## 2. 阶段 5 可选项（O1–O4）

| 编号 | 产物 | 状态 | 证据 |
|---|---|---|---|
| O1 | V6 写作页前端：提纲确认 → 起草 → 每节状态与覆盖 → 导出 MD | **已做** | `web/app/copilot/page.tsx`（V6 卡）· `web/features/copilot/useWritingV6.ts` · `web/features/copilot/__tests__/use-writing-v6.test.ts` 5 例 · e2e `vertical.spec.ts` #59 |
| O2 | V9 阅读器「待核对」小标（读 translation 接口 fidelity_ok） | **已做** | `api/app/translate.py`（on_fidelity / _fidelity_from_row）· `api/app/api_routes/translate_routes.py`（t_delta 带字段）· `web/features/reader/fidelity.ts` · `Panes.tsx` / `Overlays.tsx` / `export-doc.ts`（三处展示 + 导出报告）· `tests/test_translate_fidelity.py` +2 · `features/reader/__tests__/fidelity.test.ts` 4 例 · e2e #58 |
| O3 | V1 轻量契约：translation / memory_brief 两类产物 seal（保真标志 / M# 引用，不套 claim） | **已做** | `api/app/verification/light.py` · `translate.py`（每块 seal）· `memory_routes.py` / `services/chat.py`（简报 seal）· `tests/test_verification_bus.py` +5 · 契约金样 `import_surface.json` +1 行（`app.verification.light`） |
| O4 | V4 收尾（emit_failure/emit_recover 接线 + eval_trace 口径） | **已做（二轮）** | 提交 `1fc6afee`，`tests/test_trace_eval_events.py` |

口径：O1–O3 的验收是单测 / tsc / vitest / e2e / 契约金样（无真跑 LLM 数字）。O1 的写作页流程与后端 V6 契约对齐（`/api/copilot/writing/plan` · `/draft` · `/resume`）；O2 的「待核对」只在 `fidelity_ok === false`（high 级警告）时出现，旧行 / 开关关（null）不显示；O3 的两类产物 claims=[]，不写 claims 表。

## 2b. 静态检查 / 单测 / e2e（`r1_checks_round3.json`、`e2e/e2e_result_round3.json`）

- ruff：All checks passed!（ruff check app scripts tests）
- tsc：exit 0（cd web && ./node_modules/.bin/tsc --noEmit）
- vitest：Test Files 34 passed (34) · Tests 245 passed (245)
- pytest：1548 passed, 4 skipped, 1 warning in 339.48s (0:05:39)；0 failed（不含需 data-real 的 test_verify_goldset.py；另跑 6 passed）
- contract_golden：import_surface.json +1 行 app.verification.light（n_imports 85→86），其余未变；GOLDEN_REGEN=1 再生后人工 diff 过
- goldset_static_check：verify_goldset_vfix.py 全部通过；test_verify_goldset.py 6 passed（临时拷入 data-real/docir 后）
- e2e：56 passed / 0 failed / 0 skipped（4.2 分钟；含 #58/#59 两条新增）→ e2e/e2e_result_round3.json
- e2e 明细：56 passed / 0 failed / 0 skipped（56 passed (4.2m)）；逐文件 e2e/0-preflight.spec.ts 1、e2e/acceptance.spec.ts 31、e2e/pages.spec.ts 5、e2e/supplement.spec.ts 8、e2e/theme.spec.ts 6、e2e/vertical.spec.ts 5
- e2e 第一遍（未注入 .env，llm=false）：55 passed / 1 skipped（#57 按设计跳过）；注入后重跑通过。

## 3. 第三轮提交清单

- `284bac2` V7 第三轮（留出集对照评价）
- `2e26d2d2` O2 阅读器译文保真「待核对」小标
- `765ed4cc` O1 V6 写作页前端
- `5a50013c` O3 V1 轻量契约（translation / memory_brief seal）
- `99859148` 文档与实测产物收口（README / docs/api.md / SUMMARY-round3 / R1 / e2e / pytest 日志）
- `9938f8ad` 更正 O3 单测计数（test_verification_bus 6→11，+5 非 +6）

各提交的测试与变异检查明细见 `HANDOFF-round3.md`。

