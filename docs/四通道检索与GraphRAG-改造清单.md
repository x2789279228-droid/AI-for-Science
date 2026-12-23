# 四通道检索与 GraphRAG 改造清单（2026-12-22）

> 背景：改造前只有「双通道 + 文档图」——检索 = BM25 + dense → RRF；图谱页只有论文节点和引用边。
> 本轮把检索扩成四通道（稀疏 / 稠密 / 图 / 视觉），并补上 GraphRAG 的三层资产
> （实体图、文献关系、实体社区与摘要）。**进检索链路的每个开关都要过预注册判定线才默认打开**，
> 不过线的如实记「已实现、默认关」。

## 一、结论先行

| 项 | 状态 | 一句话 |
|---|---|---|
| 通道 1 稀疏 | 维持 SQLite FTS5 BM25 | 学习型稀疏子路**未实现**：要等嵌入端点返回词权重；`SPARSE_NN_ENABLED` 只是预留位，置 1 无效果 |
| 通道 2 稠密 | 引擎已拆分，**文本引擎仍是方舟** | 文本引擎 `EMBEDDING_*` 与视觉引擎 `VISION_EMBEDDING_*` 分开；按论文记账（`embed_ledger`），换模型 = 改 `.env` + `backfill_embeddings.py --reembed`。硅基流动 `Pro/BAAI/bge-m3` 做过引擎 A/B：不过线，未切换（§五末） |
| 通道 3 图 | 资产已落库，检索开关默认关 | 实体图 / 文献关系 / 实体社区 + 摘要都在库里；块级 `kg_search` 与篇级 `kg_paper_prior` 四次 A/B 均不过线 |
| 通道 4 视觉 | 索引已建，检索开关默认关 | `media_vecs` 独立向量表 + 独立查询向量；A/B 不过线（图像向量的区分度不如文本描述） |
| 图谱页 | 新增「实体图」视图 | 工具条「引用图｜实体图」切换，默认引用图不变；实体模式 = 类型筛选 + 实体抽屉 |
| 评测 | 报告入册 | `docs/acceptance/channels-2026-12-22/`（4 次运行，结论一致） |

20 篇评测快照上的资产规模（LLM 二档 20/20 篇完成后）：**437 个实体**（种子词表 147 / 规则发现 137 / 模型抽取 153）、**7748 条边**、**8 个实体社区**、8 份社区摘要、691 条视觉向量（444 图 + 247 表）。

## 二、改造前的核实（为什么要做）

| 层 | 核实结果 |
|---|---|
| 文档图 | 属实：图不落库，按 `data_revision` 懒建 + 进程内缓存 |
| 实体图 | 没有：全库无文献级概念抽取；`entities` 表是记忆层的，与文献无关 |
| 社区摘要 | 「有生成器，没有资产」：`future.community_summary()` 每次现算、不落库、不可检索，划的是引用图社区 |
| 图检索通道 | 没有（`hybrid.py` 只融合 bm25 / dense）；项目曾删过引用图 PPR 检索（见 `docs/时序生态-改造清单.md`） |
| 视觉 | 代码在、默认没用：靠替换图块稠密向量混进通道 2，默认 `figure_vector_mode=desc` 走纯文本 |

## 三、预注册探针（隔离快照，只读）

