# 纵向拓展修复一轮 · 交接（HANDOFF）

> 夜轮（12-24 23:50 – 12-25 08:15）做到 S2 / S5 / S7 后中断，08:20 起由接手会话续做。本文件覆盖夜轮 07:54 的版本。先看 `SUMMARY.md` 可以拿到全部数字。
>
> **修复二轮的交接在 `HANDOFF-round2.md`、数字在 `SUMMARY-round2.md`。** 本文件只记一轮：§3 的三条未达线里二轮过了两条（G1、G3a），§4 第 1–4 条与 §8 第 2、7 条二轮已有进展，以二轮文件为准。

## 1. 一句话结论

**结论：计划的阶段 0–4 做完并逐项本地提交（没做的只有 F4 注意事项里「每节 LLM 调用数」的一次实测，见 §4），修前 / 修后有了可复核的数字。三条方针线没有达到——冲突召回 0.125（线 ≥0.75）、表格格子行列全对 3/32（线 ≥0.90）、译文保真警告精确率 0.0（线 ≥0.80）——都如实登记为缺口，没有回头调规则凑线。** 接手阶段靠新写的测试抓出并修了三处真实链路上的缺陷：F6（记忆冲突检测对真实记忆形同虚设）、F7（final 的 V1 / V3 / V8 字段被 LangGraph 丢弃，此前从不下发）、F8（表格前缀剥离对无合成头文本的边界回归）。

- 分支：`fix/vertical-round1-20261225`，基于 `perf/round1-20261223`（合并基 59c75958）；未合并、未 push、未 rebase。
- 提交清单：`git log --oneline perf/round1-20261223..HEAD`
  - 夜轮：`f5be3912` 基线脚本 + before.json；`a46004b4` F5 数值归一 / 极性；`2e210fa8` F1；`286ba96d` F2；`0f7b589b` F3；`f97b4d8c` F5 其余；`2d4add60` F4；`ae7c048d` after.json；`e1cda791` SUMMARY + R1；`cd82cbaf`…`8062a5ae` 夜轮交接；`bad7f038` S2；`787e2989` S5 + S7。
  - 接手：`3e3eb9fa` G5；`314d0cd2` G1–G4 金标 + 评测脚本；`0342df06` F6；`39431995` S4 文档；`221738d7` F7 + S3 e2e；`f1645561` F8；`59b92ff0` 重放脚本带回 known_gaps；`9060bbc2` G3a 修前基线；`ff687463` R3 / S6 / R2 产物 + 契约金样；`d56e32f0` SUMMARY 重渲 + known_gaps + R1 终版；`2b39b4d9` 合并冲突预备；`a34c46e4` R4 子集真跑 + R0 + 归档对照脚本；`60cb88bb` S6 换真实产物 + SUMMARY 重渲；最后一个提交是本文件。
- 金标是模型标注（阿里云 deepseek-v4.1-flash + ZCode 会话内独立标注），不是人工真值。

## 2. 修前 / 修后对照

数字只引用 before.json、after.json 和各评测 JSON。

| 指标 | 修前 | 修后 | 来源 |
|---|---|---|---|
| 回答内冲突（归档 138 题重放） | 102 对 / 9 题 | 1 对 / 1 题 | `before.json` / `after.json` |
| 冲突规则（G1 金标 74 对，真冲突 24） | P 0.295 · R 0.75 · F1 0.424 | P 1.0 · R 0.125 · F1 0.222 | `g1_conflicts/eval_conflicts.json` |
| polarity negative 占比 | 195/716（0.272） | 176/716（0.246） | `before.json` / `after.json` |
| 仅因常见非否定词被判 negative | 3 | 0 | 同上 |
| 记忆冲突（G4，28 个合成案例 / 84 对，真冲突 13） | 返回 0（R 0.0） | 返回 7（P 1.0 · R 0.538） | `g4_memory_conflict/eval_memory_conflict.json` |
| 译文保真（G3a，同一批样本：50 块真实译文 + 141 条扰动） | 删否定检出 0/7 · 删专名 10/22 · 正常译文误报 27 条 | 3/7 · 21/22 · 51 条 | `g3a_translation_block/eval_translation_block.json` |
| compare `cell_quote_provenance` | 0.80（归档） | 1.0（R3 真跑） | `r3_compare/eval_compare_cells.json` |
| 两个失败格离线重放覆盖率 | 0.282 / 0.202 | 1.0 / 1.0 | `before.json` / `after.json` |
| 表格格子行列全对（G2，32 条） | 未测 | 3/32（列对 20/32、行对 8/32） | `g2_cell_anchor/eval_cell_anchor.json` |
| `number_not_in_evidence`（归档 138 题） | 34 题 / 47 个 | 34 题 / 47 个（同一份归档；升高归因见 S5） | `after.json`、`s5_number_guard/` |
| R4 子集真跑 64 题（与修前归档同批对照） | `answer_conflict` 3 题 · `number_not_in_evidence` 15 题 / 27 个 | 0 题 · 13 题 / 17 个；门禁 8 / 8 | `subset/r4_summary.json` |
| final 是否带 `artifact_id`（真实链路） | 从不下发 | 下发 | e2e 第 57 例、`tests/test_agents.py` |
| e2e | 未跑 | 54 passed / 0 failed / 0 skipped | `e2e/e2e_result.json` |
| 全量 pytest | 1 failed / 1484 passed（夜轮） | 1493 passed / 0 failed / 5 skipped | `R1_checks.txt` |

