"""删除级联（R3 自 jobs.py 逐字迁出）：文件 + 各表 + 版本链指针清理。"""
from __future__ import annotations

from pathlib import Path

from .. import cache, db
from ..log import logger


def delete_paper(paper_id: str) -> dict:
    """硬删除（CRUD）：文件 + DocIR + chunks/FTS + references + 双向 alert +
    相关 diff + jobs + translations 级联清理；archived 同样可删。"""
    rows = db.query("SELECT * FROM papers WHERE id=?", (paper_id,))
    if not rows:
        raise LookupError("paper not found")
    paper = rows[0]
    with db.tx() as c:
        c.execute("DELETE FROM chunks WHERE paper_id=?", (paper_id,))
        c.execute("DELETE FROM chunks_fts WHERE paper_id=?", (paper_id,))
        c.execute('DELETE FROM "references" WHERE paper_id=?', (paper_id,))
        c.execute("DELETE FROM dedup_alerts WHERE new_paper_id=? OR existing_paper_id=?",
                  (paper_id, paper_id))
        c.execute("DELETE FROM version_diffs WHERE base_id=? OR target_id=?",
                  (paper_id, paper_id))
        c.execute("DELETE FROM jobs WHERE paper_id=?", (paper_id,))
        c.execute("DELETE FROM translations WHERE paper_id=?", (paper_id,))
        c.execute("UPDATE papers SET supersedes='' WHERE supersedes=?", (paper_id,))
        c.execute("UPDATE papers SET superseded_by='' WHERE superseded_by=?", (paper_id,))
        c.execute("DELETE FROM papers WHERE id=?", (paper_id,))
    for path in (paper["file_path"], paper["docir_path"]):
        if path:
            try:
                Path(path).unlink(missing_ok=True)
            except OSError:
                logger.warning(f"删除文件失败（记录已清）: {path}", module="crud")
    cache.bump_revision()   # 级联删除 → 列表/详情/图谱缓存失效
    return {"deleted": paper_id, "title": paper["title"]}
