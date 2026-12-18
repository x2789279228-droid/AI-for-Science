"""参考文献 → 库内论文 连边消歧（深挖工程 1a.3，纯函数）。

三档匹配（配置 `citation_match_mode`）：
- `legacy`：arXiv id 全串 / 标题内 arXiv id / 标题小写全等——旧规则一字不改；
- `strict`：arXiv **基 id** 匹配（两边去版本号；搜 ref 的 arxiv_id / title / raw
  三处）+ 归一标题全等（NFKC、小写、去掉所有非字母数字字符）；
- `fuzzy`：strict 之上，对未命中标题做相似度匹配（ratio ≥ 0.92，或双方较短
  标题长度 ≥ 25 时的包含关系），且**唯一最优**（与次优差 ≥ 0.05）才采纳，
  否则记为未解析（宁缺勿滥，防误连）。

每条命中带 `match = {"kind": arxiv|title|title_norm|fuzzy, "score": 1.0~}`，
返回结构是旧结构的超集，既有调用点无需改动。
"""
from __future__ import annotations

import difflib
import re
import unicodedata

_ARXIV_ANY = re.compile(
    r"(?:arxiv[:\s/]*|abs/|pdf/)?(\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})(v\d+)?",
    re.IGNORECASE)
# legacy 档专用：与旧 tools._ARXIV_RE 逐字节同款（bug-for-bug 复现旧边集）
_ARXIV_LEGACY = re.compile(r"arXiv:(\d{4}\.\d{4,5})", re.IGNORECASE)

FUZZY_RATIO = 0.92
FUZZY_GAP = 0.05
FUZZY_CONTAIN_MIN = 25


def looks_like_authors(seg: str) -> bool:
    """疑似作者串（1a.1 标题护栏 / 覆盖率统计共用）：≥3 个逗号/and/& 分隔的
    大写开头名字段且含 and（如 "Ashish Vaswani, Noam Shazeer, and Illia Polosukhin"）。"""
    seg = re.sub(r"^\s*\[[^\]]+\]\s*", "", seg or "")
    parts = re.split(r",|\band\b|&", seg)
    caps = [p for p in parts if re.match(r"\s*[A-Z][\w\-'’]", p)]
    return len(caps) >= 3 and bool(re.search(r"\band\b", seg, re.IGNORECASE))


def norm_title(t: str) -> str:
    """归一标题键：NFKC、小写、去掉所有非字母数字字符（1a.3 strict 口径）。"""
    t = unicodedata.normalize("NFKC", (t or "")).lower()
    return re.sub(r"[^\w]+", "", t, flags=re.UNICODE).replace("_", "")


def arxiv_base(aid: str) -> str:
    """arXiv 基 id：去尾部版本号（1706.03762v5 → 1706.03762）。"""
    return re.sub(r"v\d+$", "", (aid or "").strip(), flags=re.IGNORECASE)


def ref_arxiv_ids(ref: dict) -> list[str]:
    """ref 侧 arXiv 基 id 候选（arxiv_id / title / raw 三处都搜，去版本号）。"""
    out: list[str] = []
    for field in ("arxiv_id", "title", "raw"):
        for m in _ARXIV_ANY.finditer(ref.get(field) or ""):
            b = arxiv_base(m.group(1))
            if b and b not in out:
                out.append(b)
    return out


def build_lib_index(papers: list[dict]) -> dict:
    """库内论文索引：canonical pid → 标题键 / arXiv 基 id（同键先到先得，调用方
    已按 canonical 去重）。"""
    by_full_arxiv: dict[str, str] = {}
    by_base: dict[str, str] = {}
    by_norm: dict[str, str] = {}
    by_lower: dict[str, str] = {}
    pool: list[tuple[str, str]] = []      # (pid, norm_title) 供 fuzzy
    for p in papers:
        pid = p["id"]
        aid = (p.get("arxiv_id") or "").strip()
        if aid:
            by_full_arxiv.setdefault(aid, pid)
            by_base.setdefault(arxiv_base(aid), pid)
        title = (p.get("title") or "").strip()
        if title:
            by_lower.setdefault(title.lower(), pid)
            nk = norm_title(title)
            if nk:
                by_norm.setdefault(nk, pid)
                pool.append((pid, nk))
    return {"by_full_arxiv": by_full_arxiv, "by_base": by_base,
            "by_norm": by_norm, "by_lower": by_lower, "pool": pool}


def _fuzzy_lookup(title: str, index: dict) -> tuple[str | None, float]:
    """fuzzy 档：相似度 ≥0.92 或（双方较短边 ≥25 字的包含关系），且唯一最优
    （与次优差 ≥0.05）才采纳。返回 (pid, score)。"""
    nt = norm_title(title)
    if not nt:
        return None, 0.0
    scored: list[tuple[str, float]] = []
    for pid, cand in index["pool"]:
        if cand == nt:
            continue                      # 全等由 strict 处理
        r = difflib.SequenceMatcher(None, nt, cand).ratio()
        contain = (min(len(nt), len(cand)) >= FUZZY_CONTAIN_MIN
                   and (nt in cand or cand in nt))
        if r < FUZZY_RATIO and not contain:
            continue
        scored.append((pid, 1.0 if contain else r))
    if not scored:
        return None, 0.0
    best_pid, best = max(scored, key=lambda x: x[1])
    second = max((s for pid, s in scored if pid != best_pid), default=0.0)
    if best - second < FUZZY_GAP:
        return None, 0.0                  # 非唯一最优 → 未解析（宁缺勿滥）
    return best_pid, round(best, 3)


def match_ref(ref: dict, index: dict, mode: str = "fuzzy") -> tuple[str | None, dict]:
    """单条参考文献 → 库内 target pid（None=未解析）+ match 信息。

    legacy 与旧 `_citation_graph` 内联规则逐条等价（arXiv id 全串 → 标题内
    arXiv id 全串 → 标题小写全等）。
    """
    if mode not in ("legacy", "strict", "fuzzy"):
        raise ValueError(f"citation_match_mode 只能是 legacy|strict|fuzzy，得到 {mode}")
    if mode == "legacy":
        aid = (ref.get("arxiv_id") or "").strip()
        if aid and aid in index["by_full_arxiv"]:
            return index["by_full_arxiv"][aid], {"kind": "arxiv", "score": 1.0}
        m = _ARXIV_LEGACY.search(ref.get("title") or "")
        if m and m.group(1) in index["by_full_arxiv"]:
            return index["by_full_arxiv"][m.group(1)], {"kind": "arxiv", "score": 1.0}
        title = (ref.get("title") or "").strip().lower()
        if title and title in index["by_lower"]:
            return index["by_lower"][title], {"kind": "title", "score": 1.0}
        return None, {}
    # strict / fuzzy
    for b in ref_arxiv_ids(ref):
        if b in index["by_base"]:
            return index["by_base"][b], {"kind": "arxiv", "score": 1.0}
    nt = norm_title(ref.get("title") or "")
    if nt and nt in index["by_norm"]:
        return index["by_norm"][nt], {"kind": "title_norm", "score": 1.0}
    if mode == "fuzzy":
        pid, score = _fuzzy_lookup(ref.get("title") or "", index)
        if pid:
            return pid, {"kind": "fuzzy", "score": score}
    return None, {}