| 探针 | 结果 | 对方案的影响 |
|---|---|---|
| (a) 13 道基线未命中题里，证据块含「查询可链接实体」的有几道 | 11 道能链接到实体、10 道经一跳可达证据块；但**金标块在该实体的提及块里排第 18–131** | 够条件做块级图通道（≥3），但预示「链接得到实体 ≠ 定位得到块」——后来 A/B 的失利正是这个机制 |
| (b) 规则抽取冒烟 | 602 个活跃候选；噪声样本：公式碎片（`DKL`）、训练步数型号（`ELECTRA-1.75M`）、作者名、领域缩写（`NLP`/`SOTA`） | 加了作者名过滤、停用词、变体合并；类型可信度在界面标「规则发现」 |
| (c) 多篇题的论文选择基线 | 核心金标里只有 3 道多篇题，`probe_doc_scope` 命中 5/6 | 现有金标评不了篇级扩展 → 另起草 `scripts/goldset_kg.json`（21 题，**未复核，不进 gates**） |
| (d) 通道全关基线 | recall@5 0.849 / MRR@5 0.660–0.662 | 与 12-21 口径一致；MRR 的 ±0.002 是嵌入接口的**逐次查询漂移**（同一进程共享查询向量后可消除） |
| (e) 视觉成本与区分度 | 218 次调用 0 失败，单图 p50 660 ms / p95 1033 ms；26 道图 / 表题里图像向量把金标排第 1 的 11 道，文本描述 21 道 | 图像向量明显弱于文本描述 → 视觉通道「只建索引、默认不开」 |
| (f) 文献关系密度 | 引用边 81、共引对 163（≥2 次的 117）、实体共享对 190 | 够建邻接索引，但不足以单独撑起检索 |

## 四、做了什么

### 段 1 · 引擎拆分与向量账本
- 配置拆成文本引擎（`EMBEDDING_*`）与视觉引擎（`VISION_EMBEDDING_*`，三项留空 = 逐项回退文本引擎，旧配置行为不变）；`_embed_texts(kind="vision")` 走视觉引擎。
- **向量账本** `embed_ledger(paper_id, col, model, dim, n, built_at)`：`dense_search` 对账本型号 ≠ 当前型号的论文跳过并告警（维度检查挡不住同维不同模型）；无账本的旧论文按维度兼容。`config.json` 金样 +12 字段。
- 重嵌：`scripts/backfill_embeddings.py --reembed`（按论文、可中断续跑、走限流退避；连带 `paper_vec`，新上传论文与库内论文在同一向量空间里比；记忆事件目前不存向量，不涉及）。选篇规则：账本型号 ≠ 当前引擎，**或**没有账本行但既有向量维度 ≠ 当前引擎维度（拆分前建的库换了一个不同维度的模型，旧向量一定不可用——当前维度取账本里同型号记录，没有就嵌一条探针，`engine_dim(probe=True)`，仅 CLI 用）；无账本且维度相同的旧论文不自动选（同维不同模型判定不了，`--paper` 显式指定）。换引擎**不自动**触发全库重嵌。去重阈值不随引擎重标：`calibrate_dedup.py` 本来就关着嵌入后端跑（指纹 / 标题分量），语义分量两侧同源。
- 验证：`tests/test_engine_split.py`（8 条）、`tests/test_engine_smoke.py`——现引擎行为逐项一致。

### 段 2 · 实体图与文献关系（`api/app/rag/kg/`）
- **一档规则**（零 LLM，确定性）：种子词表 + 缩写 / 型号名模式 + 括号别名 + 连字符术语；停用词、出现 ≥2 次、每篇上限；括号引文键与作者名排除。
- **二档 LLM**（每篇 1 次调用）：论文卡片 → `chat_json_validated` 出实体（含别名、描述）与类型化关系；prompt 在 `app/prompts/kg.yaml`（v1.0.1：名字逐字、每篇 ≤24 实体 / ≤16 关系，输出被截断的问题已修）。
- **接地**：LLM 给的名字 / 别名回到块文本做词边界匹配才算数，零提及实体丢弃并计数；关系边只留两端都接地的；每条边带证据块 `{chunk_id, paper_id, page}`。
- 表：`kg_entities` / `kg_mentions` / `kg_edges` / `kg_papers`（按论文的账本：卡片签名、prompt 版本、LLM 状态）；**文献关系** `graph_adj`（cites / cocites / shares_entities / same_community；`/api/graph/sky` 的分组逻辑抽成共享纯函数，行为不变）。
- 构建时机：解析完成、`index_tail` 完成、启动 drain（库里没图或有论文是 unavailable / error 时）、CLI `scripts/build_kg.py [--no-llm] [--summaries]`；删除论文级联清理 `kg_*` / `graph_adj` / `embed_ledger` / `media_vecs` 后全量重算。
- LLM 二档按「卡片签名 + prompt 版本」缓存，重算不重调。审计：`scripts/audit_kg_precision.py` 抽样打分。

