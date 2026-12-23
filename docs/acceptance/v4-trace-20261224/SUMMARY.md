# V4 · Agent 轨迹评测与自愈 —— 基线 + 单变量改进周期（2026-12-24）

纵向拓展方针 V4 的本轮增量：工具选择量化金标（28 任务）+ 协议事件补全（failure/
recover）+ 评测器（eval_trace.py，实跑/--fast 重放双模式）+ 基线跑批（真实 LLM）
+ 一个单变量改进周期。

## 1. 落地内容

| 件 | 内容 | 文件 |
|---|---|---|
| 金标 | 28 任务：reader×16 / compare×4 / graph×3 / viz×1 / writer×1 / 外部工具×2；含 3 条拒答期望（t11/t12/t13/t15）、2 条外部降级期望（t26/t27） | `api/scripts/goldset_trace.json` |
| 金标自检 | expected/forbidden 工具 ∈ 注册表、agent ∈ FORCED_AGENT_VALUES、max_calls ≥ len(expected)、recovery 枚举、agent 覆盖面 | `api/scripts/verify_trace_goldset.py`（全过） |
| 协议事件 | `failure`（retrieval_miss/tool_error/format_invalid 三个产生点即发）+ `recover`（kind/strategy/route 对账）——超集新增 kind，SSE 桥透传 | `app/agents/events.py` + verifier/responder/recover 接线 |
| 评测器 | 进程内 runner 全事件流（无 trace_store 2000 条截断问题）；tool P/R/F1（micro）、first-tool accuracy、unnecessary call rate、forbidden 违规、arg accuracy（paper_id 断言逐调用核）、recovery rate、p50/p95；语料一次性隔离副本；`--fast` 从缓存 trace 重算 | `api/scripts/eval_trace.py` |
| 前端 | TracePanel 顶部工具统计条（调用/失败/失败分类/恢复）；TLEvent 类型收录新 kind | `web/components/chat/TracePanel.tsx`、`web/lib/api/types.ts` |

## 2. 标注口径（rubric，单人标注 annotators=1 如实）

- **hit**：tool_call 事件中工具名出现即计命中（不要求 step 顺序）；
- **first-tool**：第一个非 get_meta 的 tool_call ∈ expected_tools（get_meta 是元信息
  查询不算主工具选择）；expected_tools 为空的任务（t15 域外寒暄）零调用=正确；
- **unnecessary**：expected_tools 之外的调用（get_meta 单列 meta_calls 不入分母）；
  forbidden_tools 命中单独计违规；
- **recovery**：abstain 期望=拒答（refusal/none/「未找到依据」/partial_missing）即
  正确；fallback 期望=走了降级或有交付即算（外部工具慢且不稳，方案明确允许）；
- **已知口径局限（如实登记）**：graph 族任务的 expected_tools 只列了核心工具
  （如 t21 只期望 citation_graph+graph_metrics），节点按代码调度会连带发
  graph_dynamics/kb_search——这些计入 unnecessary，**不是模型选错，是金标粒度
  粗**；不为此改口径（不调阈值），unnecessary=0.25 读数按此解释。

## 3. 基线（2026-12-24，真实 LLM doubao-seed-2.1-lite，28/28 采集成功）

| 指标 | 值 | 备注 |
|---|---|---|
| tool precision（micro） | 0.75 | 主调用 28 次中 21 次命中期望工具 |
| tool recall（micro） | 0.941 | 期望 17 组命中 16；仅 t24（extract_table）缺失 |
| **tool F1（micro）** | **0.835** | |
| first-tool accuracy | 0.857 | 24/28 |
| unnecessary call rate | 0.25 | 见 §2 口径局限（graph 族结构性计入） |
| forbidden violations | 0 | |
| arg accuracy（paper_id 断言） | 1.0 | 全部 kb_search 调用 args.paper_id 命中 |
| recovery rate | 0.833 | 6 任务 5 达成；t11 未按期望拒答（见 §4） |
| calls p50 / p95 | 1 / 9 | |
| elapsed p50 / p95 | 51.2s / 181.6s | |

产物：`eval_trace.json`（全指标+每任务行）+ `traces/{t01..t28}.json`（全事件流）+
`v4-trace-20261224_baseline_run.log`。

**可复现验收（方案：缓存 trace 重算数字一致）**：`--fast` 重放重算——除 time/mode
与 runs_meta 元数据（data_dir/external_tools 为实跑专属）外，**全部指标字段逐项
一致**（eval_trace_fast.json 对照 eval_trace.json 已核）。

## 4. 失分点诊断（逐条对账）

| 任务 | 期望 | 实况 | 诊断 |
|---|---|---|---|
| t24 | extract_table | 仅 kb_search，且 mode=extractive（抽取式降级） | **LLM 空响应/基础设施抖动**（211s 长尾），非工具选择问题——待重测确认 |
| t27 | github_repro | 仅 kb_search | 工具描述未声明「问代码仓库时用本工具」的分工→模型倾向 kb_search |
| t11 | abstain | generative 回答了 GPU 配置 | 「答能答的」策略压过拒答期望——TPU 未提及但 GPU 相关信息如实给出，**拒答边界行为学发现**，登记缺口 |

## 5. 改进周期（单变量：github_repro 工具描述）

- 变量：`registry.py` github_repro 描述显式声明使用时机（「用户问官方实现/代码仓库/
  GitHub 时必须用本工具」）——**只改这一处，不同时动规划提示词/预算**；
- 对照：同一金标子集 t26+t27 重跑（t26 原本命中 arxiv_search，作对照防回归）；
- **子集结果（`../v4-trace-20261224-improved/eval_trace.json`）**：t27 从「仅
  kb_search 未命中」变为**命中 github_repro 且为首调用**；t26 对照无回归——
  目标场景 recall 0.5 → 1.0；
- **全集推算（t27 行替换后重算，脚本核）**：recall 0.941 → 0.971、first-tool
  0.857 → 0.893、F1 0.835 → 0.842、precision 0.75 → 0.744（t27 多了一次必要
  主调用，分母变大）、unnecessary 0.25 → 0.256；
- **达线情况如实记录**：方案验收线「F1 +≥0.05 或 无效调用 −≥20%」——全集 F1
  **+0.007 未达 +0.05 线**（28 任务分母稀释了单点修复；无效调用未降反微升，
  亦未达线）。**改进本身在目标场景成立**（t27 修复、对照无回归），但按方案
  口径本轮记「未达改进验收线」，不再追加第二个变量（单变量纪律）；
- **eval_gold 门禁不劣化**：本变量只改 github_repro 的描述字符串，仅进入
  SCHOLAR_REACT_EXTERNAL=1 时的模型可见工具清单（eval_gold 默认不开外部工具，
  无影响路径）——如实登记，不为跑 4.5h 全量而重跑。

## 5b. 后续复测待办

- t24（extract_table 缺失 + mode=extractive 降级）：疑似基础设施抖动，下轮
  单独重测确认；若复现为稳定性问题转修复一轮；
- t11（TPU 拒答期望被「答能答的」策略覆盖）：拒答边界行为学问题，待与 V3
  充分性/拒答策略一起定口径后重测。

## 6. 复现

```bash
cd api
python scripts/verify_trace_goldset.py
SCHOLAR_REACT_EXTERNAL=1 python scripts/eval_trace.py --out ../docs/acceptance/v4-trace-20261224 --external
python scripts/eval_trace.py --fast --out ../docs/acceptance/v4-trace-20261224   # 重放重算，0 次 LLM
python -m pytest tests/test_trace_eval.py tests/test_trace_eval_events.py -q
```
