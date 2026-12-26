"""P0-2：现行入口文档禁止手写测试数字（唯一事实源 = latest-verify/summary.md / evidence.ts）。

扫描范围（只扫现行入口，不扫 docs/acceptance/ 与方案类历史文档）：
  - README.md（EVIDENCE 标记区块之外）
  - docs/如何运行.md
  - docs/演示脚本-*.md
出现 `N passed` / `pytest N` / `vitest N` / `e2e N 条` 即失败。
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

PATTERNS = [
    ("N passed", re.compile(r"\b\d+\s+passed\b")),
    ("pytest N", re.compile(r"\bpytest\s+\*{0,2}\s*\d+")),
    ("vitest N", re.compile(r"\bvitest\s+\*{0,2}\s*\d+")),
    ("e2e N 条", re.compile(r"\be2e\s+\*{0,2}\s*\d+\s*条")),
]

_HTML_BLOCK = re.compile(
    r"<!--\s*EVIDENCE:BEGIN[^>]*-->.*?<!--\s*EVIDENCE:END[^>]*-->", re.DOTALL)
_HASH_BLOCK = re.compile(
    r"#\s*EVIDENCE:BEGIN[^\n]*\n.*?#\s*EVIDENCE:END[^\n]*", re.DOTALL)


def _strip_evidence_blocks(text: str) -> str:
    return _HASH_BLOCK.sub("", _HTML_BLOCK.sub("", text))


def _targets() -> list[Path]:
    files = [ROOT / "README.md", ROOT / "docs" / "如何运行.md"]
    files += sorted((ROOT / "docs").glob("演示脚本-*.md"))
    return [p for p in files if p.exists()]


def _scan(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    if path.name == "README.md":
        text = _strip_evidence_blocks(text)
    hits: list[str] = []
    for no, line in enumerate(text.splitlines(), 1):
        for label, pat in PATTERNS:
            if pat.search(line):
                hits.append(f"{path.relative_to(ROOT).as_posix()}:{no} [{label}] {line.strip()[:100]}")
    return hits


def test_no_handwritten_test_counts_in_entry_docs():
    hits: list[str] = []
    for p in _targets():
        hits += _scan(p)
    assert not hits, ("现行入口文档出现手写测试数字（请改引用 latest-verify/summary.md 或 EVIDENCE 区块）：\n"
                      + "\n".join(hits))