## 3. 本计划每一条验收标准的判定

证据路径都相对 `docs/acceptance/vfix-round1-20261225/`。

### 阶段 0 · 环境与离线基线 → 达标

- 环境：worktree 分支、两个目录联接、冒烟通过 → **达标**。
- 基线脚本：before.json 与计划验收逐项对齐（102 对 / 9 题、0.80、两格 0.282 / 0.202、34 题 / 47 个） → **达标**。

### 阶段 1 · 五项修复

F1 冲突规则保守版

- 重放：102 对 / 9 题 → 1 对 / 1 题，保留的 1 对是同模板单数值位的真差异，误报 0 → **达标**。
- G1 上精确率 ≥0.95：1.0 → **达标**；召回如实报告：0.125 → **未达方针线 0.75，已记缺口**。模板相同的 3 个真冲突 3/3 抓到，模板不同的 21 个 0/21——保守规则只认「模板完全相同」，改述类冲突结构性漏报。
- 单测覆盖 8 类样例、变异检查（删「模板完全相同」→ 4 个测试变红）、开关关闭无字段 → **达标**（夜轮，`tests/test_claims_graph.py`、`test_conflict_switches.py`）。

F2 V7 表格前缀剥离

- 跨行表头夹具输出不含 `[表格` 与图注 → **达标**。
- 两个失败格真实 chunk 重放覆盖率 ≥0.85：两格 1.0 → **达标**。
- 新增 ≥4 个测试、现有 7 个全过 → **达标**（现在 `test_table_cell_anchor.py` 16 个）。
- 补充实测：引文虽然「逐字可核」了，但取到的仍是表头行（G2 行列全对 3/32，R3 的 BERT 格同源）——这是 `find_cell` 的固有形态，**记缺口**。

F3 V9 译文保真

- 构造样例：否定丢失报 `negation_drop`、「未来的工作」不误报 → **达标**。
- 939 条真实译文抽 50 对跑修前、修后 → **达标**（接手补做，`9060bbc2`）：同一批样本上删否定检出 0/7 → 3/7、删专名 10/22 → 21/22，正常译文上的误报 27 → 51 条。按金标，真实译文的保留率：数值 49/50、专名 50/50、否定 50/50。
- ≤20ms/块换真实长度块仍成立 → **达标**（夜轮）。

F5 极性 / 数值 / 合并 / 跑批 → **达标**（夜轮六条全过）。S2 把 `id_stable` 改成跨进程真检查后仍为 true（`claims/eval_claims.json`）。

F4 改写与续跑 → **达标**（夜轮五条全过）。

### 阶段 2 · 金标与评测（G1–G5）

五个金标都配了静态自检（`api/scripts/verify_goldset_vfix.py`，计划里写的是每个金标一个脚本，这里合成一个），终版全部通过。

