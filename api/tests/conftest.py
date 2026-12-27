"""会话级密闭夹具：在**任何 app 模块导入之前**固定本 pytest 进程的唯一数据目录。

此前各测试模块用 setdefault 各自设 SCHOLAR_DATA_DIR，但 app.config 只在首次导入时读 env
——整个进程实际共用第一个导入者的目录，跨模块/跨次运行数据互相污染（如 insights 的
pA「Attention Is All You Need」被 e2e 去重用例误匹配）。conftest 先于收集执行，彻底隔离。
"""
from __future__ import annotations

import os
import uuid
from pathlib import Path

_SESSION_DIR = Path(__file__).parent / f"_ses_{uuid.uuid4().hex[:8]}"
os.environ["SCHOLAR_DATA_DIR"] = str(_SESSION_DIR)

# pytest 的 basetemp（tmp_path 夹具 / pytest-of-<user>/ 溢出目录）也钉进会话目录。
# 旧口径继承 shell 环境：Git Bash 常见 TMPDIR=/tmp，原生 Windows Python 解析不了会
# 退回「当前目录」（= api/），仓库里因此堆积过 api/pytest-of-Admin/ 与临时库残骸。
os.environ["PYTEST_DEBUG_TEMPROOT"] = str(_SESSION_DIR)

# 凭据密闭（本机全局 env 泄漏史：MINIMAX_API_KEY 全局存在，必须**直接赋值**清空，
# setdefault 对已存在的全局 key 无效——test_4_audit_log 曾因此 llm_configured=True）
for _k in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_PROVIDER", "DEEPSEEK_API_KEY",
           "MINIMAX_API_KEY", "DASHSCOPE_API_KEY", "RERANK_API_KEY"):   # v2.3.0 仓库 .env 有 rerank key，须显式清空
    os.environ[_k] = ""
os.environ.setdefault("MINERU_ENABLED", "off")
os.environ.setdefault("EMBEDDING_BACKEND", "off")
# 分级索引 S3：自动后段续建在测试密闭中关闭（长文档夹具上传会触发 index_tail，
# 百分钟级作业会拖死测试进程；续建专项测试直接调 _run_index_tail / 门面）
os.environ["SCHOLAR_DISABLE_INDEX_TAIL"] = "1"
# Round4：限流在密闭测试中关闭（限流专项测试自行注入桶参数）
os.environ["RATE_LIMIT_PER_MIN"] = "0"
# 每日 LLM 额度同样关闭：全套用例在同一进程里打桩调用 chat() 上千次，按默认 2000 计
# 跑到后半程就会被自己的额度拒绝（额度专项测试自行 monkeypatch settings.daily_llm_limit）
os.environ["DAILY_LLM_LIMIT"] = "0"

# 上一批会话目录清理（防积盘）。始终保留最近 8 个（并行 pytest 各占一个会话目录，
# 按「最近 3 个」清理会删掉仍在运行进程的目录，表现为随机的文件缺失失败）；
# 其余超过 15 分钟即删——全量套件约 6 分钟，15 分钟足够覆盖「刚结束的前一批」，
# 又不会像旧口径（2 小时）那样让一次调试循环堆出几十个目录。
def _prune_old_sessions() -> None:
    import shutil
    import time

    try:
        now = time.time()
        sessions = sorted(Path(__file__).parent.glob("_ses_*"),
                          key=lambda p: p.stat().st_mtime, reverse=True)
        for old in sessions[8:]:
            if now - old.stat().st_mtime > 15 * 60:
                shutil.rmtree(old, ignore_errors=True)
    except OSError:
        pass


_prune_old_sessions()

# 全局出网拦截（默认拒绝、显式放行）：必须在任何测试 / 后台线程发起请求前安装。
# 覆盖 httpx 同步/异步 transport、urllib/裸 socket、asyncio selector+proactor 入口与 DNS；
# 回环放行；`@pytest.mark.allow_network` 或 SCHOLAR_TESTS_ALLOW_NETWORK=1 显式放行。
from tests import _network_guard

_network_guard.install()

# 导入 app 触发 config 求 env（在唯一目录下建 data 结构）
import pytest

from app import cache as _cache
from app import db as _db
from app.config import DATA_DIR as _DATA_DIR

assert str(_DATA_DIR).startswith(str(_SESSION_DIR)), "数据目录隔离失效"
_db.init_db()


