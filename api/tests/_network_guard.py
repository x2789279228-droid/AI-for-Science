"""测试全局出网拦截（默认拒绝、显式放行）。

安装点在 tests/conftest.py 导入期（任何用例执行前）。拦截三类出网入口：
1. httpx：同步 `HTTPTransport.handle_request` / 异步 `AsyncHTTPTransport.handle_async_request`
   ——Windows 上同步 httpx 走 asyncio proactor / IOCP，会绕过 `socket.socket.connect`（实测）；
2. 标准库 / 裸 socket：`socket.getaddrinfo`（DNS 也算出网）、`socket.create_connection`、
   `socket.socket.connect` / `connect_ex`；
3. asyncio 事件循环连接入口：`BaseEventLoop.create_connection`、
   `BaseSelectorEventLoop.sock_connect`、`BaseProactorEventLoop.sock_connect`
   （平台缺失的属性用 try import / getattr 保护）。

回环主机放行：127.0.0.1 / ::1 / localhost / testserver / test / 空。
字面量 IP 的 getaddrinfo 不做 DNS、原样放行（连接仍由 connect / transport 层拦截），
避免把 SSRF 护栏对公网 IP 字面量的合法校验误判为出网。

放行机制：
- `@pytest.mark.allow_network`：conftest 的 autouse 夹具按用例设置 `_state["test_allow"]`；
- `SCHOLAR_TESTS_ALLOW_NETWORK=1`：每次判定动态读取（本机调试用）。
"""
from __future__ import annotations

import asyncio.base_events as _base_events
import asyncio.selector_events as _selector_events
import ipaddress
import os
import socket
import urllib.request
from urllib.parse import urlsplit

import httpx

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost", "testserver", "test", ""})
_ALLOW_ENV = "SCHOLAR_TESTS_ALLOW_NETWORK"
_HINT = "需要外部数据的测试请打桩；确需联网用 `@pytest.mark.allow_network`"

# 被拦截的出网目标（供自检与排查断言；不参与放行判断）
BLOCKED: list[str] = []

_state = {"test_allow": False}
# 可被测试 monkeypatch 的原函数表：放行时走这里，替换成记录器即可验证放行而不触网
_ORIGINALS: dict[str, object] = {}


class NetworkBlockedError(RuntimeError):
    """测试进程内的真实出网被全局拦截器拒绝。"""


def blocked_message(target: str) -> str:
    return f"测试禁止真实出网：`{target}`——{_HINT}"


def set_test_allowance(enabled: bool) -> bool:
    """设置当前用例的放行开关，返回旧值（供 conftest 夹具恢复）。"""
    prev = _state["test_allow"]
    _state["test_allow"] = bool(enabled)
    return prev


def is_allowed() -> bool:
    return bool(_state["test_allow"]) or os.environ.get(_ALLOW_ENV, "").strip() == "1"


def _norm_host(host: object) -> str:
    if host is None:
        return ""
    if isinstance(host, bytes):
        host = host.decode("ascii", "ignore")
    s = str(host).strip().lower()
    if s.startswith("[") and s.endswith("]"):
        s = s[1:-1]
    return s.rstrip(".")


def _is_loopback(host: object) -> bool:
    return _norm_host(host) in _LOOPBACK_HOSTS


def _is_ip_literal(host: str) -> bool:
    if not host:
        return False
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False
    return True


def _address_host(address: object) -> str | None:
    """返回 INET 目的主机；非元组地址（AF_UNIX 路径等）返回 None 视为本机放行。"""
    if isinstance(address, tuple):
        return _norm_host(address[0]) if address else ""
    return None


def _fmt_addr(address: object) -> str:
    if isinstance(address, tuple) and len(address) >= 2:
        return f"{_norm_host(address[0])}:{address[1]}"
    return str(address)


def _deny(target: str) -> None:
    BLOCKED.append(target)
    raise NetworkBlockedError(blocked_message(target))


# ---------- 第 1 类：httpx 同步 / 异步 transport ----------

def _guarded_httpx_sync(self, request):
    if not (_is_loopback(request.url.host) or is_allowed()):
        _deny(f"{request.method} {request.url}")
    return _ORIGINALS["httpx_sync"](self, request)


async def _guarded_httpx_async(self, request):
    if not (_is_loopback(request.url.host) or is_allowed()):
        _deny(f"{request.method} {request.url}")
    return await _ORIGINALS["httpx_async"](self, request)


# ---------- 第 2 类：标准库 / 裸 socket + DNS ----------

def _guarded_urlopen(url, *args, **kwargs):
    """urllib 入口：即使环境配了 HTTP(S)_PROXY（连接落在回环代理上）也先按目标主机拦截。"""
    full = getattr(url, "full_url", None) or str(url)
    try:
        parts = urlsplit(full)
    except ValueError:
        parts = None
    if parts is not None and parts.hostname and not (
            _is_loopback(parts.hostname) or is_allowed()):
        method = getattr(url, "get_method", lambda: "GET")()
        _deny(f"{method} {full}")
    return _ORIGINALS["urlopen"](url, *args, **kwargs)


