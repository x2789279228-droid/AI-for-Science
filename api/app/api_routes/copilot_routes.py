"""学术写作与数据可视化 Copilot 端点（模块六）。

- POST /api/copilot/writing：无幻觉论文框架 SSE（大纲 → 分节 → References 白名单后验）
- POST /api/copilot/datasets：CSV 上传（护栏：≤5MB/≤10万行/编码嗅探/公式注入清洗）
- GET  /api/copilot/datasets、GET /{id}：数据集列表与预览
- POST /api/copilot/chart：四类图 spec + 确定性学术图注（数字可回溯数据集）
- POST /api/copilot/diagram：DiagramSpec → Mermaid/DOT/TikZ 源码 + matplotlib PNG
- POST /api/copilot/translate：中→英学术翻译（复用模块三 target_lang=en）
"""
from __future__ import annotations

import json
import queue as queue_mod
import time

from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from .. import db, translate
from .. import sse as sse_mod
from ..agents import copilot as copilot_agent
from ..agents import csv_viz, diagram
from ..config import DATA_DIR, ROOT
from ..textutil import scrub_paths

router = APIRouter(prefix="/api/copilot")


class WritingBody(BaseModel):
    idea: str
    paper_ids: list[str] = Field(max_length=64)   # 与问答同上限：每篇都会触发检索与 LLM 调用
    sections: list[str] | None = None
    # V6 只增字段：全篇目标字数（可选）——按节均摊进起草提示词，评测篇幅线用；
    # 不传时行为与旧版一致（前端不必感知）
    target_words: int | None = Field(default=None, ge=100, le=20000)


@router.post("/writing")
def writing(body: WritingBody):
    """论文框架 SSE：status（分节进度）→ final {outline, sections, references, guardrails}。"""
    if not body.idea.strip():
        raise HTTPException(400, "idea 为空")
    if not body.paper_ids:
        raise HTTPException(400, "paper_ids 为空（框架必须基于库内证据）")
    q: queue_mod.Queue = sse_mod.new_queue()

    def worker() -> None:
        try:
            def prog(name: str) -> None:
                q.put(("status", {"stage": "section", "note": f"起草：{name}"}))

            out = copilot_agent.writing_framework(body.idea.strip(), body.paper_ids,
                                                  sections=body.sections, progress=prog)
            if out.get("error"):
                q.put(("error", {"message": out["error"]}))
                return
            with db.tx() as c:
                c.execute("INSERT INTO writing_drafts(id,idea,paper_ids,outline,sections,"
                          "references_json,guardrails,created_at) VALUES(?,?,?,?,?,?,?,?)",
                          (db.new_id("wd_"), body.idea[:300],
                           json.dumps(body.paper_ids), json.dumps(out["outline"]),
                           json.dumps(out["sections"]), json.dumps(out["references"]),
                           json.dumps(out.get("guardrails", [])), time.time()))
            q.put(("final", out))
        except Exception as e:  # noqa: BLE001
            q.put(("error", {"message": f"{type(e).__name__}: {e}"}))
        finally:
            q.put(("done", {}))

    sse_mod.spawn(worker)
    return sse_mod.sse_response(q, timeout_s=600, on_timeout="error",
                                timeout_message="writing timeout")


_MAX_DATASET = 5 * 1024 * 1024   # 与 csv_viz.parse_csv 的行数/大小护栏同一上限
_MAX_ZH2EN_CHARS = 20000        # 中→英翻译单次文本上限（整篇走 paper_id，不走 text）


# ---------- V6（纵向拓展方针）· 可验证写作：计划 → 确认 → 校验起草 → 续跑 ----------