### 段 3 · 实体社区与摘要
- Louvain（seed=42）划实体社区，门槛不足如实标 `insufficient`；label = 加权度 top-3 实体名（规则，立即可用）。
- 社区摘要走现有抗幻觉链（Evidence Pack → `[E#]` 强制引用 → `validate_citations` → `verify_claims` → 锚点），落 `kg_communities`（按成员集合签名，重算后签名不变不重生成）；`summary_status ∈ pending | done | unavailable | failed`，LLM 未配置时 `unavailable` 并带 guardrail。
- `survey()`「方法族」一节追加实体社区的**计算事实**（几个实体、涉及几篇、年份跨度）；LLM 写的摘要句子不进综述 prompt。

### 段 4 · 图通道与视觉通道接入融合（`hybrid.py`）
- 块级 `kg_search`：查询 → 别名最长匹配 → idf → 实体一跳（条件概率压 hub）→ 提及块；每条命中都是真实 chunk。
- 篇级 `kg_paper_prior`：种子论文沿各关系扩展出论文先验，接入 `probe_doc_scope`（仅隐式全库范围时生效）。
- 视觉：`media_vecs`（figure 用 DocIR 图片，table 按 bbox 用 PyMuPDF 裁页图，144 dpi），`figure_desc` 作业后 / CLI `scripts/backfill_visual_vecs.py` / 启动 drain 回填；`visual_search` 用视觉引擎把查询文本转向量，作用域内没有视觉块时直接返回空（不白花一次多模态调用）。
- 融合：通道列表参数化进 `rrf_fuse(channel_weights=…)`，返回值加 `kg_count` / `visual_count`；后置 boost / rescue 不动。**任一开关关 = 与现行为逐字节一致**（`channels == ["bm25","dense"]` 钉子不动）。

### 段 5 · 评测矩阵（预注册）
`scripts/eval_channels_ab.py`：base / kg_only / kg@{0.3,0.6,1.0} / kg_noexpand@0.6 / kg_nocomm@0.6 / visual@w / both@w；按题配对（复用 `eval_rerank_ab.paired_stats`）。

**判定线（不许事后改）**：MRR@5 或 recall@5 绝对提升 ≥0.03、recall@5 与 strict@5 不降、配对符号检验 p<0.05、p95 延迟 ≤ 基线 1.5 倍；开视觉通道后 `figure_trap` 必须保持 1.0。n=86 下 0.03 ≈ 2.6 题。

### 段 6 · 图谱页「引用图｜实体图」
- 工具条新增切换件（两种视图共用；默认引用图，**默认视图的其余部分不变**）。
- 实体模式：类型筛选行（方法 / 模型 / 数据集 / 任务 / 指标 / 其他，纯前端投影层过滤，不重发请求）占时间机的位置；图例与信息条换成实体图口径；实体抽屉 = 类型徽章 / 来源 / 社区 / 别名 / 社区摘要（`[E#]` 锚点）/ 出现论文（直达阅读器）/ 相邻实体（可点切换）/ 证据块（`?page=` 深链）。
- 画布复用同一个 G6 hook（第二个实例，容器只在实体模式挂载）。投影层做两件事，否则 150 个实体是一团黑线：
  - **骨干提取**：全量共现边 3372 条，画布只画「每个实体最强 3 条共现边的并集 + 全部类型化关系」（约 390 条），全量仍在接口与 JSON 导出里；加权度前 45 的实体常显标签。
  - **布局参数**：骨干图边少、带 hub，沿用引用图的 `linkDistance 130 / -400` 会把图摊到几千像素；实体图用 `30 / -60 / distanceMax 160 / edgeStrength 0.4`（引用图不传覆盖，行为不变）。
- 默认引用图视图：唯一可见变化是工具条多了「引用图｜实体图」两个按钮。

## 五、A/B 结果与判定

报告：`docs/acceptance/channels-2026-12-22/`。题库 86 题可评（`scripts/goldset_core.json`），全部在隔离副本上跑，未写 `data-real`。