def _guarded_getaddrinfo(host, port, *args, **kwargs):
    h = _norm_host(host)
    if not (_is_loopback(h) or _is_ip_literal(h) or is_allowed()):
        _deny(f"getaddrinfo {h}:{port}")
    return _ORIGINALS["getaddrinfo"](host, port, *args, **kwargs)


def _guarded_create_connection(address, *args, **kwargs):
    host = _address_host(address)
    if host is not None and not (_is_loopback(host) or is_allowed()):
        _deny(f"connect {_fmt_addr(address)}")
    return _ORIGINALS["create_connection"](address, *args, **kwargs)


def _guarded_socket_connect(sock, address, *args, **kwargs):
    host = _address_host(address)
    if host is not None and not (_is_loopback(host) or is_allowed()):
        _deny(f"connect {_fmt_addr(address)}")
    return _ORIGINALS["socket_connect"](sock, address, *args, **kwargs)


def _guarded_socket_connect_ex(sock, address, *args, **kwargs):
    host = _address_host(address)
    if host is not None and not (_is_loopback(host) or is_allowed()):
        _deny(f"connect_ex {_fmt_addr(address)}")
    return _ORIGINALS["socket_connect_ex"](sock, address, *args, **kwargs)


# ---------- 第 3 类：asyncio 事件循环连接入口 ----------

async def _guarded_loop_create_connection(self, protocol_factory, host=None, port=None,
                                          *args, **kwargs):
    if not (_is_loopback(host) or is_allowed()):
        _deny(f"asyncio.create_connection {_norm_host(host)}:{port}")
    return await _ORIGINALS["loop_create_connection"](
        self, protocol_factory, host, port, *args, **kwargs)


async def _guarded_selector_sock_connect(self, sock, address):
    host = _address_host(address)
    if host is not None and not (_is_loopback(host) or is_allowed()):
        _deny(f"sock_connect {_fmt_addr(address)}")
    return await _ORIGINALS["selector_sock_connect"](self, sock, address)


async def _guarded_proactor_sock_connect(self, sock, address):
    host = _address_host(address)
    if host is not None and not (_is_loopback(host) or is_allowed()):
        _deny(f"sock_connect {_fmt_addr(address)}")
    return await _ORIGINALS["proactor_sock_connect"](self, sock, address)


def _install_proactor() -> None:
    try:
        import asyncio.proactor_events as _proactor_events
    except Exception:  # noqa: BLE001 —— 非 Windows / 构建裁剪无此模块
        return
    cls = getattr(_proactor_events, "BaseProactorEventLoop", None)
    orig = getattr(cls, "sock_connect", None) if cls is not None else None
    if orig is None:
        return
    _ORIGINALS["proactor_sock_connect"] = orig
    cls.sock_connect = _guarded_proactor_sock_connect


def install() -> None:
    """安装全局拦截（幂等）。在 tests/conftest.py 导入期调用。"""
    if _ORIGINALS:
        return
    _ORIGINALS["httpx_sync"] = httpx.HTTPTransport.handle_request
    _ORIGINALS["httpx_async"] = httpx.AsyncHTTPTransport.handle_async_request
    _ORIGINALS["urlopen"] = urllib.request.urlopen
    _ORIGINALS["getaddrinfo"] = socket.getaddrinfo
    _ORIGINALS["create_connection"] = socket.create_connection
    _ORIGINALS["socket_connect"] = socket.socket.connect
    _ORIGINALS["socket_connect_ex"] = socket.socket.connect_ex
    httpx.HTTPTransport.handle_request = _guarded_httpx_sync
    httpx.AsyncHTTPTransport.handle_async_request = _guarded_httpx_async
    urllib.request.urlopen = _guarded_urlopen
    socket.getaddrinfo = _guarded_getaddrinfo
    socket.create_connection = _guarded_create_connection
    socket.socket.connect = _guarded_socket_connect
    socket.socket.connect_ex = _guarded_socket_connect_ex

    loop_cls = getattr(_base_events, "BaseEventLoop", None)
    orig_create = getattr(loop_cls, "create_connection", None) if loop_cls is not None else None
    if orig_create is not None:
        _ORIGINALS["loop_create_connection"] = orig_create
        loop_cls.create_connection = _guarded_loop_create_connection

    sel_cls = getattr(_selector_events, "BaseSelectorEventLoop", None)
    orig_sel = getattr(sel_cls, "sock_connect", None) if sel_cls is not None else None
    if orig_sel is not None:
        _ORIGINALS["selector_sock_connect"] = orig_sel
        sel_cls.sock_connect = _guarded_selector_sock_connect

    _install_proactor()
