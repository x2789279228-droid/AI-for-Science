"""删除级联（R3 自 jobs.py 逐字迁出）：文件 + 各表 + 版本链指针清理。"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from .. import cache, db
from ..config import DATA_DIR
from ..docir import load_docir
from ..log import logger
from ..rag.kg import build as kg_build

# 论文的文件级派生物（与解析/导出模块的落盘位置同口径）：PyMuPDF 裁图 data/figures、
# 译文导出件 data/exports（即 export.pdf_export.EXPORT_DIR）、MinerU 输出 data/parsing
_FIGURES_DIR = DATA_DIR / "figures"
_EXPORTS_DIR = DATA_DIR / "exports"
_PARSING_DIR = DATA_DIR / "parsing"

# 带 paper_id 列的派生表（全部清；annotations 由注释路由懒建，库内可能不存在 → 删前探测）。
# kg_mentions / kg_papers / embed_ledger / media_vecs 按篇即时清；实体 / 边 / 社区是全库共享的
# 派生，删除后由 _schedule_kg_build 全量重算（秒级），不留已删论文的节点。
_DERIVED_TABLES = ("chunks", "chunks_fts", "chunks_fts_ctx", "chunks_fts_ctx_llm", "references",
                   "translations", "figure_descs", "formula_reads", "chunk_contexts",
                   "citation_intents", "translation_exports", "annotations",
                   "kg_mentions", "kg_papers", "embed_ledger", "media_vecs")


def _has_table(c, name: str) -> bool:
    return c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                     (name,)).fetchone() is not None


def _purge_derived(c, paper_id: str) -> None:
    for tbl in _DERIVED_TABLES:
        if _has_table(c, tbl):   # references 是 SQL 关键字，须加引号
            c.execute(f'DELETE FROM "{tbl}" WHERE paper_id=?', (paper_id,))


def purge_derived_rows(paper_id: str) -> None:
    """清某篇论文的全部派生行（不含 papers 行本身）。delete_paper 与「解析中途被删」的
    收尾共用：解析线程在论文被删后仍可能写回 chunks/FTS/引用，须由它自己再清一遍。"""
    with db.tx() as c:
        _purge_derived(c, paper_id)


def _inside(base: Path, path: Path) -> bool:
    """path 是否位于 base 目录内（解析绝对路径；防 DocIR 里的路径被改到数据目录之外）。"""
    try:
        path.resolve().relative_to(base.resolve())
        return True
    except (ValueError, OSError):
        return False


def _paper_files(paper_id: str, docir: dict | None) -> list[Path]:
    """论文的文件级派生物：DocIR 记录的裁图、同前缀的历史裁图（PyMuPDF 通道以
    「论文 id_页码_图号.png」命名）、译文导出件（「论文 id.语言.档位…」）、MinerU 输出目录
    （DocIR meta.mineru_output 所属的那次解析 + 同前缀的历史目录）。"""
    out: list[Path] = []
    for f in (docir or {}).get("figures") or []:
        if f.get("image_path") and _inside(DATA_DIR, Path(f["image_path"])):
            out.append(Path(f["image_path"]))
    rules = ((_FIGURES_DIR, lambda n: n.startswith(f"{paper_id}_p") and n.endswith(".png")),
             (_EXPORTS_DIR, lambda n: n.startswith(f"{paper_id}.")),
             (_PARSING_DIR, lambda n: re.fullmatch(re.escape(paper_id) + r"_\d+", n) is not None))
    for folder, match in rules:
        try:
            out += [p for p in folder.iterdir() if match(p.name)]
        except OSError:   # 目录不存在
            pass
    out_dir = ((docir or {}).get("meta") or {}).get("mineru_output") or ""
    if out_dir:
        root = Path(out_dir)
        # MinerU 输出形如 parsing/<pdf stem>_<时间戳>/<stem>/auto：上溯到 parsing/ 的直接子目录
        while _inside(_PARSING_DIR, root) and root.parent != _PARSING_DIR:
            root = root.parent
        if _inside(_PARSING_DIR, root):
            out.append(root)
    return out


def _unlink(path) -> None:
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        logger.warning(f"删除文件失败（记录已清）: {path}", module="crud")


def remove_paper_files(paper_id: str, docir: dict | None = None, *paths: str) -> None:
    """删论文的文件：上传 PDF / DocIR（paths）+ 文件级派生物（见 _paper_files）。

    paths 来自库里的 file_path / docir_path——只删数据目录之内的：库文件常被整份拷到
    另一个数据目录（沙箱实例、演示快照），行里的绝对路径仍指回原来的目录，照着删就是
    在沙箱里点删除、删掉的是真实库的 PDF。目录之外的只记日志，文件不动（记录照常清掉）。"""
    for p in _paper_files(paper_id, docir):
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
        else:
            _unlink(p)
    for path in paths:
        if not path:
            continue
        if not _inside(DATA_DIR, Path(path)):
            logger.warning(f"论文文件不在数据目录内，未删除（记录已清）: {path}", module="crud")
            continue
        _unlink(path)


def _schedule_kg_build() -> None:
    """删除后后台重算实体图（实体 / 边 / 社区是全库共享的派生，按篇删不干净）。"""
    try:
        kg_build.schedule()
    except Exception as e:  # noqa: BLE001 —— 图缺了按空图降级，删除本身已成功
        logger.warning(f"实体图重算排队失败（论文已删除）: {e}", module="kg")


def delete_paper(paper_id: str) -> dict:
    """硬删除（CRUD）：文件 + DocIR + 全部派生表（chunks/三张 FTS/引用/译文/图描述/公式读法/
    上下文句/引用意图/划线/导出审计）+ 双向 alert + 相关 diff + jobs + 版本链指针；
    archived 同样可删。"""
    rows = db.query("SELECT * FROM papers WHERE id=?", (paper_id,))
    if not rows:
        raise LookupError("paper not found")
    paper = rows[0]
    # 裁图路径与 MinerU 输出目录只记在 DocIR 里：删文件前先读出来（缺失/损坏按无派生物处理）
    docir = load_docir(paper_id, source="db_then_dir", on_corrupt="none")
    with db.tx() as c:
        _purge_derived(c, paper_id)
        c.execute("DELETE FROM dedup_alerts WHERE new_paper_id=? OR existing_paper_id=?",
                  (paper_id, paper_id))
        c.execute("DELETE FROM version_diffs WHERE base_id=? OR target_id=?",
                  (paper_id, paper_id))
        if _has_table(c, "graph_adj"):   # 文献关系邻接（引用 / 共引 / 共享实体 / 同社区）
            c.execute("DELETE FROM graph_adj WHERE src=? OR dst=?", (paper_id, paper_id))
        c.execute("DELETE FROM jobs WHERE paper_id=?", (paper_id,))
        c.execute("UPDATE papers SET supersedes='' WHERE supersedes=?", (paper_id,))
        c.execute("UPDATE papers SET superseded_by='' WHERE superseded_by=?", (paper_id,))
        c.execute("DELETE FROM papers WHERE id=?", (paper_id,))
    remove_paper_files(paper_id, docir, paper["file_path"], paper["docir_path"])
    cache.bump_revision()   # 级联删除 → 列表/详情/图谱缓存失效
    _schedule_kg_build()
    return {"deleted": paper_id, "title": paper["title"]}
