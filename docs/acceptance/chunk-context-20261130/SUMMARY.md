# 阶段 2 · 分块上下文富化 —— 验收记录（2026-11-30，滚动更新）

> 产物：`miss_report.json`（2.0 误检诊断，`diagnose_misses.py` 对 fast 档 core_retrieval.detail）、
> `ab.json`（2.4 A/B，待跑）。

## 2.0 误检诊断（已跑，fast 档 14 条未命中）

| 归类 | 条数 | 含义 |
|---|---|---|
| drift（跑偏） | 11 | top 命中是同篇论文的别的章节（距金标块 >3 块序） |
| wording（措辞） | 2 | 金标块在索引里但排不上前 5 |
| granularity（粒度） | 1 | 命中块与金标块相邻（±1） |

**结论**：跑偏/措辞占多数 → 上下文前缀（2.3）值得试（进入 2.4 A/B）；
粒度 1/14 ≈ 7% < 30% → **2.5 父子块不触发**（计划触发条件）。

## 2.1-2.3 机制（代码 + 测试）

- **双索引并存**（计划单影子表不足以支撑 2.4 三变体「切配置不重建」，保守扩展为双影子）：
  `chunks.text_index/vec_ctx/chunks_fts_ctx`（title_section 档）+ `text_index_llm/vec_ctx_llm/chunks_fts_ctx_llm`（llm 档）；
  `chunk_context_mode: none|title_section|llm`（默认 none，零行为变化）。
  `index_chunks(..., with_context=True)` 一次把新旧两套都建好；查询侧按档位选表/列，缓存键含档位。
  验收：none 档影子表被清也不影响结果（等价性构造证明）；影子行数 == chunks 行数；迁移幂等。
- **层级章节路径** `hierarchical_path`（噪声 toc（作者行/arXiv 横幅）跳过、无归属条目跳过、缺 section_id 回退）：
  三种夹具单测（噪声 / 平铺 1 级 / 缺 id）。
- **上下文前缀** `build_index_text` + `chunk_context_llm`（≤40 词、temperature=0、关思考）+ **护栏**
  （句中数字/型号不在块文本 → 整句丢弃记 guard_dropped）+ `chunk_contexts` 表缓存（同 block_key 第二次零 LLM、
  断点续跑）；`reindex_chunks.py --with-context` 2 线程生成。
- 命中扩展字段：`section_hier`、`pages`（只增不改）。

## 2.4 A/B —— 已判定：**采纳 llm**（预注册规则 1 全中）

`ab.json`（`eval_chunk_ctx_ab.py` 按 eval-spec §6 规则给出，不经人解读）：

| 变体 | MRR@5 | 相对 legacy | 符号检验 p | recall@5 | 判定 |
|---|---|---|---|---|---|
| legacy | 0.587 | — | — | 0.789 | 基准 |
| ctx_title | 0.650 | +0.063 | 0.0639 | 0.831 | 达线（次选） |
| **ctx_llm** | **0.727** | **+0.140** | **0.0023** | **0.859** | **采纳**（gain≥0.03 ✓、p<0.10 ✓、召回不降 ✓） |

- 按类别：multi_hop 6/0/2（p=0.031）、formula 5/0/3、figure 2/0/14——多跳与公式受益最明显
  （上下文句/读法正是给「问法↔块文本」搭桥）。
- 辅题集（45 题关键词口径）：ctx_llm 5 胜、ctx_title 2 胜，同向。
- 样本：核心题库 71 条可检索题（69 题版 + 图/公式类并入本次对比）；种子与逐题排名在 ab.json。

**附注（如实）**：LLM 上下文句的诚实护栏丢弃率 738/3161 ≈ 23%（句含块外数字/型号整句丢弃，
这些块的 llm 档退化为 title 前缀）——护栏在位的代价，A/B 数字仍显著。

## 2.5 父子块：不触发（见 2.0 结论）。

## 2.6 切换上线

- `chunk_context_mode` 默认值已按 decision 设为 **llm**（config.py，注释含判定出处）；
- 开发库 `reindex_chunks.py --with-context` 重建（reindex_dev.log；contexts 有缓存，主要成本=三倍向量）；
- 生效注意：运行中的 API 需**重启**才切到新档（进程内版本号 + 120s 矩阵缓存；重启不由本工程代劳——
  开发服务器是用户进程）；证据快照已随收尾轮重新生成。

## 2.2 章节路径抽样目检（20 条，种子 7）

零噪声、层级正确（2 级为主、1 级回退 section_path、UDL 多级正常）：
`Gradients and initialization › Parameter initialization`、`Diffusion models › Training`、
`Loss functions › Example 3: multiclass classification`、`Transformers › Dot-product self-attention`、
`Deep learning and ethics › Responsible AI research as a collective action problem`、
`Normalizing flows`（1 级）、`E. Proof of Theorem 1`（附录 1 级）、`Bibliography` 等 20/20 干净。

## 2.7 延迟对比 —— **未过 5% 线（已知缺口 #7，不调阈值）**

| 指标 | before（none 档） | after（llm 档，两轮） | 差异 |
|---|---|---|---|
| hybrid_warm p50 | 8.4ms | 11.8ms / 11.5ms | +37~40% |
| rerank_20 p50 | 433.6ms | 926.0ms（fail=1）/ 772.7ms | +78~113% |

判定与分析（如实）：
- 线未过。hybrid_warm 的 +3~4ms 绝对值仍在 12ms 内，但超相对线——主因候选：llm 档
  FTS 评分面对更大 text_cjk（前缀+读法）、单样本 p50 在 10ms 量级本底噪声大。
- rerank_20 的输入构造未变（build_rerank_docs 逐字节一致），差异来自外部重排端点当轮
  变慢（首轮 fail=1、p95 2.1s），与分块上下文改动无因果；两轮均超线故如实记缺口。
- **不调阈值、不推翻 A/B 采纳**（预注册规则不含延迟项，事后加码即违反「不许事后找理由」）。
  跟进项：压缩 llm 档索引文本或评估延迟 vs 召回的折中，留待下轮。
