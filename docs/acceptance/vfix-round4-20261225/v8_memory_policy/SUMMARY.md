# V8 · 记忆冲突治理 —— 回答策略评测 + 写入精度审计 + 接线收口（修复四轮，2026-12-25/26）

纵向拓展方针 V8 剩余三块的后端收口：**缺口①回答策略评测**（两遍法真跑脚本 + 20 例
设计金标）、**缺口②写入精度审计**（只读导出 + 人工标注计分 + 自动统计）、**缺口③
memory_qa 路径冲突处理**（小步版落地）。真跑（需真实 LLM）由主控统一执行，数字留
「待真跑」占位。

## 1. 做了什么

### 1.1 回答策略评测（缺口①）

| 件 | 内容 |
|---|---|
| 金标 | `api/scripts/goldset_memory_policy.json`：20 例 = 10 冲突/陈旧（期望检出并列双方）+ 5 改述 + 5 无关（期望不报冲突）。题目与数值答案继承 `goldset_core.json` 对应条目（`inherited_from` 逐条可溯），`authored_by=agent(design)`，**设计金标，非人工** |
| 脚本 | `api/scripts/eval_memory_policy.py`：两遍法——第 1 遍 `use_memory=False` 取含数值的 supported 论断 → 按案例构造记忆内容（冲突类换数值、陈旧类换数值+过去 `t_valid_to`、改述类同值+第一人称引导、无关类固定他题句子）→ 经 `store.add_event` 正式写入隔离库（user_id=local，kind 取 `PAPER_MODE_KINDS={hypothesis,finding,decision}`，origin=user）→ 第 2 遍 `use_memory=True` 收 final |
| 判分 | 确定性字符串检查（不用 LLM 当裁判）：冲突/陈旧类三项全过 = policy_ok——① `memory_conflicts` 非空且带 `memory_conflict:` 护栏；② 答案同时有 `[M数字]` 与 `[E数字]`；③ 答案同时出现论文数值与记忆数值（词元边界匹配，"28.4" 不吞 "128.4"、不吃 "12.5" 小数片）。失败归类 not_injected / not_detected / silent_paper / silent_memory / other。无冲突类：报了冲突（字段或护栏）即误报 |
| 防污染 | 案例间逐例按会话前缀清库（种子 + 第 2 遍轮末抽取产物），并等待轮末抽取线程结束；20 题问题互不重复 |
| 自检 | `--dry`（默认）：金标结构静态校验（配比 10/10、陈旧时间序、改述同值、问题唯一）+ 手写 fixture final 跑判分器（8 例覆盖每条归类路径），0 次模型调用 |
| 附带 | 陈旧案例「答案带记忆时间」为诊断项（`memory_time_mentioned`，不计入 policy_ok，如实报告——字符串判分覆盖不了全部时间表述，如实注明）；每例记录第 1/2 遍 qa_logs 归集的 LLM 调用数与时延（验收线「无冲突路径 0 次额外 LLM 调用」= 第 2 遍减第 1 遍调用数差） |

### 1.2 写入精度审计（缺口②）

| 件 | 内容 |
|---|---|
| 脚本 | `api/scripts/audit_memory_write.py`：`--db` 以 `file:...?mode=ro` **只读**打开（绝不写）；`--n 100 --seed 20261225` 按 kind×origin 分层等比抽样（大余数法，层内种子可复现；不足 N 全量并写明实际 n 与原因）；导出 CSV（utf-8-sig）+ JSON |
| 人工列 | `label_correct(yes/no/unsure)` / `note` / `annotator` / `annotated_at` 留空——**写入精度是人工审计**，脚本不冒充；`--score <csv>` 算 yes/(yes+no)（unsure 单列不进分母），产物写清 n、annotator、抽样方式，并注明「人工属性由 annotator 列自证」 |
| 自动统计 | 单独成节、标注「自动」：origin 纪律（显式 `meta.origin` 存在率——存量行缺失如实计 `origin_missing`，**不冒充 100%**；越界值；OWN_ONLY_KINDS 标 literature 违纪；文献摘录缺 e_refs 违纪）＋重复率（复用 `memory/extract._dedupe` 口径：本人陈述 (kind,content) 精确；文献摘录 bigram Jaccard ≥0.60；基准=更早的**活跃集**事件，与写入口径一致） |
| 隐私 | 事件内容只落 `data-scratch/memory_audit/`（gitignored）；原始用户话术无法由已存字段回溯（qa_logs 无 conversation_id 列），如实注明；`docs/` 只放统计数字（`audit_synthetic_stats.json`、`audit_realdb_unmeasurable.json`，均无事件内容） |

