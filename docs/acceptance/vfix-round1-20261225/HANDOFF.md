# 纵向拓展修复一轮 · 交接（HANDOFF）

## 1. 一句话结论

**结论：到停止线（06:30）为止，阶段 0（离线基线）与阶段 1（五项修复 F1–F5）已完成并逐项本地提交；阶段 2（G1–G5 金标）、阶段 3（S1–S7 横向补齐）与阶段 4 的 LLM 真跑（R3/R4）未做，如实登记为未完成。** 分支 `fix/vertical-round1-20261225`，基于 `perf/round1-20261223`（59c75958）；未合并、未 push、未 rebase 主线。

- 分支：`fix/vertical-round1-20261225`
- 提交范围：`f5be3912..HEAD`（阶段 0/1 各一项一提交带测试；完整清单见 `git log --oneline perf/round1-20261223..HEAD`，末尾若干提交为本交接文件的补充订正）
  - `f5be3912` 基线脚本 `eval_vfix_replay.py` + `before.json`
  - `a46004b4` F5 第 1/2 小点：数值归一（小数点/百分号保留）+ 极性边界与非否定词掩码
  - `2e210fa8` F1：冲突规则保守版 + `answer_conflict_detect`/`memory_conflict_detect` 开关 + 前端中性文案
  - `286ba96d` F2：V7 跨行表头剥离 + `find_cell` 中文维度同义词表
  - `0f7b589b` F3：V9 译文保真方向/边界/实体 + 暴露 `fidelity_ok`/`fidelity_warnings` + `translation_fidelity_check` 开关
  - `f97b4d8c` F5 其余：近似合并极性门控 + `eval_run` 显式标记（跑批不入图）+ `claims_graph` 关档测试
  - `2d4add60` F4：V6 定向改写句级定位（不追加标记）+ 节级落库 + 起草租约 409 + 每节 seal `writing_section`
  - `ae7c048d` `after.json`（修后离线重放）
  - `e1cda791` `SUMMARY.md` 脚本渲染 + `R1_checks.txt`
  - `cd82cbaf` 起的末尾若干提交：本交接文件 `HANDOFF.md` 及其订正（`git log --oneline -- docs/acceptance/vfix-round1-20261225/HANDOFF.md` 可列全）

## 2. 修前 / 修后对照（只引用 before.json、after.json）

| 指标 | 修前（before.json） | 修后（after.json） |
|---|---|---|
| conflicts 对数 / 被标题数 | 102 对 / 9 题（ALBERT-base 74 对；WMT EN-DE BLEU 16 对；对比层数参数量 5 对；…） | 1 对 / 1 题（`big Transformer` EN-FR BLEU 41.0 vs 41.8：同模板、单数值位不同） |
| polarity negative 占比 | 195/716（0.272） | 176/716（0.246） |
| 仅因常见非否定词被判 negative | 3 | 0 |
| claim_id 数值不同但归一 ID 相同 | 0 | 0 |
| compare cell_quote_provenance（归档） | 0.80 | 0.80（归档是旧轮实测，不变） |
| 两个失败格离线重放覆盖率 | `c_4e67f81e13de` 0.282 / `c_143f895c794e` 0.202 | 两格均 **1.0** |
| number_not_in_evidence 题 / 数字（guardrail 行） | 34 题 / 47 个 | 34 题 / 47 个（修前修后同；见 §4 缺口） |

证据：`docs/acceptance/vfix-round1-20261225/before.json`、`after.json`（均由 `api/scripts/eval_vfix_replay.py` 生成）、`SUMMARY.md`（由 `api/scripts/render_vfix_summary.py` 渲染）。

## 3. 本计划每条验收标准的判定

### 阶段 0 · 环境与离线基线
- 环境：worktree 分支切好，两个目录联接已建（`api/.venv`、`web/node_modules` 均 `isjunction=True`，`git status` 干净），冒烟通过 → **达标**。
- 基线脚本：输出 before.json 且数字与计划验收完全对齐（102 对/9 题、0.80、两失败格 0.282/0.202、34 题/47 个） → **达标**。

