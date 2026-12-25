"""阿里云百炼（DashScope OpenAI 兼容接口）最小客户端——只做批量标注/JSON 生成。

key 只从环境变量 DS_API_KEY 读，不落盘、不打印。
- 直连优先（trust_env=False）：本机代理会切断到 dashscope.aliyuncs.com 的 TLS（SSL UNEXPECTED_EOF）；
- 连接池复用 + 退避重试：短时间大量新建 TLS 连接会被对端直接断开（同为 SSL EOF）；
- 思考型模型：reasoning 也计入 max_tokens，content 为空时把预算翻倍重试。
用法见 bottom；或被任务脚本 import：ask_json / ask_json_many / label_batches。
"""
from __future__ import annotations

import json
import os
import random
import re
import threading
import time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

import httpx

BASE = os.environ.get("DS_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1")
MODEL = os.environ.get("DS_MODEL", "deepseek-v4.1-flash")
_lock = threading.Lock()
_clients: dict[bool, httpx.Client] = {}
STATS = {"calls": 0, "retries": 0, "direct": 0, "proxy": 0}


def _key() -> str:
    k = os.environ.get("DS_API_KEY", "")
    if not k:
        raise SystemExit("DS_API_KEY 未设置")
    return k


def _client(no_proxy: bool) -> httpx.Client:
    with _lock:
        c = _clients.get(no_proxy)
        if c is None:
            c = httpx.Client(trust_env=not no_proxy, follow_redirects=False,
                             limits=httpx.Limits(max_connections=16, max_keepalive_connections=16,
                                                 keepalive_expiry=120))
            _clients[no_proxy] = c
        return c


def _post(path: str, body: dict | None, timeout: int = 300, no_proxy: bool = False):
    c = _client(no_proxy)
    req = c.build_request("POST" if body is not None else "GET", BASE + path, json=body,
                          headers={"Authorization": f"Bearer {_key()}"}, timeout=timeout)
    r = c.send(req)
    if r.status_code >= 400:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
    return r.json()


def chat(system: str, user: str, *, temperature: float = 0.0, max_tokens: int = 16000,
         retries: int = 5, extra: dict | None = None) -> tuple[str, dict]:
    budget = max_tokens
    last: Exception | None = None
    errs: list[str] = []
    for attempt in range(retries):
        for no_proxy in (True, False):
            try:
                STATS["calls"] += 1
                out = _post("/chat/completions", {
                    "model": MODEL, "temperature": temperature, "max_tokens": budget,
                    "messages": [{"role": "system", "content": system},
                                 {"role": "user", "content": user}], **(extra or {})},
                    no_proxy=no_proxy)
                STATS["direct" if no_proxy else "proxy"] += 1
                ch = out["choices"][0]
                msg = ch["message"]
                text = msg.get("content") or ""
                u = out.get("usage") or {}
                if not text.strip():
                    last = RuntimeError(
                        f"空回复 finish={ch.get('finish_reason')} reasoning="
                        f"{(u.get('completion_tokens_details') or {}).get('reasoning_tokens')} "
                        f"budget={budget}")
                    print(f"  [retry] {last}", flush=True)
                    budget = min(budget * 2, 64000)
                    break
                return text, u
            except Exception as e:  # noqa: BLE001 —— 网络/限流抖动：退避后重试
                last = e
                STATS["retries"] += 1
                errs.append(f"{'direct' if no_proxy else 'proxy'}:{type(e).__name__}:{str(e)[:80]}")
        print(f"  [retry {attempt + 1}/{retries}] " + " | ".join(errs), flush=True)
        errs.clear()
        time.sleep(min(45, 5 * 2 ** attempt) + random.uniform(0, 3))
    raise RuntimeError(f"调用失败: {type(last).__name__}: {str(last)[:200]}")


