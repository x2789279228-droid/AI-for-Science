"""工具注册表与调用协议（R5 自 tools.py 逐字迁出）。

ToolSpec 白名单、双模式硬兜底（_doc_mode_ctx ContextVar）、call_tool 统一计时与
tool_call/tool_result 协议事件——事件出口 = agents/events（原为惰性导入 nodes._emit_event）。
缓存 IO 已于 R2 迁 app/tool_cache.py；_citation_graph/_reference_rows_by_paper 历史
别名指向 app/citation_graph（R2 迁出），本模块与包 __init__ 均暴露旧名。
"""
from __future__ import annotations

import time
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from ...citation_graph import citation_graph as _citation_graph
from ..events import _emit_event
from ..state import GENERAL_DISABLED_TOOLS, trace_card
from .impls import (
    _align_dimension,
    _arxiv_search,
    _chart_spec_builder,
    _extract_table,
    _get_meta,
    _github_repro,
    _graph_metrics,
    _kb_search,
    _memory_save,
    _paper_download,
    _pdf_parse,
    _python_sandbox,
    _translate_block,
)


class ToolDenied(PermissionError):
    """Agent 调用了白名单外的工具（guardrail 证据，不是 bug）。"""


@dataclass(frozen=True)
class ToolSpec:
    name: str
    desc: str
    params: dict[str, str]
    allowed_agents: set[str]
    fn: Callable[..., Any]
    returns: str = ""
    # 只读/幂等工具失败自动重试 1 次（瞬时网络故障）；有副作用的工具不重试
    retryable: bool = False


# ---- 注册表 ----

