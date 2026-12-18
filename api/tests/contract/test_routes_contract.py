"""HTTP 面契约：全部端点的 (method, path) 集合、注册顺序、OpenAPI paths。

重构不变量：路由的方法/路径/注册顺序/媒体类型不可变——前端 lib/api.ts 与
e2e、eval 脚本都按这个面工作。快照变红 = 某个端点改名/增删/换序。
"""
from __future__ import annotations

from fastapi.routing import APIRoute

from app.main import app

SSE_PATHS = {"/api/chat", "/api/chat/{thread_id}/resume", "/api/papers/{paper_id}/translate",
             "/api/discover", "/api/discover/search", "/api/graph/summary",
             "/api/graph/survey", "/api/future-checks", "/api/ideas", "/api/copilot/writing"}


def _flatten_routes(routes=None, prefix: str = "") -> list:
    """新版 FastAPI 用 _IncludedRouter 包装 include 进来的路由——递归展平为只读视图。

    前缀规则（对 app 实测归纳，含 R4 的两层嵌套 include）：
    - 生效前缀 eff = inner.prefix or ctx.prefix（旧式子路由自身带前缀且 child 路径
      已含之；新式嵌套的子路由 prefix 为空、前缀由 include 处 ctx 携带）
    - child 路径未以 eff 开头 → 补接；已带 → 原样（防 /api/api 双写）
    返回 SimpleNamespace 视图（path/methods/name）——**绝不改写活路由对象**：
    app.openapi() 的真实服务路径由包装器上下文计算，原地 mutation 会把
    /api/xxx 变成 /api/api/xxx 污染后续测试（R4 期间实测）。"""
    from types import SimpleNamespace
    out: list = []
    for r in (app.routes if routes is None else routes):
        if isinstance(r, APIRoute):
            full = prefix + r.path if prefix and not r.path.startswith(prefix) else r.path
            out.append(SimpleNamespace(path=full, methods=r.methods, name=r.name))
            continue
        inner = getattr(r, "original_router", None) or getattr(r, "routes", None)
        if inner is None:
            continue
        ctx_prefix = getattr(getattr(r, "include_context", None), "prefix", "") or ""
        inner_prefix = getattr(inner, "prefix", "") or ""
        eff = inner_prefix or ctx_prefix
        inner_routes = getattr(inner, "routes", inner)
        out.extend(_flatten_routes(
            list(inner_routes) if isinstance(inner_routes, (list, tuple)) else [],
            eff))
    return out


def _routes_snapshot() -> dict:
    """按 app.routes 注册顺序抽取 (method, path)；同 path 多 method 合并保序。"""
    ordered: list[dict] = []
    seen: dict[str, dict] = {}
    for r in _flatten_routes():
        for m in sorted(r.methods):
            entry = {"method": m, "path": r.path, "name": r.name}
            if r.path in seen:
                seen[r.path]["methods"].append(entry)
            else:
                rec = {"path": r.path, "methods": [entry]}
                seen[r.path] = rec
                ordered.append(rec)
    return {"route_order": ordered,
            "n_endpoints": sum(len(rec["methods"]) for rec in ordered)}


def _openapi_snapshot() -> dict:
    schema = app.openapi()
    return {"paths": {p: sorted(m for m in ops if m in {"get", "post", "put", "patch", "delete"})
                      for p, ops in schema.get("paths", {}).items()},
            "title": schema.get("title"), "n_paths": len(schema.get("paths", {}))}


def test_route_order_and_set_contract():
    from golden_store import assert_golden
    assert_golden("routes.json", _routes_snapshot())


def test_openapi_paths_contract():
    from golden_store import assert_golden
    assert_golden("openapi.json", _openapi_snapshot())


def test_sse_endpoints_present():
    """SSE 端点集合存在且仍为 POST（SSE 通道是前端逐字消费的协议面）。"""
    got = {r.path for r in _flatten_routes()}
    missing = SSE_PATHS - got
    assert not missing, f"SSE 端点丢失：{sorted(missing)}"
    for r in _flatten_routes():
        if r.path in SSE_PATHS:
            assert "POST" in r.methods, f"{r.path} 必须保持 POST（SSE 流式）"
