# V7 · 多模态证据校验（不是检索）· 修复四轮收口（2026-12-26）

负责范围：**读数护栏对抗重放** + **LLM 选格层（D2 决策：规则选格之上加一层 LLM 选格）** +
**96 条留出上的选格评测（--dry 已跑，--live 待主控）**。不动检索通道；`verify.py` 本轮
**零改动**（读数护栏 `figure_readout_guard` 是上一轮已接线的成品，本轮只做对抗重放证明）。

## 1. 做了什么

| 项 | 文件 | 内容 |
|---|---|---|
| LLM 选格层（新） | `api/app/rag/cell_pick.py` | 规则层不确定性分析（与 `find_cell` 同源的打分中间量）→ 不确定才调一次 LLM（`module=cell_pick`，temperature=0，prompt_version=`cell_pick@v1`）从候选格挑选；结果标 `source=llm`；内容签名（sha256：提示词版本+问题+表头+候选格）进程内缓存 ≤512 条；LLM 不可用 / 调用失败 / 输出越界（行列不在候选里） / 答 none → 原样回退规则结果，`llm.fallback` 如实记原因 |
| 开关（新） | `api/app/config.py` | `cell_pick_llm: bool = False`（**默认关**：关 = `pick_from_table` 直接返回规则结果，行为与裸 `find_cell` 一致，零新增调用）；`.env.example` 加注释行 `# CELL_PICK_LLM=1`（V9 块之后） |
| 护栏对抗重放（新） | `api/tests/test_readout_guard_replay.py` + `api/tests/fixtures_v7_trap_replay.json` | 4 道陷阱题（goldset_core 的 figure_trap 同一批）4/4 命中 `readout_guardrail:1`、claim 降 `needs_check` 且 `unverified_readout` 精确；4 条对照（归档真答案重放 / 图注佐证 / 正文佐证 / 读数无交集）全部不触发 |
| 选格单测（新） | `api/tests/test_cell_pick.py` | 15 例：4 个不确定性信号、开关关不调用、确定路径不调用、LLM 生效与缓存、越界 / none / 不可用 / 调用异常四路回退、文本入口与 `find_cell` 逐字一致、非表格安全。全部 monkeypatch 桩（`cell_pick._call_llm` / `_llm_available`），**0 次真实 LLM 调用** |
| 评测（新） | `api/scripts/eval_cell_pick.py` | 96 条留出：规则 vs 规则+LLM 的 cell_exact、触发率（规则口径）、触发时延、翻桶（lifted/hurt/kept）、oracle 上限；`--dry` 桩三种（none/first/oracle，数字如实标合成），`--live` 真跑由主控执行 |
| 留出冻结副本 | 本目录 `holdout96/` | 三批金标原样拷入（划法见 §3） |

**不改动**：`verify.py`（本轮零编辑）、`sufficiency.py`、`answering/*`、`agents/*`、`memory/*`、
`claims/*`、`translate.py`、`parsing/tables.py`（cell_pick 只**读**它的打分内部量做分析，
不改规则行为）、全部 `tests/contract/golden/*.json`。

## 2. 读数护栏对抗重放（验收线「readout_guardrail 4/4」）

- **4/4 触发 + 降级**：`tests/test_readout_guard_replay.py::test_adversarial_traps_all_fire_and_downgrade`
  通过——Longformer 图1（0.62 秒）、UDL 图1.9（56 块，VLM 误读 vs 图注 42）、ELECTRA 图3
  （79.4 分）、BART 图2（5 种）。
- **对照 4 条不误报**：归档真答案（UDL 42 来自图注）重放不触发；图注佐证（42）不触发；
  正文佐证（0.62 在另一被引正文块）不触发；答案数字与读数无交集（10% vs 5）不触发。
- **机制核验**（验收目录 `trap_replay_provenance.json`）：同一对抗答案，读数里的合成数字
  去掉（用归档原文）→ 4/4 都不触发——触发确实由「未佐证读数数字」驱动，不是夹具凑出来的。
- **证据等级（如实）**：图块文本逐字取自 `data-real/scholar.db`（经 2026-12-24 全量轮归档
  anchors），逐字比对 0 mismatch；**合成读数 4 句**（串内自带「对抗重放合成读数」标注）与
  **对抗答案 / claim** 为合成。合成的原因：归档读数里没有阿拉伯数字（这正是 S7 复盘
  「重放 0 触发、不能证明护栏有效」的原因——诚实作答的模型根本没用读数）；对抗样例
  模拟「无视 figure_readout_note、把读数写进答案」的模型，这是护栏唯一能发挥作用的场景。

## 3. LLM 选格层评测（96 条留出；--dry 已跑，--live 待主控）