### 阶段 1 · F1 冲突规则保守版
- 重放：修前 102 对/9 题 → 修后 1 对/1 题；唯一保留的 1 对经人工核对为同主体同指标同模板、仅数值位不同（big Transformer EN-FR BLEU 41.0 vs 41.8，真差异）；误报 0 → **达标**。
- 新金标 G1 上精确率 ≥0.95：**未做**（G1 未生成）。
- 单测覆盖（base/big 不报、ByteNet/GNMT 不报、embedding 64→10M vs 128→12M 不报、88.55% vs 0.8855 不报、BERT base 110M vs 220M 报、改述同数值不报、极性不同不报、GPT-3 vs GPT-4 不报） → **达标**（`api/tests/test_claims_graph.py::test_conservative_conflict_*` 等）。
- 变异检查（删「模板完全相同」条件 → ≥2 测试变红） → **达标**（实测 4 个测试变红：`test_rule_relation_conflict_and_replicate`、`test_conservative_conflict_rejections`、`test_conservative_conflict_paraphrase_same_number_replicates`、`test_cross_entity_is_not_conflict`，随后恢复）。
- 开关关闭时 final 无 `conflicts` 字段 → **达标**（`api/tests/test_conflict_switches.py::test_answer_conflict_detect_off_no_field_no_guardrail`）。

### 阶段 1 · F2 V7 表格前缀剥离
- 跨行表头夹具下输出不含 `[表格`、不含图注文字 → **达标**（`test_strip_multiline_table_header_and_prev_lines`、`test_strip_header_without_closing_bracket_removes_all_header`）。
- 用真实失败 chunk 重放 `_align_dimension`，cell_quote_coverage 两格 ≥0.85 → **达标**（两格均 1.0，见 after.json `compare_cells.replay`）。
- 新增 ≥4 个测试，现有 7 个全过 → **达标**（`test_table_cell_anchor.py` 共 13 passed，新增 6 个：跨行表头、无 `]` 表头、中文维度同义词、`_align_dimension` 跨行引文、verify 共用、回退无前缀）。
- 变异检查（恢复旧「保留头部行」行为 → 6 个测试变红） → **达标**。

### 阶段 1 · F3 V9 译文保真
- 「The model does not use recurrence.」→「该模型使用循环结构。」报 `negation_drop` → **达标**（`test_en_to_zh_negation_drop_high`）。
- 「未来的工作非常有前景。」→「Future work is very promising.」不报 → **达标**（`test_zh_to_en_non_negation_words_no_false_positive`）。
- 开发库 939 条真实译文抽 50 对进 G3 → **未做**（G3 未生成）。
- ≤20ms/块断言换真实长度块仍成立 → **达标**（`test_real_length_block_perf_under_20ms`）。
- 其它：删 `or True`、旧行返回 null、端到端暴露 `fidelity_ok`/`fidelity_warnings`、开关关闭不写三列、`check_term_consistency` 2 个测试 → **达标**（`test_translate_fidelity.py` 18 passed）。
- 变异检查（删 `negation_drop` 分支 → 2 个测试变红） → **达标**。

### 阶段 1 · F5 V2 极性/数值/合并/跑批
- 极性：「非常有效」「未来工作」「无论数据集大小」→ positive；「该方法不能降低误差」「does not use」「No significant difference」→ negative → **达标**（`test_claims_graph.py`）。
- ID：「BLEU 得分为 5.0」与「BLEU 得分为 50」不同 ID → **达标**。
- 合并：向量桩返回完全相同向量时正反两句 2 个节点、同极性改述合并 → **达标**（`test_near_merge_polarity_gate`、`test_near_pool_batch_polarity_gate`）。
- 变异检查（删极性门控 → 2 个测试变红） → **达标**。
- 跑批：`eval_run=true` 不入 claims（artifacts 照写）、默认 false 行为不变 → **达标**（`test_verification_bus.py` + `test_eval_run_wiring.py`）；`claims_graph` 关档测试已补 → **达标**。
- 重放极性分布与非否定词误判数 → **达标**（before/after.json：negative 0.272→0.246，nonneg_only 3→0）。

