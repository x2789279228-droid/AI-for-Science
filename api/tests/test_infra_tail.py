"""基础设施与安全补尾：netguard（SSRF 护栏 100%）、jobs 任务池/取消、httppool 关停、
main 的 lifespan / 指标 / CORS / 存储快照。

SSRF 用例把 socket.getaddrinfo 全部打桩（不发起真实 DNS）；lifespan 用例用
TestClient 上下文触发启动/关闭，并把所有后台 worker / 定时器 / 日志 sink 打桩，
断言关闭后没有新增的存活线程。
"""
from __future__ import annotations

import socket
import threading
import time
import types

import pytest

from app import db, httppool, jobs
from app import main as main_mod
from app.config import settings
from app.ratelimit import RateLimiter


@pytest.fixture(autouse=True)
def _restore_global_state():
    """恢复本文件用例可能改动的全局状态：jobs 线程池（lifespan 的 jobs.stop）与 httppool 共享客户端。"""
    from concurrent.futures import ThreadPoolExecutor

    pools = (jobs._pool, jobs._pool_stopped, jobs._tail_pool, jobs._tail_pool_stopped)
    shared = httppool._client
    requests_obj = main_mod._requests
    requests_snapshot = {k: (dict(v) if isinstance(v, dict) else v)
                         for k, v in requests_obj.items()}
    yield
    for attr, stopped_attr, pool, stopped, workers, prefix in (
            ("_pool", "_pool_stopped", pools[0], pools[1], 2, "job"),
            ("_tail_pool", "_tail_pool_stopped", pools[2], pools[3], 1, "tail")):
        cur = getattr(jobs, attr)
        if stopped is False and (cur is not pool or getattr(cur, "_shutdown", False)):
            # 原状态是可用池但被 jobs.stop() 关了：重建等价新池（shutdown 不可逆）
            setattr(jobs, attr, ThreadPoolExecutor(max_workers=workers,
                                                    thread_name_prefix=prefix))
            setattr(jobs, stopped_attr, False)
        else:
            setattr(jobs, attr, pool)
            setattr(jobs, stopped_attr, stopped)
    if shared is None:
        if httppool._client is not None:
            httppool._client = None
    elif httppool._client is not shared:
        httppool._client = None
        httppool.get()   # 原共享客户端可能已被 close_shared 关闭：给后续测试一个可用新客户端
    # /api/metrics 与中间件递增的请求计数：复位到本用例开始前，避免跨用例累计
    requests_obj.clear()
    requests_obj.update(requests_snapshot)


# ---------- netguard：SSRF 护栏 ----------

def test_netguard_rejects_empty_too_long_whitespace_and_bad_shape(monkeypatch):
    """入口结构校验：空串 / 超长或含空白 / 非 http(s) / 带凭据 / 缺主机名各自报错。"""
    from app.netguard import ensure_public_http_url

    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda host, port, proto=0, *a, **k: [
                            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))])

    with pytest.raises(ValueError, match="链接为空"):
        ensure_public_http_url("")
    with pytest.raises(ValueError, match="链接为空"):
        ensure_public_http_url("   ")
    with pytest.raises(ValueError, match="链接过长或含空白字符"):
        ensure_public_http_url("http://example.com/" + "a" * 2048)
    with pytest.raises(ValueError, match="链接过长或含空白字符"):
        ensure_public_http_url("http://example.com/a b.pdf")
    with pytest.raises(ValueError, match="仅支持 http / https 链接"):
        ensure_public_http_url("ftp://example.com/a.pdf")
    with pytest.raises(ValueError, match="仅支持 http / https 链接"):
        ensure_public_http_url("file:///etc/passwd")
    with pytest.raises(ValueError, match="链接不得携带用户名或密码"):
        ensure_public_http_url("http://user:pass@example.com/a.pdf")
    with pytest.raises(ValueError, match="链接不得携带用户名或密码"):
        ensure_public_http_url("http://user@example.com/a.pdf")
    with pytest.raises(ValueError, match="链接缺少主机名"):
        ensure_public_http_url("http:///path/only")
    # max_len 边界：恰好等于上限放行（后续 DNS 打桩为公网）
    ensure_public_http_url("http://x.io", max_len=11)


