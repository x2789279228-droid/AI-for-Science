"""全局出网拦截自检（tests/conftest.py + tests/_network_guard.py）。

全部用例不发起真实网络：被拦路径断言「抛出 NetworkBlockedError + 消息含提示 + 耗时 < 1s」；
放行路径把 `guard._ORIGINALS[...]` 换成记录器，验证请求穿过拦截器且不触网。
"""
from __future__ import annotations

import asyncio
import socket
import time
import urllib.request

import httpx
import pytest

from tests import _network_guard as guard

EXTERNAL_URL = "https://example.invalid/probe"
EXTERNAL_IP = "203.0.113.10"   # TEST-NET-3，不超过真实网络


def _assert_blocked(fn, target_substr: str) -> None:
    before = len(guard.BLOCKED)
    t0 = time.perf_counter()
    with pytest.raises(guard.NetworkBlockedError) as ei:
        fn()
    elapsed = time.perf_counter() - t0
    assert elapsed < 1.0, f"拦截必须立即失败（实耗 {elapsed:.3f}s）"
    msg = str(ei.value)
    assert "测试禁止真实出网" in msg and target_substr in msg, msg
    assert "@pytest.mark.allow_network" in msg, "错误信息必须带显式放行方式"
    assert len(guard.BLOCKED) == before + 1, "拦截器必须记录本次被拒目标"


def test_sync_httpx_get_blocked():
    _assert_blocked(lambda: httpx.get(EXTERNAL_URL, timeout=5.0),
                    f"GET {EXTERNAL_URL}")


def test_async_httpx_client_blocked():
    async def _call():
        async with httpx.AsyncClient(timeout=5.0) as c:
            await c.get(EXTERNAL_URL)

    _assert_blocked(lambda: asyncio.run(_call()), f"GET {EXTERNAL_URL}")


def test_urllib_urlopen_blocked():
    _assert_blocked(lambda: urllib.request.urlopen(EXTERNAL_URL, timeout=5.0),
                    "example.invalid")


def test_raw_socket_create_connection_blocked():
    _assert_blocked(lambda: socket.create_connection(("example.invalid", 443), timeout=2.0),
                    "connect example.invalid:443")


def test_getaddrinfo_blocked():
    _assert_blocked(lambda: socket.getaddrinfo("example.invalid", 443),
                    "getaddrinfo example.invalid:443")


def test_socket_connect_and_connect_ex_blocked():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        _assert_blocked(lambda: sock.connect((EXTERNAL_IP, 80)),
                        f"connect {EXTERNAL_IP}:80")
        _assert_blocked(lambda: sock.connect_ex((EXTERNAL_IP, 80)),
                        f"connect_ex {EXTERNAL_IP}:80")
    finally:
        sock.close()


def test_asyncio_create_connection_blocked_on_selector_loop():
    loop_cls = getattr(asyncio, "SelectorEventLoop", None)
    if loop_cls is None:
        pytest.skip("当前平台无 SelectorEventLoop")
    loop = loop_cls()
    try:
        t0 = time.perf_counter()
        with pytest.raises(guard.NetworkBlockedError) as ei:
            loop.run_until_complete(
                loop.create_connection(asyncio.Protocol, "example.invalid", 443))
        assert time.perf_counter() - t0 < 1.0
        assert "asyncio.create_connection example.invalid:443" in str(ei.value)
    finally:
        loop.close()


def test_asyncio_create_connection_blocked_on_proactor_loop():
    loop_cls = getattr(asyncio, "ProactorEventLoop", None)
    if loop_cls is None:
        pytest.skip("当前平台无 ProactorEventLoop")
    loop = loop_cls()
    try:
        t0 = time.perf_counter()
        with pytest.raises(guard.NetworkBlockedError) as ei:
            loop.run_until_complete(
                loop.create_connection(asyncio.Protocol, "example.invalid", 443))
        assert time.perf_counter() - t0 < 1.0
        assert "asyncio.create_connection example.invalid:443" in str(ei.value)
    finally:
        loop.close()


def test_loopback_hosts_allowed_without_network(monkeypatch):
    """回环（127.0.0.1 / ::1 / localhost / testserver / 空）不受影响，且不触网。"""
    seen: list[str] = []

    def _fake_handle(self, request):
        seen.append(str(request.url))
        return httpx.Response(200, text="ok", request=request)

    def _fake_gai(host, port, *args, **kwargs):
        seen.append(f"gai:{host}:{port}")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port or 0))]

    monkeypatch.setitem(guard._ORIGINALS, "httpx_sync", _fake_handle)
    monkeypatch.setitem(guard._ORIGINALS, "getaddrinfo", _fake_gai)
    before = len(guard.BLOCKED)
    for url in ("http://testserver/health", "http://127.0.0.1:9/x", "https://localhost/x"):
        r = httpx.get(url)
        assert r.status_code == 200 and seen[-1] == url
    for host in ("127.0.0.1", "::1", "localhost", "testserver", "", None):
        socket.getaddrinfo(host, 80)
    assert len(seen) == 3 + 6
    assert len(guard.BLOCKED) == before, "回环放行不得记入拦截记录"


@pytest.mark.allow_network
def test_allow_network_marker_permits_request(monkeypatch):
    """`@pytest.mark.allow_network` 下放行：monkeypatch 原函数为记录器，不真出网。"""
    seen: list[str] = []

    def _recorder(self, request):
        seen.append(f"{request.method} {request.url}")
        return httpx.Response(200, text="allowed", request=request)

    monkeypatch.setitem(guard._ORIGINALS, "httpx_sync", _recorder)
    r = httpx.get(EXTERNAL_URL)
    assert r.status_code == 200 and r.text == "allowed"
    assert seen == [f"GET {EXTERNAL_URL}"], "allow_network 必须绕过拦截并走到原函数"


def test_allow_network_env_permits_request(monkeypatch):
    """`SCHOLAR_TESTS_ALLOW_NETWORK=1` 动态关闭拦截；撤销后立即恢复拒绝。"""
    seen: list[str] = []

    def _recorder(self, request):
        seen.append(f"{request.method} {request.url}")
        return httpx.Response(200, text="allowed", request=request)

    monkeypatch.setitem(guard._ORIGINALS, "httpx_sync", _recorder)
    with monkeypatch.context() as m:
        m.setenv("SCHOLAR_TESTS_ALLOW_NETWORK", "1")
        r = httpx.get(EXTERNAL_URL)
        assert r.status_code == 200
    assert seen == [f"GET {EXTERNAL_URL}"]
    assert not guard.is_allowed()
    _assert_blocked(lambda: httpx.get(EXTERNAL_URL), f"GET {EXTERNAL_URL}")
