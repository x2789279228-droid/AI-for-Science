# V2 · 论断级证据图谱 —— 关系规则补全 + 惰性 LLM 关系档（vfix-round4 · 2026-12-26）

本轮范围：`relations.py` 的 supports / extends 保守确定性规则、惰性 LLM 关系档（默认关）、
金标 `goldset_relations.json` + 评测 `eval_relations.py`、压测 `bench_claims_10k.py`。
**不改** `verify.py` / `sufficiency.py` / `answering/*` / `memory/*`（并行任务所有）；
`rule_relation` 对 contradicts / replicates 的输出**一字未动**（既有调用方只取 contradicts
且带 `relation != "contradicts" → 忽略` 过滤，新关系不泄漏进冲突路径）。

## 1. 做了什么

| 件 | 内容 | 文件 |
|---|---|---|
| supports 规则 | 保守档，只接「原先判 None」的对。S1 `range_contains`（帧全同 + 一方点值另一方带连接词的区间、点值入界，conf 0.8）；S2 `granularity`（帧差一个限定词 + 双方单值、值差 ≤1% 相对或 ≤0.005 绝对——「约等于/不同粒度一致」，conf 0.7） | `app/rag/claims/relations.py` |
| extends 规则 | E1 `scope_extension`（帧真子集 + 数值全等或双方无数值 + 超集侧带扩展线索「也/同样/扩展到…」，conf 0.75）。限定词差一个**无线索**（「集成模型」）与值不同的「更大规模」对维持不判（既往刻意留给 LLM 档的模糊对） | 同上 |
| 防误报闸 | ① 正极性（否定阈值句不判）；② 同主体同指标（帧一方 ⊂ 另一方，base/large、GPT-3/GPT-4 双向不同永不命中）；③ 多出的词含评价词（「新最优成绩」）不判；④ 同帧约等对让位给冻结的 contradicts 契约（76.1% 对 76% 仍判 contradicts，不越权） | 同上 |
| 惰性 LLM 关系档 | `llm_relation_tier(pairs, use_llm=)`：只判规则 None 的候选对、批量（每批 ≤20 对）一次调用、按 claim 对缓存（text_norm 键、方向无关、FIFO 上限 4096）、输出 relation ∈ 五类 + 理由、`relation_source=llm`；LLM 不可用/解析失败/非法值 → 该对回退 None。**默认关**（`CLAIMS_RELATION_LLM=0`），问答链路（verify/sufficiency/responder/记忆冲突/落库）从不传 `use_llm`，零触发 | 同上 + `app/config.py` |
| 金标 | 48 对五分类：contradicts 12 / replicates 5 / none 19 / supports 7 / extends 5；27 条复用 goldset_conflicts.json 双评种子，其余模型构建合成对，来源逐条标注 | `api/scripts/goldset_relations.json` |
| 评测 | 规则档五分类 P/R/F1（按类型 + macro）+ `--with-llm` 可选 LLM 档（真跑由主控执行） | `api/scripts/eval_relations.py` |
| 压测 | 1 万合成 claim 关系判定：N² → 同主体 4-gram 粗筛 → 规则档；报告候选对数/耗时/分位/内存/命中分布 | `api/scripts/bench_claims_10k.py` |
| 单测 | 13 例：supports/extends 正例 + 易混负例（不同主体/指标、版本差异、条件不同、限定词无线索、否定、评价词）、冻结口径回归、LLM 档门控/批量/缓存/回退、落库路径零 LLM | `api/tests/test_claims_relations.py` |

新增 settings 字段：**`claims_relation_llm`（bool，默认 False）**——`.env.example` 已加注释行
（`# CLAIMS_RELATION_LLM=0`）。注意：该字段使 `tests/contract/golden/config.json` 需按既有流程
`GOLDEN_REGEN=1` 再生成（本轮按约束未动金样，见「交接给主控」）。

## 2. 数字（脚本产物，可直接复现）

### 2.1 规则档金标（eval_relations.json · 48 对）