### 阶段 1 · F4 V6 改写与续跑
- 改写后正文不含「此句已按证据保守化改写」 → **达标**（`test_rewrite_only_unsupported_and_converge`）。
- 杀进程续跑：前两节字节相同、LLM 调用只等于剩余节数（1 次 Results） → **达标**（`test_kill_at_section3_resume_keeps_first_two_sections`）。
- 并发：status=drafting 且租约未过期时 draft / resume 均 409 → **达标**（`test_concurrent_drafting_lease_returns_409`）；过期租约可接管 → **达标**。
- 真实总线路径上 `artifacts` 每节一行、type=writing_section → **达标**（`test_per_section_seal_artifact_type_writing_section`）。
- 新增/改写测试 ≥6 个 → **达标**（`test_copilot_verify.py` 6 个 + `test_writing_resume.py` 5 个）。
- 变异检查（恢复旧追加标记 → 2 个红；删租约领取 → 1 个红） → **达标**。

### 阶段 2 · 金标与评测（G1–G5）
全部 **未做**（超出 06:30 停止线，见 §4）。

### 阶段 3 · 横向补齐（S1–S7）
全部 **未做**（未生成任何 S5–S7 产物；S1 开关代码已随 F1/F3/F5 落地，S2 中 `eval_claims.py` 恒真断言未改，S3 e2e 未加，S4 文档未刷）。

### 阶段 4 · 真跑与收口
- R1 静态与单测 → **部分**：`ruff check app scripts tests` 全过；`tsc --noEmit` 过；全量 pytest **1 failed / 1484 passed / 4 skipped**，唯一失败 `tests/test_verify_goldset.py::test_goldset_real_passes` 因 worktree 无 `data-real/docir` 语料副本（237 条「papers 选择器不可解析」），属环境夹具缺失非本轮回归（见 `R1_checks.txt`）。计划预期约 1440 passed / 0 failed，实际多出的是本轮新增测试（+约 44）。
- R2 e2e → **未做**（未起 8100/3005 服务；预算到线）。
- R3 定向真跑（compare 3 题） → **未做**。
- R4 子集真跑 → **未做**。
- R5 收口 → **部分**：`render_vfix_summary.py` + `SUMMARY.md` 已写并提交；联接与 `_vfix_tmp` 已清理。

## 4. 没做完的和原因

1. **阶段 2 G1–G5 全部**：到达 06:30 停止线；此前阶段 1 的 F1–F5 实现与单测/变异检查耗时约 7 小时（含多次测试基座调试与契约金样再生），后续无时间做金标构建与 LLM 评测。
2. **阶段 3 S1–S7**：同上。其中 S1 的开关代码已实现（`answer_conflict_detect`、`memory_conflict_detect`、`translation_fidelity_check`），缺 `.env.example` 之外的文档同步与关档单测的部分覆盖检查；S2 恒真测试（`test_seal_deterministic_manifest` 两个空 manifest；`eval_claims.py` `id_stable` 同表达式两次）未修；S3 e2e `vertical.spec.ts` 未加；S4 README/`docs/api.md` 未刷；S5 `number_not_in_evidence` 离线定位未跑（修前修后同为 34 题/47 个，差异原因未定位）；S6 20 产物 SHA256 未做；S7 读数护栏离线重放未做。
3. **阶段 4 R2/R3/R4**：e2e 与 LLM 真跑均未启动（未起任何服务、未调 LLM）。
4. **R1 的一处失败**：`test_verify_goldset.py::test_goldset_real_passes` 需要 worktree 根 `data-real/docir` 语料副本；本轮未复制（R4 未做），如实记为环境失败而非代码回归。
5. 其它已知缺口（计划允许如实登记）：
   - 冲突召回未达方针 R≥0.75（无 LLM 语义档，保守规则有意用召回换精确率）；
   - 中文数字保真（八 vs 8）按「另议」未处理；
   - 每节 LLM 调用 ≤3 的实测未做（F4 只保证结构与测试）；
   - `number_not_in_evidence` 未从 17 题升到 34 题（S5 未做）。

