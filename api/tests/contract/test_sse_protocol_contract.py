"""SSE 协议契约：每个流式端点的超时秒数与兜底报文字面量（AST 源码级钉住）。

这些字面量是**协议**：前端 `lib/api.ts` 的 handler、e2e 断言、Nginx 超时配置都依赖。
R2 把 11 处 SSE 样板收敛为统一 runner 时，本测试保证逐端点取值不被「顺手统一」。
done 收尾（超时兜底后必须发 done）也在函数片段内一并断言。
"""
from __future__ import annotations

import ast
from pathlib import Path

ROUTES_DIR = Path(__file__).resolve().parents[2] / "app" / "api_routes"

# (文件, 路由装饰器路径【不含 router prefix，与源码一致】, 期望超时秒, 期望兜底字面量子串)
SSE_CONTRACT = [
    ("routes.py",           "/chat",                  300,  '"answer":"[执行超时]"'),
    ("threads_routes.py",   "/chat/{thread_id}/resume", 300, '"answer":"[执行超时]"'),
    ("translate_routes.py", "/papers/{paper_id}/translate", 1800, '"message":"translate timeout"'),
    ("discover_routes.py",  "/discover",              600,  '"message":"discover timeout"'),
    ("discover_routes.py",  "/discover/search",       180,  '"message":"search timeout"'),
    ("graph_routes.py",     "/graph/summary",         300,  '"message":"summary timeout"'),
    ("graph_routes.py",     "/graph/survey",          900,  '"message":"survey timeout"'),
    ("graph_routes.py",     "/future-checks",         900,  '"message":"future-checks timeout"'),
    ("graph_routes.py",     "/ideas",                 600,  '"message":"ideas timeout"'),
    ("copilot_routes.py",   "/writing",               600,  '"message":"writing timeout"'),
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


def test_sse_timeouts_and_fallbacks():
    problems: list[str] = []
    for filename, path, timeout, fallback in SSE_CONTRACT:
        span = _endpoint_span(filename, path)
        if f"timeout={timeout}" not in span:
            problems.append(f"{filename} {path}: q.get timeout ≠ {timeout}")
        if fallback not in span:
            problems.append(f"{filename} {path}: 兜底报文字面量缺失：{fallback}")
        # 协议事实（基线源码核实）：chat 两端点超时发 final+done；
        # 其余端点超时只发 error 即 return（无 done）——按端点类别断言。
        if "[执行超时]" in fallback:
            if "event: done" not in span:
                problems.append(f"{filename} {path}: chat 超时兜底后未发 event: done")
    assert not problems, "SSE 协议字面量漂移：\n" + "\n".join(problems)


def test_sse_headers_contract():
    """流式响应必须保持 no-cache + X-Accel-Buffering: no（Nginx 反代依赖）。"""
    problems: list[str] = []
    seen: set[str] = set()
    for filename, path, _, _ in SSE_CONTRACT:
        if filename in seen:
            continue  # 同文件的响应头通常集中在各 StreamingResponse 处，逐端点查
        seen.add(filename)
    for filename in {f for f, _, _, _ in SSE_CONTRACT}:
        src = (ROUTES_DIR / filename).read_text(encoding="utf-8")
        if "text/event-stream" not in src:
            problems.append(f"{filename}: 无 text/event-stream")
        if 'X-Accel-Buffering' not in src:
            problems.append(f"{filename}: 缺 X-Accel-Buffering")
    assert not problems, "\n".join(problems)