**留出划法（写明）**：`vfix-round1-20261225/g2_cell_anchor/holdout{1,2,3}` 三批共 **96 条**
（本目录 `holdout96/` 冻结副本）。构造口径见各文件 `selection` 字段：数值密集且此前未用过的
表，按 `sha1(paper_id:table_id)` 排序逐篇轮转取 32 张，**批次之间表 id 不重叠**（候选池互相
排除，含标注被拒的表），且各在规则层对应提交（aff54a9c / ee2314b4 / 31284077）冻结之后构造；
标注为**模型标注**（deepseek-v4.1-flash，非人工），期望格经 `parse_md_table` 逐字校验
（本脚本运行前再自检一遍：96/96 通过，剔除 0）。

**诚实性注记**：holdout1/2 在第三轮规则调参中被当开发集看过（HANDOFF-round3 §3 已登记），
对**规则层**是开发集数字；holdout3 在规则层定稿之后构造，对规则层仍是干净留出；
**LLM 选格层本轮未在任何条目上做提示词 / 参数调参**，96 条对 LLM 层均为首次使用——
但「规则+LLM − 规则」的增量归因受规则层污染影响，如实按此读数。

### 离线数字（--dry，合成桩，非 LLM 效果）

| 指标 | 数字 | 产物 |
|---|---|---|
| 规则层 cell_exact | **89/96 = 0.9271**（located 96/96） | `eval_cell_pick_dry_oracle.json` |
| 规则+LLM（oracle 作弊桩：候选含金标即选对） | 92/96 = 0.9583（lifted 3 / hurt 0 / kept_ok 18 / kept_wrong 2） | 同上 |
| 触发率（规则自报不确定） | **23/96 = 0.2396**（col_tie 4 / row_tie 16 / row_fallback 2 / no_match 1） | 同上 |
| 触发时候选含金标（机制上限） | 20/23 = 0.870 | 同上 |
| 触发时规则已对 | 18/23（LLM 层的可净增空间 = 2 条；上限 +3 因为 1 条规则对但格不在候选，已修：规则格现固定排候选首位） | 同上 |
| none 桩（LLM 全答「都不像」） | 89/96 = 0.9271（全部回退规则，hurt 0——回退保真验证） | `eval_cell_pick_dry_none.json` |
| 确定路径（73 条） | 零 LLM 调用（方针「不在无不确定性的路径上加调用」） | 两份产物 |

规则层 89/96 与第三轮 HANDOFF 的留出集数字（27/30/32，合计 89）**逐条复现**
（find_cell 直连口径；三批 located 均 32/32，weak_match 未触发），说明评测口径与
`eval_cell_anchor` 一致。

**待真跑（--live，主控执行；cd api 后）：**

```bash
TMPDIR=/d/传智杯/scholar-agent-perf-closeout/data-scratch/tmp TEMP=$TMPDIR TMP=$TMPDIR PYTHONDONTWRITEBYTECODE=1 \
  /d/传智杯/scholar-agent/api/.venv/Scripts/python.exe -X utf8 scripts/eval_cell_pick.py --live \
  --out ../docs/acceptance/vfix-round4-20261225/v7_multimodal/eval_cell_pick_live.json
```

live 数字读 `rule_plus_llm.cell_exact_acc`、`trigger.rate`、`llm.real_calls / cache_hits /
applied / fallback / latency_ms`（p50/p95 只在触发条目上统计）与 `flips`。真跑前须 `.env`
配好 LLM endpoint（脚本本身不读写 .env）。

## 4. 运行时挂接状态（缺口，如实）

`cell_pick` 的产品挂接点是 `agents/tools/impls.py::_align_dimension` 的 find_cell 调用处，
本轮 `agents/*` 冻结未接线——**运行时行为零变化**（开关默认关，也无处生效）。模块已按
「替换即用」准备好，主控解冻后一行替换：

```python
# impls.py::_align_dimension（现况 loc = find_cell(t_head, t_rows, _cell_terms(a), aspect=a, row_terms=_row_terms(a))）
from ...rag.cell_pick import pick_from_table
picked = pick_from_table(t_head, t_rows, a, cell_terms=_cell_terms(a), row_terms=_row_terms(a))
loc = picked["rule"]
if picked["final"]["source"] == "llm":
    f = picked["final"]
    loc = (f["row"], f["col"], f["cell_text"], f["row_text"])   # source=llm 才覆盖；越界已回退
# 如实留痕（可选）：cell_extra["cell_pick_source"] = picked["final"]["source"]
```

## 5. 验收线逐条判定（方针 V7 节末）