| 配置 | recall@5 | strict@5 | MRR@5 | 胜/负 | p | p95 ms | 判定 |
|---|---|---|---|---|---|---|---|
| base | 0.849 | 0.849 | 0.660 | | | 52.3 | — |
| kg_only | 0.209 | 0.209 | 0.141 | 4/63 | 0.000 | 5.3 | 不采纳 |
| kg@0.3 | 0.814 | 0.814 | 0.596 | 3/16 | 0.004 | 51.4 | 不采纳 |
| kg@0.6 | 0.814 | 0.814 | 0.590 | 3/17 | 0.003 | 51.5 | 不采纳 |
| kg@1.0 | 0.814 | 0.814 | 0.581 | 5/21 | 0.003 | 55.4 | 不采纳 |
| visual@0.3 | 0.826 | 0.826 | 0.594 | 1/14 | 0.001 | 835.4 | 不采纳（含 p95 超 1.5×） |
| both@0.6 | 0.791 | 0.791 | 0.518 | 4/30 | 0.000 | 55.5 | 不采纳 |

（上表为第 3 次运行；`visual@0.3` 的 835 ms 是首轮冷启动含多模态查询向量，同轮 `visual@0.6/1.0` 已回到 ~51 ms。）

**运行记录**

| 次 | 实体图 | 说明 | 文件 |
|---|---|---|---|
| 1 | 405 实体（LLM 27），7 社区 | 预注册矩阵首跑 | `run1-channels_kg.md` |
| 2 | 365 实体（LLM 27），8 社区 | 规则档加作者名 / 领域缩写 / 变体合并过滤后重跑 | `run2-channels_full.md` |
| 3 | 同上 | 视觉向量回填后的终跑 | `run3-channels_final.md` |
| 4 | **437 实体（LLM 153），8 社区** | 发现前三次 LLM 二档只覆盖 3/20 篇后，在 20/20 篇补全的图上重跑图通道 | `run4-full-llm-graph-channel.md` |

第 4 次：kg@0.3 → recall@5 0.802 / MRR@5 0.594（2 胜 16 负，p=0.001），kg_only 0.244 / 0.162。**结论不变：不采纳。**

**为什么没用（诊断，不是猜）**
- 图通道给出的是第三张「粗票」：实体链接能找到实体，但金标块在该实体的提及块里排 18–131（探针 a），图票把词面 / 语义都强的块挤下去——典型是 2–3 题好转、15–22 题回退。
- kg_only 只在 13 道基线未命中题里救回 2 道；即使只做「救回式」融合，上限也只有 +0.023，低于 0.03 的线。
- 视觉通道：图像向量把金标排第 1 的比例（11/26）不到文本描述（21/26）的一半，作为第四票只会稀释。

**重新考虑采纳的条件**（任一）
1. 金标换成多篇 / 跨论文题为主（`goldset_kg.json` 复核后），篇级扩展有用武之地；
2. 块级图通道改成「实体 → 段落级定位」而不是「实体 → 全部提及块」（需要新的块排序信号，另立评测）；
3. 换文本引擎（BGE）后重跑矩阵——实体链接与稠密票都会变。

### 文本引擎 A/B（2026-12-22 晚：方舟 doubao-embedding-vision vs 硅基流动 Pro/BAAI/bge-m3）

预注册线（计划阶段写定，不许事后改）：BGE 的 recall@5 与 strict@5 ≥ 基线 −0.01、MRR@5 ≥ 基线 −0.02 → 采纳；否则先给数据再定。
做法：同一份 20 篇评测快照复制两份——A 原样（方舟，2048 维），B 用 BGE 重嵌（16,509 条向量，零失败，23 分钟）——各跑 86 题核心金标，按题配对。

| 口径 | A 方舟 | B BGE-M3 | Δ | 判定 |
|---|---|---|---|---|
| 检索层 recall@5 / strict@5 | 0.849 | 0.791 | −0.058 | **不过线**（线 −0.01） |
| 检索层 MRR@5 | 0.660 | 0.647 | −0.013 | 过线（线 −0.02） |
| 检索层 recall@10 | 0.895 | 0.884 | −0.011 | — |
| 线上口径：top-20 候选 → 重排 → recall@8 | 0.733 | 0.709 | −0.023 | **不过线** |
| 线上口径：MRR@8 | 0.408 | 0.406 | −0.001 | 持平 |

