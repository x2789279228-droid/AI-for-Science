"""SSE 协议契约：每个流式端点的超时秒数与兜底报文（AST 源码级钉住）。

这些取值是**协议**：前端 `lib/api.ts` 的 handler、e2e 断言、Nginx 超时配置都依赖。
R2 把 11 处 SSE 样板收敛为 app/sse.py 统一 runner；本契约改为钉「每端点的 runner
调用参数」——timeout_s / on_timeout / timeout_message 与基线逐端点相同，任何一次
「顺手统一」都会在此变红。兜底字面量本体（[执行超时] final 形状）钉在 sse.py 常量上。
"""
from __future__ import annotations

import ast
from pathlib import Path

ROUTES_DIR = Path(__file__).resolve().parents[2] / "app" / "api_routes"

# (文件, 路由装饰器路径【不含 router prefix，与源码一致】, 期望超时秒, 期望兜底文案)
SSE_CONTRACT = [
    ("chat_routes.py",      "/chat",                  300,  "[执行超时]", "chat"),
    ("threads_routes.py",   "/chat/{thread_id}/resume", 300, "[执行超时]", "chat"),
    ("translate_routes.py", "/papers/{paper_id}/translate", 1800, "translate timeout", "error"),
    ("discover_routes.py",  "/discover",              600,  "discover timeout", "error"),
    ("discover_routes.py",  "/discover/search",       180,  "search timeout", "error"),
    ("graph_routes.py",     "/graph/summary",         300,  "summary timeout", "error"),
    ("graph_routes.py",     "/graph/survey",          900,  "survey timeout", "error"),
    ("graph_routes.py",     "/future-checks",         900,  "future-checks timeout", "error"),
    ("graph_routes.py",     "/ideas",                 600,  "ideas timeout", "error"),
    ("copilot_routes.py",   "/writing",               600,  "writing timeout", "error"),
]


def _endpoint_span(filename: str, route_path: str) -> str:
    """返回 (文件, 路由装饰器路径) 对应路由函数的完整源码片段。"""
    src = (ROUTES_DIR / filename).read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            call = dec if isinstance(dec, ast.Call) else None
            if call is None or not isinstance(call.func, ast.Attribute):
                continue
            if call.func.attr not in ("post", "get", "patch", "delete"):
                continue
            if not call.args or not isinstance(call.args[0], ast.Constant):
                continue
            if call.args[0].value == route_path:
                lines = src.splitlines(keepends=True)
                return "".join(lines[node.lineno - 1: node.end_lineno])
    raise AssertionError(f"未找到端点：{filename} {route_path}（路由改名/移除？契约必须同步评审）")


def test_sse_runner_params_per_endpoint():
    problems: list[str] = []
    for filename, path, timeout, message, kind in SSE_CONTRACT:
        span = _endpoint_span(filename, path)
        if f"timeout_s={timeout}" not in span:
            problems.append(f"{filename} {path}: timeout_s ≠ {timeout}")
        if kind == "chat":
            if 'on_timeout="chat"' not in span:
                problems.append(f"{filename} {path}: chat 端点未用 on_timeout=chat 兜底")
        else:
            if f'timeout_message="{message}"' not in span:
                problems.append(f"{filename} {path}: 兜底文案漂移（期望 {message}）")
    assert not problems, "SSE 协议字面量漂移：\n" + "\n".join(problems)


def test_sse_runner_constants_match_baseline():
    """兜底报文本体逐字节钉住（chat final 形状来自基线 routes.py /chat 的字面量）。"""
    from app import sse as sse_mod
    assert sse_mod.CHAT_TIMEOUT_FINAL == (
        'event: final\ndata: {"answer":"[执行超时]","claims":[],"mode":"none",'
        '"guardrails":["timeout"],"trace":[]}\n\n')
    assert sse_mod.CHAT_TIMEOUT_DONE == 'event: done\ndata: {}\n\n'


def test_sse_headers_contract():
    """流式响应必须保持 no-cache + X-Accel-Buffering: no（Nginx 反代依赖）。"""
    from app import sse as sse_mod
    assert sse_mod._SSE_HEADERS == {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


def _collect(resp):
    """收齐 StreamingResponse 的帧（新版 starlette 会把同步迭代器包成 async generator）。"""
    import anyio

    it = resp.body_iterator

    async def _run():
        if hasattr(it, "__anext__"):
            return [chunk async for chunk in it]
        return list(it)

    return anyio.run(_run)


def test_sse_runner_chat_timeout_yields_final_then_done():
    """空队列 + 超时 → chat 形态：final([执行超时]) + done，恰好两帧。"""
    from app import sse as sse_mod
    q = sse_mod.new_queue()
    resp = sse_mod.sse_response(q, timeout_s=0.05, on_timeout="chat")
    assert _collect(resp) == [sse_mod.CHAT_TIMEOUT_FINAL, sse_mod.CHAT_TIMEOUT_DONE]


def test_sse_runner_error_timeout_single_frame():
    """空队列 + 超时 → error 形态：单帧 error（端点文案），无 done——与基线一致。"""
    from app import sse as sse_mod
    q = sse_mod.new_queue()
    resp = sse_mod.sse_response(q, timeout_s=0.05, on_timeout="error",
                                timeout_message="discover timeout")
    assert _collect(resp) == ['event: error\ndata: {"message":"discover timeout"}\n\n']


def test_sse_runner_forwards_events_and_stops_on_done():
    """正常路径：事件逐条转发、done 到达即停；stop 事件在生成器退出后置位。"""
    import threading

    from app import sse as sse_mod
    q = sse_mod.new_queue()
    stop = threading.Event()
    q.put(("meta", {"thread_id": "t1"}))
    q.put(("final", {"answer": "x"}))
    q.put(("done", {}))
    resp = sse_mod.sse_response(q, timeout_s=1, on_timeout="chat", stop=stop)
    assert _collect(resp) == [
        'event: meta\ndata: {"thread_id": "t1"}\n\n',
        'event: final\ndata: {"answer": "x"}\n\n',
        'event: done\ndata: {}\n\n',
    ]
    assert stop.is_set()