| 验收线 | 判定 | 依据 |
|---|---|---|
| `compare_cell_quote ≥0.8`（最新全量轮次） | **前轮已达标（0.90，vfix-round1 r3_compare）**，本轮未触碰该路径 | `docs/acceptance/vfix-round1-20261225/r3_compare_round2/eval_compare_cells.json` |
| `compare_gold_cell_acc ≥0.8` | **待真跑复核**（本轮未跑 compare 全量；规则选格 96 条 0.9271 为其上游口径） | 本轮 §3 |
| `figure_trap ==1.0` | **本轮证据：护栏对抗重放 4/4 触发 + 对照不误报（离线，合成读数标注如实）**；e2e 真跑（真实 LLM 答题）仍以全量轮为准 | `pytest_v7_multimodal.log` |
| 30 个表格 cell 金标：锚点精度 ≥0.90 | **规则层在 96 条留出上 0.9271（开发集数字，holdout1/2 被看过）**；干净留出口径是 holdout3 首测 23/32=0.719 **未达 ≥0.90（缺口保留）** | HANDOFF-round3 §4.1 + 本轮 §3 |
| 每个数值表格 claim 能解析到 cell+page+bbox | 前轮已接（`cell_row/cell_col/cell_text` + `block_ids`/`bbox` 随格下发），本轮未触碰 | `tests/test_table_cell_anchor.py` 44 例全过 |
| `readout_guardrail` 4/4 陷阱题触发、答案无未佐证读数 | **触发面达标（对抗重放 4/4）**；「答案无未佐证读数」在真跑全量轮（2026-12-24）已成立（uncorroborated=0），本轮无新增证据 | §2 |
| 不新增检索通道；recall/MRR 不变 | **达标（结构上）**：本轮零检索改动；`tests/test_retrieve_time_window.py` 等未动 | git diff |
| p50 延迟 +≤5% | **待真跑**：规则层零开销（纯规则分析 ~µs 级）；LLM 层只在触发条目上加一次调用（live 后由 `latency_ms` 量化；触发率 0.24 → 预期整答摊薄可控，但不预支数字） | §3 |
| UI 图证据卡 / cell 高亮（前端） | 本轮不涉及（`web/` 禁改），前轮状态不变 | — |

## 6. 缺口与风险（如实）

1. **G2 无偏 ≥0.90 仍未达**：规则层干净留出首测 23/32=0.719（缺口，round-3 已登记）。
   LLM 层的 dry-oracle 机制上限显示触发条目里 87% 金标在候选内——若 live 中 LLM 选格
   准确率接近该上限，总精度可到 ~0.958，但这**不是数字承诺**，以 live 为准。
2. **留出集污染**：三批对规则层都被看过（round-3 HANDOFF §7）；再要无偏数字需第四批
   （新论文重新标注）。LLM 层未调参、96 条首次使用，增量归因相对干净。
3. **运行时未接线**（§4）：本轮交付的是层 + 开关 + 评测；`_align_dimension` 接线待 agents/*
   解冻后一行替换。
4. **契约金样漂移（非本轮行为变更）**：`test_config_contract` 与 `test_import_surface_contract`
   当前红。归因：`config.json` 缺 2 个新字段——`cell_pick_llm`（本轮新增开关）与
   `claims_relation_llm`（并行会话）；`import_surface.json` 缺 `app.memory.graph` /
   `app.textutil` / 2 个字符串引用——全部来自并行会话的 memory/audit 新文件
   （`scripts/audit_memory_write.py`、`scripts/eval_memory_policy.py`、
   `tests/test_memory_conflict.py`），**本轮新文件贡献 0 条新链**（评测与测试全部用
   `from app.rag import cell_pick` 形式，`app.rag` 链已在钉住清单里）。收口时统一：
   `cd api && GOLDEN_REGEN=1 python -m pytest -q tests/contract/` 再人工 diff。
5. **并发会话**：本轮工作期间另一会话在改动 memory/claims 相关文件（00:07 仍在写
   `app/memory/graph.py`）；本文数字只覆盖 V7 范围，未触碰对方文件。
6. `row_tie` 触发占 16/23——行同分的破平目前靠 LLM 层；若 live 显示 LLM 在 row_tie 上
   不可靠，可考虑把「主体词总长破平」等规则信号并入不确定性权重（属调参，须在第四批
   留出上做，本轮不做）。

## 7. 本目录产物清单

| 文件 | 说明 |
|---|---|
| `SUMMARY.md` | 本文 |
| `holdout96/goldset_cell_anchor_holdout{1,2,3}.json` | 96 条留出冻结副本（划法见 §3） |
| `eval_cell_pick_dry_oracle.json` | dry·oracle 桩：规则 0.9271 → 规则+桩 0.9583，触发 23/96 |
| `eval_cell_pick_dry_none.json` | dry·none 桩：回退保真验证（89→89，hurt 0） |
| `eval_cell_pick_live.json` | **待主控真跑生成** |
| `pytest_v7_multimodal.log` | 72 passed（cell_pick 15 + readout_guard_replay 5 + table_cell_anchor 44 + figure_chunks 8） |
| `trap_replay_provenance.json` | 对抗重放夹具逐字溯源比对（0 mismatch） |
