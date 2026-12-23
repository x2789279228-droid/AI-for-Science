"""LLM Provider 抽象（方案 §3）：OpenAI 兼容 Chat Completions。

支持 DeepSeek / MiniMax / 任意自定义端点；完全不可用时上层走
「抽取式证据模式」降级（方案 §13 风险预案），闭环不中断。
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Callable, Generator
from typing import Any

import httpx as _httpx

from .. import db, httppool
from ..config import settings

log = logging.getLogger("meridian.llm")


class _PoolHttp:
    """P5：把 chat/stream_chat 的传输层从「每次新建连接」切到进程级共享 `httpx.Client`。

    保持模块内 `httpx.post` / `httpx.stream` 的调用与 monkeypatch 面完全不变——本类的
    `post`/`stream` 委托共享池，其余属性（Timeout / HTTPStatusError / TimeoutException /
    TransportError 等）透传真实 httpx 模块。既拿到 keep-alive 复用（省 0.5–2s/轮远程 TLS
    握手），又不动一处既有测试。
    """

    def __init__(self, real) -> None:
        self._real = real

    def post(self, url, **kw):
        return httppool.get().post(url, **kw)

    def stream(self, method, url, **kw):
        return httppool.get().stream(method, url, **kw)

    def __getattr__(self, name):
        return getattr(self._real, name)


httpx = _PoolHttp(_httpx)

# 连接 / 写 / 取池各自短超时，只有读超时跟随调用方的 timeout：此前传单个浮点数，
# 连接超时也等于读超时（120~180s）——端点黑洞（防火墙丢包）时每次尝试先在 connect 上
# 挂满两分钟，3 次重试约 6 分钟才降级，期间占着一个同步线程池线程。
_CONNECT_TIMEOUT_S = 10.0


def _timeout(read: float) -> httpx.Timeout:
    return httpx.Timeout(connect=_CONNECT_TIMEOUT_S, read=read, write=30.0, pool=_CONNECT_TIMEOUT_S)


def _audit_safe(**kw) -> None:
    """审计落库不得影响业务结果。此前成功路径的 log_qa 写在 try 里：库锁 / 磁盘满时
    一次**已经成功**的 LLM 调用会被当成失败丢掉答案；失败路径的 log_qa 又没有保护，
    抛出来会击穿「任何 LLM 故障都降级、不 500」的约定。写不进去只记日志。"""
    try:
        db.log_qa(**kw)
    except Exception as e:  # noqa: BLE001 —— 审计是旁路
        log.warning("LLM 审计落库失败（不影响本次调用）: %s: %s", type(e).__name__, e)


# 每日调用额度（DAILY_LLM_LIMIT）：单进程口径、按本地日期分桶，进程重启即清零——
# 是「防失控」的闸，不是计费系统。此前它只在健康报告里展示，从未生效。
_daily_lock = threading.Lock()
_daily: dict[str, Any] = {"day": "", "count": 0}


def _budget_take(*, count: bool = True) -> bool:
    """取一个调用名额，额度用尽返回 False。

    count=False 只查不占：健康探测失败时每 30s 一轮、每轮 3 次重试——计入的话端点
    一抖额度就被探测吃光，恢复之后反而被自己锁死；但探测仍受额度约束（额度用尽时
    侧栏应如实显示不可用，而不是「就绪」却每问必拒）。"""
    limit = int(settings.daily_llm_limit or 0)
    if limit <= 0:
        return True
    day = time.strftime("%Y-%m-%d")
    with _daily_lock:
        if _daily["day"] != day:
            _daily["day"], _daily["count"] = day, 0
        if _daily["count"] >= limit:
            return False
        if count:
            _daily["count"] += 1
        return True


def daily_usage() -> dict:
    """今日额度占用（/api/health-report 展示用）。"""
    with _daily_lock:
        return {"limit": int(settings.daily_llm_limit or 0),
                "used": _daily["count"] if _daily["day"] == time.strftime("%Y-%m-%d") else 0}


# ---- P7#4（性能优化方针 12-23）：后台类调用分模块每日预算 + 告警 ----
#
# 全局 daily_llm_limit 挡不住「单一后台模块吃光额度」：11-29 briefing 单日 2,023 次高于
# 问答调用量。这里按 module 细分配额（BG_LLM_BUDGET="health_ping=600,briefing=400"）：
# 超限后该模块当日直接拒绝，并当日记一次告警——正是方针第 4 条要的「预算 + 告警」。
# 与全局闸同口径：单进程、本地日期分桶，重启清零（防失控闸，不是计费系统）。

_bg_lock = threading.Lock()
_bg_daily: dict[str, Any] = {"day": "", "counts": {}, "warned": set()}


def _bg_budget_limits() -> dict[str, int]:
    out: dict[str, int] = {}
    for part in (settings.bg_llm_budget or "").split(","):
        mod, sep, num = part.partition("=")
        if not sep:
            continue
        try:
            lim = int(num)
        except ValueError:
            continue
        if lim > 0:
            out[mod.strip().lower()] = lim
    return out


def _bg_budget_take(module: str) -> bool:
    """取一枚该模块当日名额；未配置预算的模块恒放行。超限返回 False 并当日告警一次。"""
    limits = _bg_budget_limits()
    mod = (module or "").strip().lower()
    if mod not in limits:
        return True
    day = time.strftime("%Y-%m-%d")
    with _bg_lock:
        if _bg_daily["day"] != day:
            _bg_daily["day"], _bg_daily["counts"], _bg_daily["warned"] = day, {}, set()
        used = int(_bg_daily["counts"].get(mod, 0))
        if used >= limits[mod]:
            if mod not in _bg_daily["warned"]:
                _bg_daily["warned"].add(mod)
                log.warning(f"[P7 告警] LLM 后台模块 {mod} 当日预算用尽（{used}/{limits[mod]}），"
                            f"今日其余调用将被拒绝（BG_LLM_BUDGET 可调）")
            return False
        _bg_daily["counts"][mod] = used + 1
        return True


def bg_usage() -> dict:
    """分模块预算占用（/api/health 展示 + 回归断言用）。"""
    limits = _bg_budget_limits()
    day = time.strftime("%Y-%m-%d")
    with _bg_lock:
        counts = dict(_bg_daily["counts"]) if _bg_daily["day"] == day else {}
    return {"limits": limits, "used": {m: counts.get(m, 0) for m in limits}}


def reset_bg_budget() -> None:
    """测试/运维钩子：清空当日计数与告警位。"""
    with _bg_lock:
        _bg_daily["day"], _bg_daily["counts"], _bg_daily["warned"] = "", {}, set()


class LLMResult(dict):
    @property
    def ok(self) -> bool:
        return bool(self.get("text"))

    @property
    def has_tool_calls(self) -> bool:
        """Function Calling 响应带 tool_calls（纯 tool_calls 响应 content 为空，ok 恒 False——
        用这个判定，不要用 ok）。"""
        return bool(self.get("tool_calls"))


def _endpoint() -> tuple[str, str, str] | None:
    return settings.llm_endpoint


# 修复一轮#3（性能优化修复一轮.txt）：thinking/reasoning_effort 是火山方舟 doubao-seed 的
# 方言字段，README 声明支持的 DeepSeek/MiniMax 等兼容端点未必接受（轻则忽略、重则 400）。
# LLM_THINKING_SUPPORTED=auto（默认）：已知不接受的供应商跳过，doubao/custom 维持下发；
# on/off 强制。被跳过时供应商按自身默认行为（这些模型本就没有默认思考问题）。
_THINKING_UNSUPPORTED_PROVIDERS = {"deepseek", "minimax"}


def _effective_provider() -> str:
    """修复二轮#4：能力判定用「实际生效」的供应商，不是只看显式配置。

    settings.llm_endpoint 在 provider 为空时按 DEEPSEEK_API_KEY / MINIMAX_API_KEY
    自动探测端点——只配 key 不配 LLM_PROVIDER 的用户实际打的是 deepseek/minimax，
    此前仅凭 llm_provider 字符串判定会把 thinking 方言误下发给它们（测试 test_fx3
    的 _payload_for("") 恰好把这个缺口固化成了预期行为）。现从解析出的 base_url
    host 反推；显式 provider 仍最优先（用户声明 custom 打 deepseek 兼容网关时尊重声明）。"""
    explicit = (settings.llm_provider or "").strip().lower()
    if explicit:
        return explicit
    ep = _endpoint()
    host = (ep[0] if ep else "").lower()
    if "deepseek" in host:
        return "deepseek"
    if "minimax" in host:
        return "minimax"
    if "volces.com" in host or "/ark" in host:
        return "doubao"
    return "custom"


def _thinking_field_supported() -> bool:
    v = (settings.llm_thinking_supported or "auto").strip().lower()
    if v in ("1", "true", "on", "yes"):
        return True
    if v in ("0", "false", "off", "no"):
        return False
    return _effective_provider() not in _THINKING_UNSUPPORTED_PROVIDERS


def chat(messages: list[dict], model: str = "", temperature: float | None = None,
         max_tokens: int = 2048, json_mode: bool = False, module: str = "chat",
         audit_prompt: str = "", prompt_version: str = "",
         thinking: str | None = None, timeout: float = 120.0,
         audit: bool = True, tools: list[dict] | None = None,
         tool_choice: str | dict | None = None) -> LLMResult:
    """同步调用。失败返回 {"text":"","error":...}；全程落审计日志（含 prompt 版本号）。

    Round6-P1：瞬时故障重试（429 限流 / 5xx / 网络异常，2 次退避 1s/3s）——
    4xx 语义错误不重试。并发问答（compare 并行评测/多标签页）下 planner 等结构化
    前置调用不再因单次 429 直接掉进规则兜底（劣化检索面语言，中文题检索崩溃）。
    thinking："disabled"/"enabled" 显式指定（评测判卷器等按调用控制），None=跟随全局。
    timeout：单次请求超时秒（健康探测传短超时，见 available()）。
    audit=False：不落 qa_logs（连通性探测每次一行，真实库里已占审计表 1/6，且只是噪声）。
    tools/tool_choice：OpenAI Function Calling——tools 协议原样进请求体，响应里的
    message.tool_calls 与 finish_reason 随 LLMResult 返回（见 has_tool_calls）；
    端点回 HTTP 4xx 时结果附 status_code（调用方据此判定「端点不支持 tools」）。"""
    ep = _endpoint()
    t0 = time.time()
    if not ep:
        if audit:
            _audit_safe(module=module, question=audit_prompt[:200], prompt=audit_prompt,
                        guardrail="llm_unavailable_fallback", prompt_version=prompt_version)
        return LLMResult(text="", error="no_llm_endpoint")
    if not _budget_take(count=audit):
        if audit:   # 探测（audit=False）不落行：额度用尽期间每 30s 一轮探测，落行会刷屏
            _audit_safe(module=module, question=audit_prompt[:200], prompt=audit_prompt,
                        guardrail="daily_llm_limit_exceeded", prompt_version=prompt_version)
        return LLMResult(text="", error="daily_llm_limit_exceeded")
    # P7#4：分模块每日预算（BG_LLM_BUDGET）。探测虽 audit=False 仍计入各自模块名额——
    # 封顶的正是「端点黑洞时每 30s 一轮」的探测风暴本身。未配置该模块则恒放行。
    if not _bg_budget_take(module):
        if audit:
            _audit_safe(module=module, question=audit_prompt[:200], prompt=audit_prompt,
                        guardrail=f"bg_budget_exceeded:{module}", prompt_version=prompt_version)
        return LLMResult(text="", error=f"bg_budget_exceeded:{module}")
    base_url, api_key, default_model = ep
    model = model or default_model
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": settings.llm_temperature if temperature is None else temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    # P1（性能优化方针 12-23）：结构化调用默认关思考。json_mode 的判卷/抽取/路由
    # 类任务实测带思考 2.5s vs 关闭 0.8s，每轮 3–5 次结构化调用省 3–8s。
    # 优先级：显式 thinking > json_mode 强制 disabled > 全局开关；需要推理的结构化
    # 任务（个别规划/判定）由调用方显式传 thinking="enabled" 放行，不一刀切。
    if _thinking_field_supported():   # 修复一轮#3：供应商能力门（见 _thinking_field_supported）
        if thinking == "disabled":
            payload["thinking"] = {"type": "disabled"}
        elif thinking == "enabled":
            payload["thinking"] = {"type": "enabled"}
        elif json_mode:
            payload["thinking"] = {"type": "disabled"}
        elif settings.llm_thinking_disabled:
            # 火山方舟 doubao-seed 系列：关闭默认思考模式（其他兼容端点忽略/需容忍该字段）
            payload["thinking"] = {"type": "disabled"}
    # 仅结构化强制关思考这一情形入审计标记（P1 验收口径），其余沿用既有 guardrail 不动
    _thinking_tag = ("off_structured"
                     if (json_mode and thinking is None and _thinking_field_supported()) else "")
    if tools:
        # Function Calling：tool_choice 缺省即 auto（各兼容端点支持面最大的取值）
        payload["tools"] = tools
        if tool_choice is not None:
            payload["tool_choice"] = tool_choice
    retried = 0
    _BACKOFF = (1.0, 3.0)
    for attempt in range(3):
        try:
            resp = httpx.post(f"{base_url}/chat/completions",
                              headers={"Authorization": f"Bearer {api_key}"},
                              json=payload, timeout=_timeout(timeout))
            if resp.status_code in (429, 500, 502, 503, 504):
                if attempt < 2:
                    retried += 1   # 只在真正发起重试时计数（审计 llm_retry:N 如实）
                    time.sleep(_BACKOFF[min(attempt, 1)])
                    continue
                resp.raise_for_status()
            resp.raise_for_status()
            data = resp.json()
            choice0 = data["choices"][0]
            message = choice0["message"]
            # Function Calling 响应的 content 可为 null（纯 tool_calls）——不能当成失败
            text = message.get("content") or ""
            usage = data.get("usage", {})
            if audit:
                _audit_safe(module=module, model=model, prompt=audit_prompt,
                            prompt_tokens=usage.get("prompt_tokens", 0),
                            completion_tokens=usage.get("completion_tokens", 0),
                            latency_ms=int((time.time() - t0) * 1000),
                            guardrail=", ".join(x for x in (
                                f"llm_retry:{retried}" if retried else "",
                                f"thinking={_thinking_tag}" if _thinking_tag else "",
                            ) if x),   # P1：off_structured 标记入审计，qa_logs 可直接聚合确认收益
                            prompt_version=prompt_version)
            return LLMResult(text=text, model=model,
                             prompt_tokens=usage.get("prompt_tokens", 0),
                             completion_tokens=usage.get("completion_tokens", 0),
                             tool_calls=list(message.get("tool_calls") or []),
                             finish_reason=choice0.get("finish_reason") or "")
        except Exception as e:  # noqa: BLE001 —— 任何 LLM 故障都必须降级而非 500
            # 瞬时判定：网络/超时异常，或 5xx HTTPStatusError。（429/5xx 状态码在
            # try 分支已按 attempt<2 处理——走到 except 的 429 只可能是末次尝试，
            # 无需也无法再重试，旧的 "429"/"5xx" 字符串嗅探是死代码，删除。）
            transient = isinstance(e, (httpx.TimeoutException, httpx.TransportError)) \
                or (isinstance(e, httpx.HTTPStatusError)
                    and e.response is not None and e.response.status_code >= 500)
            if transient and attempt < 2:
                retried += 1   # 一次真实重试计一次（此前 except 无条件 +1 且 try 分支已计 → 重复计数）
                time.sleep(_BACKOFF[min(attempt, 1)])
                continue
            if audit:
                _audit_safe(module=module, model=model, prompt=audit_prompt,
                            guardrail=f"llm_error:{type(e).__name__}"
                                      + (f"(retried{retried})" if retried else ""),
                            latency_ms=int((time.time() - t0) * 1000),
                            prompt_version=prompt_version)
            failed = LLMResult(text="", error=str(e))
            if isinstance(e, httpx.HTTPStatusError) and e.response is not None:
                failed["status_code"] = e.response.status_code
            return failed


def chat_json_validated(messages: list[dict], model_cls: Any, *, retries: int = 1,
                        module: str = "chat", audit_prompt: str = "",
                        prompt_version: str = "", **kw) -> dict | None:
    """结构化输出统一入口：json_mode → parse_json → Pydantic 校验 → 失败带错误摘要重试。

    返回校验并矫正后的 dict（model_dump：宽松入参如 ["E1"] → [1]），全部失败返回 None，
    调用方走既有降级通道。修复重试把校验错误摘要注入 follow-up，定向纠错而非盲重试。
    """
    from pydantic import ValidationError

    base = list(messages)
    last_err = ""
    last_text = ""
    for attempt in range(max(1, retries + 1)):
        res = chat(base, json_mode=True, module=module, audit_prompt=audit_prompt,
                   prompt_version=prompt_version, **kw)
        # 兼容 dict / LLMResult 两种返回（测试 stub 常以纯 dict 替身注入）
        text = res.get("text", "") if isinstance(res, dict) else ""
        data = parse_json(text) if text else None
        if data is None:
            last_err = "输出不是可解析的 JSON" if text else f"LLM 调用失败: {res.get('error', '')}"
            last_text = text
        else:
            try:
                # model_dump() 返回矫正后的数据（如 evidence_ids ["E1"]→[1]），而非原始输入
                return model_cls.model_validate(data).model_dump()
            except ValidationError as e:
                errs = "; ".join(
                    ".".join(str(p) for p in err["loc"]) + f": {err['msg']}"
                    for err in e.errors()[:3])
                last_err = f"JSON 未通过 schema 校验：{errs}"
                last_text = text
        if attempt < retries:
            base = base + [
                {"role": "assistant", "content": (last_text or "")[:2000]},
                {"role": "user",
                 "content": f"你的 JSON 输出不合法：{last_err}。"
                            "请只输出修正后的合法 JSON，不要解释、不要输出 Markdown 代码块。"},
            ]
    return None


def stream_chat(messages: list[dict], model: str = "", temperature: float | None = None,
                max_tokens: int = 2048, module: str = "", audit_prompt: str = "",
                prompt_version: str = "", thinking: bool = False,
                reasoning_effort: str = "", audit_note: str = "",
                on_reasoning: Callable[[str], None] | None = None,
                should_stop: Callable[[], bool] | None = None,
                on_close: Callable[[dict], None] | None = None) -> Generator[str, None, None]:
    """SSE 流式：逐 token 产出 delta 文本；失败时产出空流（上层降级）。

    传入 module 时在流结束（finally）落一条 qa_logs 审计（guardrail=stream），
    让主问答路径的 prompt 版本号也可审计——此前流式路径不落审计，是审计盲区。
    thinking=True 显式启用深度思考（火山方舟 doubao-seed：payload thinking={"type":"enabled"}）；
    思维链经 delta.reasoning_content 返回、由 on_reasoning 回调逐段交付调用方（不进正文流）。
    P2 修复（性能优化方针 12-23）：thinking=False 时**显式写** {"type":"disabled"}——
    旧实现只有全局 llm_thinking_disabled=True 才写，默认配置下用户关掉「深度思考」
    并不等于真关掉，模型仍按供应商默认思考（单跳首字 25.8s 的主因之一）。
    reasoning_effort："low" 等档位随 enabled 下发（供应商不识别则忽略）；空=不带。
    audit_note：附加进审计 guardrail 的标记（如 effort=auto→low），供 qa_logs 归因。
    should_stop：逐 SSE 行检查的协作取消（用户停止生成）——思维链与正文阶段都即时生效，
    命中即提前断流（已产出部分保留，finally 审计照常）。
    on_close：流收尾回调，finally 恒调一次 on_close({"done": bool, "reason": str})——
    reason ∈ done/eof/user_stop/error/no_endpoint。评审修复：此前「已产出部分 delta 后
    断流」的异常被吞掉、生成器静默结束，调用方无法区分完整流与截断流（残句被当作
    完整回答呈现）。回调式设计不改变生成器契约（content 产出逐字节不变），未传该参的
    旧调用方零影响；回调内部异常被吞，不影响已产出的流。
    """
    ep = _endpoint()
    if not ep:
        if on_close is not None:
            try:
                on_close({"done": False, "reason": "no_endpoint"})
            except Exception:  # noqa: BLE001, S110 —— 回调失败不影响调用方
                pass
        return
    if not _budget_take():
        # 额度用尽：以 on_close 如实上报（调用方按「非正常收尾」标注），不发请求
        try:
            on_close({"done": False, "reason": "daily_llm_limit_exceeded"})
        except Exception:  # noqa: BLE001, S110 —— 回调失败不影响调用方
            pass
        return
    base_url, api_key, default_model = ep
    model = model or default_model
    payload = {"model": model, "messages": messages, "stream": True,
               "temperature": settings.llm_temperature if temperature is None else temperature,
               "max_tokens": max_tokens,
               "stream_options": {"include_usage": True}}   # 末块带 usage；不支持的端点忽略
    if _thinking_field_supported():   # 修复一轮#3：能力门——不支持的供应商整段跳过
        if thinking:
            payload["thinking"] = {"type": "enabled"}
            if reasoning_effort:
                payload["reasoning_effort"] = reasoning_effort
        else:
            # P2 修复：关闭思考必须显式下发 disabled——不写字段时 doubao-seed 系列
            # 按供应商默认继续思考，全局开关掩盖下本机看不出，默认配置部署必翻车。
            payload["thinking"] = {"type": "disabled"}
    t0 = time.time()
    parts: list[str] = []
    reasoning_chars = 0
    ttft_ms = 0   # P2 验收口径：首个正文 delta 的到达时间（含思维链等待）
    usage: dict = {}
    stream_done = False
    stop_reason = "eof"   # 服务端断流/行耗尽且未见 [DONE] → 截断（on_close 如实上报）
    try:
        with httpx.stream("POST", f"{base_url}/chat/completions",
                          headers={"Authorization": f"Bearer {api_key}"},
                          json=payload, timeout=_timeout(180)) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines():
                if should_stop is not None and should_stop():
                    stop_reason = "user_stop"
                    break
                if not line.startswith("data:"):
                    continue
                body = line[5:].strip()
                if body == "[DONE]":
                    stream_done = True
                    stop_reason = "done"
                    break
                try:
                    parsed = json.loads(body)
                    if isinstance(parsed.get("usage"), dict):   # usage 块（include_usage 末块）
                        usage = parsed["usage"]
                    delta = parsed["choices"][0].get("delta", {})
                    if on_reasoning is not None:
                        rpiece = delta.get("reasoning_content")
                        if rpiece:
                            reasoning_chars += len(rpiece)
                            on_reasoning(rpiece)
                    piece = delta.get("content")
                    if piece:
                        if ttft_ms == 0:
                            ttft_ms = int((time.time() - t0) * 1000)
                        parts.append(piece)
                        yield piece
                except Exception:  # noqa: BLE001, S112 —— 单块解析失败跳过，流不中断
                    continue
    except Exception:  # noqa: BLE001 —— 流式失败返回空，调用方走非流式降级
        stop_reason = "error"
    finally:
        if on_close is not None:
            try:
                on_close({"done": stream_done, "reason": stop_reason})
            except Exception:  # noqa: BLE001, S110 —— 回调失败不影响已产出的流
                pass
        if module:
            try:
                _audit_safe(module=module, model=model, question=audit_prompt[:200],
                            prompt="[stream]", answer="".join(parts)[:8000],
                            prompt_tokens=int(usage.get("prompt_tokens") or 0),
                            completion_tokens=int(usage.get("completion_tokens") or 0),
                            latency_ms=int((time.time() - t0) * 1000),
                            guardrail=",".join(x for x in (
                                f"stream(+R{reasoning_chars})" if reasoning_chars else "stream",
                                f"ttft:{ttft_ms}ms" if ttft_ms else "",   # P2 验收：首字延迟入审计
                                audit_note,                               # 如 effort=auto→low
                            ) if x),
                            prompt_version=prompt_version)
            except Exception:  # noqa: BLE001, S110 —— 审计失败不影响已产出的流
                pass


_JSON_BLOCK = re.compile(r"```(?:json)?\s*(.+?)\s*```", re.DOTALL)

# 连通性探测缓存：key 存在 ≠ key 有效，失效 key 必须真实降级
# P0-7：成功缓存 300s；失败只缓存 30s（瞬时网络抖动不应把可用服务锁死 5 分钟），且失败前重试
_ping_cache: dict[str, Any] = {"ts": 0.0, "ok": False}
_PING_TTL = 300.0
_PING_TTL_FAIL = 30.0
_PING_RETRIES = 2
# 探测专用短超时：chat() 默认 120s，LLM 端点黑洞（防火墙丢包 / 半开连接）时 3 次重试 ≈ 6 分钟。
# /api/health 被前端侧栏每 6s 轮询，缓存过期的瞬间每个轮询请求都占住一个同步线程池线程
# 去等探测——池子（默认 40）被占满后全部同步端点一起无响应。
_PING_TIMEOUT = 8.0
_ping_lock = threading.Lock()   # 单飞：并发探测只打一次真实 ping，其余等结果复用缓存


def _ping_fresh(now: float) -> bool:
    ttl = _PING_TTL if _ping_cache["ok"] else _PING_TTL_FAIL
    return now - _ping_cache["ts"] < ttl


def available(force: bool = False) -> bool:
    """LLM 端点是否真正可用（真实 ping；成功 TTL 300s / 失败 TTL 30s + 探测前重试）。

    探测本身不落 qa_logs（audit=False）：每次一行、只有 1 个 token，真实库里已占审计表
    约 1/6，还把 /api/metrics 的「LLM 调用次数」与 /audit 的版本分布一起污染。
    修复一轮#5：qa_logs 里 health_ping 0 行只证明**审计关闭**、不证明**没有调用**——
    真实调用量由本模块内存计数（probe_usage()），/api/health 的 llm.probe 透出。"""
    if not _endpoint():
        return False
    if not force and _ping_fresh(time.time()):
        return _ping_cache["ok"]
    with _ping_lock:
        # 等锁期间别的线程可能已经刷新：再判一次，排队的请求直接复用，不逐个重探
        if not force and _ping_fresh(time.time()):
            return _ping_cache["ok"]
        ok = False
        for attempt in range(_PING_RETRIES + 1):
            with _probe_lock:
                _probe_stats["calls"] += 1
            res = chat([{"role": "user", "content": "ping"}], max_tokens=1, module="health_ping",
                       timeout=_PING_TIMEOUT, audit=False)
            ok = bool(res.get("text") or not res.get("error"))
            if ok:
                break
            if attempt < _PING_RETRIES:
                time.sleep(0.5)
        with _probe_lock:
            _probe_stats["last_ok"] = ok
            _probe_stats["last_ts"] = time.time()
            if not ok:
                _probe_stats["fails"] += 1
        _ping_cache["ts"] = time.time()
        _ping_cache["ok"] = ok
        return ok


# 修复一轮#5：health_ping 真实调用量的进程内观测（audit=False 后 qa_logs 不再可见）
_probe_lock = threading.Lock()
_probe_stats: dict[str, Any] = {"calls": 0, "fails": 0, "last_ok": None, "last_ts": 0.0}


def probe_usage() -> dict:
    with _probe_lock:
        return dict(_probe_stats)


def reset_probe_usage() -> None:
    with _probe_lock:
        _probe_stats.update(calls=0, fails=0, last_ok=None, last_ts=0.0)


# ---- P7（性能优化方针 12-23）· 只读端点读缓存 + 后台刷新 ----
#
# /api/health 被前端侧栏每 6s 轮询。available() 虽有 TTL+单飞，但缓存过期的瞬间每个轮询
# 请求都会同步等一次探测（最坏 3 次重试 × 8s）——黑洞端点下健康接口自身变成阻塞源。
# available_cached() 承诺「永不挡请求」：立即返回当前缓存判定，过期时把刷新甩给后台
# 单飞线程，本轮如实标注 stale（旧值），下一轮轮询自然拿到新值。

_refresh_lock = threading.Lock()
_refresh_active = False


def _refresh_bg() -> None:
    """后台单飞探测：同一时刻至多一个刷新线程（daemon，进程退出不受影响）。"""
    global _refresh_active
    with _refresh_lock:
        if _refresh_active:
            return
        _refresh_active = True

    def _run() -> None:
        global _refresh_active
        try:
            available(force=True)
        except Exception:  # noqa: BLE001, S110 —— 刷新失败下一轮再来
            pass
        finally:
            with _refresh_lock:
                _refresh_active = False

    threading.Thread(target=_run, daemon=True, name="llm-avail-refresh").start()


def available_cached() -> dict:
    """读缓存的可用性判定（P7）：立即返回，绝不在请求线程里探测。

    - 端点未配置：恒 unavailable（无探测可刷）；
    - 缓存新鲜：返回缓存值 stale=False；
    - 过期/冷启动：返回旧值（无旧值则 available=False）+ stale=True，并踢一次后台刷新。
    """
    if not _endpoint():
        return {"available": False, "probed": False, "age_s": None, "stale": False}
    now = time.time()
    probed = _ping_cache["ts"] > 0
    fresh = probed and _ping_fresh(now)
    if not fresh:
        _refresh_bg()
    return {"available": bool(_ping_cache["ok"]) if probed else False,
            "probed": probed,
            "age_s": round(now - _ping_cache["ts"], 1) if probed else None,
            "stale": not fresh}


def parse_json(text: str) -> dict | None:
    """从 LLM 输出鲁棒提取 JSON 对象。"""
    if not text:
        return None
    m = _JSON_BLOCK.search(text)
    candidate = m.group(1) if m else text
    try:
        return json.loads(candidate)
    except Exception:  # noqa: BLE001, S110 —— 非 JSON 文本进入截取提取
        pass
    start = candidate.find("{")
    end = candidate.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(candidate[start:end + 1])
        except Exception:  # noqa: BLE001 —— 截取仍非 JSON → 调用方走降级
            return None
    return None