TOOLS: dict[str, ToolSpec] = {spec.name: spec for spec in [
    ToolSpec(
        name="kb_search", desc="混合检索指定论文的全文证据块（BM25+dense→RRF）",
        params={"paper_id": "str", "query": "str", "top_k": "int"},
        allowed_agents={"reader", "compare", "graph", "writer"}, fn=_kb_search,
        returns='{"hits":[...], "channels":[...]}'),
    ToolSpec(
        name="get_meta", desc="读取论文元数据（标题/arXiv id/页数/版本）",
        params={"paper_id": "str"},
        allowed_agents={"reader", "compare", "graph"}, fn=_get_meta,
        returns='{"id","title","arxiv_id","page_count","version"}'),
    ToolSpec(
        name="align_dimension", desc="把证据池按维度×论文对齐成对比表（Compare 专属）",
        params={"evidence": "list[hit]", "paper_ids": "list[str]"},
        allowed_agents={"compare"}, fn=_align_dimension,
        returns='{"papers":[...], "rows":[{"dimension","cells":[...]}]}'),
    ToolSpec(
        name="citation_graph", desc="从 references 元数据建库内引用图（只由真实数据建边）",
        params={"paper_ids": "list[str]"},
        allowed_agents={"graph"}, fn=_citation_graph,
        returns='{"nodes":[...], "edges":[...], "external_count"}'),
    ToolSpec(
        name="graph_metrics", desc="引用图指标：PageRank/介数（networkx），失败降级度统计",
        params={"graph": "graph"},
        allowed_agents={"graph"}, fn=_graph_metrics,
        returns='{"backend","nodes":[{paper_id,title,pagerank,in_degree,...}]}'),
    ToolSpec(
        name="extract_table", desc="读取 Document IR 中的表格清单（页码/表头/行）",
        params={"paper_id": "str"},
        allowed_agents={"viz"}, fn=_extract_table,
        returns='{"paper_id","tables":[{id,page,title,headers,rows}]}'),
    ToolSpec(
        name="chart_spec_builder", desc="把 IR 表格变换为声明式 chart_spec（白名单变换，无代码执行）",
        params={"table": "table", "x_col": "int", "y_col": "int", "chart_type": "str"},
        allowed_agents={"viz"}, fn=_chart_spec_builder,
        returns='{"valid","spec","provenance"} | {"valid":false,"reason"}'),
    # ---- 4.4 新增（评分表 8 工具齐编 + 白名单矩阵扩展）----
    ToolSpec(
        name="arxiv_search", desc="arXiv 论文检索（Atom API，按提交时间倒序，断网回放缓存）",
        params={"query": "str", "max_results": "int"},
        allowed_agents={"reader", "compare", "writer", "explore"}, fn=_arxiv_search,
        returns='{"ok","entries":[{arxiv_id,title,authors,abstract,pdf_url,published}],"source"}',
        retryable=True),
    ToolSpec(
        name="paper_download", desc="下载 arXiv PDF 入库（主源+备源，>100MB 拒绝，复用精确去重）",
        params={"arxiv_id": "str", "pdf_url": "str"},
        allowed_agents={"explore"}, fn=_paper_download,
        returns='{"ok","paper_id","job_id","bytes","source"}'),
    ToolSpec(
        name="pdf_parse", desc="触发解析并等待（或超时返回 job_id 交前端进度条）",
        params={"paper_id": "str", "wait_s": "int"},
        allowed_agents={"explore"}, fn=_pdf_parse,
        returns='{"ok","job_id","status","progress","message"}'),
    ToolSpec(
        name="github_repro", desc="GitHub 仓库搜索 + 复现性分（stars/活跃度/许可证加权）",
        params={"title": "str"},
        allowed_agents={"reader", "explore"}, fn=_github_repro,
        returns='{"ok","repos":[{repo,stars,pushed_at,license,repro_score}],"source"}',
        retryable=True),
    # 评审加固：代码执行工具不对 LLM 暴露——allowed_agents 清空（reader/writer 白名单
    # 摘除，任何 agent 经 call_tool 都 ToolDenied）。唯一调用方 diagram.render_matplotlib_png
    # 直接导入 _python_sandbox 函数（不经注册表），渲染管线不受影响；条目保留是为
    # 14 工具注册表面契约与导入面契约不变。
    ToolSpec(
        name="python_sandbox", desc="受限 Python 执行（子进程 -I 隔离 + 30s 超时 + Agg 离线出图）",
        params={"code": "str"},
        allowed_agents=set(), fn=_python_sandbox,
        returns='{"ok","exit_code","stdout","stderr","image_path"}'),
    ToolSpec(
        name="translate_block", desc="翻译指定论文的单个 DocIR 块（占位符保护 + 术语表 + 缓存）",
        params={"paper_id": "str", "block_id": "str", "lang": "str"},
        allowed_agents={"reader", "writer"}, fn=_translate_block,
        returns='{"ok","translation":{text,format_ok},"stats"}'),
    # ---- 模块七 P1：agent 受控自写记忆（MemGPT self-editing；写记忆不是证据源，
    #      不进 GENERAL_DISABLED_TOOLS——双模式下普通文档同样可用）----
    ToolSpec(
        name="memory_save", desc="把值得跨会话记住的研究事实写入记忆流"
                                "（用户假设/实验结果/决定/偏好；只写事实与决定，勿记流水账）",
        params={"content": "str", "kind": "str", "subject": "str", "importance": "int"},
        allowed_agents={"reader", "compare", "writer", "graph"}, fn=_memory_save,
        returns='{"ok","memory_id","kind","note"}'),
]}


# ---- 双模式硬兜底（doc_mode 上下文）：普通文档禁学术专属工具 ----
# runner 在图执行线程置值；LangGraph 同步 invoke 的节点同线程执行，ContextVar 天然传播。
# 路由层白名单/条件边已拦，此处防 forced_agent 绕过与图外路径（REST 复用 call_tool）。
_doc_mode_ctx: ContextVar[str] = ContextVar("doc_mode", default="paper")


def set_doc_mode(doc_mode: str) -> None:
    """设置当前执行线程的文档模式（run_stream/resume_stream 入口调用）。"""
    _doc_mode_ctx.set("general" if doc_mode == "general" else "paper")


