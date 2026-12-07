"""Security checks for generated backend code and SPs. Pure Python, no LLM (working rule 2).

Found on the 2026-11-25 clientCompanyLink / customerProfileHistory runs: both passed review
with a route that had no auth guard and forwarded the request body (so the body chose
companyId and the acting user), a module returning `str(e)` to the client, and an SP
returning ERROR_MESSAGE() and selecting a column the live table doesn't have.

These checks are structural. They can't tell whether a role check is the right one: PRD
rules (who may call which action, in-process-only actions) still need human review.
"""
from __future__ import annotations

import ast
import re

IDENTITY_HEADER = re.compile(r"x[-_](company|client|user)[-_]id", re.IGNORECASE)
# Keys that say which tenant or which user is acting. Their value must come from the
# signed token (the guard's actor) or a constant, never from the request body.
IDENTITY_KEY = re.compile(r"^(companyId|userId|actorUserId|\w+ByUserId)$")
_HTTP_METHODS = ("get", "post", "put", "delete", "patch")


def _names(node: ast.AST) -> set[str]:
    return {x.id for x in ast.walk(node) if isinstance(x, ast.Name)}


def exception_text_leaks(tree: ast.AST) -> list[int]:
    """Lines that use a caught exception for anything but its type.

    `except Exception as e:` may log `type(e).__name__` and `raise ... from e/None`; the
    message itself carries SQL, host names and connection details, so it never reaches a
    response, a log line or a returned dict.
    """
    lines = []
    for handler in ast.walk(tree):
        if not (isinstance(handler, ast.ExceptHandler) and handler.name):
            continue
        name = handler.name
        allowed: set[int] = set()
        for x in (n for s in handler.body for n in ast.walk(s)):
            if (isinstance(x, ast.Call) and getattr(x.func, "id", "") == "type"
                    and len(x.args) == 1 and isinstance(x.args[0], ast.Name)):
                allowed.add(id(x.args[0]))
            if isinstance(x, ast.Raise) and isinstance(x.cause, ast.Name):
                allowed.add(id(x.cause))
        for x in (n for s in handler.body for n in ast.walk(s)):
            if isinstance(x, ast.Name) and x.id == name and id(x) not in allowed:
                lines.append(x.lineno)
    return sorted(set(lines))


def _route_handlers(tree: ast.AST):
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
                isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr in _HTTP_METHODS
                for d in n.decorator_list):
            yield n


def _imported_from(tree: ast.AST, prefix: str) -> set[str]:
    return {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
            and (n.module or "").startswith(prefix) for a in n.names}


def route_issues(src: str) -> list[str]:
    """Every route handler takes an auth guard, and the body never picks tenant or actor."""
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return []  # the other checks already fail an unparsable file
    guards = _imported_from(tree, "security.")
    module_fns = _imported_from(tree, "modules.")
    issues = []
    for fn in _route_handlers(tree):
        args = [*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs]
        defaults = dict(zip([a.arg for a in fn.args.args][::-1], fn.args.defaults[::-1]))
        defaults.update({a.arg: d for a, d in zip(fn.args.kwonlyargs, fn.args.kw_defaults) if d})
        actor, body = set(), set()
        for a in args:
            d = defaults.get(a.arg)
            if isinstance(d, ast.Call) and getattr(d.func, "id", "") == "Depends":
                if d.args and _names(d.args[0]) & guards:
                    actor.add(a.arg)
            else:
                body.add(a.arg)
        if not actor:
            issues.append(f"{fn.name}: no auth guard -- take `actor = Depends(<guard from security.*>)` "
                          "(loan_actor for sessions, require_worker_key for workers)")

        tainted = set(body)

        def from_body(node: ast.AST) -> bool:
            return bool(_names(node) & tainted)

        def identity_from_body(key: str, value: ast.AST, line: int) -> None:
            # A value that also goes through the actor (e.g. _company(actor, row)) is checked
            # against the token; one built from the body alone is not.
            if IDENTITY_KEY.match(key) and from_body(value) and not (_names(value) & actor):
                issues.append(f"{fn.name}: line {line} takes {key} from the request body; "
                              "it comes from the token (the guard's actor)")

        for node in ast.walk(fn):
            if isinstance(node, ast.Assign) and not isinstance(node.value, ast.Dict) and from_body(node.value):
                tainted |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        for node in ast.walk(fn):
            if isinstance(node, ast.Dict):
                for k, v in zip(node.keys, node.values):
                    if k is None and from_body(v):
                        issues.append(f"{fn.name}: line {node.lineno} spreads the body (**) into a dict; "
                                      "copy only the fields each action uses")
                    elif isinstance(k, ast.Constant) and isinstance(k.value, str):
                        identity_from_body(k.value, v, node.lineno)
            elif isinstance(node, ast.Assign):
                for t in node.targets:
                    if (isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant)
                            and isinstance(t.slice.value, str)):
                        identity_from_body(t.slice.value, node.value, node.lineno)
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Attribute) and node.func.attr in ("update", "setdefault"):
                    for kw in node.keywords:
                        if kw.arg:
                            identity_from_body(kw.arg, kw.value, node.lineno)
                if _names(node.func) & module_fns:
                    for a in [*node.args, *(k.value for k in node.keywords)]:
                        if not isinstance(a, ast.Dict) and from_body(a):
                            issues.append(f"{fn.name}: line {node.lineno} passes the request body to the module; "
                                          "build the payload from explicit fields (companyId and the actor "
                                          "from the token)")
    return issues


