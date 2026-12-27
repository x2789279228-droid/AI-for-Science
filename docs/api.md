# API 一览（MVP）

Base URL：`http://localhost:8100`（`API_PORT` 可改）

## 文献

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/papers` | multipart 上传 PDF → 建 paper + 后台解析 job；文件完全相同时返回 `dedup=exact_file` 复用（hash 查重先于落盘；插入+去重在锁内串行） |
| POST | `/api/papers/batch` | 批量上传（≤20 文件）：逐文件独立处理返回 `results[]`，单个失败不影响其他 |
| GET | `/api/papers` | 列表；默认只回 `status='active'`（软归档过滤），`?include_archived=1` 全量；命中带 `dedup_alerts[]`（双向 pending，含 score/breakdown/方向）与旧口径 `dedup_alert` |
| GET | `/api/papers/{id}` | 详情（authors/abstract/venue/year/doi/meta_source 结构化元数据；BLOB 字段不出参） |
| PATCH | `/api/papers/{id}` | 重命名（同步 DocIR meta.title + family 重算） |
| DELETE | `/api/papers/{id}` | 硬删除级联：文件/DocIR/chunks/FTS/refs/双向预警/相关 diff/jobs/translations |
| POST | `/api/papers/{id}/restore` | 归档恢复 active |
| POST | `/api/papers/{id}/reparse` | 重新解析（已有进行中任务时 409；旧 chunks/references 由解析流程自清） |
| POST | `/api/papers/{id}/dedup-decision` | 去重三态决策 `{decision: cover|keep|coexist, target_id}`；软归档语义（cover=旧 archived+superseded_by→新；keep=新 archived；coexist=双方 active+family 关联）；幂等，响应带 `diff_available` |
| POST | `/api/papers/{id}/version-diff` | DiffLens `{base_id}`：启动差异任务；已有缓存返回 `cached=true` |
| GET | `/api/papers/{id}/version-diff?base_id=` | 差异结果缓存（sections 对齐/段落 diff/数值变化/LLM 要点） |
| GET | `/api/papers/{id}/docir?page=N` | DocIR JSON（blocks/toc/tables/figures/references）；字段口径见下方「DocIR 细粒度字段」 |
| GET | `/api/papers/{id}/pdf` | 原始 PDF 文件流（阅读器 PDF.js 渲染 + bbox 高亮的取件源；容器内宿主路径缺失时按 uploads/{paper_id}.pdf 幂等回退） |
| GET | `/api/papers/{id}/figure/{figure_id}` | 图注关联裁图（MinerU 解析产物 image_path；路径校验必须落在解析输出目录内） |
| GET | `/api/papers/{id}/search?q=&top_k=10` | 全文检索（FTS5 chunk 级，CJK bigram）：`{results:[{chunk_id,page,section_path,snippet,score,block_ids}]}`——snippet 为首个命中词 ±60 字符窗口纯文本（前端 `<mark>` 自渲染，防注入）；`block_ids[0]` 供跨页块级跳转；q<2 → 400，未解析 → 404，无命中空列表 |
| GET | `/api/families` | 族视图（union-find 传递闭包）：`[{family_id, canonical_id/canonical_title/canonical_version, pending_alerts, versions:[{id,title,version,status,page_count,pending_alerts}]}]`；versions 按版本号升序，archived 成员保留（前端折叠展示）；族边=确定性同源（arXiv 基/DOI）∪ 人工已决策对，pending 分数对不入边（防错配经闭包传播） |

**DocIR 细粒度字段**（文本细粒度修复后的增量契约，只增不减）：

- `toc[]`：`{level(1-3), title, page(0基), id("s{n}"), parent_id, appendix?}`——`id/parent_id`
  由 `backfill_sections` 入口统一派生（书签/字号树/标题平铺三条路径共享）；
- `blocks[]`：`{id, type(heading|paragraph|formula), text, latex, page, bbox(归一化),
  section_path, section_id, appendix?}`；VLM 通道块级 bbox 来自 PROMPT v2 grounding 标记
  （`<<bbox:x0,y0,x1,y1>>` 0-1000），解析失败回退全页占位并标 `bbox_estimated: true`
  （meta 记 `vlm_bbox_mode: grounding|placeholder`、`vlm_prompt`）；
- `tables[]`：`{id, page, bbox, markdown, headers?, rows?, title?(表题), number?(表号)}`；
  跨页续表按「相邻页+同列数+归一表头相同+前表近页底/后表近页顶」自动合并；
- `meta.raw_orders`（模块三）：`{"<0基页码>": [perm]}`——PyMuPDF 阅读顺序重排的真实置换
  （`perm[k]`=原始序第 k 块在重排后数组中的索引，仅记真正发生重排的页）；前端阅读顺序
  可视化三级还原：demo 素材 → 解析记录（红，真实）→ x0 启发（黄，标「模拟」）；
- `meta.quality`：`{text_coverage, toc_depth, heading_rate(toc→块命中率,剥编号口径),
  title_ok, formula_count, table_count, reference_parse_rate(title≥8字才计),
  scanned_ratio, overall}`——overall 权重：覆盖率 .35/层级 .10/heading 命中 .15/
  结构化 .20/文献 .10/title_ok .10；
- 元数据链：arXiv Atom（含 title）→ 首页正则/合成 DOI `10.48550/arXiv.<id>` →
  **Crossref 按题名兜底**（相似度 ≥0.6，meta_source 追加 `crossref`）→ LLM → 启发式
  （摘要支持 `Abstract—` 行内形式与书籍前言/Preface 首段）；stem 退化标题
  （`p_xxx/seg_xxx/fx_*`）由权威层 title 回填。

**抗幻觉修订口径**（verify.py 逐字修订）：

- **L2 逐 support**：每个 support 的 quote 对**它自己引用的证据**算覆盖率，全部 ≥0.85 才
  `verified`；claim 带 `quote_coverages[]` 数组，重抽回填到覆盖率最低的 support
  （旧实现只校验 support[0]，多支持时其余引文从不被检查）；
- **L4 unchecked**：`semantic_judge` 关闭 / LLM 不可用 / 判定失败 → 候选 claim 一律
  `semantic_status="unchecked"`（前端「语义未核」灰徽章）+ guardrail
  `semantic_judge_off`/`semantic_judge_skipped`——绿色「已验证」自此仅代表 L2/L3 通过；
- **support 原句块锚点**：responder 对每个 support 的 quote 在其引用 chunk 的 DocIR 块中
  定位来源块（归一化包含），命中写 `support.block_id / block_bbox`——前端红框优先块级
  （claim 原句级），缺失回退 chunk 级 E# 锚点；未命中不写字段（诚实）；
- **compare_table 格级**：cell 增 `eid`（Evidence Pack 内 E#，点击直通原文）与行级
  `conflict`（同维度 ≥2 格数字集合两两不相交 → ⚠ 冲突徽章，系统不裁决）；三条新
  guardrail：`compare_coverage_low:{f}/{t}`（命中率<50%）、`compare_conflict:{n}`、
  `compare_one_sided:{c}/{n}`（叙述 supports 未覆盖全部选文）；
- **评测口径**（eval_gold）：Recall@5 宽口径（gate）+ `strict_recall_at5`/`mrr_at5`（报告）；
  `anchor_precision`（claim 首 support 原句块定位且 quote 归一包含，≥0.7 gate，空 claims
  不再伪装 True）；**rubric8**（方案 §2.2 官方考点 8 问：作者机构/β1β2/GPU/BLEU/论证链/
  [11] 动态引用，≥0.75 gate）；**compare_ok**（v7+BERT 双篇 forced compare 端到端：表格
  rows≥2、覆盖≥0.5、格级 eid 覆盖≥0.6、supported≥0.8、P1/P2 标签、无单侧告警）；
  对比语料由 `scripts/fetch_corpus.py` 收录（BERT/PreLN/GPT-2 arXiv 三篇）+ `--snapshot`
  固化进 data-real（含 UDL）。

语义去重口径（9 层升级）：**blocking**（MinHash 32×4 LSH band ∪ family/arXiv 基/DOI 确定性
同源 ∪ 标题 token Jaccard≥0.6 ∪ 向量 cos≥0.85，候选外零特征成本）→ 加权精判（8 特征，
缺失按剩余权重归一化——缺失是「无证据」不是 0 分）：

```
score = Σ w_k·f_k / Σ w_k ，  w = {vector .30, title .20, author .10, minhash .20,
       rerank .10, ngram .05, containment .05, year .05}
