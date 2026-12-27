"""工具注册表与调用协议（R5 自 tools.py 逐字迁出）。

ToolSpec 白名单、双模式硬兜底（_doc_mode_ctx ContextVar）、call_tool 统一计时与
tool_call/tool_result 协议事件——事件出口 = agents/events（原为惰性导入 nodes._emit_event）。
缓存 IO 已于 R2 迁 app/tool_cache.py；_citation_graph/_reference_rows_by_paper 历史
别名指向 app/citation_graph（R2 迁出），本模块与包 __init__ 均暴露旧名。

Function Calling（Agent 编排）：每个 ToolSpec 带 input_schema（JSON Schema），
openai_tools() 把注册表包成 OpenAI Chat Completions `tools` 协议——模型经 tool_calls
自主选工具、定参数；validate_tool_args() 在参数进 handler 之前校验并矫正。
"""
from __future__ import annotations

import json
import re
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
    _graph_dynamics,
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
    # Function Calling 入参 schema（JSON Schema）；缺省由 params 推断（全可选、类型按名）
    input_schema: dict[str, Any] | None = None


# ---- JSON Schema 小构造器（注册表条目可读性；不引入额外依赖） ----

def _str(desc: str, **kw: Any) -> dict[str, Any]:
    return {"type": "string", "description": desc, **kw}


def _int(desc: str, **kw: Any) -> dict[str, Any]:
    return {"type": "integer", "description": desc, **kw}


def _arr(desc: str, item: str = "string", **kw: Any) -> dict[str, Any]:
    return {"type": "array", "items": {"type": item}, "description": desc, **kw}


def _obj(desc: str, **kw: Any) -> dict[str, Any]:
    return {"type": "object", "description": desc, **kw}


def _schema(required: tuple[str, ...], **props: Any) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": list(required)}


# ---- 注册表 ----