# ── SQL ─────────────────────────────────────────────────────────────────────

_SQL_COMMENT = re.compile(r"--[^\n]*|/\*.*?\*/", re.DOTALL)


def _strip_sql(sql: str) -> str:
    return _SQL_COMMENT.sub(" ", sql or "")


def _split_top(text: str) -> list[str]:
    parts, depth, cur = [], 0, []
    for ch in text:
        depth += ch == "("
        depth -= ch == ")"
        if ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return parts


def ddl_columns(create_table: str, table: str) -> set[str]:
    """Column names of `CREATE TABLE ... <table> (...)` in the generated DDL (lower-case)."""
    sql = _strip_sql(create_table)
    m = re.search(rf"CREATE\s+TABLE\s+(?:\[?dbo\]?\.)?\[?{re.escape(table)}\]?\s*\(", sql, re.IGNORECASE)
    if not m:
        return set()
    depth, i = 1, m.end()
    while i < len(sql) and depth:
        depth += sql[i] == "("
        depth -= sql[i] == ")"
        i += 1
    cols = set()
    for part in _split_top(sql[m.end():i - 1]):
        word = re.match(r"\s*\[?(\w+)\]?", part)
        if word and word.group(1).upper() not in ("CONSTRAINT", "PRIMARY", "UNIQUE", "FOREIGN", "CHECK", "INDEX"):
            cols.add(word.group(1).lower())
    return cols


def live_columns(schema_analysis: dict, table: str) -> set[str] | None:
    """The live table's columns from schema_analysis.table_details, or None if it doesn't exist."""
    for t in (schema_analysis or {}).get("table_details") or []:
        if str(t.get("table", "")).lower() == table.lower():
            return {str(c).split(" ", 1)[0].lower() for c in t.get("columns") or []}
    return None


def sp_issues(sp: str, table: str, create_table: str, live: set[str] | None) -> list[str]:
    """ERROR_MESSAGE() returned, and columns of the module's own table that don't exist."""
    sql = _strip_sql(sp)
    issues = []
    if re.search(r"\bERROR_MESSAGE\s*\(", sql, re.IGNORECASE):
        issues.append("SP returns ERROR_MESSAGE() -- it carries object and column names to the client; "
                      "return a fixed message, a code and ERROR_NUMBER() only")
    ddl = ddl_columns(create_table, table)
    known = live if live is not None else ddl
    if not known:
        return issues
    where = "the live table" if live is not None else "its CREATE TABLE"
    tbl = rf"(?:\[?dbo\]?\.)?\[?{re.escape(table)}\]?"
    used: list[str] = []
    for m in re.finditer(rf"INSERT\s+INTO\s+{tbl}\s*\(([^)]*)\)", sql, re.IGNORECASE):
        used += [c.strip().strip("[]") for c in m.group(1).split(",")]
    for m in re.finditer(rf"UPDATE\s+{tbl}\s+SET\s+(.*?)(?=\bWHERE\b|\bOUTPUT\b|\bFROM\b|;|\bEND\b|$)",
                         sql, re.IGNORECASE | re.DOTALL):
        for part in _split_top(m.group(1)):
            lhs = re.match(r"\s*(?:\w+\.)?\[?(\w+)\]?\s*=", part)
            if lhs:
                used.append(lhs.group(1))
    if live is not None:
        # In the DDL (which IF NOT EXISTS will skip) but not live: any mention fails at runtime.
        used += [c for c in ddl - live if re.search(rf"(?<![@\w]){re.escape(c)}\b", sql, re.IGNORECASE)]
    for col in sorted({c for c in used if c and c.lower() not in known}, key=str.lower):
        issues.append(f"SP uses {table}.{col}, which is not in {where}")
    return issues