```

- `vector`=标题+摘要 BGE-M3 余弦；`minhash`=正文 MinHash（boilerplate 滤除后）；
- `containment`=|A∩B|/min（版本演进 v1⊂v7 比 Jaccard 宽容）；`ngram`=字符 3-gram 余弦
  （摘要缺失时跳过，防与 title 同证据双计）；`rerank`=bge-reranker 成对精判（≤10 对/扫描）；
- **确定性同源（arXiv 基/DOI）直接抬到底线判定分 0.90**；
- **LLM 灰区复核**（默认开，`dedup_llm_judge`）：阈值下方一个 `dedup_gray_zone`(0.10) 带宽内
  的近失对、或过阈但正文指纹弱（minhash<0.5）的对，LLM 成对判断「同族/异族」并给理由——
  判同族+高置信 → 补警抬至阈值（breakdown 记 `llm` 分量）；判异族且无确定性同源 → 撤销预警；
  id 同源不受 veto，仅附注意见；
- `score ≥ dedup_threshold`（默认 0.85，见 `scripts/calibrate_dedup.py` 校准表：难负例
  P/R/F1 + 分量消融 + LR 学习权重对照）落 `dedup_alerts`，双向对称补警（TOCTOU 防线）；
  breakdown 分量键：`title/vector/author/minhash/containment/ngram/rerank/llm/year` +
  旗标 `same_arxiv_id/same_family/same_doi/reverse`。

## 任务

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/jobs/{id}` | 解析进度：status(queued/running/cancel_requested/done/error/cancelled) + progress(0~1) + message |
| POST | `/api/jobs/{id}/cancel` | 协作式取消：阶段边界终止；MinerU 子进程 terminate；终态 `cancelled` |

## 问答（SSE）

```http
POST /api/chat
Content-Type: application/json
{"question": "...", "paper_ids": ["p_xxx"], "agent": "auto", "conversation_id": "", "doc_mode": "paper"}
# paper_ids 缺省 = 全库 active（按 doc_mode 过滤；>8 篇截断为前 8 并发 guardrail:paper_cap 事件）
# agent: 专业模式 auto|reader|compare|graph|writer|viz；普通模式 auto|reader|compare|viz
# doc_mode: paper（学术文献）| general（普通文档）——混选两类文档 400；空问题（空白）400
#   （空输入不进执行链、不产生失败轨迹；agent 超出模式白名单同样 400）
# eval_run（可选，默认 false）：评测/跑批请求——artifacts 照写、证据清单照发，但 claims 不入 V2 图谱
#   （显式标记，不靠 thread_id 前缀猜；修复一轮 F5）
```

事件流（协议 v1.1，向后兼容；`trace` 起为节点卡时间线，`plan/tool_call/tool_result/evidence/verifier` 为 Trace 增量）：

```
event: trace*      → {"node": "...", "status": "live|done", ...}              节点卡片（live）
event: plan        → {"steps": [...]}                                         Planner 检索面规划
event: tool_call / tool_result → {...}                                        工具调用时间线
event: retrieval   → {"channels": ["bm25"(,"dense")], "hits": [...]}          检索通道与命中
event: evidence    → {...}                                                    Evidence Pack [E#] 编号下发
event: delta       → {"text": "增量token"}                                    仅生成式模式
event: verifier    → {"claims": [...]}                                        L1-L4 校验过程
event: artifact    → {"type": "compare_table"|"chart_spec"|"citation_graph"|"outline", ...}
                                                                              Agent 专属产物
event: guardrail   → {"message", "kind"}                                      护栏事件（选文超 8 篇/单侧覆盖等）
event: final       → {"answer", "claims":[{text,status,support[],anchors[]}],  溯源结果（ClaimTrace 四态
                      "mode": "generative"|"extractive", "guardrails": [...],   supported/needs_check/unsupported/
                      "trace": [...], "anchors": {...}, "resumable": bool}      absent（诚实缺失声明，不计失败；
                                                                                修复四轮收口起含其展开句「证据片段仅围绕 A、B
                                                                                展开」——对侧无该维度证据时的固定写法）；
                                                                                anchors: E#→{page(1基),bbox,block_ids}}
event: done        → {}
```

- 引用格式 **`[E#]`**（Evidence Pack 显式编号，多论文自动分配 P1/P2 代号）；引用后验校验失败会剔除无效锚点并记 guardrail
- `final` 的**超集字段**（旧调用方可忽略，不出现即表示本次没有）：`artifact_id`（V1 证据清单，`VERIFICATION_MANIFEST=0` 时不发）；
  `conflicts` / `sufficiency`（V3，开关 `ANSWER_CONFLICT_DETECT`）；`memory_conflicts`（V8，开关 `MEMORY_CONFLICT_DETECT`，修复四轮起默认开）。
  对应护栏字符串：`answer_conflict:n`、`memory_conflict:n`、`readout_guardrail:n`（V7）、`number_not_in_evidence`