逐题：检索层 10 胜 16 负 60 平（p=0.33）；线上口径 13 胜 7 负 66 平（p=0.26）。两次都不显著，但方向一致——**BGE 不比方舟好**。

- 丢的主要是名次不是召回：A 在 top-5 而 B 不在的 7 题里，6 题只是掉到第 6–10 名（重排可救），掉出 top-10 的只有 1 道（`tb_scaling_nc`）；B 新进 top-5 的 2 道都是「向量维度」题（`sh_en_dmodel`、`par_dmodel`）。按类别：multi_hop recall@5 0.875 → 0.625、formula 1.0 → 0.875、table 1.0 → 0.833；paraphrase 的 MRR@5 反而 0.423 → 0.536（语义改写是 BGE 的强项）。
- 偏好提醒：检索层的 boost / rescue 与评测门禁都是在方舟向量下调的，对 A 有天然偏好；n=86 下这点无法消除。
- 线上口径的重排是智谱 `rerank`（`fuse` 节点同款：候选 ≤20 → 前 8），两边都零降级。顺带量到一件与引擎无关的事：**在这个简化口径里重排是减分的**——方舟侧不重排 recall@8 0.872 → 重排后 0.733（15 题的金标被挤出前 8，只从 9–20 名提进 3 题），BGE 侧 0.826 → 0.709。口径只拿原始问题检索，没有规划器的多步查询与图 / 表 / 公式兜底，不能直接当成线上结论；但现有门禁只测 `hybrid_search`（不执行重排），重排对召回的影响值得单独量一次。不在本轮。
- 结论：**不切换**。`.env` 里 BGE 三行已写好（注释状态）；要换 = 三行 + 一次 `--reembed`（开发库 25 篇约 30 分钟，且须与 API 重启配合：旧进程仍按方舟算查询向量）。
- 顺带暴露并修掉一个问题：`--reembed` 原先只认账本型号，而拆分前建的库没有账本——会一篇都不选。现在「无账本但向量维度 ≠ 当前引擎」也会选上（`engine_dim`，CLI 用 1 次探针定维度；`tests/test_engine_split.py` 8 条）。
- 硅基流动接口事实（官方文档 + 实测）：`POST https://api.siliconflow.cn/v1/embeddings`，OpenAI 兼容；`input` 单次 ≤32 条、单条 ≤8192 tokens（代码按 8 分批）；只返回稠密向量，没有词权重 → 稀疏子路仍无从做起；限流按账户分级（向量模型 RPM 2000–10000、TPM 50 万–1000 万）；1024 维、已 L2 归一化。证据：`docs/acceptance/channels-2026-12-22/engine-ab/`。

### 文本引擎 A/B 续（同日：硅基流动 Qwen/Qwen3-Embedding-8B）

同一套隔离副本 + 同一预注册线再试了唯一候选 Qwen3-Embedding-8B（4096 维、32k token、与 bge-m3 不同代；重嵌 16,509 条零失败，64 分钟）：

| 口径 | 方舟（同场基线） | Qwen3-8B | Δ | 判定 |
|---|---|---|---|---|
| 检索层 recall@5 / strict@5 | 0.860 | 0.814 | −0.046 | 不过（线 −0.01） |
| 检索层 MRR@5 | 0.662 | 0.632 | −0.030 | 不过（线 −0.02） |
| 重排后 recall@8 | 0.733 | 0.709 | −0.023 | 不过 |
| 重排后 MRR@8 | 0.407 | 0.411 | +0.003 | 持平（14 胜 13 负，p=1.0） |

检索层逐题 8 胜 17 负（p=0.11）。两个值得记的观察：① **候选池 recall@8 反而更高**（0.884 → 0.895）——Qwen 把金标捞进前 20 的能力不差，输在名次；compare 类 3 题全部命中（0.667 → 1.0），`figure_trap` 保持 1.0。② 方舟同场基线比昨日跑的 0.849 高 0.011——查询向量逐次漂移比之前记录的 ±0.002 更大，**引擎对照必须同场配对**，跨场比较 −0.01 量级的差异不可信。结论：**不采纳，保持方舟；模型试验到此为止**（按约定，两个不同代的专用模型都不过线，继续换模型是在花重新嵌的钱测同一把偏过的尺子）。证据：`docs/acceptance/channels-2026-12-22/engine-ab-qwen3/`。