## 5. 替你做的决定（逐条：决定了什么、为什么、怎么撤回）

1. **`memory_conflict_detect` 默认 `False`**：理由——F1 保守版要求「模板完全相同」才判冲突，记忆文本措辞自由，默认开几乎不触发且可能误报；计划 F1 注意事项明确「本轮结束时默认关」。撤回：`.env.example` 设 `MEMORY_CONFLICT_DETECT=1` 或 `app/config.py` 改默认。
2. **`answer_conflict_detect` 默认 `True`**：理由——F1 列出默认开；关时行为等价旧路径（不调检测、无字段、无 guardrail）。撤回：设 `ANSWER_CONFLICT_DETECT=0`。
3. **`translation_fidelity_check` 默认 `True`**：理由——计划 F3 明确默认开；关时不算、不写三列（旧行口径 NULL）。撤回：设 `TRANSLATION_FIDELITY_CHECK=0`。
4. **冲突唯一保留对保留为真冲突、不追加同义词表/放宽模板**：理由——计划要求误报 0 且不凑规则；该对同模板单数值位不同，属配方内。撤回：无需。
5. **F2 `_cell_terms` 同义词表按计划给的映射实现，未改 `_aspect_terms`**：理由——计划明确 `_aspect_terms` 服务 `_weak_match`，改了会动既有门禁。撤回：还原 `impls.py`。
6. **F4 异常路径把 `status` 回 `partial`、`_steps_for` 保留未起草的 pending 节**：理由——计划要求 §3「异常路径把状态回到 partial」与续跑不丢未完成节；实测不保留 pending 会 resume 丢失后两节。撤回：还原 `copilot_routes.py`。
7. **合同金样再生**：`config.json` 新增三个开关字段、`import_surface.json` 新增 `app.agents.nodes.responder` 与 `app.rag.sufficiency.detect_conflicts` 两处引用，已 `GOLDEN_REGEN=1` 再生并人工 diff 后提交。撤回：还原两个 golden 文件。
8. **R5 摘要脚本按现状渲染「未生成」**：理由——不让 SUMMARY 假装有 G1–G5/R3/R4 数字；缺产物标「未生成（超出 06:30 停止线）」。撤回：产物补齐后重跑渲染器即可覆盖。
9. **未跑 e2e / 未起服务**：理由——停止线已到且需要三终端与服务占用；不在 07:40 之后新增工作。撤回：下次干净环境按计划 8.0 跑。

## 6. 待同步到 eval-spec.md 的条目（本轮未编辑 eval-spec.md）