- `mode=extractive`：无可用 LLM 时降级为原文摘录（逐句仍挂锚点）
- 断点续跑：仅**真实可恢复中断**（图级异常且 checkpoint 已落盘）标 `final.resumable=true`，
  `POST /api/chat/{thread_id}/resume` 从 checkpoint 续跑（SSE 同协议）；健康报告将其单列为
  「可恢复中断」（不计可靠性失败）；用户输入错误（空问题/混选/agent 越界）入口即 400，不产生轨迹
- LLM 调用自带瞬时故障重试（429/5xx/网络异常，退避 1s/3s；`qa_logs.guardrail=llm_retry:n` 可审计）

## 会话线程 / Trace 回放

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/threads?conversation_id=` | 会话线程列表（chat_threads 账本，status: running/done/failed） |
| GET | `/api/threads/{thread_id}` | 线程详情（question/answer/error/resume_attempts） |
| POST | `/api/chat/{thread_id}/resume` | 断点续跑：从最近 checkpoint 续跑（SSE 事件流同 /api/chat） |
| GET | `/api/qa/{trace_id}` | 回放一次问答的完整事件流（trace_id = thread_id；trace_events 落盘，含断点续跑并入的事件） |

## 透明度 / 健康 / 限流（Round4 横切）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/audit/prompts?limit=50` | 调用日志（模块/模型/token/耗时/guardrail）+ 系统状态 |
| GET | `/api/health` | LLM 连通性（真实 ping）/ Dense 开关 / 论文数 |
| GET | `/api/health-report` | 健康评分卡（只读聚合 + 当日快照 upsert；2026-12-22 口径修订）：7 个固定权重子分（可靠性 20 / 回答可信 20 / 弃权质量 10 / 检索 15 / 解析 15 / 性能 10 / 数据卫生 10）；仅统计最近 7 天本机运行轨迹（排除 kappa_/gold_/bench_/e2e_ 等评测前缀），样本 <30 不出总分。**可靠性** = min(问答成功率, 任务成功率)，分单位不混加；失败线程是否「可恢复中断」（`samples.resumable`）以**最后一个** final 的 `resumable` 为准——恢复重试耗尽（`resume_exhausted`）计入失败。**弃权质量 / 检索质量只吃离线金标**（`core_answer.abstain_rule_rates.abstain_ood/abstain_in_corpus` 取弱者，优先核心题库 `recall_at5`），自检 verifier 通过率降为 `scores.retrieval.raw.self_check`；运行时拒答不进任何分母，只披露 `samples.refusals / refusal_rate / answer_rate`。**回答可信** = supported / 判定论断；`semantic_status=unchecked`（L4 缺席）的论断状态不变，占比在 `trace.unchecked_ratio` 披露。**解析** = 页数加权质量 × 解析成功率，质量元数据覆盖率只披露；解析失败不再在数据卫生重复扣。**性能** = SLO 达标率 `0.5·P(整轮≤20s) + 0.5·P(≤60s)`（`qa_perf.slo_ms / attainment`），p50/p95 只作明细。缺测按 0 计不重归一化，`coverage`（观测到的权重占比）/ `q_obs` / `sensitivity`（±5% 权重扰动的最大偏移）如实披露。**金标选择**按文件内 `time` 排序：门禁取最新全量轮次（`profile≠fast` 且 `generative` 非空），检索 / 弃权各取拥有该指标的最新轮次；`offline.validation ∈ full|partial|none`。**封顶取最小值**并逐条列入 `caps`：全量 gates 未全过 0.90 / 只有窄口径轮次 0.90 / 无金标 0.75 / 回答可信 <0.70 → 0.80 / `abstain_in_corpus` <0.80 → 0.85 / unchecked 占比 >0.20 → 0.90；窗口内或金标出现非法引用 → `greyed=true`、不出总分。`alerts` 只标警不改数（回归 / 回答可信低于底线 / 拒答率 >50% / 金标过期 >30 天）。**`history`**（近 30 天 `health_snapshots`，样本不足 / 置灰的日子 total 为空）与 **`change`**（最近一条有总分的快照 vs ≥7 天前最近一条，跌幅 >0.05 标 `regression` 并按 权重×Δ值 归因）。Round6-P1 增量保留：`calibration`（judge-only/pipeline 双 κ + n + bootstrap 95%CI + 「非独立人工标注」口径声明，动态读 scripts/kappa_report.json，无报告如实标「未评测」）、`trend`（近 6 轮金标 recall/hall/anchor + `scope`）、`retrieval_health`（dense 向量覆盖率——BM25 纯中文零召回，dense 是中文检索唯一通道，<95% 标 unhealthy）、`qa_perf.by_mode`（专业/普通文档延迟分列 p50/p95）。工程快照（pytest/e2e）由前端单独展示，不计分 |
| GET | `/api/metrics` | 运行指标：请求计数（总数/状态码/限流命中/in-flight）+ LLM 聚合（qa_logs：调用数/token/平均时延）+ 任务/翻译计数 + 进程 RSS/CPU |

**Request-ID**：所有响应回写 `X-Request-Id`（透传调用方值或自动生成 12 位 hex），与日志绑定。

**限流（匿名多用户口径）**：重端点 POST（chat/上传/翻译/copilot/discover/graph/recommend 等）
按 `X-User-Id`（无则 client host）分桶令牌桶限流，默认 30 次/分/用户（`RATE_LIMIT_PER_MIN`，
0=关闭）；超限 `429` + `Retry-After` + `X-RateLimit-Limit/Remaining` 头。单机单进程口径——
比赛演示档滥用防护，**非多租户鉴权**（无登录/租户隔离，如实注明）。

## 翻译与导出（模块三）

- `POST /api/papers/{id}/translate` — SSE 块级翻译。body：`{lang?, target_lang?: zh|en, source_lang?: auto|zh|en, mode?: academic|literal, page?, section?, block_ids?, include_extras?}`（include_extras=表格 markdown+图注；缓存键 `target_lang|mode`，legacy `zh` 行兼容命中）
- `GET /api/papers/{id}/translation?lang=&mode=` — 缓存译文（复合键优先，zh|academic 回退 legacy）；只返回 `src_hash` 与当前 DocIR 一致的译文——源文本被修复 / 重解析后的旧译文不下发，界面暂显原文
- `POST /api/translate/selection` — 划词翻译 `{text, context?, target_lang?, mode?}`
- `GET /api/papers/{id}/export?fmt=pdf|md|html&target_lang=&mode=&layout=overlay|bilingual&view=mono|bilingual` — 译文导出（PDF 原位替换/双语交替；响应头 X-Export-Pages/Replaced/Overflow）；与 `/translation` 同口径：只使用 `src_hash` 与当前 DocIR 一致的译文——MD/HTML 过期块回落原文，PDF 全部过期时 400（`no_translations`，提示先重译）
- Agent 工具 `translate_block` — 同口径：读回译文时按当前 DocIR 的 `src_hash` 过滤，源文本变更后的旧译文不回放；DocIR 缺失时返回 `translation: null` 不抛异常
- `GET|POST /api/terminology`、`DELETE /api/terminology/{term}` — 术语表 CRUD
- `GET /api/terminology/export`、`POST /api/terminology/import` — 术语表 CSV 导入导出

