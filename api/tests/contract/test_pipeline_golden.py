"""全链路黄金：合成 PDF → 解析（DocIR）→ 切块 → 指纹 的输出逐字节钉住。

覆盖解析管线的确定性路径（PyMuPDF 引擎，无 MinerU/VLM/LLM——conftest 已密闭）。
DocIR 的块 id / bbox / 标题树 / References 与 chunk 的 id/序 是阅读器跳转、
翻译缓存、溯源锚点的地基（「块 id 绝不能漂移」）——重构轮次若此处变红即行为漂移。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

import pytest

os.environ.setdefault(
    "SCHOLAR_DATA_DIR", str(Path(__file__).parent / "_golden_" / "data"))

from app.parsing.router import parse_document
from app.rag.chunking import chunk_docir
from app.rag.fingerprint import family_id
from tests.fixtures_pdf import make_long_pdf, make_paper_pdf, make_scanned_pdf


def _sha(obj) -> str:
    return hashlib.sha256(
        json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _normalize(docir: dict) -> dict:
    """抹掉解析产物里固有的运行环境痕迹，保留字段**形态**作为契约：
    - mineru_output：绝对路径含 pytest 临时目录号与 10 位时间戳 → 只留 parsing/ 之后的
      相对结构（目录名 `_<ts>` 化）；键的存在性仍由 docir_meta_keys 金样钉住
    - parse_memory：峰值内存属运行期测量（跨进程天然波动）→ 值置空，键保留
    - 会话目录的绝对前缀（figures[].image_path 等）：见 _desession
    """
    d = json.loads(json.dumps(docir, ensure_ascii=False))
    meta = d.setdefault("meta", {})
    mo = meta.get("mineru_output")
    if isinstance(mo, str):
        rel = re.sub(r"^.*?parsing/", "parsing/", mo.replace("\\", "/"))
        meta["mineru_output"] = re.sub(r"_(\d{10})", "_<ts>", rel)
    if "parse_memory" in meta:
        meta["parse_memory"] = None
    return _desession(d)


def _desession(obj):
    """递归抹掉密闭测试会话目录痕迹（conftest 每进程随机 `_ses_<hex8>`）：
    任何字符串里的绝对路径段 `_ses_xxx/` 统一成 `_ses_<x>/`，保结构、去环境。
    绝对路径里会话目录**之前**的前缀是仓库检出位置，同样抹掉（只留 `_ses_<x>/` 起的
    相对结构）——否则金样哈希会绑定在生成它的那个检出路径上，换个目录克隆即变红。"""
    if isinstance(obj, dict):
        return {k: _desession(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_desession(v) for v in obj]
    if isinstance(obj, str):
        s = re.sub(r"_ses_[0-9a-f]{8}", "_ses_<x>", obj)
        if "_ses_<x>" in s and re.match(r"^(?:[A-Za-z]:[\\/]|/|\\\\)", s):
            s = s[s.index("_ses_<x>"):]
        return s
    return obj


@pytest.mark.parametrize("sep, other_root", [
    ("\\", r"Z:\别处\checkout\api\tests"),
    ("/", "/elsewhere/checkout/api/tests"),
])
def test_normalize_is_checkout_location_independent(sep, other_root):
    """密闭性：金样哈希不得依赖仓库检出在哪（会话目录前的绝对前缀一律抹掉）。"""
    root = ("D:\\某处\\repo\\api\\tests" if sep == "\\" else "/home/someone/repo/api/tests")

    def docir(r: str) -> dict:
        ses = f"{r}{sep}_ses_ab12cd34"
        return {"figures": [{"id": "f1", "page": 0, "bbox": [0, 0, 1, 1], "caption": "",
                             "image_path": f"{ses}{sep}figures{sep}p0_f1.png"}],
                "meta": {"file": "x.pdf"}, "toc": [], "blocks": [], "tables": [],
                "references": []}

    here, there = _normalize(docir(root)), _normalize(docir(other_root))
    assert here == there
    assert here["figures"][0]["image_path"] == f"_ses_<x>{sep}figures{sep}p0_f1.png"
    # 非绝对路径 / 不含会话目录的字符串原样保留
    assert _desession("parsing/p_1700000000/auto") == "parsing/p_1700000000/auto"
    assert _desession(r"C:\Windows\_非会话\x.png") == r"C:\Windows\_非会话\x.png"


@pytest.fixture(scope="module")
def goldens(tmp_path_factory):
    root = tmp_path_factory.mktemp("golden_pipeline")
    out = {}

    paper = root / "paper.pdf"
    make_paper_pdf(
        paper, "Attention Is All You Need",
        body_facts=["The big model was trained on 8 NVIDIA P100 GPUs and took 3.5 days.",
                    "The base model reaches 27.3 BLEU on WMT 2014 English-to-German."],
        refs=["Vaswani et al. 2017. Attention Is All You Need. arXiv:1706.03762",
              "Bahdanau et al. 2015. Neural machine translation by jointly learning to align and translate."])
    docir = parse_document(paper)
    chunks = chunk_docir(docir)
    out["paper_docir_sha"] = _sha(_normalize(docir))
    out["paper_docir_meta_keys"] = sorted(docir.get("meta", {}).keys())
    out["paper_block_count"] = len(docir.get("blocks", []))
    out["paper_ref_count"] = len(docir.get("references", []))
    out["paper_toc_len"] = len(docir.get("toc", []))
    out["paper_chunk_sha_list"] = [_sha({k: c.get(k) for k in
                                         ("id", "seq", "paper_id", "text", "page",
                                          "kind", "section_path")} if isinstance(c, dict) else c)
                                   for c in chunks]
    out["paper_chunk_count"] = len(chunks)

    scanned = root / "scanned.pdf"
    make_scanned_pdf(scanned, "Scanned Probe",
                     body_facts=["The scanned probe page reports 42 layers and 512 dims."])
    sd = parse_document(scanned)
    out["scanned_docir_sha"] = _sha(_normalize(sd))
    out["scanned_scanned_flag"] = bool(sd.get("meta", {}).get("scanned"))
    # 扫描页整页存图：figures[].image_path 是落在会话数据目录 figures/ 下的绝对路径
    #（清理/删除按「是否在 DATA_DIR 内」判定图片归属）。哈希已抹掉绝对前缀，
    # 「绝对 + 落在 DATA_DIR/figures 内」这一形态在此单列钉住，不因归一化而失守。
    #（密闭环境下 DATA_DIR 即 conftest 设的 SCHOLAR_DATA_DIR）
    fig_paths = [f.get("image_path") for f in sd.get("figures", [])]
    out["scanned_figure_paths"] = [_desession(p) for p in fig_paths]
    figures_dir = Path(os.environ["SCHOLAR_DATA_DIR"]).resolve() / "figures"
    out["scanned_figure_paths_in_data_figures"] = bool(fig_paths) and all(
        isinstance(p, str) and Path(p).is_absolute()
        and figures_dir in Path(p).resolve().parents
        for p in fig_paths)

    longp = root / "long.pdf"
    make_long_pdf(longp)          # 默认 220 页向量 PDF（触发 long 路由）
    ld = parse_document(longp)
    out["long_docir_sha"] = _sha(ld)
    out["long_long_doc_flag"] = bool(ld.get("meta", {}).get("long_doc"))

    out["family_arxiv"] = family_id("v7 probe", "arXiv:1706.03762v7")
    out["family_title"] = family_id("Understanding Deep Learning", "")
    return out


def test_pipeline_output_matches_baseline(goldens):
    from golden_store import assert_golden
    assert_golden("pipeline.json", goldens)


def test_block_shape_invariants(goldens):
    """结构不变量（与金样互补）：锚点四元组、块必有 page、chunk 必有块 id。"""
    assert goldens["paper_block_count"] > 0 and goldens["paper_ref_count"] == 2
    assert goldens["paper_chunk_count"] >= goldens["paper_block_count"] // 2
    assert goldens["scanned_scanned_flag"] and goldens["long_long_doc_flag"]