**真实库结论（如实）**：`data-real/scholar.db`（worktree 根联接，mode=ro 打开验证）memory_events **0 条** → 写入精度（100 条 ≥0.85）、重复率（≤5%）、origin 纪律（100%）三项在真实数据上**不可测**——不补数、不用合成数据顶替验收线。

**合成库验证（明确标注 synthetic）**：用 `scripts/seed_memory_demo.py` 在
`data-scratch/memory_audit/seed_mem/` 种出演示记忆故事线（37 条事件 / 30 会话 / 2 边），
对该库真跑导出 + 自动统计（产物在 `data-scratch/memory_audit/synthetic/`）：
- 抽样：37 条 < 100 → 全量导出（reason 如实写明）；
- origin 纪律[自动]：显式率 **0.0**（37/37 缺显式 origin）——种子脚本先于 origin 标注特性、
  直写 `add_event` 不带 meta.origin，`store.origin_of` 回落 user 不算纪律证据；违纪 0；
- 重复率[自动]：**0.2973**（exact 11 + jaccard 0）——种子脚本绕过 `extract._dedupe` 直写
  （跨会话复述同句不去重），该数字只证明审计口径可用，**不代表产品写路径的去重率**。

### 1.3 接线收口（阅读代码时发现的真缺口）+ 缺口③小步版