## 检索 / 追踪 / 推荐（模块四）

- `POST /api/discover` — 方向一句话 SSE 自动闭环：LLM 抽英文检索词 → arXiv 检索 →（`auto:true` 时）自动下载 top1 → 等解析 → hybrid_search 出证据；事件 `status/discover_results/final/error/done`
- `POST /api/discover/search` — 多源检索 SSE。入口四选一：`{query}`（arXiv+S2+OpenAlex 去重）/ `{title|doi|arxiv_id}`（精确解析）/ `{references_text}`（BibTeX/RIS/纯文本 → S2 batch 补全）
- `POST /api/discover/download` — `{arxiv_id}` 或 `{pdf_url}` 二选一下载入库（`%PDF-` 魔数校验，arxiv 主源 + export 备源）
- `GET /api/discover/repro?title=` — GitHub 复现风险分懒加载（启发式，不代表代码可复现）：`repro_score = 0.4×stars 档位（≥1000/≥100/≥10）+ 0.4×活跃度（pushed_at ≤90/≤365 天）+ 0.2×许可证（MIT/Apache-2.0/BSD）`，见 `api/app/agents/tools/impls.py:629-642`；在推荐总分中只占 0.15（`api/app/agents/recommend.py`）
- `GET /api/sandbox/figure/{name}` — matplotlib 沙箱产物（文件名白名单防路径穿越）
- `GET /api/papers/{id}/ref-quality` — 参考文献含金量（实质/背景/凑数 + 引用句明细；无引用句条目不出现=中性态）。
  支持四种正文引用样式映射：数字 `[n]`、分组 `[n, m]`、字母键 `[DGM06]`、author-year `(Surname et al., 2019)`；
  响应含 `mention_count`、`coverage`（有引用句条目/真实 references 数）、`covered_refs/total_refs`、`class_stat`
  与 `guardrails`（LLM 分批增强失败的批次如实标注）。
- `GET|POST /api/tracking/subscriptions`、`DELETE /api/tracking/subscriptions/{id}` — 订阅 CRUD（keyword/author/category）
- `POST /api/tracking/refresh` — 手动刷新（Sickle OAI 主通道/Atom 回退；返回通道与新增/去重计数）
- `GET /api/tracking/items?sub_id=&status=`、`POST /api/tracking/items/{id}/dismiss` — 追踪条目
- `GET /api/recommendations?refresh=`（头 `X-User-Id` 多用户隔离）— 推荐流（五分量打分+理由）
- `POST /api/recommendations/{rec_id}/feedback` — `{vote: 1|-1}` 赞踩（重加权画像）

## 图谱 / 综述 / 前沿（模块五）

- `GET /api/graph?paper_ids=a,b,c` — 批量建图（缺省全库；含金量加权边+角色+社区）
- `POST /api/graph/survey` — `{paper_ids, refresh?}` 整批领域综述 SSE（五节结构；survey_reports 缓存；<2 篇 400）
- `POST /api/future-checks` — `{paper_ids}` 外部最新进展核查 SSE（S2 证据；verdict 含 open_unverified；结果落 future_checks）
- `POST /api/graph/summary`、`POST /api/ideas` — 社区综述 / 库内 Future Work（原有）

## 时序生态（feat/time-ecosystem）

- `GET /api/graph` 增量字段：节点 `year_source`（arxiv|pub_year|created|unknown——
  created=入库年，时间语义按未知）；边 `year`（引用方年份）。其余键不变。
- `POST /api/chat`（SSE）final 事件增量字段：
  - `time_window`：`{expr, mode: since|until|range|recent, y_from, y_to, label, papers:{in,outside,undated}}`
    （问题带发表时间窗时下发；general 模式不解析；`SCHOLAR_DISABLE_TIME_WINDOW=1` 全局关闭）
  - `time_check`：`{outside: [E#], undated: [E#]}`——回答实际引用的编号级时间后验；
    有窗外引用时 guardrails 增 `time_window_mismatch:E2,E5`
  - `anchors[E#]` 增可选键：`year / in_window / version / superseded_by / cited_by_newer`
    （带窗打标/时效画像时出现；旧会话回放无这些键）
- `GET /api/memory/brief`（研究简报）item 增可选 `evidence_freshness`：
  `{n_papers, years:[min,max]|null, newer_cited:[{title,cited_by_newer}]≤3, superseded:[{title}]≤3}`
  ——依据论文年份范围与库内引用边陈述事实，不参与判定、不推进假设状态机
- `plan` SSE 事件增可选 `time_window`（规划卡时间窗标签）

## 图谱动态化（2026-12-21：社区演化 / 研究谱系 / 主题爆发）

纯增量：无新端点 / 表 / Settings；在 `build_graph` 内计算并随 `graph_cache` 缓存，异常只降级 `dynamics` 块、图谱主载荷不受影响。
- `GET /api/graph` 新增可选块 `dynamics: {status: ok|partial|error, sub_status, evolution, lineage, bursts, caveats}`——三块都是**计算结果而非文献证据**，各自带 `status` 与 `caveat`，任一失败只降级自己：
  - `evolution`（累计快照社区演化）：`snapshots[{year,nodes,edges,insufficient,modularity,communities{paper_id→线id}}]`（节点 <5 或边 <3 的年份不跑 Louvain，`insufficient=true`）；`threads[{id,first_year,last_year,peak,size,members,final_community,color_index,terms}]`（相邻快照按 |A∩B|/min ≥0.5 做血缘匹配；活到末年的线 `color_index` = 最终社区号，与节点 `community` 一致）；`events[{year,type: birth|join|split|merge|death,thread,papers,threads,children}]`；`trends{paper_id:{trend: rising|stable|declining|null,first_rank,last_rank,peak_rank}}`（库内 PageRank 相对名次，单快照不判趋势）。
  - `lineage`（主路径分析；知识流 = 被引→引用，SPNC/SPNP 遍历权重）：`paths[{id,kind: global|local|key_route,papers,hops,weight,weight_norm,years,labels,pivot,root,front,terms}]`、`network{nodes,edges}`（候选主线并集）、`generations`、`front`、`roots`、`max_generation`、`cycles_removed`；库内边 <15 → `status:"sparse"`（只列直接邻居）。
  - `bursts`（Kleinberg 多阶爆发检测；语料 = 所选论文的参考文献标题去重 + 库内论文标题/摘要，按发表年）：`items[{term,start,end,weight,level 1–3,hits,docs,base,share,series,still_active,related}]`、`timeline[{year,docs,terms}]`（逐年主题词）、`corpus{docs,years,terms}`。
