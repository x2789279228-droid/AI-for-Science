"""手动提交后段续建（分级索引 S3）：给存量长文档补后段索引。

上传自动触发只对新解析生效（pipeline 收尾提交）；分级索引改造前入库的长文档
（如 UDL）用本脚本补。幂等：jobs 门面提交前清掉同篇 queued 旧窗口；页窗删旧
插新可重跑。预计耗时见作业消息（嵌入 ~6.2 批/min，S0 基线实测）。

用法：cd api && uv run python scripts/submit_index_tail.py [--paper p_xxx] [--all-long] [--wait]
无筛选参数默认 --all-long；--wait 轮询到全部作业终态再退出。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from app import db
from app.config import DOCIR_DIR, settings


def _long_docs() -> list[tuple[str, str]]:
    rows = db.query("SELECT id, title FROM papers WHERE status='active' ORDER BY created_at")
    out = []
    for r in rows:
        path = DOCIR_DIR / f"{r['id']}.json"
        if not path.is_file():
            continue
        try:
            meta = json.loads(path.read_text(encoding="utf-8")).get("meta", {})
        except (ValueError, OSError):
            continue
        if meta.get("long_doc"):
            out.append((r["id"], r["title"]))
    return out


def main() -> int:
    argv = sys.argv
    only = argv[argv.index("--paper") + 1] if "--paper" in argv else ""
    wait = "--wait" in argv
    pick_all = "--all-long" in argv or (not only and not any(a.startswith("--") for a in argv[1:]))
    db.init_db()
    if only:
        row = db.query("SELECT id, title FROM papers WHERE id=?", (only,))
        if not row:
            print(f"未找到论文 {only}")
            return 1
        targets = [(only, row[0]["title"])]
    elif pick_all:
        targets = _long_docs()
    else:
        print("用法：--paper p_xxx 或 --all-long（可加 --wait）")
        return 2
    if not targets:
        print("无在册长文档，无需续建")
        return 0
    from app import jobs

    sync_cap = max(int(settings.long_doc_sync_pages or 0), 1)
    target = int(settings.long_doc_index_pages or 0)
    submitted: list[str] = []
    for pid, title in targets:
        prow = db.query("SELECT page_count FROM papers WHERE id=?", (pid,))
        n_total = int(prow[0]["page_count"] or 0) if prow else 0
        if not n_total:
            path = DOCIR_DIR / f"{pid}.json"
            if path.is_file():
                n_total = int(json.loads(path.read_text(encoding="utf-8"))
                              .get("meta", {}).get("page_count", 0) or 0)
        hi = min(target, n_total) if target > 0 else n_total
        if hi and hi <= sync_cap:
            print(f"SKIP {pid} · {title[:30]} · 目标覆盖 ≤ 同步段")
            continue
        jid = jobs.submit_index_tail(pid, sync_cap, hi)
        print(f"SUBMIT {pid} · {title[:30]} · 窗口 p{sync_cap + 1}-{hi or '末'} · job={jid}")
        submitted.append(jid)
    if wait and submitted:
        pending = set(submitted)
        while pending:
            time.sleep(10)
            for jid in list(pending):
                j = db.get_job(jid)
                if j and j["status"] in ("done", "error", "cancelled"):
                    print(f"  [{j['status']}] {jid} · {j['message']}")
                    pending.discard(jid)
        print("全部续建作业已终态")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
