# V4 · Agent 轨迹评测与自愈 —— 收口轮（2026-12-25/26，vfix-round4）

本轮是 V4 的**后端收口**：金标 v2（graph 家族按分发代码推导补全 + t24 勘误）、
`eval_trace.py` 并发跑批（`--workers`）、离线/桩模式（`--offline`，0 次真实
LLM/embedding）、串行 vs 并发逐任务一致性对比（`--diff`）。**真实 LLM 跑批未执行**
（按分工由主控统一真跑），全部「待真跑」项在 §6 给出可直接执行的命令行。

改动文件：`api/scripts/goldset_trace.json`（v2）、`api/scripts/verify_trace_goldset.py`、
`api/scripts/eval_trace.py`、`api/tests/test_eval_trace_parallel.py`（新增）。
无新增 settings 字段（`--workers`/`--offline`/`--diff` 均为脚本 CLI 参数，未动 config.py）。

## 1. 金标 v2：按分发代码推导补全（用户已拍板「补全」）

推导规则（`verify_trace_goldset.py::derive_code_scheduled_tools`，机械校验不靠人工记忆）：

- **kb_search**：主图拓扑存在字面边 `g.add_edge("graph_entry", "planner")`
  （`app/agents/graph.py build_graph()`）→ graph 走共享检索管线；planner 规则计划
  必产生检索步骤（`app/agents/nodes/planner.py _rule_steps`）；
- **代码调度工具**：AST 扫描 `app/agents/specialists/graph.py` 里
  `call_tool("graph", "<tool>", …)` **字面调用点**——`graph_build_node` 无条件调度
  `citation_graph` / `graph_metrics` / `graph_dynamics`；
- AST 只认字面参数：变量/表达式调用点不冒充机械推导（单测钉住）；
- 分发代码变了（新增/删除一处 call_tool 字面调用），推导集合随之变化，金标自检自动报差。

| 任务 | v1 expected_tools | v2 expected_tools（按代码推导） | 变更理由 |
|---|---|---|---|
| t21 | citation_graph, graph_metrics | **kb_search, citation_graph, graph_metrics, graph_dynamics** | graph_build 三工具无条件代码调度 + 共享检索管线；v1 粗粒度导致 kb_search/graph_dynamics 被误计 unnecessary（2026-12-24 基线的 unnecessary=0.25 主要即此） |
| t22 | citation_graph | 同上 | 同上（引用关系问题同走 graph_build 全套） |
| t23 | citation_graph, graph_dynamics | 同上 | v1 注「graph_dynamics 为模型可自主选工具」不准确：graph_build 节点**无条件**调用它；模型只是另外也能自主选（AUTONOMOUS_TOOLS） |
| t24 | extract_table（agent=reader） | **kb_search**（agent=reader 不变） | **勘误**：`tools/registry.py` extract_table `allowed_agents={"viz"}`，reader 白名单拿不到它；2026-12-24 基线把 t24 记为「recall 缺失、疑似基础设施抖动」——实为金标口径错误，非模型选错。v2 如实修正并在 expected_tools_evidence 里登记 |

每条变更任务的 `expected_tools_basis="按代码推导"` + `expected_tools_evidence`
（文件+函数依据）入册；其余任务 `basis` 留空（=v1 人工标注，annotators=1 如实不变）。
`verify_trace_goldset.py` 新增校验：basis 枚举、graph 家族必须按代码推导、
expected_tools 与 AST 推导集合相等、期望工具对该 Agent 白名单开放。

**对既有数字的影响（如实）**：2026-12-24 基线（F1=0.835 / unnecessary=0.25 /
recovery=0.833）是**金标 v1** 口径下的数字；v2 下真实跑批的基线需重测（§6 待真跑）。
本轮离线结构性跑批只验证 harness 与工具选择结构，不替代真实基线。

## 2. eval_trace 并发跑批（`--workers`）

- `--workers N`：0=min(8, CPU)（本机 16 核 → 8），1=串行，>1 线程池并发；
  rows **按金标顺序回填**（报告与串行逐字节同构，不依赖完成序）；
- **共享状态清点（并发不污染的依据，代码注释同步）**：
  - thread_id/conversation_id 每任务由 uuid 独立生成（`runner.run_stream`）——
    chat_threads / qa_logs / trace_events / checkpoints 按各自 thread_id 写，互不覆盖；
  - SQLite：WAL + busy_timeout=30s + `db._write_lock` 串行写（`app/db/_runtime.py`）；
    checkpoints 单连接 + `AsyncCheckpointSaver` 内锁（`app/agents/checkpointer.py`，
    P9 已实测 10 并发）；
  - LLM ping 缓存单飞锁（`app/llm/client.py`）；tool_cache 按 (工具, key) 落盘；
  - 串行/并发对比各用**独立干净语料副本**（`--fresh`），任务间写入（记忆抽取等）不串场；
