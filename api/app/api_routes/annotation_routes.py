"""读书台注释层（子午星图 P5）：划线/批注持久化。
- annotations 表：user_id（X-User-Id 分桶口径，与推荐画像一致）+ paper_id + block 锚点
- 划线锚 = block_id + block_bbox（DocIR 块级，与 EvidencePack 同源）——前端在
  DocIR 文本视图按块高亮、PDF 视图按 bbox 画矩形，双视图同位
- CRUD：POST 新增 / GET 列表 / DELETE 单条；不改任何既有端点
"""
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from .. import db

router = APIRouter(prefix="/api")


class AnnotationBody(BaseModel):
    paper_id: str
    block_id: str = ""
    page: int = 1                 # 1 基人读页码（与 SSE 口径一致）
    quote: str = ""
    note: str = ""
    bbox: list[float] = []        # 块级归一化 bbox [x0,y0,x1,y1]（可选）


def _ensure_table() -> None:
    from .. import db as _db
    with _db.tx() as c:
        c.execute(
            "CREATE TABLE IF NOT EXISTS annotations ("
            " id TEXT PRIMARY KEY,"
            " user_id TEXT NOT NULL DEFAULT '',"
            " paper_id TEXT NOT NULL,"
            " block_id TEXT DEFAULT '',"
            " page INTEGER DEFAULT 1,"
            " quote TEXT DEFAULT '',"
            " note TEXT DEFAULT '',"
            " bbox_json TEXT DEFAULT '[]',"
            " created_at REAL NOT NULL)")


def _uid(request: Request) -> str:
    return request.headers.get("x-user-id") or "local"


@router.post("/annotations")
def create_annotation(body: AnnotationBody, request: Request):
    """新增划线：quote 原文 + 可选批注；block 锚点缺省时仅按 page 记录（如实降级）。"""
    if not body.paper_id:
        raise HTTPException(400, "paper_id 为空")
    _ensure_table()
    uid = _uid(request)
    from .. import db as _db
    aid = _db.new_id("an_")
    import json as _json
    import time as _time
    with _db.tx() as c:
        c.execute(
            "INSERT INTO annotations(id,user_id,paper_id,block_id,page,quote,note,"
            "bbox_json,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (aid, uid, body.paper_id, body.block_id, body.page,
             body.quote[:400], body.note[:400],
             _json.dumps(body.bbox), _time.time()))
    return {"id": aid, "paper_id": body.paper_id, "block_id": body.block_id,
            "page": body.page, "quote": body.quote, "note": body.note,
            "bbox": body.bbox}


@router.get("/annotations")
def list_annotations(request: Request, paper_id: str):
    """某篇文献的划线列表（当前用户分桶；含 bbox 供 PDF 视图画矩形）。"""
    _ensure_table()
    uid = _uid(request)
    import json as _json
    rows = db.query(
        "SELECT * FROM annotations WHERE user_id=? AND paper_id=? ORDER BY created_at",
        (uid, paper_id))
    items = []
    for r in rows:
        try:
            bbox = _json.loads(r["bbox_json"] or "[]")
        except Exception:  # noqa: BLE001
            bbox = []
        items.append({"id": r["id"], "block_id": r["block_id"], "page": r["page"],
                      "quote": r["quote"], "note": r["note"], "bbox": bbox,
                      "created_at": r["created_at"]})
    return {"items": items, "n": len(items)}


@router.delete("/annotations/{aid}")
def delete_annotation(aid: str, request: Request):
    """删除划线（仅本人）。"""
    _ensure_table()
    uid = _uid(request)
    with db.tx() as c:
        cur = c.execute("DELETE FROM annotations WHERE id=? AND user_id=?",
                        (aid, uid))
        if cur.rowcount == 0:
            raise HTTPException(404, "划线不存在")
    return {"deleted": aid}
