"""无依赖文本原语：被 infra（db 迁移）与多个领域包（rag/memory/jobs）共用的纯函数。

R2 收敛原则：**只收真正等价的实现**。审计结论——
- `cjk_bigram`：全库唯一实现（原 rag/cjk.py，此处为迁居地）；rag.cjk 保留 re-export
  （scripts/tests 的 `from app.rag.cjk import cjk_bigram` 不受影响）。
- `split_arxiv`：原 jobs._split_arxiv；jobs 与 citation_graph 共用，jobs 保留别名。
- `_percentile`（health_report vs insights）：**公式不同**（nearest-rank vs
  int(q*(n-1))），非等价重复，不合并（见 docs/内部重构-方案与分轮清单.md 发现清单 F9）。
- `_iou`（pdf_export vs mineru_engine）：边界守卫与 epsilon 不同，非等价，不合并。

本模块不得导入 app 内任何其他模块（保持为零依赖底层）。
"""
from __future__ import annotations

import json
import re

_CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")
_ARXIV_FULL = re.compile(r"^(\d{4}\.\d{4,5})(?:v(\d+))?$")


def cjk_bigram(text: str) -> str:
    """CJK 连续段切成二字词（空格分隔），其余字符原样返回。

    unicode61 把连续汉字串当成一个长 token，中文查询与中文文档永远无法按词相交；
    入库与查询两侧统一做 bigram 预切，英文/数字原样，对英文 BM25 零影响。
    （原 rag/cjk.py 逐字迁入）"""

    def repl(m: re.Match) -> str:
        s = m.group(0)
        if len(s) < 2:
            return f" {s} "
        return " " + " ".join(s[i:i + 2] for i in range(len(s) - 1)) + " "

    return _CJK_RUN.sub(repl, text)


def split_arxiv(arxiv_id: str) -> tuple[str, int]:
    """arXiv id → (base, version_int)，无版本号 version=0。（原 jobs._split_arxiv 逐字迁入）"""
    m = _ARXIV_FULL.match((arxiv_id or "").strip())
    if not m:
        return (arxiv_id or ""), 0
    return m.group(1), int(m.group(2) or 0)


def loads_lenient(raw, default):
    """JSON 列容错解析：损坏 / 半截 / 旧格式的行返回默认值。
    一个坏字段不该让整个读接口变 500（任务状态、推荐列表、会话轮次都是整表整列地读）。"""
    if not raw:
        return default
    try:
        return json.loads(raw)
    except ValueError:
        return default


def scrub_paths(text, roots: dict[str, str]) -> str:
    """把文本里的服务器绝对路径换成占位符——对外返回的错误信息（任务 message、SSE error、
    502/503 detail）不得带出部署目录结构。roots：{绝对路径: 占位符}（调用方从 config 取，
    本模块保持零依赖）。长路径先替换；Windows 盘符与分隔符大小写不敏感。"""
    if not text:
        return ""
    out = str(text)
    for raw in sorted((r for r in roots if r), key=len, reverse=True):
        variants = {raw, raw.replace("\\", "/"), raw.replace("/", "\\")}
        pattern = "|".join(re.escape(v) for v in variants)
        out = re.sub(pattern, lambda _m, tag=roots[raw]: tag, out, flags=re.IGNORECASE)
    return out
