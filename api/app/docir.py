"""DocIR 定位与装载（R2）：把 4 份各不相同的定位器收敛为一个**显式策略**的装载器。

基线事实（收敛前提——四处行为并不相同，全部原样保留，见发现清单 F4）：
- routes._resolve_paper_data：DB docir_path → DOCIR_DIR 回退；mtime/size 文件缓存；
  损坏 → None
- rag.version_diff.load_docir_for：同检索顺序；无缓存；损坏 → None
- agents.insights._load_docir：**只看 DOCIR_DIR**（忽略 DB 路径）；缺/损坏 → {}（调用方）
- export.pdf_export._docir：**DOCIR_DIR 优先、DB 兜底**（顺序相反）；损坏**不捕获**
  （json 异常向上抛）

参数化维度：检索顺序 source / 是否走文件缓存 use_cache / 损坏契约 on_corrupt。
路由的 mtime 缓存实例随迁至此（进程级单例，键 (path, mtime_ns, size) 不变）。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import db
from .cache import TTLCache
from .config import DOCIR_DIR

# 路由侧热点文件缓存（原 routes._docir_file_cache：maxsize=16, ttl=120s）
docir_file_cache = TTLCache(maxsize=16, ttl=120.0)

# paper_id 会拼进文件路径（DOCIR_DIR/<id>.json、exports/<id>.<lang>…）：含分隔符或 `..`
# 的值能读到/写到数据目录之外。装载器是全部「按 id 取 DocIR」的汇合点，在这里统一拒绝。
_UNSAFE_ID = re.compile(r"[\\/:]|\.\.")
_MAX_ID_LEN = 128


def safe_paper_id(paper_id: str) -> bool:
    """id 可否安全地拼进文件路径（无分隔符、无 `..`、长度受限）。"""
    return (isinstance(paper_id, str) and 0 < len(paper_id) <= _MAX_ID_LEN
            and not _UNSAFE_ID.search(paper_id))


def _db_docir_path(paper_id: str) -> Path | None:
    rows = db.query("SELECT docir_path FROM papers WHERE id=?", (paper_id,))
    if rows and rows[0]["docir_path"]:
        p = Path(rows[0]["docir_path"])
        if p.exists():
            return p
    return None


def load_docir(paper_id: str, *, source: str = "db_then_dir",
               use_cache: bool = False, on_corrupt: str = "none") -> dict | None:
    """按策略装载 DocIR。

    source: "db_then_dir"（routes/version_diff 基线顺序）
            | "dir_then_db"（pdf_export 基线顺序）
            | "dir_only"  （insights 基线：忽略 DB 路径）
    use_cache: 走 mtime/size 键的文件缓存（仅 routes 基线为 True）
    on_corrupt: "none"（JSON/IO 异常视同未解析返回 None）| "raise"（pdf_export 基线：不捕获）

    id 不安全（含路径分隔符 / `..`，如 `..\\name`）→ 直接 None：不得按 id 拼路径去读。
    """
    if not safe_paper_id(paper_id):
        return None
    cands: list[Path] = []
    if source == "dir_only":
        cands = [DOCIR_DIR / f"{paper_id}.json"]
    elif source == "dir_then_db":
        cands = [DOCIR_DIR / f"{paper_id}.json"]
        dbp = _db_docir_path(paper_id)
        if dbp is not None:
            cands.append(dbp)
    elif source == "db_then_dir_strict":
        # routes 基线：DB 行缺失或 docir_path 为空 → 直接 None（不走目录回退）；
        # 仅「docir_path 有值但文件不存在」才回退 DOCIR_DIR
        rows = db.query("SELECT docir_path FROM papers WHERE id=?", (paper_id,))
        if not rows or not rows[0]["docir_path"]:
            return None
        dbp = _db_docir_path(paper_id)
        cands = [dbp if dbp is not None else DOCIR_DIR / f"{paper_id}.json"]
    else:  # db_then_dir（version_diff 基线：DB 行缺失也回退目录）
        dbp = _db_docir_path(paper_id)
        if dbp is not None:
            cands.append(dbp)
        cands.append(DOCIR_DIR / f"{paper_id}.json")

    for path in cands:
        if not path.exists():
            continue
        if use_cache:
            try:
                st = path.stat()
                key = (str(path), st.st_mtime_ns, st.st_size)
                hit = docir_file_cache.get(key)
                if hit is not None:
                    return hit[0]
                data = json.loads(path.read_text(encoding="utf-8"))
                docir_file_cache.set(key, data)
                return data
            except (OSError, ValueError):   # 文件损坏视同未解析
                return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            if on_corrupt == "raise":
                raise
            return None
    return None
