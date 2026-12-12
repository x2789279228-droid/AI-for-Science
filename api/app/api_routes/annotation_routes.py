"""读书台注释层（子午星图 P5）：划线/批注持久化。
- annotations 表：user_id（X-User-Id 分桶口径，与推荐画像一致）+ paper_id + block 锚点
- 划线锚 = block_id + block_bbox（DocIR 块级，与 EvidencePack 同源）——前端在
  DocIR 文本视图按块高亮、PDF 视图按 bbox 画矩形，双视图同位
- CRUD：POST 新增 / GET 列表 / DELETE 单条；不改任何既有端点
审查批 #12：表 DDL 已迁入 db/schema.py（init_db 建，纳入 DDL 契约）——
_ensure_table 退化为进程内一次性的兜底幂等（不再每请求抢全局写锁）；
POST 回显截断后的存储值（此前存 400 字符、回显全量，两边不一致），
bbox 校验长度 ≤4 且元素为有限浮点。
"""
import math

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

_ANNOTATION_DDL = (
    "CREATE TABLE IF NOT EXISTS annotations ("
    " id TEXT PRIMARY KEY,"
    " user_id TEXT NOT NULL DEFAULT '',"
    " paper_id TEXT NOT NULL,"
    " block_id TEXT DEFAULT '',"
    " page INTEGER DEFAULT 1,"
    " quote TEXT DEFAULT '',"
    " note TEXT DEFAULT '',"
    " bbox_json TEXT DEFAULT '[]',"
    " created_at REAL NOT NULL)"
)

_ensured = False


def _ensure_table() -> None:
    """兜底建表（与 db/schema.py 的 DDL 逐字一致）；进程内只执行一次。
    正常路径 init_db() 已建表，这里只是对未跑 init_db 的裸环境保底。"""
    global _ensured
    if _ensured:
        return
    with db.tx() as c:
        c.execute(_ANNOTATION_DDL)
    _ensured = True


def _uid(request: Request) -> str:
    return request.headers.get("x-user-id") or "local"


def _check_bbox(bbox: list[float]) -> list[float]:
    """bbox 校验：最多 4 个值（[x0,y0,x1,y1]）且必须为有限浮点（NaN/Inf 落库后
    前端 JSON 序列化即坏）。返回规整后的 float 列表。"""
    if len(bbox) > 4:
        raise HTTPException(400, "bbox 最多 4 个值（[x0,y0,x1,y1]）")
    for v in bbox:
        if not math.isfinite(v):
            raise HTTPException(400, "bbox 必须是有限浮点数")
    return [float(v) for v in bbox]


@router.post("/annotations")
def create_annotation(body: AnnotationBody, request: Request):
    """新增划线：quote 原文 + 可选批注；block 锚点缺省时仅按 page 记录（如实降级）。
    quote/note 各截 400 字符落库，回显同为截断后的值（存储=回显）。"""
    if not body.paper_id:
        raise HTTPException(400, "paper_id 为空")
    _ensure_table()
    bbox = _check_bbox(body.bbox)
    uid = _uid(request)
    aid = db.new_id("an_")
    quote, note = body.quote[:400], body.note[:400]
    import json as _json
    import time as _time
    with db.tx() as c:
        c.execute(
            "INSERT INTO annotations(id,user_id,paper_id,block_id,page,quote,note,"
            "bbox_json,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (aid, uid, body.paper_id, body.block_id, body.page,
             quote, note,
             _json.dumps(bbox), _time.time()))
    return {"id": aid, "paper_id": body.paper_id, "block_id": body.block_id,
            "page": body.page, "quote": quote, "note": note,
            "bbox": bbox}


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