| 编号 | 产物 | 判定 |
|---|---|---|
| G1 | `goldset_conflicts.json`（74 对 = 归档 32 + 构造 42；计划 ≥40）+ `eval_conflicts.py` | 精确率 **达标**；召回 0.125 **未达**，记缺口。第二标注源按你的指示用 deepseek-v4.1-flash 代替了计划里的 doubao 判卷器；两名标注员 κ = 1.0 |
| G2 | `goldset_cell_anchor.json`（32 条 / 19 篇；计划 30）+ `eval_cell_anchor.py`（直接调 `_align_dimension`） | 行列全对 0.094 **未达** ≥0.90，**已记缺口** |
| G3 | `goldset_translation_block.json`（50 自然 + 141 扰动）、`goldset_translation_align.json`（25 块 / 123 句对）+ 两个 eval 脚本（计划是合一的 `goldset_translation.json`，这里按块级 / 句级拆开） | 警告精确率 0.0 **未达** ≥0.80、召回 0.0 **未达** ≥0.70，**已记缺口**。句级对齐无计划线：P 0.923 · R 0.878 |
| G4 | `goldset_memory_conflict.json`（28 个合成案例 / 84 对；计划 20）+ `eval_memory_conflict.py` | 精确率 1.0 **达标**（≥0.80 才允许默认开）；召回 0.538；κ 0.953 |
| G5 | `human_labels_v5.csv`（60 条，三档各 20）+ `human_labels_v5_RUBRIC.md` | **达标**（只出表，未填标签） |

### 阶段 3 · 横向补齐（S1–S7）→ 全部达标

- S1 三个开关（config / `.env.example` / 关档单测）→ **达标**。
- S2 四项恒真 / 空转检查改真 → **达标**（`bad7f038`）。`eval_sufficiency` 加判别力护栏后 `acc_pass` 变成 false——模块对归档 138 题全判 sufficient，0.884 就是恒判基线。这是把原先恒真的「通过」改成如实的不通过，不是回归；决策层改造不在本轮，已记缺口。
- S3 e2e `web/e2e/vertical.spec.ts` 3 条 + 既有 51 条全过 → **达标**。
- S4 README / `docs/api.md` 补 V4、V5 小节与开关、字段、`eval_run` → **达标**（`39431995`）。
- S5 `number_not_in_evidence` 17 → 34 题的离线定位 → **达标**：判定逻辑未变，与 V7 剥前缀无关；升高来自两轮答案与引用证据不同，重放集把单题波动放大 10 倍。不是代码回归。
- S6 20 个产物重算 SHA256 → **达标**：R4 的隔离库里有 63 个真实 answer 产物，按 manifest 对 chunks 表重算，指纹 63 / 63、证据项 504 / 504 一致（`s6_artifact_replay/s6_artifact_replay.json`）。此前 R4 没跑时用桩 LLM 造的 20 个 seal 结果留作 `s6_artifact_replay_stub_seals.json`。
- S7 读数护栏离线重放 → **达标**：figure 类 20 题，6 题引用读数块且答案用了读数数字，按护栏口径全部被佐证，触发 0。4 道 figure_trap 题都没有引用读数块，答案里没有只来自图说明的数字——护栏无事可做，不能据此声称它有效。

### 阶段 4 · 真跑与收口

- R1 静态与单测 → **达标**：ruff 全过；`tsc --noEmit` exit 0；vitest 234 passed；终版全量 pytest（worktree 里有 data-real 之后）**1493 passed / 0 failed / 5 skipped**。5 个 skip 里 4 个是设 `SCHOLAR_ENGINE_TESTS=1` 才跑的密闭自证，另 1 个是我没把 `checkpoints.db` 一起拷进 worktree（补上后 `tests/contract` 25 passed、无 skip）。此前每一轮都失败的 `test_goldset_real_passes` 转绿——它只是要 worktree 根下有 `data-real/docir`。
- R0 连通性冒烟 → **达标**（接手补做，`subset/r0_smoke.json`）：3 道单跳题 39.0 / 39.7 / 20.4 秒，护栏串里没有 `rerank_degraded` / `timeout` / `llm_call_failed`。
- R2 e2e → **达标**：54 passed / 0 failed / 0 skipped。
- R3 对比 3 题定向真跑 → `cell_quote_provenance` 1.0 **达标**（≥0.90）；整题 `compare_ok` **未过**（层数 / 参数量题的 BERT 格引文是表头行），记缺口。
- R4 子集真跑 → **达标**（`subset/r4_summary.json`，由 `scripts/eval_r4_subset.py` 从两份 eval_gold.json 压出）：64 题（单跳 30、表格 6、多跳 8、图 16、图陷阱 4）跑完，证据有效（没有 `rerank_degraded` / `timeout` / `llm_call_failed`），8 个门禁全过，判卷失败率 0，单题中位 42.75 秒。与修前归档同批对照：`answer_conflict` 被标题数 3 → 0；`number_not_in_evidence` 15 题 / 27 个 → 13 题 / 17 个；`readout_guardrail` 0 → 0；`memory_conflict` 默认关、评测也不带记忆，0。**逐对核对**（核对由模型会话完成，非人工）：修前的 3 题里 2 题是误报（ALBERT-base 不同 embedding size 的 74 对、WMT14 英德 base 对 big），已清掉；第 3 题（EN-FR BLEU 41.0 对 41.8）是真差异，修后的新回答没有报出——两条论断各带了不同的后半句，模板不同，保守规则不判。回答正文自己写明了「两处记载不一致」，徽标没出来。这是 G1 召回缺口在真实回答上的一例，已记入缺口。
- R5 收口 → **达标**：渲染器、SUMMARY、本文件、全部产物已提交；清理见 §7 末条。

