"""FastAPI 入口：uvicorn app.main:app --port 8000（Dockerfile / langgraph.json /
api/scripts 共同依赖 `app.main:app` 与 `main._limiter` 的模块级存在——create_app()
只负责组装，模块级 `app` 契约不变）。

Round4 横切生产化：
- RequestId + 限流 + 请求计数中间件（X-Request-Id 回写；重端点 POST 令牌桶限流
  429+Retry-After；进程内计数供 /api/metrics）
- GET /api/metrics：请求计数（内存）+ LLM/任务/翻译（qa_logs 等落库聚合）+ 进程资源
R4：路由文件拆分（papers/jobs/chat/audit 经 routes 门面）；/api/metrics 的进程
计数器留在本模块（计数器生命周期与应用实例同源）。
"""
from __future__ import annotations

import ipaddress
import os
import shutil
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.gzip import DEFAULT_EXCLUDED_CONTENT_TYPES, GZipMiddleware

from . import db, httppool, jobs, threads_store
from .agents import recovery
from .agents import tracker as tracker_worker
from .api_routes.annotation_routes import router as annotation_router
from .api_routes.artifact_routes import router as artifact_router
from .api_routes.claims_routes import router as claims_router
from .api_routes.copilot_routes import router as copilot_router
from .api_routes.discover_routes import router as discover_router
from .api_routes.export_routes import router as export_router
from .api_routes.graph_routes import router as graph_router
from .api_routes.memory_routes import router as memory_router
from .api_routes.recommend_routes import router as recommend_router
from .api_routes.routes import router as routes_router
from .api_routes.threads_routes import router as threads_router
from .api_routes.tracking_routes import router as tracking_router
from .api_routes.translate_routes import router as translate_router
from .config import CHECKPOINT_DB_PATH, DATA_DIR, DB_PATH, settings
from .log import logger
from .log import setup as _setup_log
from .ratelimit import RateLimiter

_STARTED_AT = time.time()
_requests_lock = threading.Lock()
_requests = {"total": 0, "rate_limited": 0, "in_flight": 0,
             "by_status": {}}
# 密闭测试（conftest）置 RATE_LIMIT_PER_MIN=0 关闭；宿主 .env 缺省时生产默认 30
_limiter = RateLimiter(settings.rate_limit_per_min)

# 重端点：LLM/外部 API/解析密集的 POST（限流只防滥用，不拦只读 GET）。
# /api/memory（简报 LLM 复核）、/api/tracking（arXiv 拉取）、/api/terminology（导入）此前漏网。
_HEAVY_POST_PREFIXES = (
    "/api/chat", "/api/papers", "/api/translate", "/api/copilot",
    "/api/discover", "/api/graph", "/api/ideas", "/api/future-checks",
    "/api/recommendations", "/api/subscriptions", "/api/threads",
    "/api/memory", "/api/tracking", "/api/terminology",
)


def _is_heavy_post(path: str) -> bool:
    return any(path == p or path.startswith(p + "/") for p in _HEAVY_POST_PREFIXES)


_MAX_RATE_KEY = 64


def _peer_ip(request: Request) -> str:
    """对端地址（限流分桶用）。默认就是 TCP 对端；TRUST_PROXY=1 且对端是环回地址
    （反代与 API 同机，见 deploy/nginx.conf）时改认 X-Real-IP / 首个 X-Forwarded-For。

    不开的后果：经 Nginx / Caddy 转发后所有用户的对端都是 127.0.0.1——全体共用一个
    30 次/分的桶，评委越多越容易互相挤成 429。只在环回对端上采信，直连客户端伪造
    这两个头无效。"""
    peer = request.client.host if request.client else ""
    if settings.trust_proxy and peer in ("127.0.0.1", "::1", "localhost"):
        fwd = (request.headers.get("x-real-ip")
               or request.headers.get("x-forwarded-for", "").split(",")[0]).strip()
        if fwd:
            try:
                return str(ipaddress.ip_address(fwd))
            except ValueError:
                pass   # 畸形头：按对端地址算
    return peer


