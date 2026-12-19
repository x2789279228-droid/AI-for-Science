"""低覆盖路由补测（S5 测试补充计划 P3-2，密闭）。

目标：12-13 覆盖率最低的两个路由模块的错误/校验分支——
- api_routes/discover_routes.py（67%）：空查询 400 / references_text 超限 413 /
  download 参数校验与 SSRF 护栏 / sandbox 图文件名白名单；
- api_routes/copilot_routes.py（70%）：writing/diagram 空输入 400 / 数据集 5MB 护栏
  413 / 数据集 404 / 整篇翻译 404 口径。

全部离线可跑：只打校验与护栏分支，不触外网与 LLM。
锚点用例：TC-DSC-C001 / TC-CPL-F003 / TC-CPL-S001 / TC-SYS-S006（download SSRF 面）
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)

_MAX_REFS = 256 * 1024


# ---------- discover_routes ----------

def test_discover_empty_query_400():
    r = client.post("/api/discover", json={"query": "   "})
    assert r.status_code == 400 and "query 为空" in r.json()["detail"]


def test_discover_search_all_empty_400():
    r = client.post("/api/discover/search", json={})
    assert r.status_code == 400 and "至少一个" in r.json()["detail"]


def test_discover_search_refs_too_long_413():
    r = client.post("/api/discover/search",
                    json={"references_text": "x" * (_MAX_REFS + 100)})
    assert r.status_code == 413 and "references_text 过长" in r.json()["detail"]


def test_discover_download_requires_args():
    r = client.post("/api/discover/download", json={})
    assert r.status_code == 400 and "至少一个" in r.json()["detail"]


def test_discover_download_rejects_bad_arxiv_id():
    r = client.post("/api/discover/download", json={"arxiv_id": "../evil; rm"})
    assert r.status_code == 400 and "格式不合法" in r.json()["detail"]


def test_discover_download_ssrf_guard_rejects_internal_url():
    """pdf_url-only 通道必须过 SSRF 护栏：内网地址 400，不触发下载。"""
    for url in ("http://127.0.0.1:8000/secret.pdf",
                "http://10.0.0.1/x.pdf",
                "http://169.254.169.254/latest/meta-data"):
        r = client.post("/api/discover/download", json={"pdf_url": url})
        assert r.status_code == 400, f"{url} 应被 SSRF 护栏拦截"
        assert "pdf_url 不可用" in r.json()["detail"]


def test_sandbox_figure_filename_whitelist():
    for name in ("../../app.db", "abc.png", "zzzzzzzzzzzz.png",
                 "abcdefgh1234.exe", ""):
        r = client.get(f"/api/sandbox/figure/{name}")
        assert r.status_code in (400, 404), f"{name} 不得放行"


# ---------- copilot_routes ----------

def test_writing_empty_idea_400():
    r = client.post("/api/copilot/writing", json={"idea": "  ", "paper_ids": ["p1"]})
    assert r.status_code == 400 and "idea 为空" in r.json()["detail"]


def test_writing_empty_paper_ids_400():
    r = client.post("/api/copilot/writing", json={"idea": "研究框架", "paper_ids": []})
    assert r.status_code == 400 and "paper_ids 为空" in r.json()["detail"]


def test_dataset_upload_over_5mb_413():
    big = b"a,b\n" + b"1,2\n" * 1_400_000               # ≈5.6MB > 5MB 上限
    r = client.post("/api/copilot/datasets",
                    files={"file": ("big.csv", big, "text/csv")})
    assert r.status_code == 413 and "5MB" in r.json()["detail"]


def test_dataset_get_missing_404():
    assert client.get("/api/copilot/datasets/nope_ds").status_code == 404


def test_chart_missing_dataset_404():
    r = client.post("/api/copilot/chart",
                    json={"dataset_id": "nope_ds", "chart_type": "line",
                          "x": "a", "y": ["b"]})
    assert r.status_code == 404 and "数据集不存在" in r.json()["detail"]


def test_diagram_empty_description_400():
    r = client.post("/api/copilot/diagram", json={"description": "  ", "fmt": "mermaid"})
    assert r.status_code == 400 and "description 为空" in r.json()["detail"]


def test_translate_missing_paper_404_not_500():
    r = client.post("/api/copilot/translate",
                    json={"text": "", "paper_id": "p_no_such", "scope": "full"})
    assert r.status_code == 404 and "未解析或不存在" in r.json()["detail"]