## 4. 没做完的和原因

1. **R4 的范围只有 64 题**：`--only` 模式跳过了 legacy 段和 compare / temporal / abstain / paraphrase / formula 类（compare 的 3 道题由 R3 单独跑）。所以 `answer_conflict` 在 compare 类上只有 R3 那 3 题的观察，其中 1 题带了 `compare_conflict:1`——那是对比表的行级「数值不相交」规则，是另一条既有规则，不在 F1 的改动范围内。
2. **阶段 5 可选项 O1–O4 没碰**：计划写的是前面全部完成才做；时间给了 R4 和收口。
3. **每节 LLM 调用 ≤3 的实测没做**（F4 注意事项里要求实测并记录）：F4 只保证了结构与测试，没有量过一次真实起草的调用数。
4. **三条金标线与 R3 整题通过没达到**：这是「如实记缺口」，不是没做。缺口和下一步都登记在 `after.json` 的 `known_gaps`（9 条）。
5. **G1 的第二标注源换了模型**：计划写 doubao 判卷器，按你接手时的指示换成了 deepseek-v4.1-flash。

## 5. 替你做的决定

夜轮的 9 条（三个开关的默认值、冲突唯一保留对、F2 不动 `_aspect_terms`、F4 异常路径回 partial、契约金样再生、不跑的服务等）仍然有效，见 `git show 8062a5ae:docs/acceptance/vfix-round1-20261225/HANDOFF.md` 第 5 节。接手新增：

1. **标注员 A 直连阿里云 API，不建子代理会话**：你让用 deepseek-v4.1-flash 当子代理；实际建出来的子代理会话卡在逐工具审批上（7 个已归档），改成脚本直连百炼 API 做标注员 A，我本人做标注员 B。撤回：无需。
2. **`memory_conflict_detect` 默认仍关**：G4 精确率 1.0 已过「允许默认开」的线，但金标是合成的、召回 0.54，默认值该不该翻由你定。打开：`.env` 设 `MEMORY_CONFLICT_DETECT=1`。
3. **不为凑线调规则**：G1 召回、G2、G3a 三处都只登记不改动。按计划「不要回头调规则去凑线」。
4. **F7 顺带改了前端 `FinalMeta`**：徽标不再依赖「恰好同时有护栏串」才渲染——e2e 55 的场景只有 `conflicts`、没有护栏串，徽标也必须出来。撤回：还原 `221738d7` 里 `web/components/chat/AnswerParts.tsx` 的改动。
5. **e2e 第 57 例换了论文并给问题加随机后缀**：库里排在前面的 FlashAttention 对英译法 BLEU 只会拒答，拒答不 seal 产物；库是从开发库拷的，原题会命中 V1 之前的答案缓存。拒答时如实跳过。
6. **R3 脚本里先把 checkpointer 单例建好再并行发题**：进程首批并发请求时 `checkpointer.get_saver()` 不加锁，首跑 3 题里 2 题报 `database is locked`。这是主线既有的启动竞态；预热只影响能不能跑起来，不影响测量。撤回：删 `eval_compare_cells.py` 里 `_warm_graph()` 那两行。
7. **S6 先用桩 LLM 造 seal，R4 跑完后换成真实产物**：计划允许 R4 没跑时用桩。R4 的隔离库里有 63 个真实产物，已按它们重放（63 / 63）；桩的结果留档不删。
8. **契约金样再生**：S2 的跨进程 ID 检查里有一段程序串含 `app.rag.claims.extract`，`import_surface.json` 多 1 个 string ref，人工 diff 后提交。
9. **F8 修了一个线上走不到的边界**：现有两个调用方都有守卫，但另一个会话独立修了同一个函数（合并必然碰到），两边行为对齐更稳。撤回：还原 `f1645561`。
10. **`after.json` 的 `known_gaps` 作为缺口的正式登记处，重放脚本重跑时会带上它**（`59b92ff0`）：数字由脚本产出、缺口手工登记在同一文件，原脚本整体覆盖会把登记冲掉。
11. **金标的构造与标注脚本留档进仓库**（`gold/_tasks/`）：计划只要求删临时目录；这些脚本里有标注提示词和抽样口径，是评审模型标签时要看的东西。不可直接重跑，密钥只从环境变量读。
12. **R4 在另一个会话的评测结束后补跑**：计划的前置条件（不同时跑两份、R0 通过）在 10:35 成立。`eval_gold.py` 本身一行没改。第一次启动即失败（0 次 LLM 调用）：worktree 里夜轮留下一个 4KB 的空库 `data/scholar.db`（0 张表），`eval_gold` 开头给开发库拍快照时报 `no such table: qa_logs`；把它挪开就正常了。跑完已放回原处。