- 新工具 `graph_dynamics`（第 15 个；`allowed_agents={"graph"}`，入参 `paper_ids`）：Graph Agent 的 `final.graph_data.dynamics` 与 artifact 事件带精简投影，ReAct 的 `compact_result` 同步压缩。
- `POST /api/graph/survey` 的「时间线与演进」「方法族（社区）」两节、`POST /api/graph/summary`（社区综述）的提示词注入 `<dynamics>` 数据块（有数据才注入）；`POST /api/ideas` 的 open 想法带可选 `topic_burst: {term,start,end,level,still_active,weight}`（命中爆发主题才打标）。

## 实体图 / GraphRAG（2026-12-22，docs/四通道检索与GraphRAG-改造清单.md）

两个**只读**端点；数据来自后台构建（解析完成 / 续建完成 / 启动 drain / `scripts/build_kg.py`），这里不触发任何写操作。缓存 300 s TTL，键含 `data_revision`（入库 / 删除即失效）。检索通道开关（`KG_SEARCH_ENABLED` 等）与这两个端点无关。

- `GET /api/kg?paper_ids=a,b&top_n=150&type=method,model` — 图谱页「实体图」视图的载荷：
  - `paper_ids` 缺省 = 全库；给了只看这些论文提及的实体。`top_n` 按加权度取前 N（1..1000，默认 150）；`type` 逗号分隔的类型过滤（method|model|dataset|task|metric|other，非法值忽略）。
  - `nodes[]`：`{id, name, type, aliases[], description, source: seed|rule|llm, paper_count, mention_count, degree, community}`（`community=-1` = 未划分）；没有任何边的实体不进载荷（`stats.isolated_dropped` 计数）。
  - `edges[]`（≤4000）：`{src, dst, relation: cooccur|uses|evaluated_on|compares|proposes|improves|instance_of, weight, evidence[{chunk_id,paper_id,page}], source}`，`page` 为 1 基。
  - `communities[]`：`{id, label, member_count, papers, year_span[], summary_status: pending|done|unavailable|failed, summary, anchors{E#→{page,section_path,paper_id,chunk_id?}}, members[]}`——实体社区的 Louvain 划分；`summary` 是带 `[E#]` 强制引用的生成式摘要，`summary_status` 如实（LLM 未配置 = `unavailable`）。
  - `stats`：`{built, entities, mentions, edges, papers, adjacency{kind→n}, by_source, by_type, llm_status{状态→篇数}, communities, communities_summarized, built_at, entities_total, entities_in_scope, isolated_dropped}`；未构建时 `built=false`、`nodes` / `edges` 为空。
  - `types[]`：合法类型清单。响应带 `cached` / `cache_age`。
- `GET /api/kg/entity/{entity_id}` — 实体卡（抽屉）：实体本体字段同 `nodes[]`，另带 `papers[{id,title,pub_year,mentions}]`、`neighbors[]`（相邻实体，附 `relation` / `weight` / `direction`，≤20）、`chunks[]`（证据块 ≤6：`chunk_id, paper_id, page(1 基), section_path, kind, n, block_ids[], text≤240`）、`community_info{community_id,label,summary,summary_status,member_count}|null`。不存在 → 404。

## Copilot（模块六）

- `POST /api/copilot/writing` — `{idea, paper_ids, sections?}` 无幻觉论文框架 SSE（References 白名单后验；guardrails 审计；结果落 writing_drafts）
- `POST /api/copilot/datasets`（multipart file）— CSV 上传（≤5MB/10 万行/编码嗅探/公式注入清洗/类型推断）
- `GET /api/copilot/datasets`、`GET /api/copilot/datasets/{id}` — 列表与预览（前 50 行）
- `POST /api/copilot/chart` — `{dataset_id, chart_type: table|line|bar|radar|radar3d|scatter3d, x?, y?..., title?, with_caption?}` 图表 spec（scatter3d 真 3D 散点：≥3 数值维 + 第 4 维 visualMap，echarts-gl 渲染；radar3d 为 2D radar + 前端 3D 透视层叠，如实标注"ECharts 无原生 radar3D"；bar 类别 >60 时 Top60+其他聚合，spec 带 `downsampled` 元信息）+ Figure Caption（数字可回溯）
- `POST /api/copilot/diagram` — `{description}` DiagramSpec→Mermaid/DOT/TikZ 源码 + matplotlib PNG + 各格式语法校验；LLM 不可用/解析失败时走确定性规则图（`guardrail=diagram_rule_fallback`），不再 503
- `POST /api/copilot/translate` — `{text}` 或 `{paper_id, scope}` 中→英学术翻译

## 论断图谱（V2，2026-12-24，docs/acceptance/v2-claims-20261224/）

- `GET /api/claims/{claim_id}` — 论断节点详情（论断 + 证据链[稳定 chunk_id] + contradicts/replicates 边 + 近似合并 alias 账本）；404 语义。
- `GET /api/claims?paper_id=&q=&limit=` — 论断清单（last_seen 倒序）。
- `GET /api/claims/conflicts?limit=` — 冲突面（规则口径，relation_source=rule 如实标）。
- 沉淀：answer 产物校验完成后经 V1 总线 hook 入图（`CLAIMS_GRAPH` 默认开；**评测跑批**由请求显式带 `eval_run=true` 标出、不入图，骨架产物同样不入图）。**图谱只做展示/审计/冲突分析，不进检索通道**。

## 充分性与冲突（V3，2026-12-24，docs/acceptance/v3-sufficiency-20261224/）