# 顺序随机化（T3-5，pytest-randomly 的免依赖等价物）：PYTEST_ORDER_SEED 未设 =
# 不洗牌（保持既有全绿基线）；设为任意整数（或 "random"）= 以该种子洗牌收集顺序，
# 暴露顺序依赖。失败复现：PYTEST_ORDER_SEED=<打印值> 重跑即得同一顺序。
def _shuffle_items(config, items):
    import random

    raw = os.environ.get("PYTEST_ORDER_SEED", "")
    if not raw:
        return
    seed = random.SystemRandom().randint(0, 10**9) if raw == "random" else int(raw)
    random.Random(seed).shuffle(items)
    print(f"[order] PYTEST_ORDER_SEED={seed}（复现：设同值重跑）")


def pytest_collection_modifyitems(config, items):
    _shuffle_items(config, items)


@pytest.fixture(autouse=True)
def _network_guard_allow_marker(request):
    """`@pytest.mark.allow_network`：仅该用例放行真实出网（默认拒绝非回环连接）。"""
    allow = request.node.get_closest_marker("allow_network") is not None
    prev = _network_guard.set_test_allowance(allow)
    yield
    _network_guard.set_test_allowance(prev)


@pytest.fixture(autouse=True)
def _pin_chunk_context_none():
    """深挖工程 2.6：生产默认档为 llm（A/B 采纳）；单测基线钉 none——
    手播 chunks/vec 的检索单测走旧实现等价路径，ctx 档用例自行 monkeypatch 覆盖。"""
    from app.config import settings as _settings
    _prev = _settings.chunk_context_mode
    _settings.chunk_context_mode = "none"
    yield
    _settings.chunk_context_mode = _prev


@pytest.fixture(autouse=True)
def _isolate_app_caches():
    """每个测试前清空进程内 TTL 缓存：部分测试直接经 db.tx 改库（绕过端点的
    revision bump），缓存跨测试存活会把陈旧载荷漏给后续断言。生产无影响。"""
    _cache.clear_all()
    yield


@pytest.fixture(autouse=True)
def _no_background_kg_build(monkeypatch):
    """实体图后台构建 / 社区摘要后台生成在单测里关闭：入库 / 删除用例都会排队一次重建，后台线程
    改库并 bump revision，会让缓存类断言随机翻车（启动延迟构建的定时器同理）。构建与摘要本身由
    test_kg_* 直接调 build_all / summarize_pending；触发器用例自行还原。"""
    from app.rag import kg as _kg
    monkeypatch.setattr(_kg.build, "schedule", lambda delay=0.0: True)
    monkeypatch.setattr(_kg.build, "schedule_startup_build", lambda delay_s=25.0: None)
    monkeypatch.setattr(_kg.summaries, "schedule", lambda delay=0.0: True)
    monkeypatch.setattr(_kg.summaries, "schedule_startup_summaries", lambda delay_s=40.0: None)
    from app.rag import indexing as _indexing
    monkeypatch.setattr(_indexing.visual, "schedule_backfill", lambda *a, **k: True)


@pytest.fixture(autouse=True)
def _rerank_single_channel(monkeypatch):
    """重排多通道路由（rerank_fallback_model / rerank_thinking_model）在单测里默认关闭：
    .env 若配置了兜底/思考模型，会让「失败一次」类用例多出一次兜底调用。路由行为由
    test_rerank_routing.py 显式设置并还原。"""
    from app.config import settings as _settings
    monkeypatch.setattr(_settings, "rerank_fallback_model", "")
    monkeypatch.setattr(_settings, "rerank_thinking_model", "")
    yield


@pytest.fixture(autouse=True)
def _chat_gate_off(monkeypatch):
    """P9 动作2 的 chat worker 闸在单测默认关闭（limit=0 → 无界 spawn，旧行为）：
    避免跨用例残留的 daemon worker 线程占住名额，把无关用例误判成 429。限流逻辑由
    test_perf_plan.py 直接构造 ChatGate / monkeypatch spawn_chat 显式覆盖。"""
    from app import sse as _sse
    from app.config import settings as _settings
    monkeypatch.setattr(_settings, "chat_worker_limit", 0)
    _sse.reset_chat_gate()
    yield
    _sse.reset_chat_gate()