### 重排模型 A/B（2026-12-23：智谱默认值 vs bge-reranker-v2-m3 / Pro / Qwen3-Reranker-8B）

接续 §五末的发现（重排在简化口径下丢金标），对重排环节做了完整的模型对比。方法：每嵌入轴只跑一次
`hybrid_search(top_k=20)` 并**快照候选池**，4 个重排器对**同一份候选列表**重排（方舟查询向量漂移不再污染配对）；
判定线沿用 0.03 口径（recall@8 或 MRR@8 提升 ≥0.03 且 recall@8 不降、p<0.05、p95 ≤1.5×、零降级）。

| 嵌入轴 | 不重排 | 智谱 `rerank`（在位） | bge-reranker-v2-m3 | Pro/BAAI（同底模） | Qwen3-Reranker-8B |
|---|---|---|---|---|---|
| 豆包 recall@8 / MRR@8 | 0.884 / 0.677 | 0.709 / 0.381 | **0.802 / 0.618** | 逐题同 bge | 0.872 / 0.695 |
| bge-m3 recall@8 / MRR@8 | 0.826 / 0.660 | 0.674 / 0.365 | **0.791 / 0.609** | 逐题同 bge | 0.826 / 0.671 |

- **在位的智谱重排器在主动破坏检索**：两轴都比不重排差 −0.17（p<0.001）——§五末的发现被配对统计坐实。
- **bge-reranker-v2-m3 通过全部预注册检查**（对基线 +0.093/+0.116 recall@8、+0.236/+0.243 MRR@8，p<0.001，
  p95 与智谱同档 ~460ms，零降级，双轴一致）→ **按判定线采纳**；Pro 版与免费版逐题完全相同，用免费档即可。
- **Qwen3-Reranker-8B 质量最优**（recall@8 追平不重排对照，47q 独立题集上 +0.015 MRR/+0.020 nDCG 为正），
  但 p95 ≈ 智谱 2.1 倍（1031/1450ms vs 491/523ms），**仅延迟一项不过线，不采纳**；在乎质量不在乎单题
  +0.4s 的话可手动切。
- 赢家输入开关补扫：`rerank_doc_context` 前缀对 bge **有效**（recall@8 +0.058，11-29 对智谱无效——模型×开关
  交互），但 p=0.30 未达开关纪律线（p<0.05），**不启用**；600 截断更差，维持 1200。
- 诚实边界：生产口径的候选池来自 planner 多面查询的并集，本试验用"原始问题单次检索"的池近似；zhipu 基线
  当日遭 429 限流一次（冷却后重跑干净）；方法论改进=池快照，已回写归档脚本。证据：
  `docs/acceptance/channels-2026-12-22/rerank-ab-20261223/`。
- **用户决定（2026-12-23）：启用重排多通道路由**——非深度思考问答走 bge 免费档（失败自动兜底 Pro 档，
  同底模应对免费档限流）；深度思考问答走 Qwen3-Reranker-8B（慢 ~2× 在思考链路可接受）。实现：
  `rerank_hits(thinking=…)` 通道路由 + fuse 节点把 `state.thinking`（UI 逐请求，进 checkpoint）传入；
  新配置 `RERANK_FALLBACK_MODEL` / `RERANK_THINKING_MODEL`（留空 = 单模型旧行为）；`.env` 已切换到
  硅基流动（智谱三行留注释回滚）。测试 `tests/test_rerank_routing.py`（6 条：思考路由 / 兜底 / 双失败
  降级 / 字段留空旧行为 / 显式 model 不路由 / dedup 等无思考语境走快通道）。

## 六、开关与配置（`.env.example` 有同款说明）

