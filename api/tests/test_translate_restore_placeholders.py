"""restore 占位符回填边界测试（A1-j / D5）：模型自发 ⟦n⟧ vs mapping 缺失。"""
from __future__ import annotations

from app import translate


def test_restore_spontaneous_placeholder_becomes_number_with_mapping_restored():
    """模型自发占位符（不在 mapping）就地还原为数字，mapping 内占位符正常回填 → ok=True。"""
    source = "The capacity of each GPU 5. Use $T$ here."
    protected, mapping = translate.protect(source)
    assert "⟦1⟧" in protected and "$T$" not in protected
    assert mapping == {1: "$T$"}
    translated = "每块 GPU 的容量为 ⟦5⟧。这里使用 ⟦1⟧。"
    restored, ok = translate.restore(translated, mapping)
    assert ok is True
    assert restored == "每块 GPU 的容量为 5。这里使用 $T$。"
    assert "⟦" not in restored and "5" in restored and "$T$" in restored


def test_restore_multiple_spontaneous_placeholder_ids_become_numbers():
    """多个 mapping 外的占位符（如 ⟦14⟧）都还原为数字，不因「多出」判失败。"""
    source = "low-resource languages.14 To implement temperature scaling with temperature $T$."
    protected, mapping = translate.protect(source)
    assert "⟦1⟧" in protected and "$T$" not in protected
    assert mapping == {1: "$T$"}
    translated = "低资源语言 ⟦14⟧。实现温度缩放，温度为 ⟦1⟧。"
    restored, ok = translate.restore(translated, mapping)
    assert ok is True
    assert restored == "低资源语言 14。实现温度缩放，温度为 $T$。"
    assert "⟦14⟧" not in restored and "⟦1⟧" not in restored


def test_restore_missing_mapping_placeholder_still_fails_and_returns_empty():
    """mapping 内占位符缺失仍判失败并返回空串（调用方回退原文），即使同时有多出自发占位符。"""
    protected, mapping = translate.protect("a $x$ b [3] c")
    assert set(mapping) == {1, 2}
    translated = protected.replace("⟦2⟧", "")       # 模拟 LLM 吃掉 mapping 内占位符
    restored, ok = translate.restore(translated, mapping)
    assert ok is False and restored == ""
    # 缺失 + 多出自发占位符：不能被自发占位符掩盖缺失
    translated2 = "a ⟦1⟧ b ⟦9⟧ c"
    restored2, ok2 = translate.restore(translated2, mapping)
    assert ok2 is False and restored2 == ""


def test_restore_no_mapping_and_spontaneous_placeholder_returns_digits_ok():
    """原文无占位符（mapping 为空）且模型输出 ⟦5⟧ → ok=True、输出含数字 5。"""
    restored, ok = translate.restore("容量为 ⟦5⟧。", {})
    assert ok is True
    assert restored == "容量为 5。"
    restored2, ok2 = translate.restore("分别为 ⟦5⟧ 与 ⟦5⟧。", {})
    assert ok2 is True and restored2 == "分别为 5 与 5。"
