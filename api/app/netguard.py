"""服务端代为请求的 URL 护栏（防 SSRF）。

/discover/download 接受用户给的 pdf_url 并由服务端下载。不校验时，任何调用方（CORS 为
`*`，任意网页都能打本接口）都能借它探测 / 读取内网与云元数据地址（169.254.169.254 等），
再从报错差异里读出端口与状态。这里只放行 http(s) 且主机解析到公网地址的链接。

局限（如实）：校验时的解析结果与 httpx 实际连接时的解析不是同一次，理论上可被 DNS
rebinding 绕过；要彻底封死需把连接钉在校验过的 IP 上，本机单用户演示档不做。
"""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit

_DEFAULT_PORT = {"http": 80, "https": 443}


def _is_public(ip: ipaddress._BaseAddress) -> bool:
    # IPv4 映射地址（::ffff:10.0.0.1）先还原成 IPv4 再判，免得借 IPv6 写法混过私网判断
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        ip = mapped
    return ip.is_global


def ensure_public_http_url(url: str, *, max_len: int = 2048) -> None:
    """校验服务端将代为请求的 URL；不合规抛 ValueError（消息可直接回给调用方）。

    规则：只允许 http / https；不得携带凭据；主机名必须能解析，且全部解析结果都是
    公网地址（环回 / 私网 / 链路本地 / 保留地址一律拒绝）。
    """
    url = (url or "").strip()
    if not url:
        raise ValueError("链接为空")
    if len(url) > max_len or any(ch.isspace() for ch in url):
        raise ValueError("链接过长或含空白字符")
    parts = urlsplit(url)
    if parts.scheme not in _DEFAULT_PORT:
        raise ValueError("仅支持 http / https 链接")
    if parts.username or parts.password:
        raise ValueError("链接不得携带用户名或密码")
    host = parts.hostname
    if not host:
        raise ValueError("链接缺少主机名")
    port = parts.port or _DEFAULT_PORT[parts.scheme]
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as e:
        raise ValueError("主机名无法解析") from e
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            raise ValueError("主机名解析结果不是合法地址") from None
        if not _is_public(ip):
            raise ValueError("不允许访问内网 / 本机 / 链路本地地址")