| 变量 | 默认 | 作用 |
|---|---|---|
| `KG_LLM_EXTRACT` | 1 | 实体图二档 LLM 抽取；0 = 纯规则词表 |
| `KG_SEARCH_ENABLED` | 0 | 图通道（块级）进 RRF |
| `KG_CHANNEL_WEIGHT` | 0.5 | 图通道在 RRF 里的权重 |
| `KG_PAPER_PRIOR_ENABLED` | 0 | 图通道（篇级）：论文先验收窄隐式全库范围 |
| `KG_EDGE_KINDS` | entity,cites,cocites,shares_entities,same_community | 篇级扩展沿哪些关系走 |
| `VISUAL_CHANNEL_ENABLED` | 0 | 视觉通道进 RRF；打开后入库自动回填视觉向量 |
| `VISUAL_CHANNEL_WEIGHT` | 0.5 | 视觉通道权重 |
| `VISUAL_SCOPE` | figure,table | 参与视觉索引的块类型（可加 formula） |
| `VISION_EMBEDDING_BASE_URL / API_KEY / MODEL` | 空 | 视觉引擎；空 = 回退 `EMBEDDING_*` |
| `SPARSE_NN_ENABLED` | 0 | **预留**，当前无实现 |

**文本 / 视觉引擎**：当前两者都是方舟 `doubao-embedding-vision`（`engines_differ()` 为假 = 旧的单引擎行为）。文本引擎换走时 `VISION_EMBEDDING_*` 必须显式配置——留空会逐项回退到文本引擎，纯文本模型嵌不了图像。

**首次部署注意**：图资产不受检索开关影响、始终构建。如果库里已有论文而从未跑过二档，第一次入库 / 删除（或启动 drain）会补跑 LLM 抽取（每篇 1 次）和社区摘要（每个新社区 1 次）。20 篇实测：抽取约 10 秒 / 篇，7 份社区摘要约 5 分钟。

## 七、接口

| 接口 | 说明 |
|---|---|
| `GET /api/kg?paper_ids=&top_n=&type=` | `{nodes, edges, communities, stats, types}`；节点按加权度取前 N（默认 150，1..1000）；`stats.built=false` 时如实返回空 |
| `GET /api/kg/entity/{id}` | 实体详情：论文、相邻实体、证据块、所在社区与摘要 |

详见 `docs/api.md`「实体图」。两者只读，`rev_key` 缓存 300 s，随 `data_revision` 失效。

## 八、如实交代

- **A/B 前三次的实体图是不完整的**：LLM 二档只覆盖 3/20 篇（27 个实体）。原因是最初构建时另外 17 篇没跑成二档，账本状态是 `off`。第 4 次在补全后的图上重跑，结论没变——但前三次报告里的「LLM 27」不能当成「LLM 二档的完整效果」。
- **规则档有噪声**：公式碎片、训练步数型号仍会漏进来；界面用「规则发现」标出来源，类型可信度有限。审计样本见 `scripts/kg_audit_sample.json`。
- **社区摘要是 LLM 生成的**：带 `[E#]` 锚点与 claim 校验，但校验不是保证；guardrails（`number_not_in_evidence`、`quote_unverified`）如实存库，摘要只用于展示，不进检索与综述 prompt。
- **`goldset_kg.json` 是草稿**：21 道多篇实体题由我起草，`reviewed_by` 留空；复核前不进任何 gate。
- **评测噪声**：嵌入接口的查询向量逐次漂移让 MRR@5 在 0.660–0.662 之间抖动；同一进程内共享查询向量后可消除，跨进程比较不要读小数点后第三位。
- **实体图画布是骨干视图**：不是全量边。
- **文本引擎没有换**：硅基流动 BGE-M3 的 A/B 不过线（§五末），`.env` 保持方舟；BGE 配置已验证可用，写在注释里。

## 九、文件清单

