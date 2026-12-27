"""迁移列声明 × 建表语句 静态一致性（A2-c 任务 1）。

背景：迁移里的 `ALTER TABLE … ADD COLUMN` 列声明若与 SCHEMA 建表语句里的同名列
（类型 / DEFAULT / NOT NULL）不一致，老库升级路径与新建库语义会漂移。
这里静态解析 `schema.py::SCHEMA` 与 `migrations.py` 里每个 `_migrate_*` 的
`ALTER TABLE ... ADD COLUMN`，只对**两边都出现**的「表名.列名」比对
(类型, DEFAULT, NOT NULL)；单侧列（如只由迁移加入 tracked_items 的 citation_count、
或仅存在于 SCHEMA 的列）不参与比较、不设例外。另验证新建库（tmp_path）里 SCHEMA
全部表与索引（含 migrations 动态建的索引）都存在。

不引入新依赖：SQL/DDL 用轻量括号/引号扫描，migrations 用 AST 解析（dict/tuple 字面量、
变量引用、f-string ALTER）。
"""
from __future__ import annotations

import ast
import re
import threading
from pathlib import Path

from app import db
from app.db import migrations as migrations_mod
from app.db import schema as schema_mod

# 当前两侧重叠列声明完全一致，例外清单保持为空（若未来登记例外，测试会校验其仍是真实差异，防过期）。
KNOWN_DIFFERENCES: dict[tuple[str, str], str] = {}


# ---------------------------------------------------------------------------
# SQL DDL 轻量解析（SCHEMA）
# ---------------------------------------------------------------------------

def _strip_sql_comments(text: str) -> str:
    """去掉 -- 行注释（引号内的 -- 不算；行内注释可能带逗号，必须在切分前剥掉）。"""
    out: list[str] = []
    for line in text.splitlines():
        quote = ""
        cut = len(line)
        i = 0
        while i < len(line):
            ch = line[i]
            if quote:
                if ch == quote:
                    if i + 1 < len(line) and line[i + 1] == quote:
                        i += 2
                        continue
                    quote = ""
            elif ch in ("'", '"'):
                quote = ch
            elif ch == "-" and i + 1 < len(line) and line[i + 1] == "-":
                cut = i
                break
            i += 1
        out.append(line[:cut])
    return "\n".join(out)


def _split_top_level(s: str) -> list[str]:
    """按顶层逗号切分（忽略引号/括号内的逗号）。"""
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    quote = ""
    i = 0
    while i < len(s):
        ch = s[i]
        if quote:
            buf.append(ch)
            if ch == quote:
                if i + 1 < len(s) and s[i + 1] == quote:
                    buf.append(s[i + 1])
                    i += 2
                    continue
                quote = ""
        elif ch in ("'", '"'):
            quote = ch
            buf.append(ch)
        elif ch == "(":
            depth += 1
            buf.append(ch)
        elif ch == ")":
            depth -= 1
            buf.append(ch)
        elif ch == "," and depth == 0:
            parts.append("".join(buf))
            buf = []
            i += 1
            continue
        else:
            buf.append(ch)
        i += 1
    if "".join(buf).strip():
        parts.append("".join(buf))
    return parts


def _extract_blocks(sql: str, pattern: str) -> dict[str, str]:
    """匹配 CREATE TABLE/VIRTUAL TABLE 头，返回 {表名: 括号内文本}。"""
    out: dict[str, str] = {}
    for m in re.finditer(pattern, sql, re.IGNORECASE):
        name = m.group(1).strip().strip('"`[]')
        start = m.end() - 1  # 指向 '('
        depth = 0
        quote = ""
        i = start
        while i < len(sql):
            ch = sql[i]
            if quote:
                if ch == quote:
                    if i + 1 < len(sql) and sql[i + 1] == quote:
                        i += 2
                        continue
                    quote = ""
            elif ch in ("'", '"'):
                quote = ch
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    out[name] = sql[start + 1:i]
                    break
            i += 1
    return out


def _parse_decl(decl: str) -> tuple[str, str | None, bool]:
    """列声明（类型 + 约束）→ (TYPE 大写, DEFAULT 子句或 None, NOT NULL)。"""
    text = " ".join(decl.split())
    m_type = re.match(r"^([A-Za-z][A-Za-z0-9_]*)", text)
    if not m_type:
        raise AssertionError(f"无法解析列类型：{decl!r}")
    col_type = m_type.group(1).upper()
    not_null = bool(re.search(r"\bNOT\s+NULL\b", text, re.IGNORECASE))
    default = None
    m_def = re.search(
        r"\bDEFAULT\s+(.+?)(?=\s+(?:NOT\s+NULL|PRIMARY\s+KEY|UNIQUE|CHECK|REFERENCES|COLLATE)\b|$)",
        text, re.IGNORECASE)
    if m_def:
        default = " ".join(m_def.group(1).split())
    return col_type, default, not_null


