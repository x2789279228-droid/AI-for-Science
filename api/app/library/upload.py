"""上传入口（R3 自 jobs.py 逐字迁出）：魔数/大小护栏 + hash 复用 + TOCTOU 串行。"""
from __future__ import annotations

import hashlib
import json
import re

from .. import cache, db
from ..config import UPLOAD_DIR
from .dedup import _dedup_lock

# 与路由层改名上限（papers_routes._MAX_TITLE）同口径
_TITLE_MAX = 300
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")


def title_from_filename(filename: str) -> str:
    """文件名去扩展名作初始标题：去控制字符、折叠空白、截到上限。

    文件名是用户任意给的——改名路由限 300 字，这条入口却原样落库：换行 / 制表符会
    带进列表、侧栏与图谱标签里撑破排版；Windows 路径上限 255 字符所以超长不常见，
    但经 API 直传可以任意长。"""
    stem = filename.rsplit(".", 1)[0] if "." in filename else filename
    stem = " ".join(_CTRL_RE.sub(" ", stem).split())
    return (stem or "untitled")[:_TITLE_MAX]


def upload_pdf(filename: str, content: bytes, doc_type: str = "paper") -> dict:
    """保存文件 → 查重 → 建 paper 记录 → 提交解析任务。

    hash 查重先于写文件（消灭孤儿文件）；插入+复用在 _dedup_lock 内串行，
    (file_hash, doc_type) 唯一索引作并发最后防线。
    Round4 安全体检：入口魔数（%PDF-）+ 大小上限（200MB，与路由层同口径）——
    伪装 .pdf 后缀的任意文件不再进入解析管线。
    双模式：doc_type=paper（学术文献，默认）| general（普通文档）——
    精确去重按 doc_type 作用域（同一文件允许以两种类型各存一份）。
    """

    if doc_type not in ("paper", "general"):
        raise ValueError(f"bad_doc_type:doc_type 仅支持 paper|general，收到 {doc_type!r}")
    if len(content) < 1024 or bytes(content[:5]) != b"%PDF-":
        raise ValueError("not_a_pdf:文件必须是以 %PDF- 开头的真实 PDF（≥1KB）")
    if len(content) > 200 * 1024 * 1024:
        raise ValueError("file_too_large:超过 200MB 上限")
    h = hashlib.sha256(content).hexdigest()
    with _dedup_lock:
        exact = db.query("SELECT id,title FROM papers WHERE file_hash=? AND doc_type=?",
                         (h, doc_type))
        if exact:  # 同类型内文件级完全相同 → 直接复用
            return {"paper_id": exact[0]["id"], "dedup": "exact_file",
                    "existing_title": exact[0]["title"], "job_id": None}

        paper_id = db.new_id("p_")
        title = title_from_filename(filename)
        dest = UPLOAD_DIR / f"{paper_id}.pdf"
        dest.write_bytes(content)
        try:
            with db.tx() as c:
                c.execute("INSERT INTO papers(id,title,file_path,file_hash,created_at,"
                          "meta_json,doc_type) VALUES(?,?,?,?,?,?,?)",
                          (paper_id, title, str(dest), h, db.now(),
                           json.dumps({"orig_filename": filename}, ensure_ascii=False),
                           doc_type))
        except Exception:
            # 唯一索引兜底（跨进程并发同 hash+类型）：复用既有记录并清理本进程孤儿文件
            dest.unlink(missing_ok=True)
            exact = db.query("SELECT id,title FROM papers WHERE file_hash=? AND doc_type=?",
                             (h, doc_type))
            if exact:
                return {"paper_id": exact[0]["id"], "dedup": "exact_file",
                        "existing_title": exact[0]["title"], "job_id": None}
            raise
        from .. import jobs as _jobs  # 队列入口在 facade（避免 import 环）
        job_id = _jobs.submit_parse(paper_id)
    cache.bump_revision()   # 新文献入库 → /papers 等列表缓存立即失效
    return {"paper_id": paper_id, "dedup": None, "job_id": job_id}