> 注意：worktree `fix/vertical-round1-20261225` 的 `docs/acceptance/eval-spec.md` 当前仍是 **59c75958 的旧版**（`anchor_precision` 阈值 0.85、缺少 §8 V1–V9 对照与 §9 阶段 D 收口登记）；而主线分支 `perf/round1-20261223` 上有 `59c75958` 的 0.80 调整与 `147697a0` 的 §8/§9 追加。下层分支切出点早于 `147697a0`（合并基为 59c75958`），故本轮**没有**改 eval-spec.md，但合回主线前需确认以主线为准、不要回退主线的 0.80/§8/§9。待同步条目：
1. 新开关：`ANSWER_CONFLICT_DETECT`（默认 1）、`MEMORY_CONFLICT_DETECT`（默认 0）、`TRANSLATION_FIDELITY_CHECK`（默认 1）。
2. 冲突规则口径改为保守版：同模板（数值位占位）+ 单数值位不同 + 极性相同 → `contradicts`；模板不同/多数值位不同/极性不同不报；模板相同数值全等不报；改述同数值 ≥0.9 → `replicates`。V8 记忆域不再用 0.70 阈值。
3. 新字段：`GET /api/papers/{id}/translation` 每块返回 `fidelity_ok`（旧行 null）与 `fidelity_warnings`；`POST /api/chat` 请求体新增 `eval_run`（默认 false；true 时不入 claims 图谱，artifacts 照写）。
4. `compare_cell_quote` 口径：表格 chunk 前缀剥离改为跨行表头感知（正文从首个 `|`/`上文：` 行起，头部到最后一个含 `]` 的行）；离线重放两个历史失败格覆盖率 0.282/0.202 → 1.0/1.0。
5. V9 保真检查方向与边界：中英两套否定标记任一侧出现性检测；中文掩常见非否定词；普通大写专名丢失 medium；arXiv/DOI/连字符名/量级数字 strong high。
6. `V6 写作节`：每节产物 seal 为 `writing_section`（thread_id=`writing:{draft_id}`），不入 claims 图谱；续跑状态含 `planned/partial/drafting(租约 15min)/done`。
7. 金标缺口仍待补：G1–G5、S5–S7 与 R3/R4 数字未生成，eval-spec 需在补齐后再同步。

## 7. 留下的风险

- **可能和另一个会话改了同一批文件**：另一个会话在 `D:\传智杯\scholar-agent` 主工作区正在做 phase-d 收口（`docs/acceptance/eval-spec.md` 未提交改动、`phase-d-20261224/` 未跟踪、三份 run 日志），并在 02:10 前还在写 `phase-d-20261224_run3.log`（观察 mtime 02:10，之后无新写）。本轮全程只读主仓库 DB（只读打开 `data-real/scholar.db`），未改主工作区任何字节；但合回主线时 `eval-spec.md` 与 `docs/acceptance/` 可能与那个会话的文件冲突，需以主线为准人工核对（见 §6 注意）。
- **未跑 LLM 真跑**：R3/R4 未执行 → 无修后 `answer_conflict`/`memory_conflict`/`number_not_in_evidence`/`readout_guardrail` 在新回答上的触发数，金标 P/R 未标定。G1–G5 的「达标/不达标」不能声称。
- **F1 召回风险**：保守规则可能漏报真矛盾（模板被改写/多数值位变化的冲突不报）；以 G1 金标补测前只能报「误报 0、召回未测」。
- **F2 真实语料覆盖率**：离线重放两格 1.0 用的是归档 block_text 与真实 chunk 文本；真实 compare 3 题端到端（R3）未跑，生产上是否所有表格 chunk 都能命中表头列需后续验证。
- **F4 契约**：`artifacts` 行的 `writing_section` 只在 `verification_manifest` 开时写；用户若关开关，写作节无 artifacts 行（按计划属预期）。
- **测试基座**：本轮新增的 `test_writing_resume.py` / `test_copilot_verify.py` 用 `llm.chat` 按 module 分派桩、真实 `llm_claims→verify_claims` 跑；若后续改 `module=` 名或 prompt 结构，可能需同步桩。
- **未清理项**：`D:\传智杯\scholar-agent-perf-closeout\api\tmp*`（会话开始前即存在的历史残留目录，未删以遵守「不递归删除」约束；已确认非联接；本轮测试临时目录走 `D:\传智杯\_vfix_tmp` 并已删除），以及主仓库的 `phase-d-*` 文件与日志未触碰。worktree 的 `api/.venv`、`web/node_modules` 联接已用 `os.rmdir` 删除。

## 8. 需要你早上做的

- 复核 `goldset_conflicts.json` 的 40 对标注（约 10 分钟）——**该文件本轮未生成，待阶段 2 补做**。
- 填 `human_labels_v5.csv` 的 60 条标签（约 15 分钟）——**该文件本轮未生成，待阶段 2 补做**。
- 决定是否把分支合进主线（当前分支未合并、未 push；先核对 §6 的 eval-spec 冲突）。
- 决定 `memory_conflict_detect` 的默认值（当前默认 `False`；若 G4 金标后续过线 0.80 可改 `True`）。
- 补做阶段 2/3/4 的剩余项（G1–G5、S1–S7 剩余、R2–R4），或按现状接受「阶段 1 已修、其余未做」的交付。