def assert_allowed(agent: str, tool: str) -> None:
    spec = TOOLS.get(tool)
    if spec is None:
        raise ToolDenied(f"unknown_tool:{tool}")
    if agent not in spec.allowed_agents:
        raise ToolDenied(f"agent '{agent}' not allowed for tool '{tool}'"
                         f" (allowed: {sorted(spec.allowed_agents)})")
    if _doc_mode_ctx.get() == "general" and tool in GENERAL_DISABLED_TOOLS:
        raise ToolDenied(f"tool '{tool}' disabled in general doc mode"
                         f" (paper-only: {sorted(GENERAL_DISABLED_TOOLS)})")


def call_tool(agent: str, name: str, config: dict | None, *,
              step_id: str = "", retries: int | None = None, **args) -> dict:
    """统一工具调用入口：白名单校验 → 计时 → tool_call/tool_result 事件 + trace 卡。

    step_id 用于前端 Trace 时间线点亮（计划内步骤传 plan 分配的 id，计划外传
    "align:*" 等自描述 id，TracePanel 以独立工具行渲染）。
    失败重试（评分表"失败重试"）：只读/幂等工具（spec.retryable）默认自动重试 1 次；
    有副作用工具默认不重试，可显式传 retries 覆盖。失败详情注明"已重试"。
    返回 {"ok": bool, "tool": name, "data"|"error", "elapsed_ms", "failure"|"trace_card"}；
    业务异常不上抛——调用方拿 failure 自行决策（计入 failures / 交 recover）。
    """
    t0 = time.time()
    _emit_call(config, agent, name, args, step_id)
    spec = TOOLS.get(name)
    n_tries = (retries if retries is not None else 0) + 1
    if retries is None and spec is not None and spec.retryable:
        n_tries = 2
    retried = False
    try:
        assert_allowed(agent, name)
        data: Any = None
        last_exc: Exception | None = None
        for attempt in range(n_tries):
            try:
                data = TOOLS[name].fn(**args)
                last_exc = None
                break
            except Exception as e:  # noqa: BLE001
                last_exc = e
                retried = attempt > 0   # 只有真正发起过第二次尝试才标"已重试"
        if last_exc is not None:
            raise last_exc
        elapsed = int((time.time() - t0) * 1000)
        card = trace_card("tool", f"工具·{name}",
                          f"{agent} 调用成功 · {elapsed}ms", {"tool": name, "agent": agent})
        _emit_result(config, agent, name, ok=True, elapsed=elapsed,
                     summary=card["summary"], refs=[], step_id=step_id)
        return {"ok": True, "tool": name, "data": data, "elapsed_ms": elapsed,
                "trace_card": card}
    except Exception as e:  # noqa: BLE001 —— 失败也是证据：计入 failures 供 recover 决策
        elapsed = int((time.time() - t0) * 1000)
        suffix = "（已自动重试仍失败）" if retried else ""
        detail = f"{type(e).__name__}: {e}"[:120]
        card = trace_card("tool", f"工具·{name}", f"{agent} 调用失败{suffix} · {detail}",
                          {"tool": name, "agent": agent, "error": detail,
                           "retried": retried})
        _emit_result(config, agent, name, ok=False, elapsed=elapsed, summary=card["summary"],
                     refs=[], error=detail + suffix, step_id=step_id)
        return {"ok": False, "tool": name, "error": detail + suffix, "elapsed_ms": elapsed,
                "failure": {"node": "tool", "kind": "tool_failure",
                            "detail": detail + suffix, "retried": retried},
                "trace_card": card}


def _emit_call(config: dict | None, agent: str, name: str, args: dict,
               step_id: str = "") -> None:
    _emit_event(config, "tool_call", {"step_id": step_id, "tool": name, "agent": agent,
                                      "args": {k: str(v)[:80] for k, v in args.items()}})


def _emit_result(config: dict | None, agent: str, name: str, *, ok: bool,
                 elapsed: int, summary: str, refs: list, error: str = "",
                 step_id: str = "") -> None:
    payload: dict[str, Any] = {"step_id": step_id, "tool": name, "agent": agent, "ok": ok,
                               "summary": summary, "refs": refs, "elapsed_ms": elapsed}
    if error:
        payload["error"] = error
    _emit_event(config, "tool_result", payload)

