"""核心纯函数黄金 I/O：哈希/键名/解析器的逐值钉住。

这些函数的输出是**缓存键、去重键、线程标识、翻译缓存命中**的原料——
值变一处，用户侧表现是「缓存全部 miss」「去重误判」「旧会话打不开」。
涉及相对时间的用例只取绝对窗口（不依赖 now()）；本文件不引入任何随机性。
"""
from __future__ import annotations

import pytest

from app.agents.state import AGENT_INTENT, trace_card
from app.threads_store import make_thread_id
from app.translate import cache_key, detect_lang, protect, restore, src_hash
from app.rag.cjk import cjk_bigram
from app.rag.fingerprint import family_id
from app.rag.timewindow import parse_pub_window


def case_cjk_bigram():
    return cjk_bigram("注意力机制"), cjk_bigram("Attention IS great")


def case_detect_lang():
    return detect_lang("这是一段中文提问，关于注意力机制"), detect_lang("what is attention?")


def case_placeholder_roundtrip():
    text = "公式 $E=mc^2$ 与代码 `x=1` 以及引用 [12] 保持不动"
    protected, mapping = protect(text)
    restored, ok = restore(protected, mapping)
    return protected, restored == text, ok


def case_translate_keys():
    return cache_key("zh", "academic"), src_hash("Attention Is All You Need")


def case_thread_id():
    return make_thread_id("conv123", 3)


def case_trace_card():
    return trace_card("router", "分发", "意图识别", {"k": 1})


def case_family_id():
    return family_id("Attention Is All You Need", "arXiv:1706.03762v7"), \
           family_id("Understanding Deep Learning", "")


def case_pub_windows():
    """绝对窗口四种表述（近X年等相对表述依赖时钟，不在契约内）。"""
    return [parse_pub_window(q) for q in
            ("2019 年及以后", "截至 2018 年", "2019 到 2020 年间", "since 2019 until 2021")]


def case_intent_tables():
    return AGENT_INTENT


CASES = {
    "cjk_bigram": case_cjk_bigram,
    "detect_lang": case_detect_lang,
    "placeholder_roundtrip": case_placeholder_roundtrip,
    "translate_keys": case_translate_keys,
    "thread_id": case_thread_id,
    "trace_card": case_trace_card,
    "family_id": case_family_id,
    "pub_windows": case_pub_windows,
    "intent_tables": case_intent_tables,
}


def test_pure_golden_matches_baseline():
    from golden_store import assert_golden
    import json
    actual = {name: fn() for name, fn in CASES.items()}
    actual_json = json.loads(json.dumps(actual, ensure_ascii=False, default=str, sort_keys=True))
    assert_golden("pure.json", actual_json)