@router.post("/writing/plan")
def writing_plan_route(body: WritingBody):
    """V6 步骤 1：LLM 视角+子问题规划 → 证据池（chunk_id 去重，每节 ≤8）。
    **只产出提纲不起草**，落库 status=planned；用户确认后 POST /writing/{id}/draft。"""
    if not body.idea.strip():
        raise HTTPException(400, "idea 为空")
    if not body.paper_ids:
        raise HTTPException(400, "paper_ids 为空（框架必须基于库内证据）")
    out = copilot_agent.writing_plan(body.idea.strip(), body.paper_ids,
                                     sections=body.sections,
                                     target_words=body.target_words)
    draft_id = db.new_id("wd_")
    with db.tx() as c:
        c.execute("INSERT INTO writing_drafts(id,idea,paper_ids,outline,sections,"
                  "references_json,guardrails,status,steps,topic,claims_json,"
                  "coverage_json,prompt_version,model,created_at,updated_at)"
                  " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (draft_id, body.idea[:300], json.dumps(body.paper_ids),
                   json.dumps({"idea": body.idea[:300],
                               "sections": [s["title"] for s in out["sections"]],
                               "perspectives": out["perspectives"],
                               "target_words": body.target_words}),
                   json.dumps(out["sections"]), "[]", json.dumps(out["guardrails"]),
                   "planned", json.dumps([{"title": s["title"], "status": "pending",
                                            "questions": s.get("questions") or [],
                                            "evidence": s.get("evidence") or []}
                                           for s in out["sections"]]),
                   body.idea[:120], "{}", "{}", "", "", time.time(), time.time()))
    return {"draft_id": draft_id, "status": "planned", **out}


@router.get("/writing/{draft_id}")
def get_writing_draft(draft_id: str):
    """V6：草稿读回（含 status/steps/claims/coverage）。"""
    rows = db.query("SELECT * FROM writing_drafts WHERE id = ?", (draft_id,))
    if not rows:
        raise HTTPException(404, f"draft 不存在：{draft_id}")
    r = rows[0]
    keys = ("id", "idea", "status", "topic", "prompt_version", "model", "created_at",
            "updated_at")
    out = {k: r[k] for k in keys}
    for col, key in (("outline", "outline"), ("sections", "plan_sections"),
                     ("guardrails", "guardrails"), ("steps", "steps"),
                     ("claims_json", "claims_by_section"),
                     ("coverage_json", "coverage")):
        try:
            out[key] = json.loads(r[col] or "[]")
        except (ValueError, TypeError):
            out[key] = []
    return out


# F4（修复一轮）：起草租约——status='drafting' 的租约超过 15 分钟视为进程已死，
# resume/draft 可接管；未过期时第二个请求 409（防并发重复起草、重复扣费）。
_DRAFTING_LEASE_S = 900.0


def _claim_lease(draft_id: str, *, resume: bool) -> bool:
    """原子领取起草租约：status → 'drafting'。影响行数 0 → 已被他人持有/状态不符。"""
    now = time.time()
    if resume:
        cond = ("(status IN ('planned','partial') OR "
                "(status='drafting' AND COALESCE(updated_at,0) < ?))")
        params: tuple = (now, draft_id, now - _DRAFTING_LEASE_S)
        sql = ("UPDATE writing_drafts SET status='drafting', updated_at=? "
               f"WHERE id=? AND {cond}")
    else:
        sql = ("UPDATE writing_drafts SET status='drafting', updated_at=? "
               "WHERE id=? AND status IN ('planned','partial')")
        params = (now, draft_id)
    with db.tx() as c:
        cur = c.execute(sql, params)
        return cur.rowcount > 0


def _steps_for(sections: list[dict], steps_plan: list[dict]) -> list[dict]:
    """steps 列：保留计划里的全部节（含尚未起草的 pending）——只写已起草节会让
    resume 丢掉未完成节（F4 实测）。"""
    done_titles = {s["title"] for s in (sections or [])
                   if s.get("status") == "done" and s.get("title") != "References"}
    drafted_order = [s["title"] for s in (sections or [])
                     if s.get("title") != "References"]
    if steps_plan:
        by_title = {s["title"]: s for s in steps_plan if s.get("title")}
        order = [s["title"] for s in steps_plan if s.get("title")]
        for t in drafted_order:
            if t not in order:
                order.append(t)
        out = []
        for t in order:
            base = by_title.get(t) or {}
            st = base.get("status") or "pending"
            if t in done_titles:
                st = "done"
            out.append({"title": t, "status": st,
                        "questions": base.get("questions") or [],
                        "evidence": base.get("evidence") or []})
        return out
    return [{"title": s["title"], "status": s.get("status") or "done",
             "questions": [], "evidence": []}
            for s in (sections or []) if s.get("title") != "References"]