def _rate_limit_key(request: Request) -> str:
    """限流桶键：X-User-Id（规整后）优先，否则对端地址。原始头既不限长也不限字符——
    任意长的头做键会白白驻留内存；规整口径与 recommend 路由的 _uid 一致（≤64、仅字母数字 - _）。"""
    uid = (request.headers.get("x-user-id") or "").strip()
    if 0 < len(uid) <= _MAX_RATE_KEY and uid.replace("-", "").replace("_", "").isalnum():
        return uid
    return _peer_ip(request) or "anonymous"


# ---------- CORS：默认只放行「同机」来源 ----------
# 后端无鉴权：任意来源（旧版 allow_origins=["*"]）意味着用户浏览器里打开的任何网页都能读写
# 本机 8100 的全部接口（删论文、触发 LLM 调用）。默认改为：
#   ① 环回来源（localhost / 127.0.0.1 / ::1，任意端口）——本机开发、docker compose；
#   ② 私网 IP 来源——局域网演示（评委机访问 http://<演示机IP>:3000）；
#   ③ 与本 API 同一个 IP 的来源——云服务器 IP 直连（:3000 的前端调 :8100 的后端）。
# 域名来源不在其列：显式写进 CORS_ORIGINS（逗号分隔）；否则借「同主机」规则可被 DNS
# rebinding 冒充。CORS_ALLOW_ANY=1 恢复旧的任意来源口径。

_cors_request_host: ContextVar[str] = ContextVar("cors_request_host", default="")
# 本次请求的编号：中间件写入，异常处理函数读取（通用异常在最外层才被接住，
# 那时拿不到 request.state，只能走上下文变量）
_request_id_ctx: ContextVar[str] = ContextVar("request_id", default="")


def _shutdown(*steps: tuple[str, Callable[[], None]]) -> None:
    """关停清理逐项执行到底：某一步抛错只记录、不跳过后面的；全部跑完后重抛第一个错误
    （保留「关停出了问题」的可见性，但不让它连累其余清理）。"""
    first: Exception | None = None
    for name, step in steps:
        try:
            step()
        except Exception as e:  # noqa: BLE001 —— 关停路径：记下并继续清下一步
            if first is None:
                first = e
            logger.opt(exception=e).error(
                f"关停步骤失败 {name}: {type(e).__name__}: {e}", module="lifespan")
    if first is not None:
        raise first


def _file_mb(path: Path) -> float:
    try:
        return round(path.stat().st_size / 1e6, 1)
    except OSError:
        return 0.0   # 库还没建 / 路径不可达：如实为 0，不阻断指标


def storage_stat() -> dict:
    """存储体积快照（只读）：数据盘剩余空间 + 两个库文件及其 WAL 的体积。

    库文件只增不删是本机实际发生过的状况（checkpoints.db 曾到 400MB+）——指标里看得见，
    才能在演示机写满之前发现。任何一项取不到都如实为 0，绝不让 /api/metrics 因此失败。"""
    out = {"free_gb": 0.0, "total_gb": 0.0, "free_pct": 0.0,
           "scholar_db_mb": 0.0, "scholar_wal_mb": 0.0,
           "checkpoints_db_mb": 0.0, "checkpoints_wal_mb": 0.0}
    try:
        du = shutil.disk_usage(DATA_DIR)
        out["free_gb"] = round(du.free / 1e9, 1)
        out["total_gb"] = round(du.total / 1e9, 1)
        out["free_pct"] = round(du.free * 100.0 / du.total, 1) if du.total else 0.0
    except OSError:
        pass
    out["scholar_db_mb"] = _file_mb(Path(DB_PATH))
    out["scholar_wal_mb"] = _file_mb(Path(str(DB_PATH) + "-wal"))
    out["checkpoints_db_mb"] = _file_mb(Path(CHECKPOINT_DB_PATH))
    out["checkpoints_wal_mb"] = _file_mb(Path(str(CHECKPOINT_DB_PATH) + "-wal"))
    return out


def cors_extra_origins() -> tuple[str, ...]:
    raw = os.environ.get("CORS_ORIGINS", "")
    return tuple(o.strip() for o in raw.split(",") if o.strip())


