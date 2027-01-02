"""传输层性能基准（perf-transfer）：GZip / PDF ETag-304 / Range 的前后对比。

口径：**进程内 TestClient**——同一份代码、同一份数据，唯一变量是客户端
携带的请求头（Accept-Encoding / If-None-Match / Range）。传输字节数是
确定性计数（与网络无关）；「带宽换算传输时间」按标注带宽算术换算，
单独列出，不当实测报告。轮询（④）是纯算术，无运行时测量。

① gzip：同一大 JSON 端点（/api/graph 与 /api/papers/{id}/docir?page=1）
   Accept-Encoding: identity（优化前行为） vs gzip（优化后）→ 线上字节数对比
② etag_304：PDF 二次打开 If-None-Match 命中 → 304（0 字节）vs 200 全量 N MB
③ range：模拟 pdf.js 首屏分块会话（文件头 + xref 尾 + 当前页 128KB 分块）
   vs 整份下载 → 字节数对比（模拟口径，真实分块数因文档而异，如实标注）
④ poll：侧栏轮询自适应降频的请求次数算术（6s 固定 vs 6/20s 自适应 + 隐藏暂停）

用法：cd api && uv run python scripts/bench_transfer.py --out ../../docs/acceptance/perf-transfer-20270102/
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import subprocess
import sys
from pathlib import Path

# 确定性口径：在导入 app 之前关闭外部依赖（与 tests/conftest.py 同一组 key——
# 本机全局 env 有 MINIMAX_API_KEY 等泄漏史，必须逐一显式清空）
for _k in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_PROVIDER", "DEEPSEEK_API_KEY",
           "MINIMAX_API_KEY", "DASHSCOPE_API_KEY", "RERANK_API_KEY"):
    os.environ[_k] = ""
os.environ["EMBEDDING_BACKEND"] = "off"
os.environ["MINERU_ENABLED"] = "off"

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# 复用测试的全局出网拦截（默认拒绝、仅放行回环）：基准期间 0 次真实外部请求，
# 引用数富化等外部通道走降级/缓存回放（与全量测试同口径）
from tests import _network_guard as _guard

_guard.install()

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

RANGE_CHUNK = 128 * 1024          # pdf.js rangeChunkSize（PdfAnchored.tsx 同值）
BYTES_PER_SEC = 5 * 1024 * 1024   # 带宽换算标注：5 Mbps（云服务器常见下行档），仅用于算术换算


def _git_info() -> dict:
    def _run(*args: str) -> str:
        return subprocess.run(["git", *args], check=False, capture_output=True, text=True,
                              cwd=Path(__file__).resolve().parents[2]).stdout.strip()
    head = _run("rev-parse", "HEAD")
    dirty = len(_run("status", "--porcelain").splitlines())
    return {"head": head[:8], "dirty_files": dirty}


def _pick_targets(data_dir: Path) -> dict:
    """选库内已解析论文：docir 取首页端点，PDF 取 uploads 里最大的文件（Range 差距最直观）。"""
    from app import db
    rows = db.query("SELECT id, title FROM papers WHERE status='active' AND docir_path != '' ORDER BY id")
    if not rows:
        return {}
    uploads = data_dir / "uploads"
    pdfs = sorted(uploads.glob("*.pdf"), key=lambda p: p.stat().st_size, reverse=True) if uploads.exists() else []
    return {"docir_paper": rows[0]["id"], "pdf_name": pdfs[0].name if pdfs else "",
            "pdf_size": pdfs[0].stat().st_size if pdfs else 0}


def bench_gzip(client, docir_paper: str) -> dict:
    """同一端点、唯一变量 Accept-Encoding：identity vs gzip 的线上字节数。"""
    out: dict = {}
    for name, url in [("graph", "/api/graph"), ("docir_page1", f"/api/papers/{docir_paper}/docir?page=1")]:
        r_plain = client.get(url, headers={"Accept-Encoding": "identity"})
        r_gzip = client.get(url, headers={"Accept-Encoding": "gzip"})
        if r_plain.status_code != 200 or r_gzip.status_code != 200:
            out[name] = {"skipped": f"HTTP {r_plain.status_code}/{r_gzip.status_code}"}
            continue
        plain_bytes = int(r_plain.headers.get("content-length") or len(r_plain.content))
        enc = r_gzip.headers.get("content-encoding", "")
        gzip_wire = int(r_gzip.headers.get("content-length") or 0) if enc == "gzip" else len(r_gzip.content)
        out[name] = {
            "plain_bytes": plain_bytes,
            "gzip_wire_bytes": gzip_wire,
            "content_encoding": enc,
            "ratio": round(plain_bytes / gzip_wire, 2) if gzip_wire else None,
            "plain_transfer_s_at_5mbps": round(plain_bytes / BYTES_PER_SEC, 3),
            "gzip_transfer_s_at_5mbps": round(gzip_wire / BYTES_PER_SEC, 3),
        }
    return out


def bench_etag(client, pdf_name: str) -> dict:
    """PDF 首次 GET（200 全量）与二次 GET（If-None-Match → 304）的字节数。"""
    if not pdf_name:
        return {"skipped": "uploads 无 PDF"}
    url = f"/api/papers/{pdf_name[:-4]}/pdf"
    r1 = client.get(url, headers={"Accept-Encoding": "identity"})
    if r1.status_code != 200:
        return {"skipped": f"HTTP {r1.status_code}"}
    etag = r1.headers.get("etag", "")
    r2 = client.get(url, headers={"If-None-Match": etag})
    full = r1.content
    return {
        "pdf_bytes": len(full),
        "etag": etag,
        "revalidate_status": r2.status_code,
        "revalidate_bytes": len(r2.content),
        "repeat_open_saving": "100%（304 空体；旧实现每次重开全量重下）",
        "full_transfer_s_at_5mbps": round(len(full) / BYTES_PER_SEC, 2),
    }


def bench_range(pdf_path: Path) -> dict:
    """模拟 pdf.js 首屏分块会话 vs 整份下载（模拟口径：真实分块数因文档而异）。"""
    size = pdf_path.stat().st_size
    # pdf.js 典型首屏：取文件头定位 + 取文件尾 xref + 当前页所需对象分块（此处按 3×128KB 计）
    session_ranges = [0, size - RANGE_CHUNK, size // 2]
    session_bytes = sum(RANGE_CHUNK for _ in session_ranges)
    return {
        "pdf_bytes": size,
        "full_download_bytes": size,
        "simulated_first_screen_bytes": min(session_bytes, size),
        "chunks": [f"bytes={off}-{min(off + RANGE_CHUNK - 1, size - 1)}" for off in session_ranges],
        "note": "模拟口径：pdf.js 真实会话的分块数/偏移随文档结构变化（首屏通常 3–6 块）；"
                "服务端已支持 206（test_e2e 2b 断言），代理不支持 Range 时前端回退整份下载。",
        "full_transfer_s_at_5mbps": round(size / BYTES_PER_SEC, 2),
        "first_screen_transfer_s_at_5mbps": round(min(session_bytes, size) / BYTES_PER_SEC, 3),
    }


def bench_poll() -> dict:
    """侧栏轮询算术：6s 固定（旧）vs 6/20s 自适应 + 标签页隐藏暂停（新）。

    会话假设（如实标注）：连续打开 1 小时，其中前 5 分钟库内有文献在解析。
    """
    hour_s = 3600
    parse_s, idle_s = 300, 3300
    old_per_hour = hour_s / 6
    new_parse = parse_s / 6
    new_idle = idle_s / 20
    return {
        "old_interval_s": 6, "new_interval_parse_s": 6, "new_interval_idle_s": 20,
        "assumption": "连续打开 1 小时，前 5 分钟有文献在解析，其余空闲；标签页隐藏时新实现暂停（旧实现照常）",
        "old_req_per_hour": round(old_per_hour),
        "new_req_per_hour": round(new_parse + new_idle),
        "reduction_front": f"{round((1 - (new_parse + new_idle) / old_per_hour) * 100)}%",
        "hidden_tab_req_per_hour": {"old": round(hour_s / 6), "new": 0},
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, help="证据输出目录（docs/acceptance/<轮次>/）")
    ap.add_argument("--data-dir", default=str(Path(__file__).resolve().parents[2] / "data-real"),
                    help="SCHOLAR_DATA_DIR（默认仓库根 data-real 演示快照）")
    args = ap.parse_args()

    os.environ["SCHOLAR_DATA_DIR"] = str(Path(args.data_dir).resolve())
    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    from fastapi.testclient import TestClient

    from app.main import create_app

    data_dir = Path(os.environ["SCHOLAR_DATA_DIR"])
    targets = _pick_targets(data_dir)
    if not targets:
        print("✗ 库内无已解析论文（先 make demo 恢复 data-real 或指定 --data-dir）")
        return 1

    with TestClient(create_app()) as client:
        gzip_res = bench_gzip(client, targets["docir_paper"])
        etag_res = bench_etag(client, targets["pdf_name"])
    range_res = bench_range(data_dir / "uploads" / targets["pdf_name"]) if targets["pdf_name"] else {"skipped": "无 PDF"}
    poll_res = bench_poll()

    result = {
        "generated_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "git": _git_info(),
        "method": "进程内 TestClient；唯一变量为请求头（Accept-Encoding/If-None-Match/Range）；"
                  "传输字节数为确定性计数，带宽换算（5 Mbps）仅为算术、非网络实测",
        "targets": {k: v for k, v in targets.items() if k != "pdf_size"},
        "gzip": gzip_res,
        "etag_304": etag_res,
        "range_first_screen": range_res,
        "poll_adaptive": poll_res,
    }
    (out_dir / "bench_transfer.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    _render_summary(result, out_dir)

    print(f"✓ 已写入 {out_dir / 'bench_transfer.json'} 与 SUMMARY.md")
    return 0


def _fmt(n: float | None) -> str:
    if n is None:
        return "—"
    n = float(n)
    return f"{n / 1024 / 1024:.2f} MB" if n >= 1024 * 1024 else f"{n / 1024:.1f} KB"


def _render_summary(r: dict, out_dir: Path) -> None:
    L: list[str] = []
    L.append("# 传输层性能对比 · SUMMARY（由 api/scripts/bench_transfer.py 渲染，勿手改）")
    L.append("")
    L.append(f"- 生成时间：{r['generated_at']} · git：`{r['git']['head']}`（工作区 dirty 文件数 {r['git']['dirty_files']}）")
    L.append(f"- 口径：{r['method']}")
    L.append(f"- 测量对象：graph/docir 取 `{r['targets'].get('docir_paper', '—')}`；PDF 取 `{r['targets'].get('pdf_name', '—')}`")
    L.append("")
    L.append("## ① GZip：大 JSON 响应线上字节（identity=优化前行为 vs gzip=优化后）")
    L.append("")
    L.append("| 端点 | 未压缩 | gzip 线上 | 压缩比 | 5Mbps 传输（前→后） |")
    L.append("|---|---|---|---|---|")
    for name, m in r["gzip"].items():
        if "skipped" in m:
            L.append(f"| {name} | {m['skipped']} | — | — | — |")
        else:
            L.append(f"| {name} | {_fmt(m['plain_bytes'])} | {_fmt(m['gzip_wire_bytes'])} "
                     f"| {m['ratio']}× | {m['plain_transfer_s_at_5mbps']}s→{m['gzip_transfer_s_at_5mbps']}s |")
    L.append("")
    L.append("## ② PDF ETag/304：二次打开同一篇")
    L.append("")
    m = r["etag_304"]
    if "skipped" in m:
        L.append(f"- SKIP：{m['skipped']}")
    else:
        L.append(f"- 首次打开：200 全量 {_fmt(m['pdf_bytes'])}（5Mbps 约 {m['full_transfer_s_at_5mbps']}s）")
        L.append(f"- 二次打开：{m['revalidate_status']} 空体 {_fmt(m['revalidate_bytes'])}——旧实现每次重开全量重下，重复打开零下载")
    L.append("")
    L.append("## ③ PDF Range 分块：首屏按需加载（模拟口径）")
    L.append("")
    m = r["range_first_screen"]
    if "skipped" in m:
        L.append(f"- SKIP：{m['skipped']}")
    else:
        L.append(f"- 整份下载：{_fmt(m['full_download_bytes'])}（5Mbps 约 {m['full_transfer_s_at_5mbps']}s）"
                 f" vs 模拟首屏分块 {_fmt(m['simulated_first_screen_bytes'])}（约 {m['first_screen_transfer_s_at_5mbps']}s）")
        L.append(f"- 分块清单：{'、'.join(m['chunks'])}")
        L.append(f"- {m['note']}")
    L.append("")
    L.append("## ④ 侧栏轮询自适应降频（算术，非实测）")
    L.append("")
    m = r["poll_adaptive"]
    L.append(f"- 假设：{m['assumption']}")
    L.append(f"- 请求次数/小时：{m['old_req_per_hour']}（固定 6s）→ {m['new_req_per_hour']}"
             f"（解析中 6s / 空闲 20s），**-{m['reduction_front']}**；标签页隐藏：{m['hidden_tab_req_per_hour']['old']}→0")
    L.append("")
    (out_dir / "SUMMARY.md").write_text("\n".join(L) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