def _run_writing_sse(draft_row, *, resume: bool):
    """确认后起草 / 断点续跑的公共 SSE 主体。resume=true 时已完成节字节不变、0 次 LLM。

    F4：每节完成即落库（on_section → UPDATE sections/claims_json/coverage_json/
    guardrails/steps、status='partial'），中途被杀不丢已完成节；异常路径状态回
    'partial' 以便续跑；全部完成置 'done'。"""
    q: queue_mod.Queue = sse_mod.new_queue()
    draft_id = draft_row["id"]

    def worker() -> None:
        try:
            # 计划读 steps 列（含 questions/evidence——sections 列存的是最终成稿，
            # draft 覆写后计划仍可从 steps 恢复，resume 才能补未完成节）
            try:
                steps_plan = json.loads(draft_row["steps"] or "[]")
            except (ValueError, TypeError):
                steps_plan = []
            plan_sections = ([{"title": s["title"], "questions": s.get("questions") or [],
                               "evidence": s.get("evidence") or []}
                              for s in steps_plan if s.get("title")]
                             if steps_plan and any(s.get("evidence") for s in steps_plan)
                             else json.loads(draft_row["sections"] or "[]"))
            idea = draft_row["idea"]
            paper_ids = json.loads(draft_row["paper_ids"] or "[]")
            # 篇幅目标从计划 outline 带回（plan 时落库；旧行无该键 → None，行为不变）
            try:
                target_words = (json.loads(draft_row["outline"] or "{}")
                                or {}).get("target_words")
            except (ValueError, TypeError):
                target_words = None
            drafted_prev = json.loads(draft_row["claims_json"] or "{}")
            prior: dict = {}
            done_titles: set[str] = set()
            guard_prev: list[str] = []
            if resume:
                # 恢复口径：sections 列里 status=done 的节**字节不变、0 次 LLM**；
                # 各节 claims 沿用既有产物（增量并入新节）。
                prior_drafted = [s for s in json.loads(draft_row["sections"] or "[]")
                                 if s.get("status") == "done"
                                 and s.get("title") != "References"]
                if prior_drafted:
                    prior["__drafted__"] = prior_drafted
                    done_titles = {s["title"] for s in prior_drafted}
                for title, claims in (drafted_prev or {}).items():
                    if title != "__drafted__":
                        prior.setdefault(title, claims)

            def prog(name: str) -> None:
                q.put(("status", {"stage": "section", "note": f"起草：{name}"}))

            def on_section(part: dict) -> None:
                # 节级落库：每节完成即落 sections/claims/coverage/guardrails/steps，
                # status='partial'（诚实的进行中状态，可 resume）。
                with db.tx() as c:
                    c.execute("UPDATE writing_drafts SET sections=?, guardrails=?, "
                              "status='partial', steps=?, claims_json=?, coverage_json=?, "
                              "updated_at=? WHERE id=?",
                              (json.dumps(part["sections"]),
                               json.dumps(part.get("guardrails") or []),
                               json.dumps(_steps_for(part["sections"], steps_plan)),
                               json.dumps(part.get("claims_by_section") or {}),
                               json.dumps(part.get("coverage") or {}),
                               time.time(), draft_id))

            out = copilot_agent.draft_verified_sections(
                idea, paper_ids, plan_sections, progress=prog,
                done_titles=done_titles, claims_by_section=prior,
                guardrails_all=guard_prev, draft_id=draft_id,
                on_section=on_section, target_words=target_words)
            if out.get("error"):
                with db.tx() as c:
                    c.execute("UPDATE writing_drafts SET status='partial', updated_at=?"
                              " WHERE id=?", (time.time(), draft_id))
                q.put(("error", {"message": out["error"]}))
                return
            steps = _steps_for(out["sections"], steps_plan)
            with db.tx() as c:
                c.execute("UPDATE writing_drafts SET sections=?, references_json=?,"
                          " guardrails=?, status='done', steps=?, claims_json=?,"
                          " coverage_json=?, prompt_version=?, updated_at=? WHERE id=?",
                          (json.dumps(out["sections"]),
                           json.dumps(out["references"]),
                           json.dumps(out["guardrails"]),
                           json.dumps(steps),
                           json.dumps(out["claims_by_section"]),
                           json.dumps(out["coverage"]),
                           out.get("prompt_version") or "", time.time(), draft_id))
            q.put(("final", out))
        except Exception as e:  # noqa: BLE001 —— 异常路径状态回 partial（可续跑）
            try:
                with db.tx() as c:
                    c.execute("UPDATE writing_drafts SET status='partial', updated_at=?"
                              " WHERE id=?", (time.time(), draft_id))
            except Exception:  # noqa: BLE001, S110 —— 回退状态失败不遮蔽原异常
                pass
            q.put(("error", {"message": f"{type(e).__name__}: {e}"}))
        finally:
            q.put(("done", {}))

    sse_mod.spawn(worker)
    return sse_mod.sse_response(q, timeout_s=900, on_timeout="error",
                                timeout_message="writing timeout")