def cors_origin_allowed(origin: str, host: str, extra: tuple[str, ...] = ()) -> bool:
    """来源 origin 能否跨域访问 Host 为 host（形如 `ip:port`）的本 API。纯函数，便于单测。"""
    origin = (origin or "").strip()
    if not origin or origin in extra:
        return bool(origin)
    try:
        o = urlsplit(origin)
        h = urlsplit("//" + (host or ""))
        _ = o.port   # 越界端口只在读取 .port 时才抛 ValueError（urlsplit 本身不校验）
    except ValueError:   # 畸形端口等
        return False
    if o.scheme not in ("http", "https"):
        return False
    o_host, h_host = (o.hostname or "").lower(), (h.hostname or "").lower()
    if not o_host:
        return False
    if o_host == "localhost" or o_host.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(o_host)
    except ValueError:
        return False   # 域名来源：只认 CORS_ORIGINS 白名单（上面已判）
    if ip.is_loopback or ip.is_private:
        return True
    return o_host == h_host   # 公网 IP：仅当与本 API 同机


def _host_of(scope) -> str:
    for k, v in scope.get("headers") or []:
        if k == b"host":
            return v.decode("latin-1")
    return ""


class _SameSiteCORSMiddleware(CORSMiddleware):
    """CORS 中间件：静态白名单之外按「同机」规则放行（见 cors_origin_allowed）。
    请求 Host 经 ContextVar 交给 is_allowed_origin——中间件单实例并发处理请求，不能存 self。"""

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "http":
            _cors_request_host.set(_host_of(scope))
        await super().__call__(scope, receive, send)

    def is_allowed_origin(self, origin: str) -> bool:
        return super().is_allowed_origin(origin) \
            or cors_origin_allowed(origin, _cors_request_host.get())


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _setup_log()
    db.init_db()
    threads_store.init()
    jobs.start()
    # 环境自检（T1）：临时目录不可用时 SQLite 溢出/VACUUM/评测脚本都会随机炸——
    # 启动即如实告警（细节见 app/envcheck.py；不改 env，处置留给启动脚本/运维）。
    # 注：S5 曾试验「TEMP 损坏自动改写系统临时目录」，实测本机 Python 对系统
    # 临时目录的写入会挂起/失败（Git Bash 却可写），自动改写反而危险，已回退。
    from .envcheck import tempdir_ok
    _td = tempdir_ok()
    if not _td["writable"]:
        logger.warning(f"临时目录不可用（{_td}）——SQLite 溢出/评测脚本可能随机失败，"
                       "请修正 TMPDIR/TEMP 指向存在的本机路径", module="envcheck")
    elif _td.get("fell_back_to_cwd"):
        logger.warning(f"tempfile 退回当前目录（{_td['path']}）——TMPDIR/TEMP 指向了"
                       "Python 无法解析的路径（如 Git Bash 的 /tmp），临时文件会写进仓库",
                       module="envcheck")
    _limiter.rate = max(0, int(settings.rate_limit_per_min))   # 与导入期同源（env 可调）
    n = recovery.start_recovery_worker()  # 断点续跑：恢复上次崩溃/失败遗留的会话线程
    if n:
        logger.info(f"已派发 {n} 个未完成会话线程的后台续跑", module="recovery")
    try:
        from .agents.checkpointer import get_saver
        get_saver()   # checkpoint 库在启动时建表：被其他进程占用时启动即失败，而非拖到首个问答请求
    except Exception as e:  # noqa: BLE001 —— 不阻断启动；首个问答请求会再次尝试并如实报错
        logger.warning(f"checkpoint 库初始化失败（问答断点续跑暂不可用）: {type(e).__name__}: {e}",
                       module="checkpoint")
    if tracker_worker.start_tracking_worker():  # 模块四 P0-3：arXiv 定时追踪
        logger.info(f"arXiv 追踪 worker 已启动（间隔 {tracker_worker.settings.tracking_interval_s}s）",
                    module="tracking")
    from .memory import worker as memory_worker
    if memory_worker.start_memory_worker():     # 模块七 P1：巩固 worker（强度/FSM 复核/简报预热）
        logger.info(f"记忆巩固 worker 已启动（间隔 {settings.memory_worker_interval_s}s）",
                    module="memory")
    if settings.checkpoint_prune:
        # checkpoint 修剪挂在巩固 worker 的维护 tick 上（worker 不 import agents：分层守卫，
        # 故由这里注入）。只清已结束会话的冗余 checkpoint，每线程保留最新一条。
        from .agents.checkpointer import prune_checkpoints
        memory_worker.register_maintenance(
            lambda: {"checkpoints": prune_checkpoints(vacuum_min_free_mb=256)})
    # 引用意图的 LLM 判定挪到后台后，全库待判条目在启动后自行消化：
    # 第一个打开图谱的人不再撞上冷构建里的 LLM 批次
    from .agents.insights.citations import schedule_startup_drain
    schedule_startup_drain()
    # 四通道检索：换过文本嵌入引擎时如实告警——未重嵌的论文 dense 通道缺席（账本按篇判定）。
    # 只提示不自动重嵌：全库重嵌受嵌入端点配额制约，由 scripts/backfill_embeddings.py --reembed 执行。
    try:
        from .rag.indexing import engine_status
        st = engine_status()
        if st["stale"]:
            logger.warning(f"嵌入引擎已是 {st['model']}，但 {st['stale']} 篇论文的向量仍由旧模型产出"
                           f"（dense 对其缺席）——运行 scripts/backfill_embeddings.py --reembed 重嵌",
                           module="embed")
    except Exception as e:  # noqa: BLE001 —— 启动期诊断，失败不影响服务
        logger.warning(f"嵌入引擎一致性检查失败: {type(e).__name__}: {e}", module="embed")
    # GraphRAG：库里还没有实体图、或有论文的二档状态是 unavailable / error（LLM 现在可用了）
    # 时，启动后延迟在后台补建——与引用意图补判同一口径，不占启动路径。
    from .rag import kg as _kg
    _kg.build.schedule_startup_build()
    _kg.summaries.schedule_startup_summaries()   # 有图但社区摘要没补齐（上次 LLM 不可用）→ 补生成
    # 四通道检索 · 视觉通道：开关打开时启动后延迟在后台补建视觉向量（按裁图签名增量，可中断续跑）
    if settings.visual_channel_enabled:
        from .rag.indexing import schedule_backfill as _visual_backfill
        _visual_backfill(delay=90.0)
    try:
        yield
    finally:
        # 逐项独立保护：finally 只保证「进入这个块」，块内第一步抛错，后面的语句照样被跳过
        # （运行中的解析线程会拖住进程退出）——每一步各自 try，全部跑完再抛出第一个错误
        from . import answer_cache as _ac
        from .agents import checkpointer as _ck
        _shutdown(("tracking", tracker_worker.stop_tracking_worker),
                  ("memory", memory_worker.stop_memory_worker),
                  ("jobs", jobs.stop),
                  # P6/修复一轮#7：未落库的命中计数随关停写回
                  ("ac_flush_hits", _ac.flush_hits),
                  # P9：checkpoint writer 线程收尾（flush 剩余批次后停线程）
                  ("ckpt_writer", _ck.close_saver),
                  # P5：释放共享 HTTP 连接池（keep-alive 池，关停尽力而为）
                  ("httppool", httppool.close_shared))


