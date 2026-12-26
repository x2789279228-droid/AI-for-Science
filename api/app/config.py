"""全局配置：环境变量驱动，密钥绝不落仓库（只读 .env / 进程环境）。"""
from __future__ import annotations

import os
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]  # scholar-agent/
DATA_DIR = Path(os.environ.get("SCHOLAR_DATA_DIR", ROOT / "data"))
UPLOAD_DIR = DATA_DIR / "uploads"
DOCIR_DIR = DATA_DIR / "docir"
DB_PATH = DATA_DIR / "scholar.db"
CHECKPOINT_DB_PATH = DATA_DIR / "checkpoints.db"  # LangGraph SqliteSaver 断点续跑存储

for d in (DATA_DIR, UPLOAD_DIR, DOCIR_DIR):
    d.mkdir(parents=True, exist_ok=True)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    # LLM
    llm_provider: str = ""  # deepseek | minimax | custom | ""(自动探测)
    deepseek_api_key: str = ""
    minimax_api_key: str = ""
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    llm_reasoning_model: str = ""
    llm_temperature: float = 0.1
    # 火山方舟 doubao-seed 系列默认开思考；QA 场景置 1 关闭（thinking={"type":"disabled"}）
    llm_thinking_disabled: bool = False
    # 修复一轮#3（性能优化修复一轮.txt）：thinking/reasoning_effort 字段的下发能力。
    # auto（默认）= doubao/volcano/ark/custom 端点下发（既往行为），deepseek/minimax 已知
    # 不接受该字段的供应商跳过；on/off 强制。未知供应商按 auto 下发（兼容端点通常忽略
    # 不认识的字段；400 时可用 off 快速排除该变量）。
    llm_thinking_supported: str = "auto"
    # 修复一轮#2：ReAct/tool-calling planner 决策调用同样默认关思考——P1 只覆盖了
    # json_mode，tools 路径没有 json_mode 也没有 thinking 参数，默认配置（本机 .env
    # 掩盖）下新部署会按供应商默认思考跑，planner 每轮多 1.5–2s。置 enabled 可回退
    # （若 plan 质量测试显示推理确有收益）。
    react_thinking: str = "disabled"
    # ChatGLM 式深度思考：仅 responder 流式调用启用（reasoning_content 经 SSE reasoning_delta
    # 下发）。置 0 全局熔断——无论前端每请求开关状态如何一律直出（结构化调用始终关闭思考）。
    llm_qa_thinking: bool = True

    # P6（性能优化方针 12-23）：答案级缓存。同键（归一化问题+选文+模式+思考档+模型+
    # 提示词版本+data_revision+memory_revision）重复问答 0 次 LLM；置 0 整体关闭。
    answer_cache_enabled: bool = True
    answer_cache_ttl_s: int = 86400        # 单条答案最长复用时长（默认 24h）
    answer_cache_max_rows: int = 2000      # 表行数上限（写入时按 created_at 最旧先淘汰）
    # P9 归因后第一优先动作：checkpoint 写异步化（专用 writer 线程 + WAL synchronous=NORMAL；
    # 10 并发下 put/put_writes 串行化写通道占 1.5s/请求）。置 0 回退同步写。
    checkpoint_async_writes: bool = True
    # P4#2：fan_out 前按 steps 查询批量预热查询向量（命中 _query_vector 缓存，
    # 每路 retrieve 不再各自串行调嵌入 API）。嵌入后端 off/失败时自动降级为无操作。
    query_prefetch_enabled: bool = True
    # P4#3：范围外确定性短路（你好/算术/写诗类 → 直接 chitchat 拒答，不检索不思考）。
    # **默认开（修复四轮产品决策）**：开默认前的金标误判检查已做——scripts/check_oos_shortcircuit.py
    # 对 194 道库内金标题（goldset_* + ab_probe）过规则，误判 0；真跑 5 道范围外输入
    # 0 次 LLM、全部 refusal（产物 docs/acceptance/vfix-round4-20261225/d4_oos_check/）。
    # 置 0 回退（短路不参与，链路逐字节如旧）。
    oos_shortcircuit_enabled: bool = True
    # P4#1：中文快路径（短中文单跳题规则直判 qa_single，跳过 Router/Planner LLM）。
    # 已由 `scripts/eval_zh_fastpath.py` 对 goldset_core.json（112 题）离线校验：收紧
    # 多子句（≥2 问号）后**危险误判率 0/112**（复杂题被误判单跳），达到方针门禁 →
    # 启用默认开。置 0 可回退（中文题全走 Router LLM 旧行为）。
    zh_fastpath_enabled: bool = True
    # P7#2（性能优化方针 12-23）：简报预热从固定 600s 全量改事件驱动——新论文入库/
    # 新记忆写入触发 schedule_warm（防抖合并），worker 轮只按 fallback_ticks 低频兜底。
    # **默认开（修复四轮产品决策）**：接线点两处（memory.store.add_event / library.pipeline
    # 解析完成）+ 兜底 tick（每 6 轮全量扫描防陈旧），防抖/冷却/兜底由 test_perf_plan
    # P7#2 四条确定性用例钉住。置 0 回到「每轮全量预热」旧行为。
    memory_event_warm_enabled: bool = True
    memory_warm_debounce_s: float = 1.0     # 触发合并窗（一次问答连写多条事件只热一次）
    memory_warm_cooldown_s: int = 120       # 同 key 两次真实预热的最小间隔
    memory_warm_fallback_ticks: int = 6     # 事件模式下每 N 轮仍做一次全量兜底扫描
    # P10#1（性能优化方针 12-23）：稳定 chunk key——c_ + sha1(paper_id + sorted(block_ids)
    # + text_hash)，同输入重索引 id 不漂（增量 upsert/锚点复用的前提，方针②）。
    # **默认开（修复二轮#7 产品决策）**：541 页真实库副本验证锚点不漂、增量 8.1×/零重嵌
    # （p10_replica_check.json PASS：run2 id/锚点明细 0 漂移、FTS 一致；run3 旧口径对照
    # 2506 id 全换；run4 同输入同键可复现）。迁移面核查：翻译/批注锚定 block_id（DocIR
    # 层，重索引不变），chunk_id 引用仅 kg_mentions（KG 管线重建时再生）——存量论文首次
    # 重索引会一次性从 uuid 换到稳定键（run3 实测 2506 id 全换），此后恒定；置 0 回退
    # 既往 uuid 全删全插行为。
    stable_chunk_keys_enabled: bool = True
    # P10#3：三列嵌入（text/text_index/llm_text）跨列去重——相同文本只嵌一次再映射回
    # 各列（嵌入对同文本输出同向量，结果等价、请求数按重复率下降；none 档三列同文，
    # 收益最大）。**默认开（修复二轮#7，与稳定键同批）**：确定性等价变换，p102 单测
    # 钉住语义；与稳定键组合下增量重索引嵌入 0 条（副本 run2 实测）。置 0 回退逐列独立调用。
    embed_dedup_enabled: bool = True
    embed_batch_size: int = 8            # API 后端单批条数（方舟上限 10，默认维持既往 8）
    # P10#4：论文级并行索引（方针：并行度放论文级 2–4 篇，**不放 chunk 级**；每篇的
    # chunks+三张 FTS 影子行仍在其 index_chunks 单写事务内完成——删插原子性不变）。
    # 默认关 = 串行逐篇，与既往逐字一致。修复二轮#7 决策：维持默认关——并行会瞬时放大
    # 嵌入 API 并发（429 风险，与 P3 同类顾虑），且 541 页副本只验证了稳定键/增量路径；
    # 批量入库场景手动开启即可（PAPER_PARALLEL_INDEX_ENABLED=1）。
    paper_parallel_index_enabled: bool = False
    paper_parallel_workers: int = 2      # 论文级并发度（钳制 1–4，方针上限）
    # P9 归因动作2（p95 保护闸）：chat/resume worker 有界并发。超上限的请求先在请求线程
    # 里短暂排队（不占 worker 名额），排队超时返回 429 + Retry-After。依据：TestClient/
    # uvicorn 同进程下无上限 daemon 线程会把内存与 GIL 争用放大成雪崩。默认 8；置 0 =
    # 关闭闸门（回到无界 daemon 线程的旧行为）。
    chat_worker_limit: int = 8
    chat_queue_wait_s: float = 1.5      # 满闸后最长排队秒数（0 = 不排队直接 429）
    chat_retry_after_s: int = 2         # 429 的 Retry-After 建议秒数
    # P9 归因动作3（prepare_chat 去排队）：probe_doc_scope 探查与隐式全库清单的进程内
    # 短缓存（键含 data_revision，重新解析/增删文档自动失效）。归因实测 probe=160ms 挡在
    # SSE 之前、并发 prepare_chat 24→254ms。置 0 = 关闭缓存回到每请求重探。
    probe_cache_ttl_s: int = 60

    # Embedding / Rerank
    embedding_api_key: str = ""
    embedding_base_url: str = "https://api.siliconflow.cn/v1"
    embedding_model: str = "BAAI/bge-m3"
    embedding_backend: str = "auto"  # auto | api | local | off
    rerank_api_key: str = ""
    rerank_base_url: str = "https://api.siliconflow.cn/v1"
    rerank_model: str = "BAAI/bge-reranker-v2-m3"
    # 重排多通道路由（2026-12-23 重排 A/B 采纳后的用户决定；docs/acceptance/channels-2026-12-22/rerank-ab-20261223/）：
    # 非深度思考 = 快通道 rerank_model（免费档），失败兜底 rerank_fallback_model（Pro 档，同底模更稳）；
    # 深度思考问答 = rerank_thinking_model（Qwen3-Reranker-8B，质量最优但慢 ~2×，深度思考链路可接受）。
    # 两个字段留空 = 单模型旧行为（fallback/thinking 路由不生效）。
    rerank_fallback_model: str = ""
    rerank_thinking_model: str = ""
    # 重排输入侧开关（docs/检索层小改-方案.md §三.3；默认=旧版行为，A/B 证实有效才打开）
    rerank_doc_context: bool = False   # 重排输入每块前加「论文标题 › 章节路径」
    rerank_doc_chars: int = 1200       # 重排输入截断字符数
    # P8（性能优化方针 12-23）：重排条件化闸门（语义见 fuse._rerank_skip）。
    # deep（默认，性能收口 2026-12-24）= 只在深度思考且配了 rerank_thinking_model 时重排；
    #   非深度思考不重排——bge 对不重排两次独立同池配对同向为负（12-23 矩阵 recall@8
    #   0.8023 vs 0.8837；12-24 recall@5 0.802 vs 0.849、MRR 0.671 vs 0.689，p50 437ms）。
    # auto = 融合候选 ≤ 目标 top_k(8) 时跳过（首版闸门，实测跳过率 0，保留为 opt-in）；
    # on = 恒重排（旧行为）；off = 一律不重排。
    rerank_mode: str = "deep"
    summary_rrf_weight: float = 1.0    # kind=summary 章节概览块融合后乘权（1.0=不加权）
    # 四通道检索（稀疏 · 稠密 · 图 · 视觉）：视觉引擎独立配置——多模态图像向量与视觉查询
    # 向量走这一组；三项留空 = 逐项回退到上面的文本引擎三项（旧的单引擎配置行为不变）
    vision_embedding_base_url: str = ""
    vision_embedding_api_key: str = ""
    vision_embedding_model: str = ""
    # 视觉通道（通道 4）：默认关——A/B 过预注册判定线才改默认
    # （docs/四通道检索与GraphRAG-改造清单.md）
    visual_channel_enabled: bool = False
    visual_channel_weight: float = 0.5
    visual_scope: str = "figure,table"   # 参与视觉索引的块类型：figure | table | formula
    # 实体图（GraphRAG 层 2）：二档 LLM 抽取（每篇 1 次调用，按卡片签名缓存）；关 = 纯规则词表
    kg_llm_extract: bool = True
    # 图通道（通道 3）块级：查询 → 实体链接 → 实体提及块；默认关（同上，A/B 过线才改默认）
    kg_search_enabled: bool = False
    kg_channel_weight: float = 0.5
    # 图通道篇级：种子论文沿文献关系扩展出的论文先验，接入隐式全库的范围收窄；默认关
    kg_paper_prior_enabled: bool = False
    kg_edge_kinds: str = "entity,cites,cocites,shares_entities,same_community"
    # 稀疏通道的学习型稀疏子路——预留位：嵌入端点返回词权重时再实现；当前置 1 无效果（通道 1 维持 BM25）
    sparse_nn_enabled: bool = False

    # 多模态兜底
    dashscope_api_key: str = ""

    # 解析路由：MinerU 原生通道（独立 venv 的 mineru CLI；auto=检测到才启用）。
    # venv 必须在纯 ASCII 路径：fast_langdetect 的 fasttext C 库在 Windows 上
    # 打不开含中文的 site-packages 路径（见 docs/adr-001-bbox.md）
    mineru_enabled: str = "auto"   # auto | on | off
    mineru_cmd: str = r"D:\mineru-venv\Scripts\mineru.exe"
    mineru_timeout_s: int = 1800   # 单次解析（或长文档单批）超时
    # VLM 扫描件通道：默认跟随 LLM 端点（火山方舟 token plan 的 doubao-seed 系列本身
    # 支持图像输入，实测整页版面识读准确）；也可显式指向 DashScope qwen-vl-max
    vlm_base_url: str = ""         # 空 → 用 llm_base_url
    vlm_api_key: str = ""          # 空 → 用 llm_api_key
    vlm_model: str = ""            # 空 → 用 llm_model
    vlm_enabled: bool = True       # 0 关闭（扫描件回退 MinerU OCR / 诚实标注）
    # 长文档分级索引（S2）：sync_pages=上传同步建索引的正文页数（前段；方舟嵌入限流下
    # 前 120 页 + 全书目录层 ≈750 块 ×3 列 ≈26–46 分钟（2026-12-26 3.2b 实测 1539s；
    # 限流高峰曾 2790s），界面按「建索引 k/M 批」逐批上报进度；
    # 实测见 docs/acceptance/vfix-round5-20261226/ 与 tiered-index-s0/README.md §四）；
    # index_pages=全书目标覆盖页数（后段由 index_tail 后台续建作业补齐，S3；
    # ≤0 表示不限页数）。目录层块（全书 toc）随同步段一并入索引。
    long_doc_sync_pages: int = 120
    long_doc_index_pages: int = 600
    # 长文档批切页 MinerU：每段页数（0=关闭批切、维持整本单次调用）
    mineru_chunk_pages: int = 100
    # 语义去重综合分阈值（scripts/calibrate_dedup.py 扫 0.80~0.95 标定）
    dedup_threshold: float = 0.85
    # 去重 cross-encoder 精判：每次扫描最多精判的对数（blocking 后候选通常 <10）
    dedup_rerank_max: int = 10
    # 去重 LLM 灰区复核（默认开）：只对规则分最不可信的对调用，≤上限次/扫描
    dedup_llm_judge: bool = True
    dedup_llm_judge_max: int = 6
    # 灰区带宽：阈值下方该带宽内的近失对触发 LLM 复核（补警/否决）
    dedup_gray_zone: float = 0.10
    # 批量上传单次文件数上限
    batch_upload_max: int = 20

    # 运行时
    daily_llm_limit: int = 2000
    # P7#4（性能优化方针 12-23）：后台类调用的**分模块**每日预算 + 告警（全局闸 daily_llm_limit
    # 之外的细粒度防护——11-29 曾出现 briefing 单日 2,023 次高于问答调用）。格式
    # "module=limit,…"，未列出的模块不受细粒度限制；置空串关闭。超限：拒绝该模块调用 +
    # 当日记一次 logger 告警，/health 的 llm.budget.bg 暴露 used/limit。
    # 默认 health_ping=600（端点黑洞时 30s 一轮的探测封顶）、briefing=400（预热判卷）。
    bg_llm_budget: str = "health_ping=600,briefing=400"
    api_port: int = 8000
    # L4 语义支持 judge（verify.py）：批量一次调用判 claim 能否被证据推出；0 关闭
    semantic_judge: bool = True
    # P3 本地对齐 2.0（性能优化方针 · 修复四轮）：按句窗口修不了的引文，再试同证据字符
    # 窗口对齐 + 同篇跨证据重指向（都是零 API，引文仍为原文逐字子串）；0 = 只做按句窗口。
    quote_local_align_v2: bool = True
    # 检索面可答性 judge（v2.3.0 分级作答）：verifier 规则判缺时 LLM 逐面复核
    # 「证据能否真正回答该面」（表格命中≠可回答）；关闭则纯标签口径。0 关闭
    aspect_judge: bool = True
    # Prompt A/B 开关（app/prompts/*.yaml 的 variants 档位）：default | strict，运行时可切
    prompt_variant: str = "default"
    # 深挖工程 0.3：独立判卷器（eval_judge）——默认关思考；可换模型降低同源偏好
    eval_judge_thinking: bool = False
    eval_judge_model: str = ""   # 空 = 同问答模型
    # V1（纵向拓展方针）：校验总线证据清单开关。关=旧行为逐字节复现（不写
    # artifacts 行、final 不带 artifact_id）；校验流水本身不受开关影响。
    verification_manifest: bool = True
    # V2（纵向拓展方针）：论断图谱沉淀开关。answer 产物校验完成后把 claims 写入
    # claims/claim_evidence/claim_edges（只做展示/审计/冲突，不进检索）；关=零写入。
    claims_graph: bool = True
    # V2 修复四轮：惰性 LLM 关系档总闸（**默认关**）。仅当调用方显式传
    # use_llm=True（如 eval_relations.py --with-llm / 未来显式回填作业）且本开关
    # 开启时，才对「规则判不出（None）」的候选对批量调一次 LLM 判语义关系
    # （relations.llm_relation_tier）；问答链路（verify/sufficiency/responder/
    # 记忆冲突）从不传 use_llm，故默认零触发、零新增 LLM 调用。
    claims_relation_llm: bool = False
    # V3 回答内冲突检测（F1 修复一轮）：保守规则（模板相同 + 单数值位不同）；关=不调
    # detect_conflicts、无对应 guardrail、final 无 conflicts 字段。
    answer_conflict_detect: bool = True
    # V8 记忆×论文冲突检测（F1/G4）：**默认开（修复四轮产品决策）**。检测是保守的确定性规则
    # （记忆文本与论断模板相同、恰好一个数值不同），G4 合成金标 28 案 84 对：精确率 1.0 /
    # 召回 0.54——只抓得到「模板完全相同、恰好一个数值不同」的冲突对，换种说法的抓不到
    # （召回缺口如实登记在 known_gaps）。关=不调 detect_memory_conflicts、无 guardrail/字段。
    memory_conflict_detect: bool = True
    # V8 修复四轮收口：记忆×论文冲突的 LLM 语义档（**默认关 — 性能优先/与 README 口径一致**）。
    # 规则档只抓「模板相同、单数值不同」——两遍法真跑 10 个冲突只检出 1 个（论文侧换个说法就
    # 命不中，而回答正文其实已把双方并列）。置 MEMORY_CONFLICT_LLM=1 打开：规则档没检出、且既有
    # 记忆锚点又有 supported 论断，才把候选对批量送一次 LLM 判 contradicts（不可用 / 失败 / 拿不准
    # → 不产出，回退规则档口径）。只在带记忆的回答上多 1 次调用；评测与无记忆问答零触发。
    memory_conflict_llm: bool = False
    # V9 译文保真检查（修复一轮 F3）：关 = 不算 check_fidelity/align_sentences、不写
    # fidelity_json / fidelity_ok / alignment_json 三列（旧行口径 null）。
    translation_fidelity_check: bool = True
    # V7 LLM 选格层（修复四轮 D2 决策，默认关）：compare 选格规则层不确定（多列平票 /
    # 行主体零分或平票 / 表头无命中）时才调一次 LLM 从候选格挑选；关 = 纯规则零新增调用。
    # 96 条留出上的真跑数字出来之前不默认开（eval_cell_pick.py --live 出证）。
    cell_pick_llm: bool = False
    # 深挖工程 1a.3：参考文献连边消歧档位（legacy=旧规则 / strict=基id+归一标题 /
    # fuzzy=strict+唯一最优相似度）；默认 fuzzy，legacy 可回退复现旧边集
    citation_match_mode: str = "fuzzy"
    # 深挖工程 2.1：分块上下文档位（none=旧索引 / title_section=「论文标题 › 层级章节」
    # 前缀 / llm=再加 LLM 上下文句）。默认 llm——2.4 A/B 预注册判定采纳
    # （MRR@5 +0.140、符号检验 p=0.0023、召回不降；docs/acceptance/chunk-context-20261130/ab.json）
    chunk_context_mode: str = "llm"
    # 深挖工程 3.3：图块向量来源（none=无图向量 / desc=描述文本向量 / image=图像向量 /
    # fused=图+图注融合）；默认 desc（纯文本路径，零新依赖），按 3.0(b) 结论切换
    figure_vector_mode: str = "desc"
    # 深挖工程 3.1/3.4：图块与公式读法开关（默认开；关闭=回到无图块/无读法行为）
    figure_index_enabled: bool = True
    formula_read_enabled: bool = True
    # GitHub 仓库搜索（4.4 复现性分）；无 token 时 GitHub API 限流 10 次/分，如实降级
    github_token: str = ""
    # arXiv 动态追踪（模块四 P0-3）：后台刷新间隔秒（默认 6h；演示可调小）；0 = 关闭定时
    tracking_interval_s: int = 21600
    # 模块七巩固 worker（P1）：强度重算/FSM 复核/简报预热周期秒；0 = 关闭（仿 tracking_interval_s）
    memory_worker_interval_s: int = 600
    # FadeMem 参数（清单 §2.3，env 可覆盖供 P2 网格消融——踩坑 #2：不照搬论文参数）
    fade_mu: float = 0.5                # 重要性衰减系数：λ = λ_base · e^(−μI)
    fade_beta_lml: float = 0.8          # 长期层指数 β（亚线性慢衰减）
    fade_beta_sml: float = 1.2          # 短期层指数 β（超线性快衰减）
    fade_theta_promote: float = 0.7     # 滞回：v ≥ 0.7 迁入 LML
    fade_theta_demote: float = 0.3      # 滞回：v ≤ 0.3 迁入 SML（中间保持原层防抖）
    # 检索三信号权重（r10 网格扫参 42 组实测最优：recency 降权 + relevance 强化，
    # 平均得分 0.92 vs 等权 0.845——recency 主导会压制跨会话的历史记忆；env 可消融）
    ret_w_recency: float = 0.3
    ret_w_importance: float = 1.0
    ret_w_relevance: float = 1.2
    ret_stale_penalty: float = 0.1      # 「当前不为真」降权乘子（0.6/0.3/0.1 网格实测 0.1 最优）
    ret_hop_penalty: float = 0.5        # 多跳邻居衰减基数
    # 单次订阅刷新的条目上限（OAI/Atom 全量拉回后再截断，防止巨类目刷库）
    tracking_max_items: int = 30
    # Round4 横切：匿名用户限流（重端点 POST 每分钟次数；0 = 关闭）。单机单进程
    # 令牌桶口径——比赛演示档，非分布式限流（如实注明，不冒充多租户治理）
    rate_limit_per_min: int = 30
    # 数据保鲜（挂在巩固 worker 的维护 tick 上；worker 关闭则都不跑）：
    # qa_logs 审计行保留天数，0 = 永久保留；推荐反馈孤儿行清理默认关；
    # 已结束会话的冗余 checkpoint 修剪默认开（checkpoints.db 只增不删，本机已 400MB+）
    qa_log_retention_days: int = 0
    prune_orphan_feedback: bool = False
    checkpoint_prune: bool = True
    # Trace 回放账本（trace_events）保留天数，0 = 永久保留。每轮问答的事件流（证据包 /
    # 工具结果）整份落库，实测均 25KB/轮、是主库里仅次于 dense 向量的第二大表，且只增不删。
    # 显式设为正整数后，超龄且已结束的轮次账本随维护 tick 清理（会话问答正文不受影响，
    # 只是这些旧轮次的「执行 / 证据」回放不再可用）。
    trace_retention_days: int = 0
    # 反向代理之后取真实客户端 IP 做限流分桶（仅当对端是环回地址时采信 X-Real-IP /
    # X-Forwarded-For；Nginx / Caddy 与 API 同机的部署才需要，见 deploy/nginx.conf）。
    trust_proxy: bool = False

    # --- 派生属性 ---

    @property
    def llm_endpoint(self) -> tuple[str, str, str] | None:
        """返回 (base_url, api_key, default_model)；无可用配置返回 None。"""
        provider = self.llm_provider or "auto"
        if provider == "deepseek" and self.deepseek_api_key:
            return "https://api.deepseek.com", self.deepseek_api_key, self.llm_model or "deepseek-chat"
        if provider == "minimax" and self.minimax_api_key:
            return "https://api.minimax.io/v1", self.minimax_api_key, self.llm_model or "MiniMax-M2"
        if provider == "custom" and self.llm_base_url and self.llm_api_key:
            return self.llm_base_url.rstrip("/"), self.llm_api_key, self.llm_model or "gpt-4o-mini"
        # auto：按 key 存在性探测
        if self.deepseek_api_key:
            return "https://api.deepseek.com", self.deepseek_api_key, self.llm_model or "deepseek-chat"
        if self.minimax_api_key:
            return "https://api.minimax.io/v1", self.minimax_api_key, self.llm_model or "MiniMax-M2"
        if self.llm_base_url and self.llm_api_key:
            return self.llm_base_url.rstrip("/"), self.llm_api_key, self.llm_model or "gpt-4o-mini"
        return None

    @property
    def dense_enabled(self) -> bool:
        backend = self.embedding_backend
        if backend == "off":
            return False
        if backend == "api":
            return bool(self.embedding_api_key)
        if backend == "local":
            return True
        # auto：有 API key 走 API，否则尝试本地 fastembed
        return bool(self.embedding_api_key) or _fastembed_available()


def _fastembed_available() -> bool:
    try:
        import fastembed  # noqa: F401
        return True
    except Exception:  # noqa: BLE001 —— 依赖探测失败视为不可用
        return False


settings = Settings()