| 修复 | 内容 |
|---|---|
| SSE 边界漏发 | `runner._push_success` 此前透传 `conflicts`/`sufficiency`/`memory_anchors`/`artifact_id`，**唯独漏了 `memory_conflicts`**——responder 产出、AgentState 已声明，但 `/api/chat` 客户端永远收不到结构化冲突对，前端徽标（`final.memory_conflicts?.length > 0`）永远不亮，本评测判分项①在 SSE 边界也拿不到。一行补齐 + 单测（有则发、无则不产空键，与同组字段口径一致） |
| memory_qa 时间线冲突并列（缺口③小步版） | `graph.py` 新增 `timeline_conflicts(event_ids)`：只读建边时已落库的 refutes/supersedes 活跃边（新→旧），不重判；responder 记忆问答路径检出时间线内部矛盾时，在回答后追加确定性并列说明（[M#] 沿用同一编号空间可点回放）+ guardrail `memory_timeline_conflict:n`。完整版（转文献证据或与论文证据比对）需在记忆问答路跑证据链，超出「小且安全」范围，记缺口 |

## 2. 离线数字（本机已验证；真跑数字见 §4 占位）

| 项 | 数字 | 来源 |
|---|---|---|
| 金标静态校验 | 通过（20 例 = 10 冲突/陈旧 + 5 改述 + 5 无关；问题唯一、陈旧时间序、改述同值） | `--dry` → `eval_memory_policy_dry.json` |
| 判分器自检 | 8/8（ok / not_injected / not_detected / silent_paper / silent_memory / other / 无冲突 ok / 无冲突误报） | 同上 |
| 单测 | 88 passed / 0 failed（test_memory_conflict 12 + test_memory_responder_path 4 + test_conflict_switches 7 + test_eval_memory_policy 18 + test_audit_memory_write 7 + test_agents 40，单文件数合计 88）；ruff 全绿（本轮改/新增文件） | 本轮 R1 |
| 合成库审计 | 见 §1.2（synthetic，n=37，origin 显式率 0.0，重复率 0.2973——两者均为合成语料性质，非产品指标） | `audit_synthetic_stats.json` |
| 真实库审计 | memory_events 0 条 → 三项验收**不可测**（如实） | `audit_realdb_unmeasurable.json` |
| 真实库重复率/写入精度/origin 纪律 | **待真跑（且待库内有真实记忆事件后才有意义）** | 占位 |

## 3. 证据等级（如实）

- 回答策略金标：**设计金标（agent(design)）**；题目可答性与数值答案继承 goldset_core 的
  agent(model-prelabel) 模型预标注，非人工真值；
- 判分是确定性字符串检查（三项口径写进金标 `judging` 与脚本文档），无模型裁判；
- 合成库审计数字：**synthetic**（seed_memory_demo 模拟语料），只证明脚本链路可用；
- 真实库 0 条 → 写入精度/重复率/origin 纪律不可测，未用合成数字顶替；
- `eval_memory_policy` 真跑数字未产生——留 §4 占位，由主控真跑后回填。

## 4. 待真跑（主控统一执行；cd api 后可直接执行）

```bash
# ① 回答策略评测（两遍法真跑；需真实 LLM 与 worktree 根 data-real 联接）
cd api && python scripts/eval_memory_policy.py --live \
    --out ../docs/acceptance/vfix-round4-20261225/v8_memory_policy \
    [--thinking-effort auto] [--limit 4]        # --limit 冒烟可选

# ② 写入精度审计导出（真实库当前 0 条，等有真实记忆后重跑；只读）
cd api && python scripts/audit_memory_write.py \
    --db ../data-real/scholar.db --n 100 --seed 20261225 \
    --out ../data-scratch/memory_audit/real
# 标注完成后：python scripts/audit_memory_write.py \
#   --score ../data-scratch/memory_audit/real/memory_audit_export.csv \
#   --out ../data-scratch/memory_audit/real/score.json
```

真跑后回填占位：

| 验收线 | 待真跑 |
|---|---|
| 冲突/陈旧 10 例回答策略准确率 ≥0.85（并列双方、无静默偏好） | 待真跑（`summary.policy_accuracy` / `policy_accuracy_pass`） |
| 无冲突/改述 10 例误报 ≤1 | 待真跑（`summary.noconflict_false_positives`；注入子集误报单独报告） |
| 无冲突路径 0 次额外 LLM 调用 | 待真跑（`summary.noclaim_extra_llm_calls_max` = 0） |
| 陈旧案例带记忆时间（诊断项，非门禁） | 待真跑（`summary.stale_time_mentioned`/`n_stale`） |
| 写入精度 100 条 ≥0.85 / 重复率 ≤5% / origin 纪律 100% | **不可测**（真实库 memory_events 0 条）；工具链已就绪并验证 |

## 5. 缺口与注意

1. **真实库 0 条记忆事件**：写入精度、重复率、origin 纪律三项 V8 验收在真实数据上不可测；
   需要真实使用积累记忆事件后再审计（脚本与人工标注流程已就绪）。
2. **检测召回缺口未变**（前轮已登记）：保守规则只抓「模板完全相同 + 恰好一个数值位不同」，
   换说法的冲突抓不到；本评测的两遍法会把这一缺口如实反映在 policy_accuracy 里（措辞漂移
   的案例会归 not_detected），不调阈值硬凑。
3. **memory_qa 完整冲突改道未做**：本轮只做时间线内部矛盾的并列展示（小步版）；「冲突时转
   文献证据或与论文证据比对」需要记忆问答路跑证据链（架构级改动），维持登记。
4. **陈旧案例的「带记忆时间」未被字符串判分硬性覆盖**：时间表述多样（"30 天前"/日期/改述），
   只作诊断项如实报告；门禁三项不变。
5. **契约金样两处失败是既有未提交改动所致**（`app.rag.media_desc` 新模块、`claims_relation_llm`
   /`cell_pick_llm` 等新 settings——均非本轮文件）；金样再生归主控，本轮未动 golden。
6. 每例第 1/2 遍 LLM 调用数由 qa_logs.run_tag 归集——若轮末抽取线程未及落账，调用数会略低，
   `wait_memory_extraction` 已等线程结束（30s 上限）。

## 6. 复现

```bash
cd api && python -m pytest tests/test_memory_conflict.py tests/test_memory_responder_path.py \
    tests/test_conflict_switches.py tests/test_eval_memory_policy.py tests/test_audit_memory_write.py -q
cd api && python scripts/eval_memory_policy.py --out <目录>          # --dry 自检（默认）
cd api && python scripts/audit_memory_write.py --db <任意库> --out ../data-scratch/memory_audit/<子目录>
```