@router.post("/writing/{draft_id}/draft")
def writing_draft_route(draft_id: str):
    """V6 步骤 2：用户确认提纲后起草（SSE：status 分节进度 → final）。

    F4：并发防护——领取租约失败（状态 drafting 且租约未过期等）返回 409。"""
    rows = db.query("SELECT * FROM writing_drafts WHERE id = ?", (draft_id,))
    if not rows:
        raise HTTPException(404, f"draft 不存在：{draft_id}")
    if not _claim_lease(draft_id, resume=False):
        cur = db.query("SELECT status FROM writing_drafts WHERE id=?", (draft_id,))
        st = cur[0]["status"] if cur else "unknown"
        raise HTTPException(409, f"draft 状态为 {st}，不可起草（并发起草或已在进行）")
    return _run_writing_sse(rows[0], resume=False)


@router.post("/writing/{draft_id}/resume")
def writing_resume_route(draft_id: str):
    """V6 步骤 5：断点续跑——已完成节字节不变、0 次 LLM；只补未完成节。

    F4：resume 额外允许 status='drafting' 且租约超过 15 分钟（进程已死）的接管；
    未过期时第二个请求 409。"""
    rows = db.query("SELECT * FROM writing_drafts WHERE id = ?", (draft_id,))
    if not rows:
        raise HTTPException(404, f"draft 不存在：{draft_id}")
    if not _claim_lease(draft_id, resume=True):
        cur = db.query("SELECT status FROM writing_drafts WHERE id=?", (draft_id,))
        st = cur[0]["status"] if cur else "unknown"
        raise HTTPException(409, f"draft 状态为 {st}，正在起草中（租约未过期），不可续跑")
    return _run_writing_sse(rows[0], resume=True)


@router.post("/datasets")
async def upload_dataset(file: UploadFile = File(...)):  # noqa: B008 —— FastAPI 惯用法
    """CSV 上传：大小/行数护栏 + 编码/分隔符嗅探 + 列类型推断 + 公式注入清洗。

    5MB 上限在读取**之前**判：multipart 先落磁盘临时文件，`file.read()` 再整体载入内存——
    此前上限在 parse_csv 里、读完才判，一个数 GB 的「csv」请求就先把进程内存吃光。
    解析（≤10 万行）+ 写库放到线程池：async 路由里同步跑会卡住事件循环，并发的问答
    SSE 流跟着停摆（papers 上传同理走 run_in_threadpool）。"""
    if file.size is not None and file.size > _MAX_DATASET:
        raise HTTPException(413, "文件超过 5MB")
    raw = await file.read(_MAX_DATASET + 1)   # 分块编码（size 未知）时最多多读 1 字节用于判超限
    if len(raw) > _MAX_DATASET:
        raise HTTPException(413, "文件超过 5MB")
    try:
        out = await run_in_threadpool(csv_viz.store_dataset, raw, file.filename or "dataset.csv")
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if out["truncated"]:
        out["note"] = f"行数超 10 万，已截断保留前 {out['row_count']} 行"
    return out


@router.get("/datasets")
def list_datasets():
    rows = db.query("SELECT id,name,columns,row_count,created_at FROM csv_datasets "
                    "ORDER BY created_at DESC LIMIT 50")
    return {"datasets": [dict(r) | {"columns": json.loads(r["columns"])} for r in rows]}


