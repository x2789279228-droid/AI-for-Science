"""HTTP 语义复用件（R2）：热点 GET 的 ETag/304 出口。

原 api_routes/routes.py 私有函数，被 graph/translate 路由跨模块引用（分层倒置）。
迁至根级后，路由层共同引用；`routes._etag_json` 保留别名，测试与脚本导入面不变。
ETag 算法（MD5 of ensure_ascii=False, default=str JSON）、排除键、响应头集合——
全部为前端缓存协议的一部分，逐字节保持。
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from fastapi import Request
from fastapi.responses import Response

from . import cache


def etag_json(data: Any, request: Request) -> Response:
    """热点 GET 统一出口：ETag + Cache-Control: no-cache + If-None-Match → 304。

    选 no-cache 而非 max-age：写操作（上传/删除）后浏览器若用 max-age 缓存会
    脏读 30s 陈旧列表；no-cache 强制每次重验证，304 命中时零下载——
    永不脏读，且配合前端内存缓存层把重复请求收敛为一次 HEAD 级往返。
    ETag 排除 cached/cache_age 等命中元信息（否则 hit/miss 翻转会让 ETag 抖动，
    重验证永远 miss）；body 只序列化一次（Response 直发，不经 JSONResponse 二次编码）。
    （R2 自 api_routes/routes.py 逐字迁出；routes._etag_json 保留别名）
    """
    volatile: dict[str, Any] = {}
    if isinstance(data, dict):
        for k in ("cached", "cache_age"):
            if k in data:
                volatile[k] = data.pop(k)   # data 为端点新建的包装 dict，弹出安全
    body = json.dumps(data, ensure_ascii=False, default=str)
    etag = f'"{hashlib.md5(body.encode("utf-8")).hexdigest()}"'
    headers = {"ETag": etag, "Cache-Control": "no-cache",
               "X-Data-Revision": str(cache.get_revision())}   # 数据版本可见（审计/演示）
    inm = request.headers.get("if-none-match")
    if inm and etag in inm:   # 容忍多值/弱ETag形式
        return Response(status_code=304, headers=headers)
    if volatile:   # 命中元信息只进响应体，不进 ETag（第二次序列化仅热点小载荷）
        body = json.dumps({**data, **volatile}, ensure_ascii=False, default=str)
    return Response(content=body, media_type="application/json", headers=headers)