| 关系 | P | R | F1 | gold / pred |
|---|---|---|---|---|
| supports | 1.0 | 0.714 | 0.833 | 7 / 5 |
| extends | 1.0 | 1.0 | 1.0 | 5 / 5 |
| contradicts | 0.917 | 0.917 | 0.917 | 12 / 12 |
| replicates | 1.0 | 0.4 | 0.571 | 5 / 2 |
| none | 0.792 | 1.0 | 0.884 | 19 / 24 |
| **整体** | — | — | **macro-F1 0.841**（accuracy 0.875） | 48 |

全部 4 处混淆都是**刻意保留的诚实漏报/已知碰撞**（金标 note 里逐条写明）：
- replicates×3（gr013–15 = cf19/20/142）：语序改述 difflib <0.90——规则档既有已知局限，
  正是 LLM 档目标场景；
- contradicts×1（gr010 = cf122）：限定词「发现准确率」破坏 frame 规则的 trailing 判定；
- supports×1（gr038）：「76.5% **与** 78.5% 之间」——区间连接词表不含「与」（防误报保守口径）；
- supports→contradicts×1（gr039）：同帧约等（76.1% 对 76%）——冻结的 contradicts 契约先行，
  本轮不可改。

### 2.2 1 万 claim 压测（bench_claims_10k.json · 全合成 · 种子 20261226）

- 构造：按（主体 16 × 数据集 10 × 指标 8 × 句型 6）分组生成 2–4 条组内变体（换值/改述/
  区间/扩展/跨主体干扰），**100% 合成**，无真实论文或回答数据；9,986 条唯一归一文本。
- 候选对策略：N² = 49,995,000 不可行 → 同主体粗筛（`memory/conflict._share_subject` 同口径：
  归一文本共享任一 4-gram；倒排索引 + 桶 >120 高频 gram 整桶跳过，IDF）→
  **候选 901,157 对**（−98.2%），粗筛 0.29s；跳过 428/7157 个 gram 桶。
- 规则判定：**197.99s 总耗时**（4,551 对/s）；**单对 p50 212.0µs / p95 332.6µs**（均值 218.8µs）。
- 峰值内存：**111.6MB**（粗筛索引 + 判定，tracemalloc 二遍法单独测，不影响计时遍）。
- 命中分布：none 891,229 / contradicts 8,094 / extends 660 / supports 936 / replicates 238
  （命中率 1.1%——高噪样本池下的真实分布；replicates 偏低如实反映 difflib<0.90 局限与
  高频桶跳过的代价）。

### 2.3 测试（原样数字）

- 新增 `tests/test_claims_relations.py`：**13 passed**。
- 回归合并跑（claims_relations + claims_graph + claims_writepath + claims_quotes +
  memory_conflict + verify_local_align + conflict_switches + verification_bus）：
  **112 passed, 1 warning**。
- `tests/test_sufficiency.py`：1 failed（`test_parse_unanswered_keeps_only_the_first_sentence_of_an_item`）
  ——**与本轮无关的既有失败**：该用例属于并行任务未提交的 `test_sufficiency.py`/`sufficiency.py`
  改动（parse_unanswered 纯文本解析，不经过 rule_relation；本轮未触碰这两个文件）。
- ruff：本轮全部触碰文件 `All checks passed!`。

## 3. 证据等级（如实标注）

- 金标 48 对是**模型标注/模型构建**：27 条复用 `goldset_conflicts.json` 双评种子
  （模型双评 raw_agreement=1.0，非人工），21 条为 GLM 构建的合成对（单标注、无人工复核、
  **无第二标注员**——不冒充双评）。supports/extends 规则参照这些对设计，**macro-F1 0.841
  是回归基线不是无偏验收数字**；压测 1 万条 claim 为合成数据。人工标注轮（方案 V2 的
  「100 条金标」验收）仍未做。
- 数字全部出自脚本产物，命令见 §5，可复现。

## 4. 验收线逐条（纵向拓展方针 V2 节末）