## 6. 待同步到 eval-spec.md 的条目（本轮未编辑 eval-spec.md）

注意版本：本分支的 `eval-spec.md` 是合并基 59c75958 的版本；主线分支上已有 `147697a0` 的终同步。合并时以主线为准，本分支没有改过这个文件。

1. 新开关：`ANSWER_CONFLICT_DETECT`（默认 1）、`MEMORY_CONFLICT_DETECT`（默认 0）、`TRANSLATION_FIDELITY_CHECK`（默认 1）。
2. 冲突规则口径改保守版，以及金标实测（P 1.0 / R 0.125；模板相同 3/3、模板不同 0/21）。
3. 新字段：`GET /api/papers/{id}/translation` 每块的 `fidelity_ok` / `fidelity_warnings`；`POST /api/chat` 的 `eval_run`；final 的 `artifact_id` / `conflicts` / `sufficiency` / `memory_conflicts`（F7 之后真实链路才下发）。
4. `compare_cell_quote`：表格前缀按跨行表头剥离；离线两格 0.282 / 0.202 → 1.0 / 1.0；R3 真跑 `cell_quote_provenance` 0.80 → 1.0，但格内容仍是表头行（G2 3/32）。
5. V9 保真：方向 / 边界 / 实体规则，以及 G3a 实测（正常译文上 51 条警告全为误报）。
6. V6 写作节：每节 seal 为 `writing_section`、不入 claims 图谱；续跑状态与租约。
7. `eval_sufficiency` 的判别力护栏：输出退化时 `acc_pass` 置 false。
8. `eval_claims` 的 `id_stable` 改为跨进程真检查。
9. R4 子集真跑的口径与结果：`--only` 模式 64 题、门禁 8 / 8；`answer_conflict` 被标题数 3 → 0，以及逐对核对的结论（2 题误报已清、1 处真差异因模板不同未报）。评测前要把 provider 域名加进 `NO_PROXY`，否则重排降级会让整轮作废。

## 7. 留下的风险