- 后端新增：`app/rag/kg/{lexicon,extract,llm_extract,store,litgraph,communities,summaries,build}.py`、`app/rag/indexing/{kg_channel,visual}.py`、`app/services/kg.py`、`app/prompts/kg.yaml`、`scripts/{build_kg,backfill_visual_vecs,eval_channels_ab,audit_kg_precision}.py`、`scripts/goldset_kg.json`
- 后端修改：`db/schema.py`（`embed_ledger`、6 张 `kg_*` / `graph_adj`、`media_vecs`）、`config.py`、`rag/indexing/{embeddings,dense,media,__init__,hybrid}.py`、`library/{pipeline,cleanup}.py`、`main.py`、`agents/insights/survey.py`、`api_routes/graph_routes.py`、`scripts/backfill_embeddings.py`
- 测试：`tests/test_kg_{extract,build,routes,summary,channel}.py`、`tests/test_engine_split.py`、`tests/test_visual_channel.py`、`tests/fixtures_kg.py`；金样 `ddl.json` / `config.json` / `routes.json` / `openapi.json`（`import_surface.json` 未变）
- 前端：`lib/api/kg.ts`（+ 桶导出与 api-surface 锁）、`features/graph/{kgProject,useKgData}.ts`、`components/graph/KgChrome.tsx`、`components/graph/GraphChrome.tsx`（公共工具条段 + 切换件）、`app/graph/page.tsx`、`features/graph/useGraphCanvas.ts`（标签直出 / 负社区号 / 布局覆盖，引用图路径不变）、`app/styles/pages/graph.css`
- e2e：`web/e2e/supplement.spec.ts` 54

## 十、验证记录（2026-12-22）

- 后端：`ruff check app/ tests/ scripts/` 通过；全量 `pytest` 1273 passed / 4 skipped（12 分 24 秒）——含重嵌选篇的两条新测试（其中「无账本旧库按维度选篇」一条在全量下暴露过精确断言的隔离性问题，已改为成员断言并复跑验证）；契约金样只含上述增量（`config.json` +12 字段、`ddl.json` +96 行、`routes.json` / `openapi.json` +2 GET，`import_surface.json` 未变）。
- 前端：`tsc --noEmit`、`next lint`、`vitest` 234 通过；对比度门禁 FAIL=0。
- 文本引擎 A/B：隔离副本重嵌（16,509 条零失败）→ 两侧各跑 86 题 → 配对；重排口径两侧各 86 次重排零降级。未写 `data-real` 与开发库 `data/`。
- 隔离栈实测（自有端口 13005 / 18100，未碰 `:3005` / `:8100`）：e2e 54 通过（默认视图 → 实体图 → 类型筛选与载荷逐一对齐 → 抽屉 → Esc → 切回且画布层数一致）；导入 PDF → 解析完成后自动重建、新论文进入账本；删除 → `kg_papers` / `kg_mentions` / 边证据 / `graph_adj` / `embed_ledger` / `media_vecs` 零残留；亮 / 暗截图见 `docs/acceptance/channels-2026-12-22/screens/`。

## 十一、下一步（需要你决定）

1. **文本引擎保持方舟**：BGE-M3 与 Qwen3-Embedding-8B 两个候选都不过预注册线（§五末），试验按约定终止。仍坚持要换哪个的话说一声——切 `.env` 三行 + 重嵌开发库（25 篇约 30–60 分钟）；需要先停 API，或接受重嵌期间 dense 缺席。下一个更值钱的课题是把「重排在丢金标」量清楚（§五末的简化口径里它丢的比换引擎多得多）。
2. **复核 `scripts/goldset_kg.json`**：多篇题金标定了，才能评篇级扩展。
3. 想自己体验图 / 视觉通道：把 `KG_SEARCH_ENABLED=1` 或 `VISUAL_CHANNEL_ENABLED=1` 打开即可，关掉即回现行为。
4. **重排模型切换待确认**：bge-reranker-v2-m3 过全部预注册检查（§五），切换 = `.env` RERANK_* 三行改指
   SiliconFlow（key 已在），重启 API 生效；等你确认。
5. **检索漏斗逐级归因（L2）**：门禁只测 hybrid_search、重排口径已量；还没量的是 planner 多查询 → 多面并集
   → dedup floor → 重排的真实链路（planner 有规则档可零费用确定性复现）。图通道"进池票 + 重排细分"的
   翻盘假设也只能在 L2 检验（kg@0.3 补测）。