@router.get("/datasets/{ds_id}")
def get_dataset(ds_id: str):
    ds = csv_viz.load_dataset(ds_id)
    if ds is None:
        raise HTTPException(404, "数据集不存在")
    ds["rows"] = ds["rows"][:50]     # 预览仅前 50 行
    return ds


class ChartBody(BaseModel):
    dataset_id: str
    chart_type: str                 # table | line | bar | radar
    x: str | None = None
    y: list[str] | None = None
    title: str = ""
    with_caption: bool = True


@router.post("/chart")
def chart(body: ChartBody):
    """四类图 + 学术图注。caption 数字全部来自数据集统计（可回溯）。"""
    ds = csv_viz.load_dataset(body.dataset_id)
    if ds is None:
        raise HTTPException(404, "数据集不存在")
    try:
        out = csv_viz.build_chart(ds, body.chart_type, body.x, body.y, body.title)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    spec = out["spec"]
    caption = ""
    if body.with_caption and spec.get("type") in ("line", "bar", "radar"):
        x_col = spec["x"]["name"]
        y_col = spec["series"][0]["name"] if spec.get("series") else ""
        if y_col:
            caption = csv_viz.make_caption(ds, spec, x_col, y_col)
    art_id = db.new_id("va_")
    with db.tx() as c:
        c.execute("INSERT INTO viz_artifacts(id,dataset_id,spec,caption,created_at)"
                  " VALUES(?,?,?,?,?)",
                  (art_id, body.dataset_id, json.dumps(spec, ensure_ascii=False),
                   caption, time.time()))
    return {"id": art_id, "spec": spec, "caption": caption}


class DiagramBody(BaseModel):
    description: str
    fmt: str = "all"                # all | mermaid | dot | tikz | matplotlib


@router.post("/diagram")
def diagram_route(body: DiagramBody):
    """拓扑图脚本：LLM 只产 DiagramSpec，四格式确定性渲染 + 语法校验。"""
    if not body.description.strip():
        raise HTTPException(400, "description 为空")
    try:
        return diagram.generate_diagram(body.description.strip(), body.fmt)
    except RuntimeError as e:
        raise HTTPException(503, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, f"spec 无效：{e}") from e
    except Exception as e:
        raise HTTPException(502, scrub_paths(f"{type(e).__name__}: {e}",
                                           {str(DATA_DIR): "<data>", str(ROOT): "<root>"})) from e


class Zh2EnBody(BaseModel):
    text: str = ""
    paper_id: str = ""              # 库内论文整篇/摘要（二选一）
    scope: str = "selection"        # selection | abstract | full


@router.post("/translate")
def zh2en(body: Zh2EnBody):
    """中→英学术翻译（模块六学术翻译 Tab，复用模块三双向管线）。"""
    if body.paper_id:
        try:
            blocks = translate.load_blocks(body.paper_id)
        except FileNotFoundError as e:
            # 论文不存在/未解析：与 /api/papers/{id}/translate 同口径 404（原为裸 500）
            raise HTTPException(404, "论文未解析或不存在") from e
        ids = translate.select_block_ids(blocks, include_extras=False)
        if body.scope == "abstract":
            ids = ids[:6]
        if not ids:
            raise HTTPException(404, "论文无可译块")
        out_blocks: dict[str, str] = {}

        def prog(done, total, bid, text, ok):
            out_blocks[bid] = text

        stats = translate.translate_blocks(body.paper_id, ids, lang="en",
                                           mode="academic", progress=prog)
        return {"stats": stats, "blocks": out_blocks}
    if not body.text.strip():
        raise HTTPException(400, "text 与 paper_id 至少一个")
    if len(body.text) > _MAX_ZH2EN_CHARS:
        raise HTTPException(413, f"text 过长（最多 {_MAX_ZH2EN_CHARS} 字符）")
    if translate.detect_lang(body.text) != "zh":
        raise HTTPException(400, "检测到输入不是中文（本端点专做中→英学术翻译）")
    out = translate.translate_selection(body.text.strip(), target_lang="en", mode="academic")
    return out
