"""references.raw 修复（评审 E3）：把 DocIR 的干净 references 重新导入 DB。

背景（2026-11-29 调查结论）：库内 1025 条 references 的 raw 以 `{"index": …` 开头
（UDL 教材 991 条 + BART 34 条）。定位：**历史一次性写回工具**在 round6 UDL 重解析
时把 _parse_references 的条目 dict 整体序列化进了 raw（git 全史无此代码；现行
jobs.py 落库读 `r["raw"]` 字符串、解析管线输出 dict→DocIR，均干净——磁盘上的
DocIR 即现行代码产物且 raw 全部为纯文本）。当前代码路径无缺陷，属数据陈旧：
DB 行早于 DocIR 重建，未被同步。

本脚本对指定论文用磁盘上干净的 DocIR references 重新执行 jobs.py 同一落库语义。
安全护栏（评审整改复检）：
- DocIR 无 references 或为空列表 → **跳过不落库**（否则会先删光 DB 再插空，数据丢失）；
- DocIR 自身含污染行 → 跳过（先重新解析）；
- 逐篇 try/except，单篇失败不影响其他论文，结束如实报告成功/失败；
- **保留既有行 id**（按 idx 对齐更新，缺的插入、多的删除）——不重新生成 id，
  重复执行不再churn 行身份，幂等语义成立；
- 结束提示：服务运行期间落库后，运行中的 API 的图谱/年份缓存（TTL 300s）与
  矩阵缓存（TTL 120s）不会立即反映，需要立即生效请重启 API。
默认 dry-run，--apply 落库。

用法：cd api && SCHOLAR_DATA_DIR=<开发库> python scripts/reimport_refs_from_docir.py [--apply]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from app import db
from app.config import DOCIR_DIR

# 评审 E3 调查中确认 raw 被序列化污染的两篇（UDL 教材 + BART）
DEFAULT_PAPERS = ["p_1264458b503d", "p_07f89969ed4f"]


def _sync_paper(c, pid: str, refs: list[dict]) -> tuple[int, int]:
    """按 DocIR refs 同步单篇的 references 行：idx 对齐——既有行 UPDATE 保留 id，
    缺失行 INSERT，多余行 DELETE。返回 (更新, 插入) 行数。调用方负责事务与异常。"""
    existing = {r["idx"]: r["id"] for r in
                db.query('SELECT id, idx FROM "references" WHERE paper_id=?', (pid,))}
    new_ids = {r["index"] for r in refs}
    updated = inserted = 0
    for r in refs:
        rid = existing.get(r["index"])
        if rid is None:
            c.execute('INSERT INTO "references"'
                      '(id,paper_id,idx,raw,title,arxiv_id,doi,authors,year,venue,title_norm)'
                      " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                      (db.new_id("r_"), pid, r["index"], r["raw"],
                       r.get("title", ""), r.get("arxiv_id", ""), r.get("doi", ""),
                       r.get("authors", ""), r.get("year", 0),
                       r.get("venue", ""), r.get("title_norm", "")))
            inserted += 1
        else:
            c.execute('UPDATE "references" SET raw=?,title=?,arxiv_id=?,doi=?,authors=?,'
                      'year=?,venue=?,title_norm=? WHERE id=?',
                      (r["raw"], r.get("title", ""), r.get("arxiv_id", ""), r.get("doi", ""),
                       r.get("authors", ""), r.get("year", 0),
                       r.get("venue", ""), r.get("title_norm", ""), rid))
            updated += 1
    for idx in set(existing) - new_ids:
        c.execute('DELETE FROM "references" WHERE id=?', (existing[idx],))
    return updated, inserted


def main() -> int:
    apply = "--apply" in sys.argv
    paper_ids = [a for a in sys.argv[1:] if not a.startswith("-")] or DEFAULT_PAPERS
    db.init_db()
    ok_papers = failed_papers = skipped = 0
    for pid in paper_ids:
        docir_path = DOCIR_DIR / f"{pid}.json"
        try:
            docir = json.loads(docir_path.read_text(encoding="utf-8"))
        except (ValueError, OSError) as e:
            print(f"{pid}: DocIR 读取失败 {docir_path.name}: {type(e).__name__}: {e} → 跳过")
            skipped += 1
            continue
        refs = docir.get("references") or []
        if not refs:
            # 空保护（复检高1）：DocIR 没有参考文献时**绝不落库**——否则会先删光
            # 该论文的全部引用行再插入空列表，数据直接丢失。
            print(f"{pid}: DocIR 无 references（空列表）→ 跳过不落库（现有 DB 行保持不动）")
            skipped += 1
            continue
        bad_docir = sum(1 for r in refs
                        if isinstance(r, dict) and str(r.get("raw") or "").startswith('{"index"'))
        if bad_docir:
            print(f"{pid}: DocIR 自身含 {bad_docir} 条污染行，需先重新解析 → 跳过不落库")
            skipped += 1
            continue
        bad_now = db.query(
            'SELECT COUNT(*) n FROM "references" WHERE paper_id=? AND raw LIKE \'{"index"%\'',
            (pid,))[0]["n"]
        print(f"{pid}: DocIR refs={len(refs)}（DocIR 内污染 0 条）· DB 现存污染 {bad_now} 条")
        if not apply:
            print(f"{pid}: dry-run：将以 DocIR {len(refs)} 条按 idx 对齐同步"
                  f"（保留既有 id；--apply 落库）")
            continue
        try:
            with db.tx() as c:
                updated, inserted = _sync_paper(c, pid, refs)
        except Exception as e:  # noqa: BLE001 —— 逐篇异常保护：单篇失败不拖垮整批
            failed_papers += 1
            print(f"{pid}: 落库失败 {type(e).__name__}: {e}（该篇未变更，其余论文不受影响）")
            continue
        after = db.query(
            'SELECT COUNT(*) n FROM "references" WHERE paper_id=? AND raw LIKE \'{"index"%\'',
            (pid,))[0]["n"]
        ok_papers += 1
        print(f"{pid}: 已同步 {len(refs)} 条（更新 {updated} · 插入 {inserted}，"
              f"既有 id 保留）· 重建后污染 {after} 条")
    print(f"结束：成功 {ok_papers} · 失败 {failed_papers} · 跳过 {skipped}（共 {len(paper_ids)} 篇）")
    if apply and ok_papers:
        # 缓存提示（复检）：运行中的 API 的图谱/年份缓存 TTL 300s、矩阵缓存 TTL 120s，
        # 进程外落库不会立即反映——需要立即生效请重启 API。
        print("提示：服务运行期间做过进程外落库，年份/图谱缓存（TTL 300s）与矩阵缓存"
              "（TTL 120s）最多 300 秒后才反映新数据；需要立即生效请重启 API。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
