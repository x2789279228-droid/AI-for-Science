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
    # ChatGLM 式深度思考：仅 responder 流式调用启用（reasoning_content 经 SSE reasoning_delta
    # 下发）。置 0 全局熔断——无论前端每请求开关状态如何一律直出（结构化调用始终关闭思考）。
    llm_qa_thinking: bool = True

    # Embedding / Rerank
    embedding_api_key: str = ""
    embedding_base_url: str = "https://api.siliconflow.cn/v1"
    embedding_model: str = "BAAI/bge-m3"
    embedding_backend: str = "auto"  # auto | api | local | off
    rerank_api_key: str = ""
    rerank_base_url: str = "https://api.siliconflow.cn/v1"
    rerank_model: str = "BAAI/bge-reranker-v2-m3"
    # 重排输入侧开关（docs/检索层小改-方案.md §三.3；默认=旧版行为，A/B 证实有效才打开）
    rerank_doc_context: bool = False   # 重排输入每块前加「论文标题 › 章节路径」
    rerank_doc_chars: int = 1200       # 重排输入截断字符数
    summary_rrf_weight: float = 1.0    # kind=summary 章节概览块融合后乘权（1.0=不加权）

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
    # 长文档分级索引（S2）：sync_pages=上传同步建索引的正文页数（前段，秒级~分钟级）；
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
    api_port: int = 8000
    # L4 语义支持 judge（verify.py）：批量一次调用判 claim 能否被证据推出；0 关闭
    semantic_judge: bool = True
    # 检索面可答性 judge（v2.3.0 分级作答）：verifier 规则判缺时 LLM 逐面复核
    # 「证据能否真正回答该面」（表格命中≠可回答）；关闭则纯标签口径。0 关闭
    aspect_judge: bool = True
    # Prompt A/B 开关（app/prompts/*.yaml 的 variants 档位）：default | strict，运行时可切
    prompt_variant: str = "default"
    # 深挖工程 0.3：独立判卷器（eval_judge）——默认关思考；可换模型降低同源偏好
    eval_judge_thinking: bool = False
    eval_judge_model: str = ""   # 空 = 同问答模型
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