- **合并会和另一个会话冲突（两个文件）**：它独立修了同一个 `strip_table_prefix`，已提交到主线分支（`5e1a76d5`，10:26）。内存合并演练（`git merge-tree`）确认冲突只在 `api/app/parsing/tables.py` 和 `api/tests/test_table_cell_anchor.py`；主线那个提交改的其余 13 个文件（都是 phase-d 证据）与本分支无交集。**解法已备好**：解冲突时这两个文件都取本分支的版本——本分支的实现是主线版的超集（主线剥到首个 `]`，标题里带 `]` 会残留后半段头部；本分支按计划剥到最后一行含 `]` 的行），主线新增的测试已原样收进本分支（`2b39b4d9`）。合并前再跑一次 `tests/test_table_cell_anchor.py`（16 个）确认。
- **另一个会话还在用同一个主工作区和同一批 LLM 配额**：它的 r5 全量评测 10:3x 跑完并提交；本轮全程没有改主工作区一个字节，只读它的 `data-real` 和 `.env`（`.env` 只注入进程环境，没有拷贝）。
- **夜轮全量评测作废的根因是本机代理**：`127.0.0.1:7890`（环境变量 `HTTP_PROXY` / `HTTPS_PROXY`）对 `api.siliconflow.cn`（重排 `bge-reranker-v2-m3`）和 `dashscope.aliyuncs.com` 的 TLS 握手直接断开，对 `ark.cn-beijing.volces.com`（LLM）和 `api.deepseek.com` 能连但慢 5–7 秒；直连全部正常。12-24 夜里 phase-d run3 的 95 次 `rerank_degraded` 与大量超时来自这里。本轮所有真跑都把这些域名加进了 `NO_PROXY`，3 次 R0 + 3 道 R3 + 64 道 R4 没有出现一次 `rerank_degraded`。
- **checkpointer 启动竞态是主线既有的**：进程首批并发请求会触发 `database is locked`。R3 的脚本里已预热；`eval_gold` 主流程是顺序发题，踩不到。
- **金标是模型标注**：G1 两名标注员 κ = 1.0 不代表真实语料上的标注一致性——构造样例是按类别生成的，定义清晰，一致率高在预期之内。G3a 的自然集取自开发库的译文表；从专名误报的词看（Conference、Proceedings、URL、作者名），误报里有相当一部分来自页眉 / 参考文献块。评测没有按块类型拆开，正文块上的误报率是多少现在不知道。
- **R4 是单次运行，修前 / 修后的差异里混着两轮回答不同**：LLM 回答有随机性，`answer_conflict` 3 → 0、`number_not_in_evidence` 15 → 13 这些是同一批题上的观察，不是受控实验。规则改动本身的干净证据是同一份归档上的离线重放（102 对 → 1 对）和 G1 金标。
- **`cell_quote_provenance` = 1.0 不代表定位变准**：它量的是引文能否在原块里逐字找到；F2 之后引文是干净的表头行，所以过线。用户看到的格子仍然常常不是数据格。
- **译文保真的警告目前不能直接给用户看**：正常译文上 51 条警告全是误报。阶段 5 的 O2（阅读器「待核对」小标）在精确率修好之前不要做。
- **冲突召回换精确率**：改述类真冲突不报，徽标会很少出现——这是 F1 的预期结果。
- **测试基座**：`test_writing_resume.py` / `test_copilot_verify.py` 按 `module=` 分派桩，改 prompt 结构或模块名时可能要同步。vitest 在联接环境里必须从真实路径启动（见 `R1_checks.txt`）。
- **收尾状态**：本会话启动的后端（8117）、前端（3005）已按 PID 停掉；两个目录联接已用 `os.rmdir` 删除；`D:\传智杯\_vfix_tmp`、worktree 里的 `data-real\`（R4 用的语料副本）与 R4 的 `_isolated\` 副本、前端的 `.next` 与 `test-results` 构建残留已删除——所以在这个 worktree 里重跑全量 pytest 会回到「1 failed」（那一个环境夹具），把主仓库的 `data-real\` 拷进来即可。保留未动的：worktree 里 182 个 `api\tmp*`（夜轮测试在当前目录回退生成的 `claims.db` 夹具，已被 gitignore，不是联接），要清可以执行 `Remove-Item -Recurse -Force D:\传智杯\scholar-agent-perf-closeout\api\tmp*`；主工作区的 `phase-d-*` 文件未触碰。

## 8. 需要你做的

1. **轮换阿里云的 key**：它贴进过聊天窗口。本轮只以环境变量 `DS_API_KEY` 的形式给标注进程用过，没有写进任何文件（已扫描 worktree 与临时目录确认）。看完这份交接就到百炼控制台作废重建。
2. **给本机代理加例外**：把 `api.siliconflow.cn`、`dashscope.aliyuncs.com`、`ark.cn-beijing.volces.com`、`api.deepseek.com` 加进代理的直连规则或 `NO_PROXY`，否则下一轮评测还会被重排降级拖垮。
3. **决定是否把分支合进主线**：合并会冲突两个文件，解法见 §7 第一条。合并前确认主线没有新的未提交改动。
4. **决定 `MEMORY_CONFLICT_DETECT` 的默认值**：现在默认关。G4 精确率 1.0，是否默认开由你定。
5. **复核金标标注**：`api/scripts/goldset_conflicts.json` 74 对（约 15 分钟）。标注提示词在 `gold/_tasks/`。
6. **填 `human_labels_v5.csv` 的 60 条标签**（约 15 分钟），口径见同目录的 `human_labels_v5_RUBRIC.md`。
7. **定三条未达线的下一步**：冲突召回需要 LLM 语义冲突档或模板归一；格子定位要把行选择改成匹配行标签并跳过二级表头；保真检查要先解决首字母大写普通词、LaTeX 残留、中文数字三类误报。这些都不在本轮范围，没有动。