def test_netguard_dns_failure_and_invalid_address_are_rejected(monkeypatch):
    """解析失败 → 「主机名无法解析」；解析结果不是合法 IP → 「主机名解析结果不是合法地址」。"""
    from app.netguard import ensure_public_http_url

    seen: list[tuple] = []

    def fail(host, port, proto=0, *a, **k):
        seen.append((host, port, proto))
        raise socket.gaierror("name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", fail)
    with pytest.raises(ValueError, match="主机名无法解析"):
        ensure_public_http_url("http://no-such-host.invalid/a.pdf")
    assert seen == [("no-such-host.invalid", 80, socket.IPPROTO_TCP)], \
        "http 默认端口 80，且必须使用 TCP 解析"

    seen.clear()
    with pytest.raises(ValueError, match="主机名无法解析"):
        ensure_public_http_url("https://no-such-host.invalid/a.pdf")
    assert seen == [("no-such-host.invalid", 443, socket.IPPROTO_TCP)], "https 默认端口 443"

    seen.clear()
    with pytest.raises(ValueError, match="主机名无法解析"):
        ensure_public_http_url("https://no-such-host.invalid:8443/a.pdf")
    assert seen == [("no-such-host.invalid", 8443, socket.IPPROTO_TCP)], "显式端口原样传入"

    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda host, port, proto=0, *a, **k: [
                            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("not-an-ip", port))])
    with pytest.raises(ValueError, match="主机名解析结果不是合法地址"):
        ensure_public_http_url("http://garbage-result.example/a.pdf")


@pytest.mark.parametrize("ip", [
    "127.0.0.1",            # 回环
    "10.0.0.5",             # 私网 A
    "172.16.0.1",           # 私网 B
    "192.168.1.10",         # 私网 C
    "169.254.169.254",      # 云元数据 / 链路本地
    "0.0.0.0",              # 未指定地址（非 global）
    "100.64.0.1",           # CGNAT（非 global）
    "::1",                  # IPv6 回环
    "fc00::1",              # IPv6 唯一本地
    "fe80::1",              # IPv6 链路本地
    "::ffff:10.0.0.1",      # IPv4 映射私网
    "::ffff:127.0.0.1",     # IPv4 映射回环
], ids=["loopback_v4", "private_10", "private_172", "private_192", "metadata_linklocal",
        "unspecified_0", "cgnat", "loopback_v6", "unique_local_v6", "linklocal_v6",
        "mapped_private", "mapped_loopback"])
def test_netguard_rejects_non_public_resolved_addresses(monkeypatch, ip):
    """DNS 解析到任何非公网地址（含 IPv4-mapped 写法）一律拒绝。"""
    from app.netguard import ensure_public_http_url

    calls: list[tuple] = []

    def fake(host, port, proto=0, *a, **k):
        calls.append((host, port))
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake)
    with pytest.raises(ValueError, match="不允许访问内网 / 本机 / 链路本地地址"):
        ensure_public_http_url("http://internal.example/x.pdf")
    assert calls == [("internal.example", 80)]


def test_netguard_rejects_when_any_resolved_address_is_private(monkeypatch):
    """多条解析结果（双栈 / 轮询）必须全部为公网：混入一个私网即拒绝。"""
    from app.netguard import ensure_public_http_url

    fake = lambda host, port, proto=0, *a, **k: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", port)),
    ]
    monkeypatch.setattr(socket, "getaddrinfo", fake)
    with pytest.raises(ValueError, match="不允许访问内网 / 本机 / 链路本地地址"):
        ensure_public_http_url("https://dual-stack.example/a.pdf")