- `--offline`：清空 LLM/重排凭据 + embedding off（同 tests/conftest.py 的凭据密闭
  手法，直接赋值防全局 env 泄漏）——0 次真实 LLM/embedding 调用，管线走规则规划 +
  抽取式降级；run 报告 `mode` 字段如实标注；
- `--diff 串行目录,并发目录`：逐任务归一化对比并写 `serial_parallel_diff.json`。

## 3. 串行 vs 并发逐任务一致性（离线 28 任务全量）

对比口径（如实标注，`eval_trace.py` 内注释同步）：Send 并行扇出的分支完成序、RRF
平分时融合序的 tie 翻转，使**事件流顺序**天然非确定（串行重跑两遍也一样）——这是
管线固有性质，不是并发污染。故判据为归一层：事件多集（剔时序字段与卡片内嵌
「· 123ms」、剔 uuid thread_id）+ final 核心字段 + claims 多集 + 工具步多集；
原始层顺序差异单独报告不判负。

| 对比 | 归一层一致 | 原始层仅顺序不同 | 说明 |
|---|---|---|---|
| offline_serial vs offline_parallel（各 28 任务，各自干净副本） | **28/28** | 5 个（t18/t19/t20/t22/t23） | 均为多分支任务（compare/graph），Send 扇出分支完成序 |
| offline_serial vs offline_serial_run2（串行重跑基线） | **28/28** | 6 个（t17/t18/t19/t21/t22/t23） | 同类顺序差异在串行内部也存在 → 证明非并发引入 |

聚合指标三方完全一致（串行 = 并发 = --fast 重放）：
tool P=0.918 / R=0.951 / **F1=0.934** / first-tool=0.893 / unnecessary=0.082 /
forbidden=0 / arg_accuracy=1.0 / recovery=0.5（离线口径，见 §4 注）。

产物：`serial_parallel_diff.json`（主对比）、`diff_serial_rerun/`（串行重跑基线）、
`offline_serial/`、`offline_parallel/`（含 `eval_trace_fast.json` 重放重算）、
`offline_serial_run2/`、两个 run.log。

## 4. 离线基线跑批（28 任务，0 次 LLM/embedding，如实标注口径）

| 项 | 串行（workers=1） | 并发（workers=8） |
|---|---|---|
| 任务采集 | 28/28 成功 | 28/28 成功 |
| 总耗时 wall_s | **5.5s** | **3.6s** |
| 每任务耗时 p50 / p95 | 0.1s / 0.5s | 0.5s / 1.8s（并发下每任务含排队） |

工具选择结构（离线）：graph 家族三任务 seen 恰为 v2 期望的四工具（4/4 命中）；
compare 族 kb_search×N + get_meta×每篇 + align_dimension（2/2）；viz 族
extract_table + chart_spec_builder（2/2）；reader 单跳族 kb_search（命中）。

**离线读数的口径限制（如实）**：
- recovery=0.5 是离线口径：t15 恰好因 BM25 零命中走了 re_retrieve→无证据拒答（凑巧
  达成 abstain，机理与真跑的域外识别不同）；t26/t27 的 fallback 期望按 rubric
  「有交付即算」计成恢复——离线并无外部工具参与；t11/t12/t13 抽取式照答了证据、未按
  期望拒答（拒答依赖 LLM/verifier，属真实跑批行为）；
- unnecessary=0.082 全部来自 t15（4 次 kb_search，离线无法识别域外）与 t26/t27
  （离线无 LLM 不能选外部工具）——均为 LLM 依赖行为，真跑数字待重测；
- 失败分类→恢复策略矩阵（按代码登记，非实测）：

| failure 事件 kind | 产生点 | recover 策略（recover 事件 kind→strategy→route） |
|---|---|---|
| retrieval_miss | nodes/verifier.py:166 | insufficient_evidence → re_retrieve → executor |
| tool_error | nodes/responder.py:410（llm_empty_response） | format_invalid → regen → responder |
| format_invalid | nodes/responder.py:463 | format_invalid → regen → responder |
| （状态级）tool_failure | 各 call_tool 失败汇入 failures | tool_failure → degrade → responder（抽取式降级） |
| verification_fail / budget_exceeded / abstain | **未发 failure 事件（缺口）**：budget_exhausted 只进 guardrails（react_budget_exhausted）；abstain 由 eval_trace 按 final.mode 判定，不作为失败事件 | — |

## 5. 验收线逐条对照（纵向拓展方针 V4 节末）

