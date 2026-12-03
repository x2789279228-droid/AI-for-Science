"""架构分层守卫（R2 起）：AST 扫描 app/ 的模块级+函数级导入，钉住依赖方向。

目标分层（docs/内部重构-方案与分轮清单.md §四）：
  api_routes → services → 领域包(agents/rag/parsing/memory/library/translate/…) → llm/infra
本文件先立首批规则（每轮随重构扩展）：
  R1) rag / memory / parsing 不得导入 agents（R2 已解除全部三条反向边）
  R2) llm 是最底层领域包：不得导入 rag/memory/parsing/agents/api_routes
  R3) infra（config/db/cache/log/ratelimit/textutil/tool_cache/sse/http/docir/
      workers/threads_store/trace_store）不得导入任何领域包或路由
  R4) agents 不得导入 api_routes
历史例外（惰性导入、行为敏感）以 ALLOWED_LAZY 显式登记，新增需评审。
"""
from __future__ import annotations

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"

DOMAIN = {"agents", "rag", "parsing", "memory", "library", "translate",
          "citation_graph", "export", "llm"}
INFRA = {"config", "db", "cache", "log", "ratelimit", "textutil", "tool_cache",
         "sse", "http", "docir", "workers", "threads_store", "trace_store"}

# 历史惰性导入豁免（模块级或函数级均可出现；新条目须在计划文档评审）
ALLOWED: set[tuple[str, str]] = set()


def _resolve(module: str, level: int, pkg: str) -> str:
    """相对导入解析为 app 内绝对模块链（app. 前缀省略，统一为根相对名）。"""
    if level:
        base = pkg.split(".")[: len(pkg.split(".")) - (level - 1)] if level > 1 else []
        # level=1 → 当前包；level=2 → 上一级
        parts = pkg.split(".")
        if level == 1:
            base = parts
        else:
            base = parts[: len(parts) - (level - 1)]
        mod = ".".join(base + ([module] if module else []))
        return mod
    return module


def _imports_of(path: Path) -> list[str]:
    pkg = ".".join(path.relative_to(APP.parent).with_suffix("").parts[1:])
    if path.name == "__init__.py":
        pkg = ".".join(path.relative_to(APP.parent).parts[1:-1])
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                out.append(a.name)
        elif isinstance(node, ast.ImportFrom):
            out.append(_resolve(node.module or "", node.level, pkg))
    return out


def _root(mod: str) -> str:
    return mod.split(".")[0] if mod else ""


def _check(rule: str, files: list[str], forbidden: set[str]) -> None:
    bad: list[str] = []
    for rel in files:
        path = APP / rel
        if not path.exists():
            continue
        for mod in _imports_of(path):
            root = _root(mod)
            if root in forbidden and (rel.replace("\\", "/").rsplit(".", 1)[0], mod) not in ALLOWED:
                bad.append(f"{rel} → {mod}")
    assert not bad, f"架构规则[{rule}] 被违反（分层回退/环）：\n" + "\n".join(sorted(bad))


def _py(rel_dir: str) -> list[str]:
    base = APP / rel_dir
    if base.is_file():
        return [rel_dir]
    return [str(p.relative_to(APP)).replace("\\", "/")
            for p in sorted(base.rglob("*.py")) if "__pycache__" not in p.parts]


def test_rag_memory_parsing_do_not_import_agents():
    files = _py("rag") + _py("memory") + _py("parsing")
    _check("R1 领域包不得依赖 agents", files, {"agents"})


def test_llm_is_bottom_domain():
    files = _py("llm")
    _check("R2 llm 不得依赖其他领域包/路由", files, {"rag", "memory", "parsing", "agents", "api_routes"})


def test_infra_never_imports_domain():
    files = [f for name in INFRA for f in _py(f"{name}.py")]
    _check("R3 infra 不得导入领域包/路由", files, DOMAIN | {"api_routes"})


def test_agents_do_not_import_routes():
    files = _py("agents")
    _check("R4 agents 不得导入 api_routes", files, {"api_routes"})