TOOLS: dict[str, ToolSpec] = {spec.name: spec for spec in [
    ToolSpec(
        name="kb_search", desc="混合检索指定论文的全文证据块（BM25+dense→RRF）",
        params={"paper_id": "str", "query": "str", "top_k": "int"},
        allowed_agents={"reader", "compare", "graph", "writer"}, fn=_kb_search,
        returns='{"hits":[...], "channels":[...]}',
        input_schema=_schema(
            ("paper_id", "query"),
            paper_id=_str("论文 id——逐字取自可用论文列表"),
            query=_str("全文检索的关键词查询（BM25+dense 混合检索）"),
            aspect=_str("检索面标签：这次检索服务的子问题（规划元数据，不参与检索）"),
            top_k=_int("返回的证据块数", default=10, minimum=1, maximum=30))),
    ToolSpec(
        name="get_meta", desc="读取论文元数据（标题/arXiv id/页数/版本）",
        params={"paper_id": "str"},
        allowed_agents={"reader", "compare", "graph"}, fn=_get_meta,
        returns='{"id","title","arxiv_id","page_count","version"}',
        input_schema=_schema(("paper_id",), paper_id=_str("论文 id"))),
    ToolSpec(
        name="align_dimension", desc="把证据池按维度×论文对齐成对比表（Compare 专属）",
        params={"evidence": "list[hit]", "paper_ids": "list[str]"},
        allowed_agents={"compare"}, fn=_align_dimension,
        returns='{"papers":[...], "rows":[{"dimension","cells":[...]}]}',
        input_schema=_schema(
            ("evidence", "paper_ids"),
            evidence=_arr("证据池（fuse 后的证据块）", "object"),
            paper_ids=_arr("参与对比的论文 id"))),
    ToolSpec(
        name="citation_graph", desc="从 references 元数据建库内引用图（只由真实数据建边）",
        params={"paper_ids": "list[str]"},
        allowed_agents={"graph"}, fn=_citation_graph,
        returns='{"nodes":[...], "edges":[...], "external_count"}',
        input_schema=_schema(("paper_ids",), paper_ids=_arr("建图范围的论文 id 列表"))),
    ToolSpec(
        name="graph_metrics", desc="引用图指标：PageRank/介数（networkx），失败降级度统计",
        params={"graph": "graph"},
        allowed_agents={"graph"}, fn=_graph_metrics,
        returns='{"backend","nodes":[{paper_id,title,pagerank,in_degree,...}]}',
        input_schema=_schema(
            ("graph",),
            graph=_obj("citation_graph 返回的引用图 {nodes, edges}"))),
    ToolSpec(
        name="graph_dynamics",
        desc="引用图动态分析：按年份累计快照追踪社区演化（诞生 / 加入 / 分裂 / 并入 / 解散）、"
             "主路径分析给出研究谱系主线（知识流：被引 → 引用）、主题词爆发检测"
             "（Kleinberg，语料 = 所选论文的参考文献标题）。问及领域如何演进、研究脉络、"
             "近期热点时调用",
        params={"paper_ids": "list[str]"},
        allowed_agents={"graph"}, fn=_graph_dynamics,
        returns='{"status","evolution","lineage","bursts","caveats"}',
        input_schema=_schema(("paper_ids",), paper_ids=_arr("建图范围的论文 id 列表"))),
    ToolSpec(
        name="extract_table", desc="读取 Document IR 中的表格清单（页码/表头/行）",
        params={"paper_id": "str"},
        allowed_agents={"viz"}, fn=_extract_table,
        returns='{"paper_id","tables":[{id,page,title,headers,rows}]}',
        input_schema=_schema(("paper_id",), paper_id=_str("论文 id"))),
    ToolSpec(
        name="chart_spec_builder", desc="把 IR 表格变换为声明式 chart_spec（白名单变换，无代码执行）",
        params={"table": "table", "x_col": "int", "y_col": "int", "chart_type": "str"},
        allowed_agents={"viz"}, fn=_chart_spec_builder,
        returns='{"valid","spec","provenance"} | {"valid":false,"reason"}',
        input_schema=_schema(
            ("table",),
            table=_obj("extract_table 返回的单个表格 {headers, rows, …}"),
            x_col=_int("X 轴列索引", default=0, minimum=0),
            y_col=_int("Y 轴列索引（须为数值列）", default=1, minimum=0),
            chart_type=_str("图表类型", enum=["bar", "line", "pie"], default="bar"))),
    # ---- 4.4 新增（评分表 8 工具齐编 + 白名单矩阵扩展）----
    ToolSpec(
        name="arxiv_search", desc="arXiv 论文检索（Atom API，按提交时间倒序，断网回放缓存）",
        params={"query": "str", "max_results": "int"},
        allowed_agents={"reader", "compare", "writer", "explore"}, fn=_arxiv_search,
        returns='{"ok","entries":[{arxiv_id,title,authors,abstract,pdf_url,published}],"source"}',
        retryable=True,
        input_schema=_schema(
            ("query",),
            query=_str("arXiv 检索词（英文效果最好）"),
            max_results=_int("返回条数", default=8, minimum=1, maximum=20))),
    ToolSpec(
        name="paper_download", desc="下载 arXiv PDF 入库（主源+备源，>100MB 拒绝，复用精确去重）",
        params={"arxiv_id": "str", "pdf_url": "str"},
        allowed_agents={"explore"}, fn=_paper_download,
        returns='{"ok","paper_id","job_id","bytes","source"}',
        input_schema=_schema(
            (),
            arxiv_id=_str("arXiv id（如 2301.00001）"),
            pdf_url=_str("PDF 直链（与 arxiv_id 至少给一个）"))),
    ToolSpec(
        name="pdf_parse", desc="触发解析并等待（或超时返回 job_id 交前端进度条）",
        params={"paper_id": "str", "wait_s": "int"},
        allowed_agents={"explore"}, fn=_pdf_parse,
        returns='{"ok","job_id","status","progress","message"}',
        input_schema=_schema(
            ("paper_id",),
            paper_id=_str("论文 id"),
            wait_s=_int("最长等待秒数", default=90, minimum=0, maximum=300))),
    ToolSpec(
        # V4 改进周期（单变量，2026-12-24 基线 t27）：原描述未触发「用户问代码仓库/
        # 官方实现」时的工具选择——模型倾向 kb_search。描述显式声明使用时机与分工。
        name="github_repro",
        desc="GitHub 仓库搜索 + 复现性分（stars/活跃度/许可证加权）。"
             "用户问「官方实现/代码仓库/开源地址/GitHub」时必须用本工具（库内 kb_search 查不到仓库）",
        params={"title": "str"},
        allowed_agents={"reader", "explore"}, fn=_github_repro,
        returns='{"ok","repos":[{repo,stars,pushed_at,license,repro_score}],"source"}',
        retryable=True,
        input_schema=_schema(
            ("title",), title=_str("论文标题（用于搜索对应的 GitHub 仓库）"))),
    # 评审加固：代码执行工具不对 LLM 暴露——allowed_agents 清空（reader/writer 白名单
    # 摘除，任何 agent 经 call_tool 都 ToolDenied）。唯一调用方 diagram.render_matplotlib_png
    # 直接导入 _python_sandbox 函数（不经注册表），渲染管线不受影响；条目保留是为
    # 14 工具注册表面契约与导入面契约不变。
    ToolSpec(
        name="python_sandbox", desc="受限 Python 执行（子进程 -I 隔离 + 30s 超时 + Agg 离线出图）",
        params={"code": "str"},
        allowed_agents=set(), fn=_python_sandbox,
        returns='{"ok","exit_code","stdout","stderr","image_path"}',
        input_schema=_schema(("code",), code=_str("要执行的 Python 代码"))),
    ToolSpec(
        name="translate_block", desc="翻译指定论文的单个 DocIR 块（占位符保护 + 术语表 + 缓存）",
        params={"paper_id": "str", "block_id": "str", "lang": "str"},
        allowed_agents={"reader", "writer"}, fn=_translate_block,
        returns='{"ok","translation":{text,format_ok},"stats"}',
        input_schema=_schema(
            ("paper_id", "block_id"),
            paper_id=_str("论文 id"), block_id=_str("DocIR 块 id"),
            lang=_str("目标语言", default="zh"))),
    # ---- 模块七 P1：agent 受控自写记忆（MemGPT self-editing；写记忆不是证据源，
    #      不进 GENERAL_DISABLED_TOOLS——双模式下普通文档同样可用）----
    ToolSpec(
        name="memory_save", desc="把值得跨会话记住的研究事实写入记忆流"
                                "（用户假设/实验结果/决定/偏好；只写事实与决定，勿记流水账）",
        params={"content": "str", "kind": "str", "subject": "str", "importance": "int"},
        allowed_agents={"reader", "compare", "writer", "graph"}, fn=_memory_save,
        returns='{"ok","memory_id","kind","note"}',
        input_schema=_schema(
            ("content",),
            content=_str("要记住的研究事实"),
            kind=_str("记忆类型（如 hypothesis / experiment_result / decision / preference / finding）",
                      default="finding"),
            subject=_str("主题"), importance=_int("重要度 1-10", default=6, minimum=1, maximum=10))),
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


# ---- Function Calling：模型可自主选择的工具集合 ----
# 自主选择的门槛是「只读 + 模型自己能构造入参」：有副作用的下载/解析/写记忆、入参是
# 上一步产物的链式工具（graph_metrics 吃 graph、align_dimension 吃证据池）、viz 专用
# 管线工具都不在其中——它们仍由节点按代码调度。
AUTONOMOUS_TOOLS: frozenset[str] = frozenset({"kb_search", "get_meta", "citation_graph",
                                              "graph_dynamics"})
# 外部 API（arXiv / GitHub）：默认向模型开放（SCHOLAR_REACT_EXTERNAL 默认 1；置 0 关闭；结果经 tool_notes 进回答）
EXTERNAL_TOOLS: frozenset[str] = frozenset({"arxiv_search", "github_repro"})


def openai_tools(agent: str | None = None, *, external: bool = False) -> list[dict[str, Any]]:
    """注册表 → OpenAI `tools` 协议：[{"type":"function","function":{name,description,parameters}}]。

    agent=None：全部注册工具（协议面完整，15 个全覆盖）。
    给 agent：只返回该 Agent 可自主调用的工具——白名单 ∩ 双模式 ∩（只读集合，external=True
    时再加外部 API 集合）。模型只看得到自己有权调的工具，越权调用在源头就不会发生；
    真要发生（模型幻觉出不存在的工具），call_tool 的 assert_allowed 仍会拒绝。
    """
    general = _doc_mode_ctx.get() == "general"
    out: list[dict[str, Any]] = []
    for name, spec in TOOLS.items():
        if agent is not None:
            autonomous = name in AUTONOMOUS_TOOLS or (external and name in EXTERNAL_TOOLS)
            if agent not in spec.allowed_agents or not autonomous:
                continue
            if general and name in GENERAL_DISABLED_TOOLS:
                continue
        out.append({"type": "function",
                    "function": {"name": name, "description": spec.desc,
                                 "parameters": spec.input_schema
                                 or _schema_from_params(spec.params)}})
    return out


def _schema_from_params(params: dict[str, str]) -> dict[str, Any]:
    """input_schema 缺省时的兜底：按 params 的类型串推断（全部可选）。"""
    props: dict[str, Any] = {}
    for key, typ in params.items():
        t = (typ or "str").lower()
        if t.startswith("int"):
            props[key] = {"type": "integer"}
        elif t.startswith("list"):
            props[key] = {"type": "array",
                          "items": {"type": "object" if "hit" in t else "string"}}
        elif t.startswith("dict") or t in ("graph", "table"):
            props[key] = {"type": "object"}
        else:
            props[key] = {"type": "string"}
    return {"type": "object", "properties": props, "required": []}


def _coerce(v: Any, p: dict) -> Any:
    """按 schema 属性把模型给的值矫正为目标类型；类型不对抛 TypeError、取值不合法抛 ValueError。"""
    typ = p.get("type", "string")
    if typ == "integer":
        if isinstance(v, bool):
            raise TypeError("应为整数")
        if isinstance(v, int):
            n = v
        elif (isinstance(v, float) and v.is_integer()) or \
                (isinstance(v, str) and re.fullmatch(r"\s*[+-]?\d+\s*", v)):
            n = int(v)
        else:
            raise TypeError("应为整数")
        # 越界钳制而非拒绝：top_k/max_results 给大给小是常见小错，不值得打回重来
        # （minimum / maximum 各自独立生效：只写一侧时另一侧不得把钳制结果拉回去）
        if "minimum" in p:
            n = max(int(p["minimum"]), n)
        if "maximum" in p:
            n = min(int(p["maximum"]), n)
        return n
    if typ == "number":
        if isinstance(v, bool):
            raise TypeError("应为数字")
        if isinstance(v, (int, float)) or (isinstance(v, str) and re.fullmatch(
                r"\s*[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?\s*", v)):
            n = float(v)
        else:
            raise TypeError("应为数字")
        if "minimum" in p:
            n = max(float(p["minimum"]), n)
        if "maximum" in p:
            n = min(float(p["maximum"]), n)
        return n
    if typ == "boolean":
        if isinstance(v, bool):
            return v
        if isinstance(v, int) and v in (0, 1):
            return bool(v)
        if isinstance(v, str):
            s = v.strip().lower()
            if s in ("true", "1"):
                return True
            if s in ("false", "0"):
                return False
        raise TypeError("应为布尔值")
    if typ == "array":
        if isinstance(v, str):
            items = [s for s in re.split(r"[,，、\n]+", v) if s.strip()]
        elif isinstance(v, (list, tuple)):
            items = list(v)
        else:
            raise TypeError("应为数组")
        if (p.get("items") or {}).get("type", "string") == "string":
            return [_coerce(x, {"type": "string"}) for x in items]
        return items
    if typ == "object":
        if isinstance(v, dict):
            return v
        if isinstance(v, str):
            try:
                parsed = json.loads(v)
            except ValueError:
                parsed = None
            if isinstance(parsed, dict):
                return parsed
        raise TypeError("应为对象")
    if isinstance(v, str):
        s = v.strip()
    elif isinstance(v, (int, float)) and not isinstance(v, bool):
        s = str(v)
    elif isinstance(v, (list, tuple)):
        s = ", ".join(str(x) for x in v)
    else:
        raise TypeError("应为字符串")
    enum = p.get("enum")
    if enum and s not in enum:
        raise ValueError(f"取值须为 {'/'.join(enum)} 之一")
    return s


def validate_tool_args(name: str, args: dict) -> tuple[dict[str, Any], str]:
    """按 input_schema 校验并矫正模型给出的参数，返回 (矫正后的参数, 错误信息)。

    模型的参数不可信：缺必填、类型走样（"10" / 10.0）、夹带未知键都可能发生。这里做
    轻量矫正（数值字符串→int、逗号串→list），未知键丢弃（否则 handler 的 **args 直接
    TypeError）；必填缺失或类型无法矫正 → 错误信息非空，调用方应拒绝本次调用并把错误
    回喂模型自纠。不引入 jsonschema 依赖：schema 是自己写的，形态可控。
    """
    spec = TOOLS.get(name)
    if spec is None:
        return {}, f"unknown_tool:{name}"
    schema = spec.input_schema or _schema_from_params(spec.params)
    props: dict = schema.get("properties") or {}
    clean: dict[str, Any] = {}
    for key, p in props.items():
        if key not in args or args[key] is None:
            continue
        try:
            clean[key] = _coerce(args[key], p)
        except (TypeError, ValueError) as e:
            return {}, f"参数 {key} 不合法：{e}"
    missing = [k for k in schema.get("required") or []
               if k not in clean or clean[k] in ("", [])]
    if missing:
        return {}, f"缺少必填参数：{', '.join(missing)}"
    return clean, ""


def call_tool(agent: str, name: str, config: dict | None, *,
              step_id: str = "", retries: int | None = None,
              emit_events: bool = True, **args) -> dict:
    """统一工具调用入口：白名单校验 → 计时 → tool_call/tool_result 事件 + trace 卡。

    step_id 用于前端 Trace 时间线点亮（计划内步骤传 plan 分配的 id，计划外传
    "align:*" 等自描述 id，TracePanel 以独立工具行渲染）。
    失败重试（评分表"失败重试"）：只读/幂等工具（spec.retryable）默认自动重试 1 次；
    有副作用工具默认不重试，可显式传 retries 覆盖。失败详情注明"已重试"。
    emit_events=False：不发协议事件（调用方要发自带的富事件时用，如 retrieve_task 的
    带命中数/refs 的 tool_result）；白名单、计时、重试、trace 卡照常。
    返回 {"ok": bool, "tool": name, "data"|"error", "elapsed_ms", "failure"|"trace_card"}；
    业务异常不上抛——调用方拿 failure 自行决策（计入 failures / 交 recover）。
    """
    t0 = time.time()
    if emit_events:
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
        if emit_events:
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
        if emit_events:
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