| 验收线 | 状态 | 证据 |
|---|---|---|
| 金标 25–30 条，verify_trace_goldset.py 全过 | **达标**（28 条，v2） | 本文 §1；`python scripts/verify_trace_goldset.py` 输出「金标自检通过：28 条任务」+ AST 推导行 |
| rubric 和标注口径入册 | **达标（本轮修订）** | v1 rubric 在 `docs/acceptance/v4-trace-20261224/SUMMARY.md §2`；v2 增补「按代码推导」口径（金标 note 字段 + 本文档 §1）；annotators=1 如实 |
| 基线报告（tool P/R/F1、first-tool、unnecessary、recovery、p50/p95 调用与耗时） | **离线达标；真实基线待真跑** | 离线数字见 §4；v1 金标真实基线见 `docs/acceptance/v4-trace-20261224/SUMMARY.md §3`（P=0.75/R=0.941/F1=0.835）；**v2 金标真实基线未跑** |
| 一个改进周期后 F1 +≥0.05 或无效调用 −≥20% | **上一轮已做且如实记「未达线」**（github_repro 描述单变量，F1 +0.007）；本轮**未追加第二个变量**（单变量纪律） | `docs/acceptance/v4-trace-20261224/SUMMARY.md §5`。本轮金标补全是**口径修正**（消除 graph 族误计），不是模型改进变量；其效果待真跑后计入下一轮基线对比 |
| eval_trace.py 单次 ≤10 分钟 | **离线达标**（5.5s）；真实跑批串行 28.1min（v1 实测）**超线** → 本轮 --workers 并发即为收敛手段：8 worker 理论下界≈最长任务 211s + LLM 竞争，预计 <10min，**待真跑实测** | §4 + v1 基线 28 任务耗时合计 1685.5s（28.1 min） |
| 可复现（缓存 trace 重算数字一致） | **达标** | --fast 重放重算与实跑指标逐项一致（offline_parallel live==fast 已核）；串/并/重跑三方归一层 28/28 |
| TracePanel 显示每轮工具统计；e2e 绿 | **上轮已交付前端**（TracePanel 工具统计条）；本轮未动 web/（分工约束），e2e 归前端收口 | `docs/acceptance/v4-trace-20261224/SUMMARY.md §1` |

## 6. 待真跑项（主控执行；命令行 cd api 后可直接执行）

```bash
# ① 真实 LLM 基线（金标 v2，含外部工具任务 t26/t27；--workers 8 并发）
SCHOLAR_REACT_EXTERNAL=1 python scripts/eval_trace.py --external --workers 8 \
  --fresh --out ../docs/acceptance/vfix-round4-20261225/v4_trace/live_v2_baseline

# ② 真实 LLM 串行对照（同一金标；验证真跑下串/并一致，--diff 只读缓存不调模型）
python scripts/eval_trace.py --external --workers 1 --fresh \
  --out ../docs/acceptance/vfix-round4-20261225/v4_trace/live_v2_serial
python scripts/eval_trace.py --diff \
  ../docs/acceptance/vfix-round4-20261225/v4_trace/live_v2_serial,\
../docs/acceptance/vfix-round4-20261225/v4_trace/live_v2_baseline \
  --out ../docs/acceptance/vfix-round4-20261225/v4_trace
# 注意：真跑 --diff 只能到「归一层工具步/调用结构一致」级别——LLM 规划的 query 文案
# 与调用次数本身有随机性，events_norm 不保证逐字节一致（口径已在脚本注释如实标注）

# ③ 重放重算（0 次 LLM，验收「可复现」）
python scripts/eval_trace.py --fast \
  --out ../docs/acceptance/vfix-round4-20261225/v4_trace/live_v2_baseline
```

真跑时验收点：wall_s（runs_meta 已记录）≤10min；v2 金标下的 tool P/R/F1、
unnecessary（graph 族不应再被金标粒度污染）、t24 首调用、t11-13/t15 拒答行为、
t26/t27 外部工具恢复。

## 7. 测试与缺口

- 测试：`api/tests/test_eval_trace_parallel.py` 新增 12 例 + 既有
  `test_trace_eval.py` / `test_trace_eval_events.py` 三文件合计
  **23 passed**（0.65s，0 次 LLM）；ruff 全绿
  （`scripts/eval_trace.py`、`scripts/verify_trace_goldset.py`、新测试文件）。
  覆盖：并发 rows 按金标序回填、并发与串行评测行逐项相等、Barrier 证明并发真发生、
  单任务失败不拖垮整轮、--diff 归一化口径（顺序/时序/uuid/内嵌耗时免疫，内容差异必抓）、
  真实金标结构校验全过、AST 推导规则（字面调用点/拓扑边/非字面不冒充）。
- 缺口（如实）：
  1. **v2 金标的真实 LLM 基线未跑**（分工约束）——§6 命令交主控；改进验收线
     「F1 +≥0.05 或无效调用 −≥20%」在 v2 口径下的读数需真跑后重算；
  2. `verification_fail` / `budget_exceeded` / `abstain` 三类失败事件未在管线里发
     （emit_failure 的 docstring 声明了但无产生点）——失败分类矩阵 3/6 类有实测事件，
     补齐属后续增量；
  3. 真跑下 LLM 规划的随机性使 `--diff` 只能验证结构层一致（调用集合/工具步/恢复
     结构），不能要求逐字节一致（离线规则路径已证 28/28）；
  4. 离线 recovery=0.5 的机理与真跑不同（§4 已逐条说明），不得作为恢复能力证据。
- 语料副本（各 `_corpus/`，共约 1.2GB）为跑批工作副本，验收后删除；重跑自动重建。