def create_app() -> FastAPI:
    """组装应用（中间件 + /api/metrics + 11 个路由，注册顺序与基线一致）。"""
    app = FastAPI(title="科研助手 Agent API", version="0.1.0", lifespan=lifespan)
    # JSON 响应压缩（docir 单页 ~100KB、图谱 ~1MB；SSE 与 PDF 已排除）：
    # 在 CORS 之前注册 → 实际位于 CORS 内层，压缩响应仍带跨域头。
    app.add_middleware(
        GZipMiddleware,
        minimum_size=1024,
        compresslevel=6,
        exclude_content_types=(*DEFAULT_EXCLUDED_CONTENT_TYPES, "application/pdf"),
    )
    # 跨域暴露：pdf.js 读取 Accept-Ranges / Content-Length 以启用 Range 按块加载。
    _expose = ["Accept-Ranges", "Content-Range", "Content-Length", "Content-Disposition", "ETag"]
    if os.environ.get("CORS_ALLOW_ANY", "0") == "1":
        app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"],
                           allow_headers=["*"], expose_headers=_expose)
    else:
        app.add_middleware(_SameSiteCORSMiddleware, allow_origins=cors_extra_origins(),
                           allow_methods=["*"], allow_headers=["*"], expose_headers=_expose)

    # ---------- 异常出口：JSON 错误体 + 请求编号 ----------
    # 此前端点里冒出来的未处理异常只有一行纯文本 Internal Server Error：前端只能报「HTTP 500」，
    # 响应不带 X-Request-Id（中间件在 call_next 抛错后没机会补），日志里也对不上是哪一次请求。
    # 编号经 ContextVar 交给处理函数：通用异常由最外层的 ServerErrorMiddleware 接住，
    # 那里在中间件的任务上下文里跑，读得到。

    def _error(status: int, detail: str, request: Request, **headers: str) -> JSONResponse:
        rid = _request_id_ctx.get("")
        if rid:
            headers["X-Request-Id"] = rid
        return JSONResponse({"detail": detail, "request_id": rid}, status_code=status,
                            headers=headers or None)

    @app.exception_handler(Exception)
    async def _unhandled_exception(request: Request, exc: Exception):
        """未处理异常 → JSON 500。异常照常向上重抛（Starlette 约定）：uvicorn 仍打完整堆栈，
        TestClient 的 raise_server_exceptions 语义不变；这里只补一行带请求编号的索引。"""
        rid = _request_id_ctx.get("")
        logger.bind(request_id=rid).error(
            f"未处理异常 {type(exc).__name__}: {exc} · {request.method} {request.url.path}",
            module="http")
        return _error(500, "服务器内部错误，请稍后重试", request)

    @app.exception_handler(sqlite3.OperationalError)
    async def _sqlite_unavailable(request: Request, exc: sqlite3.OperationalError):
        """SQLite 繁忙 / 写满：是「稍后重试」而不是代码缺陷——给可操作的状态码与 Retry-After，
        不再与普通 500 混在一起（前端照常读到 detail 文案）。其余 OperationalError 原样上抛。"""
        msg = str(exc).lower()
        if "locked" in msg or "busy" in msg:
            logger.warning(f"数据库繁忙（已回 503）· {request.method} {request.url.path}",
                           module="db", request_id=_request_id_ctx.get(""))
            return _error(503, "数据库忙，请稍后重试", request, **{"Retry-After": "2"})
        if "full" in msg:
            logger.error(f"数据库/磁盘已满 · {request.method} {request.url.path}",
                         module="db", request_id=_request_id_ctx.get(""))
            return _error(507, "存储空间不足，请联系管理员清理磁盘", request)
        raise exc

    @app.middleware("http")
    async def _request_id_and_ratelimit(request: Request, call_next):
        """① X-Request-Id（透传或生成，回写响应+日志绑定）；
        ② 重端点 POST 令牌桶限流（匿名 X-User-Id / client host 分桶，429+Retry-After）；
        ③ 进程内请求计数（/api/metrics 数据源）。"""
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
        _request_id_ctx.set(rid)
        with _requests_lock:
            _requests["total"] += 1
            _requests["in_flight"] += 1
        t0 = time.monotonic()
        try:
            if request.method == "POST" and _limiter.rate > 0 and _is_heavy_post(request.url.path):
                key = _rate_limit_key(request)
                # 进程内验收脚本豁免（TestClient host 恒为 testclient）：限流对象是网络滥用方，
                # 不是自家 eval/bench（e2e 走真端口照常受限）。豁免只认「无 X-User-Id 且对端
                # 就是 testclient」——此前只比对 key 字面量，网络上带 X-User-Id: testclient 即可绕过。
                in_process = (not request.headers.get("x-user-id") and request.client is not None
                              and request.client.host == "testclient")
                ok, retry = (True, 0.0) if (in_process or not key) else _limiter.allow(key)
                if not ok:
                    # in_flight 只在 finally 扣一次（此处再扣会与 finally 重复，计数变负）
                    with _requests_lock:
                        _requests["rate_limited"] += 1
                        _requests["by_status"]["429"] = _requests["by_status"].get("429", 0) + 1
                    logger.warning(f"rate_limited {key} {request.url.path}", module="ratelimit",
                                   request_id=rid)
                    return JSONResponse({"detail": "rate_limited"},
                                        status_code=429,
                                        headers={"Retry-After": str(max(1, int(retry) + 1)),
                                                 "X-RateLimit-Limit": str(_limiter.rate),
                                                 "X-RateLimit-Remaining": "0",
                                                 "X-Request-Id": rid})
            try:
                response = await call_next(request)
            except Exception:
                # 通用异常在 call_next 里重新抛出（最外层才转成响应）——这里补记状态码，
                # 否则 /api/metrics 的 by_status 里永远看不到 500
                with _requests_lock:
                    _requests["by_status"]["500"] = _requests["by_status"].get("500", 0) + 1
                raise
            response.headers["X-Request-Id"] = rid
            with _requests_lock:
                _requests["by_status"][str(response.status_code)] = \
                    _requests["by_status"].get(str(response.status_code), 0) + 1
            return response
        finally:
            with _requests_lock:
                _requests["in_flight"] -= 1
            logger.bind(request_id=rid).debug(
                f"{request.method} {request.url.path} {(time.monotonic() - t0) * 1000:.0f}ms",
                module="http")

    @app.get("/api/metrics")
    def get_metrics():
        """运行指标：内存请求计数 + 落库聚合（LLM/任务/翻译）+ 进程资源 + 存储体积。只读、无敏感信息。"""
        with _requests_lock:
            req = {k: (dict(v) if isinstance(v, dict) else v) for k, v in _requests.items()}
        llm = db.query("SELECT COUNT(*) c, COALESCE(SUM(prompt_tokens),0) pt,"
                       " COALESCE(SUM(completion_tokens),0) ct,"
                       " COALESCE(AVG(latency_ms),0) avg_ms FROM qa_logs")[0]
        jobs_stat = {"done": 0, "error": 0, "queued": 0}
        for r in db.query("SELECT status, COUNT(*) c FROM jobs GROUP BY status"):
            if r["status"] in jobs_stat:
                jobs_stat[r["status"]] = r["c"]
        papers = db.query("SELECT COUNT(*) c FROM papers WHERE status='active'")[0]["c"]
        translations = db.query("SELECT COUNT(*) c FROM translations")[0]["c"]
        proc = {"rss_mb": 0.0, "cpu_percent": 0.0}
        try:
            import psutil
            p = psutil.Process()
            proc = {"rss_mb": round(p.memory_info().rss / 1e6, 1), "cpu_percent": p.cpu_percent(0.0)}
        except Exception as e:  # noqa: BLE001 —— psutil 不可用则如实为 0（不阻断指标）
            logger.debug(f"psutil 不可用：{type(e).__name__}", module="metrics")
        return {"uptime_s": round(time.time() - _STARTED_AT, 0),
                "rate_limit_per_min": _limiter.rate,
                "requests": req, "llm": {"calls": llm["c"], "prompt_tokens": llm["pt"],
                                         "completion_tokens": llm["ct"],
                                         "avg_latency_ms": round(llm["avg_ms"], 0)},
                "jobs": jobs_stat, "papers": papers, "translations": translations,
                "process": proc, "storage": storage_stat()}

    # 注册顺序与基线 routes.py 单文件顺序一致：metrics（中间件后首个）→
    # papers/jobs/chat/audit（原 routes.py 顺序，经门面展开）→ 其余 10 个路由。
    app.include_router(routes_router)      # 内部按 papers → jobs → chat → audit 展开
    app.include_router(threads_router)
    app.include_router(translate_router)
    app.include_router(discover_router)
    app.include_router(graph_router)
    app.include_router(annotation_router)
    app.include_router(export_router)
    app.include_router(tracking_router)
    app.include_router(recommend_router)
    app.include_router(memory_router)
    app.include_router(copilot_router)
    app.include_router(artifact_router)    # V1 校验总线：证据清单只读导出
    app.include_router(claims_router)      # V2 论断图谱：节点/清单/冲突（只读）
    return app


app = create_app()