- final 事件超集新增 `sufficiency`（多跳题：verdict=sufficient|partial|insufficient + covered/missing/confidence；单跳题只在答案自述「未能回答的部分」时下发——修复四轮）与 `conflicts`（回答内 claims 数值冲突对：双方论断文本+证据 eid/chunk_id/page 定位 + confidence + source=rule）。
- 冲突检测为确定性规则（复用 V2 rule_relation）；LLM 语义冲突档未启用。前端徽标「文献不一致 ×n（并列呈现，未取一边）」「充分性 partial · 覆盖 x/y 面」。
- qa.yaml 2.6.0 规则 3.5：证据间数值/结论冲突并列双方与各自 [E#] 出处，不得静默取一边；发表时间先后导致的新旧差异不算冲突。
- **冲突规则口径（修复一轮 F1，2026-12-25）**：只有两条论断**模板完全相同**（数值换成 `#` 后逐字一样）且**恰好一个数值位不同**才判 `contradicts`；极性不同（一肯一否）直接不判。旧行为是「数值剥除相似度 ≥0.70」——G1 金标 74 对上误报 43 对（P 0.295），新规则 P 1.0 / R 0.125（改述类冲突抓不到，见 `../acceptance/vfix-round1-20261225/g1_conflicts/`）。开关 `ANSWER_CONFLICT_DETECT`（默认开）。

## Agent 轨迹评测与自愈（V4，2026-12-24，docs/acceptance/v4-trace-20261224/）

- 协议事件超集新增 `failure`（在 `retrieval_miss` / `tool_error` / `format_invalid` 三个产生点即发）与 `recover`（kind / strategy / route 对账）；只加 kind 与字段，不改既有事件顺序。TracePanel 顶部显示每轮工具统计（调用 / 失败 / 失败分类 / 恢复）。
- `api/scripts/goldset_trace.json`（28 条任务：question / paper_ids / agent / expected_tools / forbidden_tools / max_calls / expected_args / recovery_expected；单人标注，`annotators=1` 如实）+ `verify_trace_goldset.py`（期望工具在注册表内、参数合法、`max_calls ≥ len(expected_tools)`）。
- `api/scripts/eval_trace.py`：进程内 runner 读全事件流（不受 trace_store 2000 条截断影响），算 tool P/R/F1（micro）、first-tool accuracy、unnecessary call rate、forbidden 违规、arg accuracy、recovery rate、p50/p95 调用数与耗时；`--fast` 用缓存 trace 重算（0 次 LLM，数字逐项一致）。
- 基线（真实 LLM）：tool F1 0.835、first-tool 0.857、unnecessary 0.25、recovery 0.833。单变量改进（github_repro 工具描述）后目标场景 recall 0.5 → 1.0，全集 F1 +0.007——**未达「+≥0.05 或无效调用 −≥20%」线**，如实记未达。

## 独立判卷与校准（V5，2026-12-24，docs/acceptance/v5-calibration-20261224/）

- 校准集重建：`docs/acceptance/eval-calibration/{items,key,labels}.*`，论断按 supported / needs_check / absent|unsupported 各 20 层内打散，回答负例先抽满；`build_calibration_set.py`。
- `eval_kappa.py` 防伪：模型预标不再与判卷器自对拍（旧代码恒产出假 κ=1）；报告带 prevalence；跨家族第二标注源对拍 `cross_family_pairs`。
- 现状：跨家族 κ=0.716（论断类，n=59）只证明判定稳定；**人工标注 0 条，判卷器不进门禁**，`labels.csv` 留空不伪造。风险-覆盖 `eval_risk_coverage.py`（AURC 0.906 vs 随机 0.778，真值为模型预标，仅参考）。
- 待人工填写的标注表：`docs/acceptance/vfix-round1-20261225/human_labels_v5.csv`（60 条论断，只含 id / 论断 / 证据；口径见同目录 `human_labels_v5_RUBRIC.md`）。

## 可验证写作（V6，2026-12-24，docs/acceptance/v6-writing-20261224/）

- `POST /api/copilot/writing/plan` — 提纲规划（LLM 视角+子问题、证据池 chunk_id 去重每节 ≤8）；**只落库 status=planned 不起草**。
- `GET /api/copilot/writing/{draft_id}` — 草稿读回（status/steps/claims/coverage）。
- `POST /api/copilot/writing/{draft_id}/draft` — 确认后起草（SSE：status 分节进度 → final；每节 [E#] 生成 → V1 总线校验 → 未支持句定向改写 1-2 轮；coverage 每节 supported/unsupported/needs_check 计数；跨节重复/冲突只标记 guardrail cross_section_marks）。
- `POST /api/copilot/writing/{draft_id}/resume` — 断点续跑（已完成节字节不变、0 次 LLM；计划存 steps 列可跨轮恢复）。旧 `POST /api/copilot/writing` 一次性框架路径原样保留。

## 多模态证据校验（V7，2026-12-24，docs/acceptance/v7-multimodal-20261224/）

- compare_table 格级字段超集：表格格 quote 改为**原表行文本**（剥 `[表格 t…]` 合成前缀），新增 `cell_row`/`cell_col`/`cell_text` 溯源；表头无命中回退表体并标 `cell_anchor_fallback`。
- final.anchors 表格锚点透传 cell 字段（前端 cell 高亮数据面就位）。
- final.guardrails 新增 `readout_guardrail:n`：图说明（VLM 读数）中的数字未经图注/正文佐证进入答案时触发，相关论断降 needs_check（`unverified_readout` 字段）。纯规则零 LLM；**不做视觉检索**。
- 修复一轮 F2（2026-12-25）：合成前缀的剥离改为「`[表格 …]` 到表头行最后一个 `]`」（跨行表头此前只剥到第一个 `]`，残片留在表头里导致表头列匹配不上）；`find_cell` 的中文维度同义词表补全。
- **格子定位的实测形态（修复一轮 G2，`../acceptance/vfix-round1-20261225/g2_cell_anchor/`）**：32 条「表格块 + 提问维度 + 期望格」金标上，列对 20/32、行对 8/32、**行列全对 3/32**。`find_cell` 按特征词匹配表头**列**后取该列**第一个有值的数据行**——它区分列、不区分行，行是不同模型的表只要问的不是第一行就取错。`cell_row/cell_col` 应按「列大致可信、行不可信」来读。

## 译文保真（V9，2026-12-24，docs/acceptance/v9-translation-20261224/）

- 翻译流水内嵌保真检查（纯规则零 LLM ≤20ms/块）：数字多重集/否定出现性/实体集合/引用计数/术语覆盖 → warnings + fidelity_ok；**警告不阻断交付**（format_ok 仍只管占位符）；引用标记 `[n]` 数字排除在数字比对外（引用计数单独查）。
- translations 表迁移 +fidelity_json/fidelity_ok/alignment_json（幂等；旧行 NULL=未测）。
- 读侧（`cached_translations` 等返回的每块字典）字段：`text` / `format_ok` 之外新增 `fidelity_ok`（布尔；有 high 级警告为 false；未测或旧行为 null）与 `fidelity_warnings`（`[{code, detail, severity}]` 或 null）。code 取值：`number_missing` / `number_extra` / `negation_drop` / `negation_extra` / `entity_missing` / `citation_count` / `term_missing`。
- 开关 `TRANSLATION_FIDELITY_CHECK`（默认开；0 = 不算保真/对齐、三列保持 NULL）。
- **保真检查的实测形态（修复一轮 G3a，`../acceptance/vfix-round1-20261225/g3a_translation_block/`）**：删数字 / 改数字检出 0.92、换掉专名 0.96、删否定 0.43；但正常译文上 `entity_missing` 误报 37/50（多是 Conference / Learning / URL 这类首字母大写词）、数值误报 9/50（LaTeX 残留的引用、上标写法），整数写成中文数字误报 0.89。`fidelity_ok=false` 只看 high 级（数字丢失 / 否定丢失 / 强专名丢失），在 50 个正常块上有 20 块为 false——**警告只供「待核对」标注，不代表译文有错**。
- 句级对齐 `align_sentences`（顺序贪心不强行 1:1，unmatched_src/dst + confidence）与 `check_term_consistency`（术语覆盖率，缺术语≠错误）供阅读器「待核对」标注。

## 记忆冲突治理（V8，2026-12-24，docs/acceptance/v8-memory-conflict-20261224/）

- final 事件超集新增 `memory_conflicts`：时间线记忆×论文论断的确定性冲突对（双方文本+M#/E#+chunk_id/page 定位+事件时间戳+origin）；guardrail `memory_conflict:n`。
- 检测为确定性规则：记忆文本先剥引导语（冒号标签 + **第一人称引导**「我记录 / 我假设 / 我测得…」，修复一轮 F6——记忆是从用户原话抽的，不剥的话规则对真实记忆永远命不中），再走与 V3 相同的保守规则（模板完全相同 + 恰好一个数值位不同）。G4 合成金标 28 案 84 对：P 1.0 / R 0.54（修复二轮放宽改述判定后同集 P 1.0 / R 0.769；规则按这份金标改过，非无偏）。开关 `MEMORY_CONFLICT_DETECT`（**修复四轮起默认开**；此前 SSE 边界漏发 `memory_conflicts`，已修）。前端「记忆与论文不一致 ×n」徽标并列双方。
- qa.yaml 2.7.0：记忆例外条款追加「不一致时并列 [M#]/[E#] 与时间，不得静默取一边，裁决权在用户」。
- **LLM 语义档（修复四轮收口，2026-12-26；默认关 — 性能优先）**：规则档一对都没检出时，候选对（同主体粗筛：共享 4-gram / 拉丁词 / 两个汉字二元组，上限 40 对）批量送一次 `relations.llm_relation_tier` 判 contradicts；命中入册 `source=llm`、`confidence=null`、带 `reason`。开关 `MEMORY_CONFLICT_LLM`（**默认关**；置 1 开启，带记忆的回答多 1 次调用）。依据：两遍法真跑 10 个冲突规则档只检出 1 个（论文侧换个说法模板就对不上），而回答正文 9/10 已把双方并列——结构化字段落后于正文。无记忆 / 评测零触发。

## 深挖工程（2026-11-30，docs/深挖工程-总方案.md）

**接口增量（全部为旧结构超集，旧调用方不改）**
- `GET /api/graph`：每条边新增 `match: {kind: arxiv|title|title_norm|fuzzy, score}`（1a.3 连边消歧档位 `citation_match_mode`，默认 `fuzzy`）；`/api/graph/sky` 背景星聚合键升级（arXiv 基 id 优先、title_norm 去空格合并）。
- `GET /api/papers/{id}/ref-quality`：每条 quality 新增 `intent`（1b.1 出向意图五档：background/uses/compares/critiques/perfunctory；阅读器 References 面板出意图标签）。意图按 `(paper_id, idx, prompt_version)` 落库 `citation_intents`，同版本重复打开零 LLM 调用。
- `GET /api/papers/{id}/docir?outline=true`：references 条目附 `intent`（已落库时）。
- 检索命中（`hybrid_search`）新增字段 `section_hier`、`pages`、`has_formula`；图块 `kind=figure` 带 `figure_id`。图提示词（图/Figure/架构图/示意图/曲线）触发图块 ×2.0 加成与保位注入；公式提示词（公式/Equation/Eq./类 LaTeX 记号）对含公式块（`has_formula`）×2.0 加成与保位（3.5）。

**配置开关（7.4 全表）**
| 配置 | 取值 | 默认 |
|---|---|---|
| `CITATION_MATCH_MODE` | legacy / strict / fuzzy | fuzzy |
| `CHUNK_CONTEXT_MODE` | none / title_section / llm | llm（2.4 A/B 采纳；未重建索引的库需先跑 `reindex_chunks.py --with-context`，否则影子全文表为空、BM25 静默返回空） |
| `FIGURE_VECTOR_MODE` | none / desc / image / fused | desc |
| `FIGURE_INDEX_ENABLED` / `FORMULA_READ_ENABLED` | 布尔 | 开 |
| `EVAL_JUDGE_THINKING` / `EVAL_JUDGE_MODEL` | | 关 / 同问答模型 |

**新脚本（api/scripts/）**
- `report_citation_coverage.py`：1a.0 只读覆盖率报告（三档边数/覆盖率/断词/背景星/缝隙；`--contexts` 引用语境复测）。
- `rebuild_references.py`：1a.2 references[] 断词刷新（哈希护栏 + NULL-id 修复 + DB 同步；dry-run 默认）。
- `backfill_ref_meta.py`：1a.4 外部元数据回填（限速/断点续跑/严格采纳；`--trial` 200 条试跑）。
- `backfill_figure_desc.py`：3.2/3.4 图描述 + 公式读法回填（幂等缓存）。
- `build_calibration_set.py` / `eval_kappa.py`（重写）：0.4 校准集与 κ 报告（label_source 如实）。
- `verify_goldset.py`：0.5/3.6 题库自检（引文逐字/key_points 覆盖/类别题量/变异测试）。
- `diagnose_misses.py`：2.0 误检诊断（lost/granularity/drift/wording 归类）。
- `eval_chunk_ctx_ab.py`：2.4 分块上下文 A/B（规则预注册）。
- `eval_gold.py` 新参数：`--profile fast|full`、`--only <类别>`、`--variant legacy|ctx_title|ctx_llm`、`--isolated`（默认开，data-real 隔离副本）、`--goldset-core`。

**评测口径**：见 `docs/acceptance/eval-spec.md`（门禁 v2 定义、判卷器激活条件、已知缺口）。

## 校验总线 / 证据清单（V1，2026-12-24，docs/acceptance/v1-verification-bus-20261224/）

- `GET /api/artifacts/{artifact_id}/manifest` — 产物证据清单（确定性 manifest：归一化 SHA256、键排序、无时间戳、E#→chunk_id 映射）+ `manifest_sha256` 指纹（防篡改校验）；不存在 404。final 事件超集新增 `artifact_id`（answer 产物默认下发），前端「导出证据清单」徽标据此下载 `.evidence.json`。
- 落库：`artifacts` 表（每次产物级校验一行；answer/survey/future_check/community_summary/writing_section 已接入；translation / memory_brief 走**轻量契约**——见下）。
- 轻量契约（修复三轮 O3，2026-12-25）：`translation` 每块译文一段 `extra.translation`（`fidelity_ok` 三态 / `fidelity_warnings_n` / `fidelity_high_n` / `src_hash` / `lang` / `mode` / `block_id`），`memory_brief` 一次简报一段 `extra.memory_brief`（`m_refs` M# 假设引用、`memory_refs` 证据 memory_id 去重、`engine`、`verdicts` 分布）；两者 `claims=[]`，不写 claims 表（不硬套 claim 结构）。`POST /api/memory/brief` 返回 `artifact_id`；翻译每块 `artifact_id` 记在 stats.artifact_ids。
- 开关：`VERIFICATION_MANIFEST=1`（默认开；0 = 旧行为逐字节复现：不写行、final 无 artifact_id）。校验流水本身（L1-L4）不受开关影响。
- 修复一轮 F4/F5（2026-12-25）：V6 起草的**每一节**也经总线 seal 为 `writing_section` 产物；请求带 `eval_run=true` 时 artifacts 照写、但 claims 不入 V2 图谱（显式标记，不靠 thread_id 前缀）。

## 纵向拓展开关一览（修复一轮后，2026-12-25，docs/acceptance/vfix-round1-20261225/）

| 开关（.env） | 默认 | 关掉时的行为 |
|---|---|---|
| `VERIFICATION_MANIFEST` | 开 | 不写 `artifacts`、final 不发 `artifact_id`（旧行为逐字节复现） |
| `CLAIMS_GRAPH` | 开 | 问答 claims 不入图；`/api/claims*` 仍可读历史 |
| `ANSWER_CONFLICT_DETECT` | 开 | 不跑回答内冲突检测：final 无 `conflicts`、无 `answer_conflict:n` |
| `MEMORY_CONFLICT_DETECT` | 开（修复四轮起） | 不跑记忆×论断检测：final 无 `memory_conflicts`、无 `memory_conflict:n` |
| `MEMORY_CONFLICT_LLM` | 关（性能优先；置 1 开启） | 记忆×论断只剩规则档（模板相同 + 单数值不同）；规则检不出时不送 LLM，带记忆的回答少 1 次调用 |
| `TRANSLATION_FIDELITY_CHECK` | 开 | 不算保真/对齐、不写 `fidelity_json/fidelity_ok/alignment_json` |
| `QUOTE_LOCAL_ALIGN_V2` | 开（修复四轮） | 引文本地对齐回退 1.0（只按句窗口裁剪），模型重抽触发率回到 ~49% |
| `OOS_SHORTCIRCUIT_ENABLED` | 开（修复四轮；金标误判 0/194 后改） | 范围外短路不生效，短输入照走 Router LLM |
| `MEMORY_EVENT_WARM_ENABLED` | 开（修复四轮） | 回到每轮全量预热 |
| `CLAIMS_RELATION_LLM` | **关** | 关 = 关系只有确定性规则档（supports/extends/contradicts/replicates）；开 = 规则判不出的对才批量调一次 LLM，`relation_source=llm`。问答链路不触发 |
| `CELL_PICK_LLM` | **关** | 关 = 对比表选格只用规则；开 = 规则不确定（平票 / 兜底 / 无命中）时补一次 LLM 挑格，该格带 `cell_pick_source=llm` |

修复四轮（2026-12-26）追加的契约，详见 `docs/acceptance/vfix-round4-20261225/SUMMARY.md`：

- **证据卡**：anchors 每条带 `source_label`（`vlm_readout` / `table_cell` / 普通…）与 `has_readout`（图 / 表描述里含模型读数 → 诚实风险标记）；表格锚点带 `cell_row` / `cell_col`（**0 基**，前端显示时 +1）。final 的 `sufficiency` 改为：多跳题恒发，单跳题只在答案自述「未能回答的部分」时发（`single_hop=true` + `missing_source=answer_declared`）。
- **拒答**：模型整条回答就是一句带 `[E#]` 的「未找到依据」时按拒答收尾（`mode=refusal`、guardrail `refusal_with_citations`、原文保留）——此前会被「剥离尾部矛盾句」裁成空答案。
- **记忆冲突**：`/api/chat` 的 final 事件现在真的带 `memory_conflicts`（此前 SSE 边界漏发，前端徽标永远不亮）；记忆问答路径的时间线内部矛盾（反驳 / 取代边）在回答后追加并列清单，guardrail `memory_timeline_conflict:n`。徽标可点，跳 `/memory?event=<id>`。
- **译文**：翻译 SSE / 读侧每块带 `alignment`（句对：源句与译句的字符区间 + 置信度；未对齐的句子标 unmatched），阅读器双语栏句级联动；`protect()` 额外保护被换行 / 空格拆开的数字。
- **写作**（`POST /api/copilot/writing/plan` 增可选 `target_words` 100–20000）：每节的论断抽取与支撑判定合并为一次调用、改写一轮批量 + 本地复核；仍无证据支撑的句子移出正文进 `sections[].pending_review[]`（`text / reason / evidence / rewritten / removed`），coverage 增 `pending_review_n` / `rewritten_n`；导出 MD 附「待核对」清单；断点续跑不重复已完成节的调用。
- **论断图**：`/graph` 增「论断」视图（节点 = 论断、边 = supports / contradicts / extends / replicates），抽屉看证据链与关系（来源 rule / llm 如实标）；接口仍是 `GET /api/claims`、`/api/claims/{id}`、`/api/claims/conflicts`。

修复三轮（2026-12-25）追加的界面与契约：翻译 SSE 的 `t_delta` 在服务端下发时带 `fidelity_ok` / `fidelity_warnings`（旧行 / 开关关不下发）；阅读器双语右栏、PDF↔译文右栏、悬停浮窗显示「待核对」小标（只在 `fidelity_ok === false`），中英对照 MD/HTML 导出附「⚠ 待核对：…」报告行。V6 写作页：`POST /api/copilot/writing/plan` → `POST /api/copilot/writing/{id}/draft` / `/resume` SSE，前端在 `/copilot` 写作 Tab 内完成提纲 → 确认起草 → 每节状态与论断覆盖 → 导出 MD（`planWriting` / `streamWritingDraft` / `getWritingDraft`）。

请求级标记：`POST /api/chat` 的 `eval_run`（默认 false）——评测跑批用，claims 不入图谱。