| 验收线 | 状态 | 说明 |
|---|---|---|
| 关系 macro-F1 ≥0.70 | **达标（弱证据）** | 0.841，但金标为模型自建合成对（§3），待人工金标复核 |
| 冲突 P/R ≥0.75/0.70 | **达标（弱证据）** | 本金标 contradicts P 0.917 / R 0.917；G1 既有金标口径未动（contradicts/replicates 输出冻结），数字应与 vfix-round1 一致 |
| 同一 claim 三问法 → 1 节点 3 证据；否定不合并 | **达标（沿用既有）** | test_upsert_three_paraphrases_one_node_three_evidence / test_negation_not_merged 等本轮回归通过，本轮未改该路径 |
| 1 万 claim 规模查询 p95 ≤300ms | **未做** | 本轮压的是**关系判定**（查询侧 API 压测沿用 v2-claims-20261224 缺口登记，需真实数据/服务起服务压） |
| 图谱页论断图视图 + e2e | 不在本轮 | 前端（web/）按约束未触碰；claims-graph.spec.ts 为并行任务产物 |
| pytest 绿 | **部分** | 本轮相关 112 passed；test_sufficiency 1 例既有失败（并行任务未提交改动，非本轮引入）；config 金样需再生成（见下） |
| ddl/routes/openapi 金样更新 | 不涉及 | 本轮无新表/新路由/新 schema |

## 5. 复现

```bash
cd api
# 规则档评测（0 次 LLM）：
python scripts/eval_relations.py --out ../docs/acceptance/vfix-round4-20261225/v2_relations/eval_relations.json
# 1 万 claim 关系压测（0 次 LLM，约 4 分钟）：
python scripts/bench_claims_10k.py --n 10000 --out ../docs/acceptance/vfix-round4-20261225/v2_relations/bench_claims_10k.json
# 单测：
python -m pytest tests/test_claims_relations.py tests/test_claims_graph.py -q
```

**待真跑（主控执行）**——LLM 关系档真跑命令行（cd api 后可直接执行；先置 `CLAIMS_RELATION_LLM=1`，
LLM 端点可用）：

```bash
cd api && CLAIMS_RELATION_LLM=1 python scripts/eval_relations.py --with-llm \
  --out ../docs/acceptance/vfix-round4-20261225/v2_relations/eval_relations_llm.json
```

开关没开时 `--with-llm` 如实记录 `gate_on=false`、0 次调用、LLM 档 = 规则档（已验证）。

## 6. 缺口（不冒充，如实登记）

1. **人工金标未做**：48 对是模型标注/合成对；方案 V2「100 条金标、关系 macro-F1 ≥0.70」
   的人工验收仍欠。
2. **单位换算仍是 contradicts 假阳性源**（如 110M 对 1.1 亿、3.5 天对 84 小时）：改它必改
   contradicts 输出（冻结约束），本轮未动；金标刻意未收 unit_equiv 对，G1 口径不受影响。
3. **LLM 档未真跑**：`--with-llm` 的真实 P/R 待主控执行（§5 命令）；LLM 档提示词为
   relations.py 内置版（未进 `app/prompts/*.yaml`——claims.yaml 正被并行任务改动，避免冲突；
   转正时随 prompts 目录版本化）。
4. **查询侧 1 万 claim p95 压测未做**（沿用既有缺口）：本轮压测覆盖关系判定侧。
5. **config 金样**：新增 `claims_relation_llm` 字段使 `tests/contract/golden/config.json`
   与代码不一致（本轮按约束未动金样）。主控需统一执行：
   `cd api && GOLDEN_REGEN=1 python -m pytest tests/contract/test_config_contract.py -q`
   再人工 diff 入库（工作树中该金样已有并行任务的同性质改动）。
6. **extends 的「值变化的更大规模」**（如「扩展到 100M 规模仍有效」）规则档不判（值位不同
   归 contradicts 管），语义判定在 LLM 档。

## 7. 交接给主控

- 新增 settings 字段：`claims_relation_llm`（默认 False，`.env.example` 注释行已加）。
- 待真跑命令见 §5；config 金样再生成见 §6.5。
- 触碰文件：`api/app/rag/claims/relations.py`、`api/app/config.py`、`.env.example`、
  新增 `api/scripts/goldset_relations.json`、`api/scripts/eval_relations.py`、
  `api/scripts/bench_claims_10k.py`、`api/tests/test_claims_relations.py`。
  `store.py` / `query.py` / `extract.py` 未改（规则档新关系经既有落库路径自动入
  claim_edges，relation_source=rule；落库路径零 LLM 调用，有测试钉住）。