def to_json(text: str):
    """从回复里抠出 JSON（容忍 ```json 围栏与前后说明文字）。"""
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.MULTILINE).strip()
    try:
        return json.loads(t)
    except ValueError:
        pass
    # 先按括号配平找最外层对象，再退化为首尾截取
    for open_c, close_c in (("{", "}"), ("[", "]")):
        a = t.find(open_c)
        if a < 0:
            continue
        depth, in_str, esc = 0, False, False
        for i in range(a, len(t)):
            ch = t[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == open_c:
                depth += 1
            elif ch == close_c:
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(t[a:i + 1])
                    except ValueError:
                        break
    b = t.rfind("}")
    if b > a:
        return json.loads(t[a:b + 1])
    raise ValueError(f"回复里没有可解析的 JSON：{text[:200]}")


def ask_json(system: str, user: str, **kw):
    text, usage = chat(system, user, **kw)
    try:
        return to_json(text), usage
    except ValueError:
        # 一次修复机会：把坏输出交回模型修正
        text2, usage2 = chat(system, user + "\n\n（上一次输出不是合法 JSON。请只输出一个合法的 JSON 对象，"
                                             "字符串里的引号要转义，不要有尾逗号。）", **kw)
        return to_json(text2), usage2


def ask_json_many(pairs: list[tuple[str, str]], *, workers: int = 5, **kw) -> list:
    """pairs = [(system, user), …] 并发逐条调用；第 i 个结果为 dict 或 None（失败时打印原因）。"""
    def _one(p: tuple[str, str]):
        try:
            out, _ = ask_json(p[0], p[1], **kw)
            return out
        except Exception as e:  # noqa: BLE001
            print(f"  [fail] {type(e).__name__}: {str(e)[:160]}", flush=True)
            return None
    with ThreadPoolExecutor(max_workers=workers) as ex:
        return list(ex.map(_one, pairs))


def label_batches(items: list[dict], system: str, fields: list[str], *, batch_size: int = 12,
                  workers: int = 4, user_wrap=None, bool_field: str | None = None) -> tuple[dict, dict]:
    """把 items 分批送进模型，要求返回 {"labels": {<id>: <任意 JSON>}}；合并所有批次。

    fields：每个 item 里要送给模型的字段（id 总会带上）。user_wrap(batch) 可自定义用户消息。
    某批解析失败 → 拆成两半各自重试（单条仍失败则记 None），不让一批坏输出拖垮整轮。
    bool_field：模型把标注写成裸 true/false 时，包成 {bool_field: 布尔}（二元判断类任务）。
    返回 (labels_by_id, usage 合计)。"""
    usage_all: dict = {}

    def _add(usage: dict) -> None:
        with _lock:
            for k, v in (usage or {}).items():
                if isinstance(v, int):
                    usage_all[k] = usage_all.get(k, 0) + v

    def _ask(batch: list[dict]) -> dict:
        slim = [{"id": b["id"], **{f: b.get(f) for f in fields}} for b in batch]
        user = user_wrap(batch) if user_wrap else (
            "下面是待标注的条目（JSON 数组）。逐条判断后，只输出一个 JSON 对象："
            "{\"labels\": {\"<id>\": <标注>}}，不要输出任何别的内容。\n\n" + json.dumps(slim, ensure_ascii=False))
        try:
            out, usage = ask_json(system, user)
            _add(usage)
            return out.get("labels", {}) if isinstance(out, dict) else {}
        except Exception as e:  # noqa: BLE001
            if len(batch) > 1:
                h = len(batch) // 2
                return {**_ask(batch[:h]), **_ask(batch[h:])}
            print(f"  [fail] 单条 {batch[0]['id']} 标注失败：{type(e).__name__}: {str(e)[:120]}", flush=True)
            return {batch[0]["id"]: None}

    batches = [items[i:i + batch_size] for i in range(0, len(items), batch_size)]
    with ThreadPoolExecutor(max_workers=workers) as ex:
        results = list(ex.map(_ask, batches))
    labels: dict = {}
    for r in results:
        labels.update(r)
    if bool_field:
        for k, v in list(labels.items()):
            if isinstance(v, bool):
                labels[k] = {bool_field: v}
    return labels, usage_all


def relabel_non_dict(labels_file: str, items: list[dict], system: str, fields: list[str],
                     bool_field: str | None = "is_conflict", batch_size: int = 5) -> int:
    """模型偶发把标注写成裸字符串（如只给类别名）。把 labels 文件里非 dict 的条目重新标注（小批），
    写回文件；返回重标的条数。bool_field 为 None 时把裸 true/false 包成 {bool_field: 布尔} 的逻辑关闭。"""
    p = Path(labels_file)
    data = json.loads(p.read_text(encoding="utf-8"))
    lab = data.get("labels", {})
    bad = [it for it in items if not isinstance(lab.get(it["id"]), dict)]
    if not bad:
        return 0
    new, _ = label_batches(bad, system, fields, batch_size=batch_size, workers=3, bool_field=bool_field)
    for it in bad:
        v = new.get(it["id"])
        if isinstance(v, dict):
            lab[it["id"]] = v
    data["labels"] = lab
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    left = [it["id"] for it in bad if not isinstance(lab.get(it["id"]), dict)]
    print(f"[relabel] {p.name}: 重标 {len(bad)} 条，仍非 dict {left}", flush=True)
    return len(bad)


if __name__ == "__main__":
    t0 = time.time()
    text, usage = chat("你只输出 JSON。", "输出 {\"ok\": true, \"model\": \"<你的模型名>\"}")
    print(f"[chat] {text[:120]!r} · usage={usage} · {time.time() - t0:.1f}s · {STATS}")