def test_netguard_accepts_global_addresses_and_is_public_mapped(monkeypatch):
    """全部解析到公网地址放行；_is_public 对 IPv4-mapped 公网地址还原后为 True。"""
    import ipaddress

    from app.netguard import _is_public, ensure_public_http_url

    def fake_v4(host, port, proto=0, *a, **k):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_v4)
    ensure_public_http_url("http://example.com/paper.pdf")
    ensure_public_http_url("https://example.com/paper.pdf")

    def fake_v6(host, port, proto=0, *a, **k):
        return [(socket.AF_INET6, socket.SOCK_STREAM, 6, "",
                 ("2606:4700:4700::1111", port, 0, 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_v6)
    ensure_public_http_url("https://[2606:4700:4700::1111]/paper.pdf")

    assert _is_public(ipaddress.ip_address("93.184.216.34")) is True
    assert _is_public(ipaddress.ip_address("::ffff:93.184.216.34")) is True
    assert _is_public(ipaddress.ip_address("::ffff:10.0.0.1")) is False
    assert _is_public(ipaddress.ip_address("169.254.169.254")) is False


# ---------- jobs：任务池与取消 ----------

def test_live_tail_pool_rebuilds_after_stop(monkeypatch):
    """tail 池被 stop 关闭后再次取用会持锁重建（不抛 cannot schedule）；未关闭则复用。"""
    old_pool = jobs._tail_pool
    monkeypatch.setattr(jobs, "_tail_pool_stopped", True)
    rebuilt = jobs._live_tail_pool()
    assert isinstance(rebuilt, type(old_pool))
    assert rebuilt is not old_pool, "stopped 状态必须重建新池"
    assert jobs._tail_pool_stopped is False
    assert jobs._live_tail_pool() is rebuilt, "恢复后复用同一池（不重复建）"
    rebuilt.shutdown(wait=False, cancel_futures=True)
    assert old_pool is not None   # 原池由 monkeypatch 在收尾时还原


def test_cancel_job_terminal_and_missing_states(monkeypatch):
    """cancel_job：不存在 → None；终态不改为 cancel_requested 原样返回；queued/running 置请求。"""
    made: list[str] = []

    def _job(status: str) -> str:
        jid = db.create_job("parse", paper_id="p_cancel_probe")
        db.update_job(jid, status=status)
        made.append(jid)
        return jid

    try:
        assert jobs.cancel_job("job_does_not_exist") is None

        done_id = _job("done")
        done = jobs.cancel_job(done_id)
        assert done["id"] == done_id and done["status"] == "done", "终态任务不得被改写"
        assert db.get_job(done_id)["status"] == "done"

        err_id = _job("error")
        assert jobs.cancel_job(err_id)["status"] == "error"

        for active in ("queued", "running"):
            jid = _job(active)
            got = jobs.cancel_job(jid)
            assert got["status"] == "cancel_requested"
            assert "等待阶段边界终止" in got["message"]
            assert db.get_job(jid)["status"] == "cancel_requested"
    finally:
        with db.tx() as c:
            for jid in made:
                c.execute("DELETE FROM jobs WHERE id=?", (jid,))


# ---------- httppool：关停释放共享客户端 ----------

def test_close_shared_closes_client_swallows_errors_and_is_idempotent(monkeypatch):
    """close_shared：关池并置 None；close 抛错被吞；无池时幂等；测试结束恢复原共享客户端变量。"""
    original = httppool._client
    closed: list[int] = []

    class _FakeClient:
        def close(self):
            closed.append(1)

    monkeypatch.setattr(httppool, "_client", _FakeClient())
    httppool.close_shared()
    assert closed == [1], "已建的共享客户端必须被 close"
    assert httppool._client is None, "关停后清空模块级客户端引用"
    httppool.close_shared()          # 已是 None：幂等
    assert closed == [1]

    class _BrokenClient:
        def close(self):
            raise RuntimeError("close failed")

    monkeypatch.setattr(httppool, "_client", _BrokenClient())
    httppool.close_shared()          # close 抛错必须被吞掉
    assert httppool._client is None
    httppool._client = original      # 显式还原共享客户端引用（monkeypatch 兜底同样还原）
    assert httppool._client is original


# ---------- main：存储快照 / CORS / 宿主头 ----------

def test_file_mb_reports_size_and_zero_when_missing(tmp_path):
    """_file_mb：存在文件按 MB 四舍五入一位小数；路径不可达返回 0.0 不抛。"""
    f = tmp_path / "scholar.db"
    f.write_bytes(b"x" * 1_500_000)
    assert main_mod._file_mb(f) == 1.5
    empty = tmp_path / "empty.db"
    empty.write_bytes(b"")
    assert main_mod._file_mb(empty) == 0.0
    assert main_mod._file_mb(tmp_path / "missing.db") == 0.0


def test_storage_stat_handles_disk_usage_failure_and_zero_total(monkeypatch, tmp_path):
    """storage_stat：盘用量失败只置零不抛；total=0 时 free_pct=0；库文件体积逐个统计。"""
    db_file = tmp_path / "scholar.db"
    db_file.write_bytes(b"x" * 2_000_000)
    ck_file = tmp_path / "checkpoints.db"
    ck_file.write_bytes(b"x" * 500_000)
    monkeypatch.setattr(main_mod, "DB_PATH", str(db_file))
    monkeypatch.setattr(main_mod, "CHECKPOINT_DB_PATH", str(ck_file))

    monkeypatch.setattr(main_mod.shutil, "disk_usage",
                        lambda _path: types.SimpleNamespace(free=25_000_000_000,
                                                            total=100_000_000_000))
    st = main_mod.storage_stat()
    assert st["free_gb"] == 25.0 and st["total_gb"] == 100.0 and st["free_pct"] == 25.0
    assert st["scholar_db_mb"] == 2.0 and st["checkpoints_db_mb"] == 0.5
    assert st["scholar_wal_mb"] == 0.0 and st["checkpoints_wal_mb"] == 0.0

    monkeypatch.setattr(main_mod.shutil, "disk_usage",
                        lambda _path: types.SimpleNamespace(free=0, total=0))
    st2 = main_mod.storage_stat()
    assert st2["free_gb"] == 0.0 and st2["total_gb"] == 0.0 and st2["free_pct"] == 0.0

    def denied(_path):
        raise OSError("disk usage unavailable")

    monkeypatch.setattr(main_mod.shutil, "disk_usage", denied)
    st3 = main_mod.storage_stat()
    assert st3["free_gb"] == 0.0 and st3["total_gb"] == 0.0 and st3["free_pct"] == 0.0
    assert st3["scholar_db_mb"] == 2.0, "盘用量失败不影响库文件体积统计"


@pytest.mark.parametrize(("origin", "host", "extra", "want"), [
    ("", "localhost:8100", (), False),
    ("   ", "localhost:8100", (), False),
    ("https://ok.example", "api.example.com", ("https://ok.example",), True),
    ("https://full.example/", "api.example.com", ("https://full.example/",), True),
    ("http://localhost:999999", "localhost:8100", (), False),      # .port 抛 ValueError
    ("ftp://localhost:3000", "localhost:8100", (), False),         # 非 http(s)
    ("http://", "localhost:8100", (), False),                      # 无主机名
    ("http:///only-path", "localhost:8100", (), False),            # 无主机名
    ("http://localhost:3000", "127.0.0.1:8100", (), True),
    ("http://foo.localhost:3000", "127.0.0.1:8100", (), True),
    ("http://127.0.0.1:3000", "8.8.8.8:8100", (), True),           # 环回
    ("http://192.168.1.20:3000", "10.0.0.1:8100", (), True),       # 私网
    ("http://example.com:3000", "example.com:8100", (), False),    # 域名：只认白名单
    ("http://8.8.8.8:3000", "8.8.8.8:8100", (), True),             # 公网 IP 同机
    ("http://8.8.8.8:3000", "9.9.9.9:8100", (), False),            # 公网 IP 异机
    ("http://[2001:4860:4860::8888]:3000", "[2001:4860:4860::8888]:8100", (), True),
    ("http://[2001:4860:4860::8888]:3000", "[2001:4860:4860::8844]:8100", (), False),
], ids=["empty", "blank", "allowlist", "allowlist_dup", "bad_port", "ftp_scheme",
        "no_host_scheme_only", "no_host_path", "localhost", "sub_localhost", "loopback_ip",
        "private_ip", "domain_not_whitelist", "public_same_host", "public_other_host",
        "ipv6_same_host", "ipv6_other_host"])
def test_cors_origin_allowed_branches(origin, host, extra, want):
    """CORS 同机规则各分支：空/白名单/畸形端口/协议/无主机/域名/IP 同机与异机。"""
    assert main_mod.cors_origin_allowed(origin, host, extra) is want


def test_host_of_reads_host_header_and_defaults_empty():
    """_host_of：取小写 host 头（latin-1 解码）；缺头 / headers 为 None 返回空串。"""
    assert main_mod._host_of({"headers": [(b"host", b"demo:8100"), (b"x", b"y")]}) == "demo:8100"
    assert main_mod._host_of({"headers": []}) == ""
    assert main_mod._host_of({}) == ""
    assert main_mod._host_of({"headers": None}) == ""


def test_create_app_cors_allow_any_switch(monkeypatch):
    """CORS_ALLOW_ANY=1 → CORSMiddleware allow_origins=['*']；否则装同机中间件 + CORS_ORIGINS 白名单。"""
    from fastapi.middleware.cors import CORSMiddleware

    monkeypatch.setenv("CORS_ALLOW_ANY", "1")
    any_app = main_mod.create_app()
    assert any(m.cls is CORSMiddleware and m.kwargs.get("allow_origins") == ["*"]
               for m in any_app.user_middleware)

    monkeypatch.setenv("CORS_ALLOW_ANY", "0")
    monkeypatch.setenv("CORS_ORIGINS", " https://a.example , https://b.example ")
    same_app = main_mod.create_app()
    same = [m for m in same_app.user_middleware if m.cls is main_mod._SameSiteCORSMiddleware]
    assert len(same) == 1
    assert same[0].kwargs.get("allow_origins") == ("https://a.example", "https://b.example")
    assert not any(m.cls is CORSMiddleware for m in same_app.user_middleware)


def test_metrics_psutil_failure_reports_zero_process(monkeypatch):
    """psutil 不可用时不阻断 /api/metrics：process 如实归零，其余指标结构不变。"""
    import psutil
    from fastapi.testclient import TestClient

    def boom():
        raise RuntimeError("psutil unavailable")

    monkeypatch.setattr(psutil, "Process", boom)
    client = TestClient(main_mod.app)
    r = client.get("/api/metrics")
    assert r.status_code == 200
    data = r.json()
    assert data["process"] == {"rss_mb": 0.0, "cpu_percent": 0.0}
    assert "storage" in data and "requests" in data and "jobs" in data


# ---------- main.lifespan：启动告警与关停清理 ----------

def _patch_lifespan(monkeypatch, *, tempdir: dict, get_saver, engine_status,
                    tracking_ok: bool = False, memory_ok: bool = False, recovery_n: int = 0,
                    checkpoint_prune: bool = False, visual: bool = False):
    """把 lifespan 会拉起/依赖的全部后台组件替换成记录器（不起真实线程/定时器）。"""
    import app.agents.checkpointer as ck
    import app.memory.worker as memory_worker
    from app import answer_cache, envcheck
    from app.agents import recovery, tracker
    from app.agents.insights import citations
    from app.rag import indexing

    rec: dict = {"register_maintenance": [], "visual_backfill": [], "stop_tracking": 0,
                 "stop_memory": 0, "queue_starts": []}

    monkeypatch.setattr(settings, "rate_limit_per_min", 0)
    monkeypatch.setattr(settings, "memory_worker_interval_s", 60)
    monkeypatch.setattr(settings, "tracking_interval_s", 60)
    monkeypatch.setattr(settings, "checkpoint_prune", checkpoint_prune)
    monkeypatch.setattr(settings, "visual_channel_enabled", visual)
    monkeypatch.setattr(main_mod, "_setup_log", lambda: None)
    monkeypatch.setattr(envcheck, "tempdir_ok", lambda: dict(tempdir))
    monkeypatch.setattr(recovery, "start_recovery_worker", lambda: recovery_n)
    monkeypatch.setattr(ck, "get_saver", get_saver)
    monkeypatch.setattr(ck, "close_saver", lambda: None)
    monkeypatch.setattr(ck, "prune_checkpoints", lambda **k: 0)
    monkeypatch.setattr(tracker, "start_tracking_worker", lambda: tracking_ok)
    monkeypatch.setattr(tracker, "stop_tracking_worker",
                        lambda: rec.__setitem__("stop_tracking", rec["stop_tracking"] + 1))
    monkeypatch.setattr(memory_worker, "start_memory_worker", lambda: memory_ok)
    monkeypatch.setattr(memory_worker, "stop_memory_worker",
                        lambda: rec.__setitem__("stop_memory", rec["stop_memory"] + 1))
    monkeypatch.setattr(memory_worker, "register_maintenance",
                        lambda fn: rec["register_maintenance"].append(fn))
    monkeypatch.setattr(citations, "schedule_startup_drain", lambda *a, **k: None)
    monkeypatch.setattr(indexing, "engine_status", engine_status)
    monkeypatch.setattr(indexing, "schedule_backfill",
                        lambda *a, **k: rec["visual_backfill"].append((a, k)))
    monkeypatch.setattr(answer_cache, "flush_hits", lambda: 0)
    return rec


def _thread_snapshot():
    return set(threading.enumerate())


def _assert_no_new_threads(before: set, timeout_s: float = 2.0) -> None:
    """短轮询等待新增线程退出（AnyIO worker 高负载下可能稍晚退出）；2 秒后仍在才失败。"""
    deadline = time.monotonic() + timeout_s
    snapshot = _thread_snapshot()
    lingering = sorted(t.name for t in snapshot - before if t.is_alive())
    while lingering and time.monotonic() < deadline:
        time.sleep(0.05)
        snapshot = _thread_snapshot()
        lingering = sorted(t.name for t in snapshot - before if t.is_alive())
    assert lingering == [], f"关闭后仍有新增的存活线程：{lingering}"
    forbidden = sorted(t.name for t in snapshot
                       if any(k in t.name.lower() for k in ("memory", "kg", "tracker", "worker")))
    assert forbidden == [], f"后台 worker 线程活过了测试：{forbidden}"


def test_lifespan_startup_warnings_shutdown_steps_and_no_thread_leak(monkeypatch):
    """启动期：临时目录不可用告警 + checkpoint 初始化失败告警 + 引擎陈旧告警 + 各 worker
    维护注入/视觉回填；关停按步执行 tracking/memory/jobs 等且不遗留线程。"""
    from fastapi.testclient import TestClient

    def saver_boom():
        raise RuntimeError("checkpoint db locked")

    rec = _patch_lifespan(
        monkeypatch,
        tempdir={"writable": False, "path": "/tmp", "reason": "denied"},
        get_saver=saver_boom,
        engine_status=lambda: {"stale": 2, "model": "new-embed-model"},
        tracking_ok=True, memory_ok=True, recovery_n=3,
        checkpoint_prune=True, visual=True)
    old_rate = main_mod._limiter.rate
    try:
        before = _thread_snapshot()
        with TestClient(main_mod.app) as client:
            r = client.get("/api/metrics")
            assert r.status_code == 200
        assert rec["stop_tracking"] == 1 and rec["stop_memory"] == 1
        assert len(rec["register_maintenance"]) == 1
        assert callable(rec["register_maintenance"][0])
        assert rec["visual_backfill"] == [((), {"delay": 90.0})]
        _assert_no_new_threads(before)
    finally:
        main_mod._limiter.rate = old_rate


def test_lifespan_engine_status_failure_is_swallowed_and_threads_clean(monkeypatch):
    """启动期嵌入引擎一致性检查抛错：只告警不阻断启动；关停后无新增存活线程。"""
    from fastapi.testclient import TestClient

    def engine_boom():
        raise RuntimeError("engine status down")

    rec = _patch_lifespan(
        monkeypatch,
        tempdir={"writable": True, "fell_back_to_cwd": True, "path": "/tmp"},
        get_saver=lambda: object(),
        engine_status=engine_boom,
        tracking_ok=False, memory_ok=False, recovery_n=0,
        checkpoint_prune=False, visual=False)
    old_rate = main_mod._limiter.rate
    try:
        before = _thread_snapshot()
        with TestClient(main_mod.app) as client:
            assert client.get("/api/metrics").status_code == 200
        assert rec["stop_tracking"] == 1 and rec["stop_memory"] == 1
        assert rec["register_maintenance"] == [] and rec["visual_backfill"] == []
        _assert_no_new_threads(before)
    finally:
        main_mod._limiter.rate = old_rate


# ---------- httppool：懒建共享客户端 ----------

def test_get_creates_shared_client_lazily_and_reuses(monkeypatch):
    """get()：首次懒建 httpx.Client（带连接池限额、无默认超时），之后复用同一实例。"""
    import httpx

    made: list[dict] = []

    class _FakeClient:
        def __init__(self, **kwargs):
            made.append(kwargs)

        def close(self):
            pass

    original = httppool._client
    monkeypatch.setattr(httppool, "_client", None)
    monkeypatch.setattr(httppool.httpx, "Client", _FakeClient)
    c1 = httppool.get()
    c2 = httppool.get()
    assert c1 is c2 and len(made) == 1, "并发/重复取用只能建一个客户端"
    assert made[0]["limits"].max_connections == 64
    assert made[0]["limits"].max_keepalive_connections == 32
    assert made[0]["timeout"] == httpx.Timeout(None)
    httppool._client = original   # 显式还原共享客户端变量


# ---------- jobs：各 submit_* 提交封装 ----------

def test_submit_wrappers_create_jobs_and_dispatch_to_pools(monkeypatch):
    """submit_parse/version_diff/figure_desc/index_tail：建 job 行、投递到正确池与参数。"""
    submitted: list[tuple] = []

    class _Pool:
        def submit(self, fn, *args):
            submitted.append((fn.__name__, args))

    monkeypatch.setattr(jobs, "_live_pool", lambda: _Pool())
    monkeypatch.setattr(jobs, "_live_tail_pool", lambda: _Pool())
    made: list[str] = []
    try:
        j_parse = jobs.submit_parse("p_sub_p")
        made.append(j_parse)
        assert db.get_job(j_parse)["kind"] == "parse"
        assert db.get_job(j_parse)["paper_id"] == "p_sub_p"
        assert submitted[-1] == ("_run_parse", (j_parse, "p_sub_p"))

        j_vd = jobs.submit_version_diff("p_base_x", "p_target_x")
        made.append(j_vd)
        assert db.get_job(j_vd)["kind"] == "version_diff"
        assert db.get_job(j_vd)["paper_id"] == "p_target_x"
        assert submitted[-1] == ("_run_version_diff", (j_vd, "p_base_x", "p_target_x"))

        j_fd = jobs.submit_figure_desc("p_sub_f")
        made.append(j_fd)
        assert db.get_job(j_fd)["kind"] == "figure_desc"
        assert submitted[-1] == ("_run_figure_desc", (j_fd, "p_sub_f"))

        old_queued = db.create_job("index_tail", paper_id="p_sub_t")
        made.append(old_queued)
        running_old = db.create_job("index_tail", paper_id="p_sub_t")
        db.update_job(running_old, status="running")
        made.append(running_old)
        j_tail = jobs.submit_index_tail("p_sub_t", 120, 541)
        made.append(j_tail)
        assert db.get_job(old_queued)["status"] == "cancelled", "同篇旧 queued 续建作业被作废"
        assert "旧窗口作废" in db.get_job(old_queued)["message"]
        assert db.get_job(running_old)["status"] == "running", "running 旧作业不强行中断"
        assert db.get_job(j_tail)["kind"] == "index_tail"
        assert submitted[-1] == ("_run_index_tail", (j_tail, "p_sub_t", 120, 541))
    finally:
        with db.tx() as c:
            for jid in made:
                c.execute("DELETE FROM jobs WHERE id=?", (jid,))


# ---------- main：限流键 / 代理头 / 重端点判定 ----------

def _request(peer="127.0.0.1", headers=(), path="/api/chat", method="POST"):
    from starlette.requests import Request

    scope = {"type": "http", "method": method, "path": path, "scheme": "http",
             "query_string": b"", "headers": [(b"host", b"demo:8100"), *headers]}
    if peer is not None:
        scope["client"] = (peer, 4444)
    return Request(scope)


def test_is_heavy_post_matches_prefixes():
    """_is_heavy_post：重端点前缀（含子路径）命中；只读/未知路径不命中。"""
    assert main_mod._is_heavy_post("/api/chat") is True
    assert main_mod._is_heavy_post("/api/chat/stream") is True
    assert main_mod._is_heavy_post("/api/papers/upload") is True
    assert main_mod._is_heavy_post("/api/health") is False
    assert main_mod._is_heavy_post("/api/chatty") is False


def test_peer_ip_trusts_proxy_headers_only_from_loopback(monkeypatch):
    """_peer_ip：TRUST_PROXY 只在环回对端采信 X-Real-IP / X-Forwarded-For；畸形值回退对端。"""
    monkeypatch.setattr(settings, "trust_proxy", False)
    assert main_mod._peer_ip(_request("93.184.216.34")) == "93.184.216.34"
    assert main_mod._peer_ip(_request("127.0.0.1",
                                      [(b"x-real-ip", b"9.9.9.9")])) == "127.0.0.1"

    monkeypatch.setattr(settings, "trust_proxy", True)
    assert main_mod._peer_ip(_request("127.0.0.1",
                                      [(b"x-real-ip", b"9.9.9.9")])) == "9.9.9.9"
    assert main_mod._peer_ip(_request("127.0.0.1",
                                      [(b"x-forwarded-for", b"1.2.3.4, 5.6.7.8")])) == "1.2.3.4"
    assert main_mod._peer_ip(_request("127.0.0.1",
                                      [(b"x-real-ip", b"not-an-ip")])) == "127.0.0.1"
    assert main_mod._peer_ip(_request("10.0.0.5",
                                      [(b"x-real-ip", b"9.9.9.9")])) == "10.0.0.5", \
        "非环回对端不采信代理头"
    assert main_mod._peer_ip(_request(None)) == ""


def test_rate_limit_key_uses_valid_user_id_or_peer():
    """_rate_limit_key：合法匿名 X-User-Id 优先；超长/含非法字符回退对端；无对端 anonymous。"""
    assert main_mod._rate_limit_key(_request(headers=[(b"x-user-id", b"user_1-a")])) == "user_1-a"
    bad_long = b"u" * 65
    assert main_mod._rate_limit_key(_request("8.8.8.8", [(b"x-user-id", bad_long)])) == "8.8.8.8"
    assert main_mod._rate_limit_key(_request("8.8.8.8", [(b"x-user-id", b"a.b")])) == "8.8.8.8"
    assert main_mod._rate_limit_key(_request(None)) == "anonymous"


def test_shutdown_runs_all_steps_and_reraises_first_error():
    """_shutdown：某步抛错只记录并继续执行后续步骤；全部跑完后重抛第一个错误。"""
    steps: list[str] = []

    def boom1():
        steps.append("boom1")
        raise ValueError("first failure")

    def boom2():
        steps.append("boom2")
        raise RuntimeError("second failure")

    with pytest.raises(ValueError, match="first failure"):
        main_mod._shutdown(("a", boom1), ("b", lambda: steps.append("ok")), ("c", boom2))
    assert steps == ["boom1", "ok", "boom2"], "后续步骤不得因前一步失败被跳过"


def test_rate_limit_429_and_exception_handlers_on_local_app(monkeypatch):
    """限流 429 分支 + 未处理异常/数据库繁忙/写满/其他 OperationalError 的错误出口。"""
    import sqlite3

    from fastapi.testclient import TestClient

    app = main_mod.create_app()

    @app.post("/api/papers/_probe")
    def _probe():
        return {"ok": True}

    @app.get("/api/_boom")
    def _boom():
        raise RuntimeError("boom")

    @app.get("/api/_locked")
    def _locked():
        raise sqlite3.OperationalError("database is locked")

    @app.get("/api/_full")
    def _full():
        raise sqlite3.OperationalError("database or disk is full")

    @app.get("/api/_other")
    def _other():
        raise sqlite3.OperationalError("no such table: nope")

    monkeypatch.setattr(main_mod, "_limiter", RateLimiter(1))
    monkeypatch.setattr(main_mod, "_requests", {"total": 0, "rate_limited": 0, "in_flight": 0,
                                                "by_status": {}})
    client = TestClient(app, raise_server_exceptions=False)

    r1 = client.post("/api/papers/_probe", headers={"x-user-id": "u1", "x-request-id": "rid-1"})
    assert r1.status_code == 200 and r1.headers["x-request-id"] == "rid-1"
    r2 = client.post("/api/papers/_probe", headers={"x-user-id": "u1"})
    assert r2.status_code == 429 and r2.json() == {"detail": "rate_limited"}
    assert r2.headers["x-ratelimit-remaining"] == "0" and r2.headers["x-request-id"]
    assert main_mod._requests["by_status"].get("429") == 1
    assert main_mod._requests["rate_limited"] == 1
    # 不带 X-User-Id 的 TestClient 请求属于进程内豁免（不消耗桶）
    assert client.post("/api/papers/_probe").status_code == 200

    boom = client.get("/api/_boom", headers={"x-request-id": "rid-boom"})
    assert boom.status_code == 500
    assert boom.json()["detail"] == "服务器内部错误，请稍后重试"
    assert boom.headers["x-request-id"] == "rid-boom"
    assert main_mod._requests["by_status"].get("500") == 1, "未处理异常必须计入 by_status"

    locked = client.get("/api/_locked")
    assert locked.status_code == 503 and locked.json()["detail"] == "数据库忙，请稍后重试"
    assert locked.headers.get("retry-after") == "2"
    full = client.get("/api/_full")
    assert full.status_code == 507 and "存储空间不足" in full.json()["detail"]
    other = client.get("/api/_other")
    assert other.status_code == 500 and "no such table" not in other.text

    cors = client.get("/api/metrics", headers={"Origin": "http://localhost:3005"})
    assert cors.status_code == 200
    assert cors.headers.get("access-control-allow-origin") == "http://localhost:3005"


def test_metrics_counts_jobs_by_status():
    """/api/metrics 的 jobs 分状态计数：done/error/queued 计入，其他状态忽略。"""
    from fastapi.testclient import TestClient

    added: list[str] = []
    statuses = ["done", "error", "queued", "cancelled"]
    try:
        for st in statuses:
            jid = db.create_job("probe_metrics", paper_id="p_metrics_probe")
            db.update_job(jid, status=st)
            added.append(jid)
        client = TestClient(main_mod.app)
        data = client.get("/api/metrics").json()
        assert data["jobs"]["done"] >= 1
        assert data["jobs"]["error"] >= 1
        assert data["jobs"]["queued"] >= 1
        assert set(data["jobs"]) == {"done", "error", "queued"}
    finally:
        with db.tx() as c:
            for jid in added:
                c.execute("DELETE FROM jobs WHERE id=?", (jid,))
