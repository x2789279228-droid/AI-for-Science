"""契约测试共享工具：金样读写 + 语义化 diff 输出。

金样（golden/ 下的 JSON）是重构前的行为基线；比对失败即行为改变。
`assert_golden` 在不一致时打印逐键差异，便于定位是哪一项外部行为漂移。
再生金样必须显式 `GOLDEN_REGEN=1`（golden/README.md 流程），不存在静默再生。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

GOLDEN_DIR = Path(__file__).parent / "golden"


def load_golden(name: str):
    path = GOLDEN_DIR / name
    if not path.exists():
        if os.environ.get("GOLDEN_REGEN") == "1":
            raise FileNotFoundError(name)   # 由 assert_golden 走再生分支
        raise AssertionError(
            f"金样缺失：{path} —— 契约测试不允许静默再生；"
            f"如确为有意的行为变更，请按 golden/README.md 流程重建并人工审查")
    return json.loads(path.read_text(encoding="utf-8"))


def _diff(path: str, a, b, out: list[str]) -> None:
    """递归找差异，输出可读的 path 级 diff（金样 vs 当前）。"""
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a:
                out.append(f"{path}.{k}: 新增（金样无）→ {json.dumps(b[k], ensure_ascii=False)[:120]}")
            elif k not in b:
                out.append(f"{path}.{k}: 丢失（当前代码无）")
            else:
                _diff(f"{path}.{k}", a[k], b[k], out)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append(f"{path}: 长度 金样={len(a)} 当前={len(b)}")
        for i, (x, y) in enumerate(zip(a, b)):
            _diff(f"{path}[{i}]", x, y, out)
    elif a != b:
        out.append(f"{path}: 金样={json.dumps(a, ensure_ascii=False)[:80]} 当前={json.dumps(b, ensure_ascii=False)[:80]}")


def assert_golden(name: str, actual) -> None:
    if os.environ.get("GOLDEN_REGEN") == "1" and not (GOLDEN_DIR / name).exists():
        path = write_golden(name, actual)
        print(f"[golden] 已生成 {path}（GOLDEN_REGEN=1，须人工 diff 审查后入库）")
        return
    expected = load_golden(name)
    out: list[str] = []
    _diff(name, expected, actual, out)
    if out:
        head = "\n".join(out[:30])
        more = f"\n…（共 {len(out)} 处差异）" if len(out) > 30 else ""
        raise AssertionError(
            f"行为快照不一致：{name}\n外部可观察行为相对基线发生变化——"
            f"若是无意变更请回退；若是有意变更请按 golden/README.md 重建金样。\n{head}{more}")


def write_golden(name: str, data) -> Path:
    """仅在按 README 流程重建金样时使用（pytest --golden-regen 或手动）。"""
    GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
    path = GOLDEN_DIR / name
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                    encoding="utf-8")
    return path
