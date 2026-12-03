"""入口导入面契约：scripts / tests / langgraph.json / Dockerfile 依赖的全部 app.* 符号。

这是重构的**隐性公共面**：40+ 个验收/评测/回填脚本和 70 个测试文件直接导入
`app.jobs._ver_int`、`app.agents.tools._citation_graph` 这类私有符号，并以字符串
monkeypatch（如 "app.llm.client.chat_json_validated"）。本测试扫描出全量清单并钉住：
任何重构轮次若移除/移动了清单中的符号而无 re-export 垫片，此处变红。
"""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path

API_ROOT = Path(__file__).resolve().parents[2]          # api/
SELF = Path(__file__).parent


def _scan_py(path: Path) -> tuple[set[str], set[str]]:
    """返回 (导入的 app 模块链, monkeypatch 字符串里的 app.* 点路径)。"""
    imports: set[str] = set()
    strings: set[str] = set()
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except SyntaxError:
        return imports, strings
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name == "app" or a.name.startswith("app."):
                    imports.add(a.name)
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if mod == "app" or mod.startswith("app."):
                imports.add(mod)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            for m in re.finditer(r"\bapp(?:\.[A-Za-z_]\w*)+", node.value):
                strings.add(m.group(0))
    return imports, strings


def _scan_targets() -> dict:
    imports: set[str] = set()
    strings: set[str] = set()

    for base in (API_ROOT / "scripts", API_ROOT / "tests"):
        for p in sorted(base.rglob("*.py")):
            if SELF in p.parents:      # 契约测试自身不进清单
                continue
            imp, s = _scan_py(p)
            imports |= imp
            strings |= s

    lg = (API_ROOT / "langgraph.json").read_text(encoding="utf-8")
    for m in re.finditer(r'"(app(?:\.[\w.]+):[\w]+)"', lg):
        strings.add(m.group(1))
    docker = (API_ROOT / "Dockerfile").read_text(encoding="utf-8")
    for m in re.finditer(r"(app\.main:app)", docker):
        strings.add(m.group(1))
    return {"imports": sorted(imports), "string_refs": sorted(strings),
            "n_imports": len(imports), "n_string_refs": len(strings)}


def test_import_surface_matches_baseline():
    from golden_store import assert_golden
    assert_golden("import_surface.json", _scan_targets())


def test_critical_symbols_still_importable():
    """清单里的关键符号必须仍可导入（比清单比对更硬的一条：直接 import 验证）。"""
    from app.agents import graph as agents_graph
    from app.agents import nodes, runner, state, tools
    from app import config, db, jobs, main, translate
    from app.parsing import pipeline, router as parsing_router
    from app.rag import indexing, chunking, verify, timewindow, discovery, metadata, version_diff
    from app.memory import retrieve, briefing, store
    from app.llm import client, prompts, schemas
    # 探索报告点名的私有符号消费方（脚本/测试/跨模块）
    assert callable(jobs.submit_parse) and hasattr(jobs, "_index_view") and hasattr(jobs, "_ver_int")
    assert callable(tools._citation_graph) and hasattr(tools, "_tool_cache_read") and hasattr(tools, "_tool_cache_write")
    assert callable(runner.run_stream) and hasattr(runner, "_push_success")
    assert callable(pipeline.parse_pdf) and hasattr(pipeline, "_ARXIV_ID") and hasattr(pipeline, "_ref_year")
    assert hasattr(indexing, "_embed_texts") and hasattr(indexing, "_pack")
    assert callable(agents_graph.build_graph)
    assert hasattr(main, "app") and hasattr(main, "_limiter")
    assert isinstance(config.settings.rate_limit_per_min, int)
    assert hasattr(state, "AGENT_LABEL") and hasattr(state, "GENERAL_DISABLED_TOOLS") and hasattr(state, "MAX_REGEN")
    assert hasattr(translate, "translate_blocks")
    assert hasattr(client, "chat_json_validated")
    assert hasattr(prompts, "resolve") and hasattr(schemas, "JudgeAnswer")
    assert hasattr(version_diff, "load_docir_for") and hasattr(metadata, "extract_and_store_metadata")
    assert hasattr(discovery, "_S2_FIELDS") and hasattr(verify, "_norm") and hasattr(timewindow, "_paper_year_info")
    assert hasattr(retrieve, "_kw_score") and hasattr(nodes, "_emit_event") and hasattr(briefing, "cached_brief")
    assert hasattr(store, "add_event")
    assert json is not None  # json 仅保证 import 有意义