def _schema_tables_and_columns() -> tuple[dict[str, str], dict[tuple[str, str], tuple[str, str | None, bool]]]:
    """SCHEMA 文本 → (表名→块文本, {(表,列): (类型, DEFAULT, NOT NULL)})。"""
    sql = _strip_sql_comments(schema_mod.SCHEMA)
    regular = _extract_blocks(
        sql, r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(\"?[A-Za-z_][\w]*\"?)\s*\(")
    virtual = _extract_blocks(
        sql, r"CREATE\s+VIRTUAL\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(\"?[A-Za-z_][\w]*\"?)\s+USING\s+\w+\s*\(")
    blocks = {**regular, **virtual}
    columns: dict[tuple[str, str], tuple[str, str | None, bool]] = {}
    constraint_re = re.compile(
        r"^(?:UNIQUE|PRIMARY\s+KEY\s*\(|FOREIGN\s+KEY|CHECK\s*\(|CONSTRAINT\b)", re.IGNORECASE)
    for table, block in regular.items():
        for part in _split_top_level(block):
            raw = part.strip()
            if not raw or constraint_re.match(raw):
                continue
            tokens = raw.split(None, 1)
            if len(tokens) < 2:
                continue
            col = tokens[0].strip('"`[]')
            if col.upper() in ("PRIMARY", "UNIQUE", "CHECK", "FOREIGN", "CONSTRAINT"):
                continue
            columns[(table, col)] = _parse_decl(tokens[1])
    return blocks, columns


def _schema_table_names() -> set[str]:
    blocks, _ = _schema_tables_and_columns()
    return set(blocks)


def _schema_index_names() -> set[str]:
    return _index_names_in_text(schema_mod.SCHEMA)


def _index_names_in_text(text: str) -> set[str]:
    names: set[str] = set()
    pattern = (r"CREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?"
               r"(\"?[A-Za-z_][\w]*\"?)\s+ON\b")
    for m in re.finditer(pattern, text, re.IGNORECASE):
        names.add(m.group(1).strip('"`[]'))
    return names


def _migration_index_names() -> set[str]:
    """migrations.py 常量 SQL 字符串里的 CREATE (UNIQUE) INDEX 名（走 AST，避开注释/文档串误报）。"""
    source = Path(migrations_mod.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    names: set[str] = set()
    for node in ast.walk(tree):
        if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                and "INDEX" in node.value.upper()):
            names |= _index_names_in_text(node.value)
    return names


# ---------------------------------------------------------------------------
# migrations.py AST 解析（_migrate_* 里的 ALTER TABLE ... ADD COLUMN）
# ---------------------------------------------------------------------------

def _literal_value(node: ast.AST, env: dict[str, object]) -> object | None:
    """求值 dict/tuple/list/常量/变量/.items()；失败返回 None。"""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return env.get(node.id)
    if isinstance(node, ast.Dict):
        out: dict[object, object] = {}
        for k, v in zip(node.keys, node.values, strict=True):
            kv = _literal_value(k, env) if k is not None else None
            vv = _literal_value(v, env)
            if kv is None or vv is None:
                return None
            out[kv] = vv
        return out
    if isinstance(node, (ast.Tuple, ast.List)):
        vals = [_literal_value(e, env) for e in node.elts]
        if any(v is None for v in vals):
            return None
        return tuple(vals) if isinstance(node, ast.Tuple) else vals
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "items":
        base = _literal_value(node.func.value, env)
        if isinstance(base, dict):
            return tuple(base.items())
    return None


def _iter_pairs(node: ast.AST, env: dict[str, object]) -> list[tuple[str, str]] | None:
    val = _literal_value(node, env)
    if not isinstance(val, (dict, list, tuple)):
        return None
    pairs = list(val.items()) if isinstance(val, dict) else list(val)
    out: list[tuple[str, str]] = []
    for item in pairs:
        if (isinstance(item, (list, tuple)) and len(item) == 2
                and isinstance(item[0], str) and isinstance(item[1], str)):
            out.append((item[0], item[1]))
    return out or None


def _table_from_alter(text: str) -> str | None:
    m = re.search(r'ALTER\s+TABLE\s+("?[A-Za-z_][\w]*"?)', text, re.IGNORECASE)
    return m.group(1).strip('"`[]') if m else None


def _migration_columns() -> tuple[dict[tuple[str, str], tuple[str, str | None, bool]], dict[str, str]]:
    """解析 migrations.py 的 ALTER TABLE ADD COLUMN → ({(表,列): 声明}, 原始声明文本)。"""
    source = Path(migrations_mod.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    columns: dict[tuple[str, str], tuple[str, str | None, bool]] = {}
    raw_decls: dict[str, str] = {}

    def record(table: str, col: str, decl: str) -> None:
        columns[(table, col)] = _parse_decl(decl)
        raw_decls[f"{table}.{col}"] = decl

    for fn in [n for n in tree.body if isinstance(n, ast.FunctionDef)
               and n.name.startswith("_migrate_")]:
        env: dict[str, object] = {}
        for node in ast.walk(fn):
            if (isinstance(node, ast.Assign) and len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Name)):
                val = _literal_value(node.value, env)
                if val is not None:
                    env[node.targets[0].id] = val

        # 1) 循环里的 f-string ALTER：{name}/{decl} 来自 dict / tuple 字面量或变量
        for node in ast.walk(fn):
            if not isinstance(node, ast.For):
                continue
            pairs = _iter_pairs(node.iter, env)
            if not pairs:
                continue
            for sub in ast.walk(node):
                if not (isinstance(sub, ast.Call) and sub.args):
                    continue
                arg = sub.args[0]
                if isinstance(arg, ast.JoinedStr):
                    template = ast.unparse(arg)
                    table = _table_from_alter(template)
                    if table:
                        for col, decl in pairs:
                            record(table, col, decl)
                elif isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    m = re.search(r"ADD\s+COLUMN\s+(\S+)\s+(.+)$", arg.value, re.IGNORECASE)
                    table = _table_from_alter(arg.value)
                    if table and m:
                        record(table, m.group(1).strip('"`[]'), m.group(2).strip())

        # 2) 顶层/条件分支里的常量 ALTER 字符串
        for node in ast.walk(fn):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                    and "ALTER TABLE" in node.value.upper() and "ADD COLUMN" in node.value.upper():
                m = re.search(r"ADD\s+COLUMN\s+(\S+)\s+(.+)$", node.value.strip(), re.IGNORECASE)
                table = _table_from_alter(node.value)
                if table and m:
                    record(table, m.group(1).strip('"`[]'), m.group(2).strip())
    return columns, raw_decls


# ---------------------------------------------------------------------------
# 测试
# ---------------------------------------------------------------------------

def test_schema_and_migration_column_declarations_agree():
    """SCHEMA 与迁移两处都声明的列：类型 / NOT NULL / DEFAULT 子句必须一致。"""
    _, schema_cols = _schema_tables_and_columns()
    mig_cols, raw_decls = _migration_columns()
    assert mig_cols, "迁移解析结果为空——解析器可能失效"
    compared = sorted(set(schema_cols) & set(mig_cols))
    assert compared, "两侧没有可比对的重叠列——解析器可能失效"

    mismatches: list[str] = []
    for key in compared:
        if key in KNOWN_DIFFERENCES:
            continue
        s = schema_cols[key]
        m = mig_cols[key]
        if s != m:
            mismatches.append(
                f"{key[0]}.{key[1]}: SCHEMA {s} vs 迁移 {m}（迁移声明原样：{raw_decls[key[0] + '.' + key[1]]!r}）")
    assert not mismatches, "列声明不一致：\n" + "\n".join(mismatches)
    # 显式例外清单必须是真实存在且仍不一致的项（避免过期例外长期滞留）
    for key in KNOWN_DIFFERENCES:
        assert key in schema_cols and key in mig_cols, f"例外已无对应列：{key}"
        assert schema_cols[key] != mig_cols[key], f"两边已一致，请从 KNOWN_DIFFERENCES 移除：{key}"


def test_fresh_db_contains_all_schema_tables_and_indexes(tmp_path, monkeypatch):
    """tmp_path 建新库后：SCHEMA 里每个表（含虚拟表）与每个索引（SCHEMA + 迁移）都存在。"""
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "schema_parity.db"))
    import app.db._runtime as rt
    monkeypatch.setattr(rt, "_local", threading.local())
    db.init_db()

    tables = {r["name"] for r in db.query(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    missing_tables = _schema_table_names() - tables
    assert not missing_tables, f"新库缺少 SCHEMA 表：{sorted(missing_tables)}"

    indexes = {r["name"] for r in db.query(
        "SELECT name FROM sqlite_master WHERE type='index'")}
    conn = getattr(rt._local, "conn", None)
    if conn is not None:
        conn.close()
    expected_indexes = _schema_index_names() | _migration_index_names()
    missing_indexes = expected_indexes - indexes
    assert not missing_indexes, f"新库缺少索引：{sorted(missing_indexes)}"
