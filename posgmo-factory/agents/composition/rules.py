"""Composition gate + reviewer. Pure Python, no LLM (factory working rule 2).

Both outrank the model: the gate reads the real backend checkout, and the
reviewer checks generated code against the PRD by AST.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from agents.retry import parse_json_object
from agents.reviewer.raw_sql import find_raw_sql
from composition_schema import CompositionPRD
from knowledge_sync.config import repo_paths

MAX_ITERATIONS = 3
_STDLIB = {"__future__", "asyncio", "base64", "binascii", "datetime", "hashlib", "hmac", "inspect",
           "json", "logging", "re", "typing", "uuid"}
_BODY_NAMES = {"json_file", "body", "payload", "json", "row", "rows", "request"}
_IDENTITY_HEADER = re.compile(r"x[-_](company|client|user)[-_]id", re.IGNORECASE)


# ── Gate ────────────────────────────────────────────────────────────────────

def backend_root() -> Path:
    return repo_paths()["backend"]


def _parse(path: Path) -> ast.Module | None:
    try:
        return ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return None


def _top_level_functions(path: Path) -> set[str]:
    tree = _parse(path)
    return {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))} if tree else set()


def _routes(tree: ast.AST) -> list[tuple[str, str, ast.AST]]:
    """(METHOD, full path, handler node) for every @router.<method>("...")."""
    prefix = ""
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", "")) == "APIRouter":
            for k in n.keywords:
                if k.arg == "prefix" and isinstance(k.value, ast.Constant):
                    prefix = str(k.value.value)
    found = []
    for n in ast.walk(tree):
        if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for d in n.decorator_list:
            if (isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute)
                    and d.func.attr in ("get", "post", "put", "delete", "patch")
                    and d.args and isinstance(d.args[0], ast.Constant)):
                found.append((d.func.attr.upper(), prefix + str(d.args[0].value), n))
    return found


def _shape(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "{}", path.rstrip("/"))


def compute_gate(prd: CompositionPRD, root: Path) -> dict:
    """APPROVED only when everything the enabled endpoints call exists for real."""
    problems: list[str] = []
    if not (root / "modules").is_dir():
        problems.append(f"{root} is not a backend checkout (BACKEND_REPO_PATH): composed modules can't be verified.")
    else:
        for module, functions in prd.required_modules().items():
            path = root / "modules" / f"{module}.py"
            if not path.is_file():
                problems.append(f"modules/{module}.py does not exist: run its own PRD first.")
                continue
            missing = sorted(set(functions) - _top_level_functions(path))
            if missing:
                problems.append(f"modules/{module}.py has no top-level function(s) {missing}.")
        guard = root / (prd.guard.module.replace(".", "/") + ".py")
        if prd.guard.name not in _top_level_functions(guard):
            problems.append(f"Guard {prd.guard.module}.{prd.guard.name} does not exist.")
        own_route = f"{prd.module}.py"
        wanted = {(e.method.value, _shape(e.path)) for e in prd.endpoints}
        for f in sorted((root / "routes_").glob("*.py")):
            tree = None if f.name == own_route else _parse(f)
            for method, path, _ in _routes(tree) if tree else []:
                if (method, _shape(path)) in wanted:
                    problems.append(f"{method} {path} already exists in routes_/{f.name}.")
    base = {
        "backend_pattern": "COMPOSITION",
        "module_file": f"modules/{prd.module}.py",
        "route_file": f"routes_/{prd.module}.py",
        "tests_file": f"tests/test_{_snake(prd.module)}.py",
        "allowed_modules": prd.required_modules(),
        "problems": problems,
    }
    if problems:
        return {**base, "status": "BLOCKED", "reason": " ".join(problems),
                "fix": "Build what is missing, or set the endpoint's enabled=false until it exists."}
    return {**base, "status": "APPROVED", "reason": ""}


def _snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def read_sources(prd: CompositionPRD, root: Path) -> str:
    """Real source the generated code must call: a signature can't be guessed."""
    files = [root / "modules" / f"{m}.py" for m in prd.required_modules()]
    files.append(root / (prd.guard.module.replace(".", "/") + ".py"))
    files.append(root / "security" / "rate_limit.py")
    return "\n\n".join(f"# ===== {f.relative_to(root)} =====\n{f.read_text(encoding='utf-8')}"
                       for f in files if f.is_file())


# ── Reviewer ────────────────────────────────────────────────────────────────

def _content(entry) -> tuple[str, str]:
    entry = entry if isinstance(entry, dict) else {}
    return str(entry.get("path") or ""), str(entry.get("content") or "")


def _imports(tree: ast.AST):
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                yield a.name, None
        elif isinstance(n, ast.ImportFrom):
            for a in n.names:
                yield "." * n.level + (n.module or ""), a.name


def _check_common(label: str, src: str, tree: ast.AST, issues: list[str]) -> None:
    for hit in find_raw_sql(src):
        issues.append(f"{label}: raw SQL is forbidden ({hit})")
    if _IDENTITY_HEADER.search(src):
        issues.append(f"{label}: X-*-Id headers never identify the caller; use the guard's actor")
    for n in ast.walk(tree):
        if isinstance(n, ast.ExceptHandler) and n.name:
            for inner in (x for s in n.body for x in ast.walk(s)):
                if isinstance(inner, ast.Return) and inner.value is not None and any(
                        isinstance(x, ast.Name) and x.id == n.name for x in ast.walk(inner.value)):
                    issues.append(f"{label}: line {inner.lineno} returns exception text to the client")
        if not isinstance(n, ast.Call):
            continue
        name = getattr(n.func, "id", getattr(n.func, "attr", ""))
        owner = getattr(getattr(n.func, "value", None), "id", "")
        if name in ("eval", "exec", "__import__", "print", "import_module"):
            issues.append(f"{label}: line {n.lineno} calls {name}()")
        if name in ("execute", "executemany", "callproc"):
            issues.append(f"{label}: line {n.lineno} talks to the DB; a composition only calls modules")
        if name.startswith("log_") or owner in ("logger", "logging"):
            for a in [*n.args, *(k.value for k in n.keywords)]:
                if any(isinstance(x, ast.Name) and x.id in _BODY_NAMES for x in ast.walk(a)):
                    issues.append(f"{label}: line {n.lineno} logs request data; log ids, codes and statuses only")


def review(prd: CompositionPRD, gate: dict, artifacts: dict) -> list[str]:
    """Every problem found; [] = passed. No scoring: one violation fails."""
    issues: list[str] = []
    trees: dict[str, ast.Module] = {}
    sources: dict[str, str] = {}
    for key in ("module_file", "route_file", "tests_file"):
        path, src = _content(artifacts.get(key))
        if path != gate[key]:
            issues.append(f"{key}: path must be '{gate[key]}', got '{path}'")
        if not src.strip():
            issues.append(f"{key}: missing or empty")
            continue
        try:
            trees[key], sources[key] = ast.parse(src), src
        except SyntaxError as e:
            issues.append(f"{key}: syntax error line {e.lineno}: {e.msg}")
    extra = set(artifacts) - {"module_file", "route_file", "tests_file"}
    if extra:
        issues.append(f"unexpected output key(s) {sorted(extra)}: a composition has no SQL and no frontend")
    if "module_file" in trees:
        _review_module(prd, gate, sources["module_file"], trees["module_file"], issues)
    if "route_file" in trees:
        _review_route(prd, sources["route_file"], trees["route_file"], issues)
    if "tests_file" in trees:
        _review_tests(prd, trees["tests_file"], issues)
    return issues


def _review_module(prd, gate, src, tree, issues):
    label = "module_file"
    _check_common(label, src, tree, issues)
    allowed = {f"modules.{m}": set(fns) for m, fns in gate["allowed_modules"].items()}
    for mod, name in _imports(tree):
        if mod in allowed:
            if name is None or name not in allowed[mod]:
                issues.append(f"{label}: import only {sorted(allowed[mod])} from {mod}, not {name or 'the module'}")
        elif not (mod in _STDLIB or mod == "fastapi.responses" or mod == "observability"):
            issues.append(f"{label}: import '{mod}' is not declared in composes")
    defs = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    calls = {f: {x.id for x in ast.walk(n) if isinstance(x, ast.Name)} for f, n in defs.items()}

    def reach(fn: str) -> set[str]:
        seen, todo = set(), [fn]
        while todo:
            for name in calls.get(todo.pop(), set()):
                if name not in seen:
                    seen.add(name)
                    if name in defs:
                        todo.append(name)
        return seen

    for e in prd.endpoints:
        fn = defs.get(e.function)
        if not isinstance(fn, ast.AsyncFunctionDef):
            issues.append(f"{label}: missing async def {e.function}(json_file: dict)")
            continue
        a = fn.args
        if [x.arg for x in a.args] != ["json_file"] or a.posonlyargs or a.kwonlyargs or a.vararg or a.kwarg:
            issues.append(f"{label}: {e.function} must take exactly one argument, json_file: dict")
        reached = reach(e.function)
        if e.enabled:
            for m in e.uses:
                if not reached & set(gate["allowed_modules"].get(m, [])):
                    issues.append(f"{label}: {e.function} never calls modules.{m}")
        else:
            used = reached & {f for fns in gate["allowed_modules"].values() for f in fns}
            if used:
                issues.append(f"{label}: {e.function} is disabled but calls {sorted(used)}")
            consts = {x.value for x in ast.walk(fn) if isinstance(x, ast.Constant)}
            helpers = {x.value for h in reached if h in defs
                       for x in ast.walk(defs[h]) if isinstance(x, ast.Constant)}
            if "NOT_AVAILABLE" not in consts | helpers or 503 not in consts | helpers:
                issues.append(f"{label}: {e.function} is disabled and must answer 503 NOT_AVAILABLE")


def _review_route(prd, src, tree, issues):
    label = "route_file"
    _check_common(label, src, tree, issues)
    own = f"modules.{prd.module}"
    for mod, _ in _imports(tree):
        if not (mod in _STDLIB or mod in ("fastapi", "fastapi.responses", own, prd.guard.module, "security.rate_limit")):
            issues.append(f"{label}: import '{mod}' is not allowed")
    for n in ast.walk(tree):
        if isinstance(n, ast.Dict):
            keys = [k.value if isinstance(k, ast.Constant) else None for k in n.keys]
            if "actor" in keys and None in keys[keys.index("actor"):]:
                issues.append(f"{label}: line {n.lineno}: set \"actor\" last, or the body can replace it")
    routes = _routes(tree)
    wanted = {(e.method.value, _shape(e.path)): e for e in prd.endpoints}
    by_key = {(m, _shape(p)): n for m, p, n in routes}
    for m, p, _ in routes:
        if (m, _shape(p)) not in wanted:
            issues.append(f"{label}: {m} {p} is not in the PRD")
    for key, e in wanted.items():
        node = by_key.get(key)
        if node is None:
            issues.append(f"{label}: missing {key[0]} {e.path}")
            continue
        if not isinstance(node, ast.AsyncFunctionDef):
            issues.append(f"{label}: {e.path} handler must be async")
        depends = [d for d in [*node.args.defaults, *(k for k in node.args.kw_defaults if k)]
                   if isinstance(d, ast.Call) and getattr(d.func, "id", "") == "Depends"]
        if not any(d.args and isinstance(d.args[0], ast.Name) and d.args[0].id == prd.guard.name for d in depends):
            issues.append(f"{label}: {e.path} must take Depends({prd.guard.name})")
        if not any(isinstance(x, ast.Name) and x.id == e.function for x in ast.walk(node)):
            issues.append(f"{label}: {e.path} must call {e.function}")
        if e.method.value != "GET":
            limits = [x for d in [*node.decorator_list, *depends] for x in ast.walk(d)
                      if isinstance(x, ast.Name) and x.id == "rate_limit"]
            if not limits:
                issues.append(f"{label}: {e.path} needs Depends(rate_limit(...))")


def _review_tests(prd, tree, issues):
    label = "tests_file"
    for mod, name in _imports(tree):
        if mod.split(".")[0] in ("main", "databases", "dotenv") or name in ("main", "databases"):
            issues.append(f"{label}: never import {mod}.{name or ''}: it reaches the real DB")
    tests = [n for n in ast.walk(tree)
             if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test_")]
    if len(tests) < len(prd.acceptance):
        issues.append(f"{label}: {len(tests)} tests for {len(prd.acceptance)} acceptance criteria")


# ── Stage functions (agents/deterministic_stage.py) ─────────────────────────

def run_review(ctx) -> None:
    prd = CompositionPRD.model_validate(parse_json_object(ctx.state.get("prd_raw")))
    gate = parse_json_object(ctx.state.get("gate_result"))
    iteration = int(ctx.state.get("composition_iteration") or 0) + 1
    # Fail closed: a crash below must leave a failed verdict, not a stale one.
    ctx.state["review_result"] = {"passed": False, "issues": ["review did not finish"]}
    issues = review(prd, gate, parse_json_object(ctx.state.get("backend_artifacts")))
    ctx.state["composition_iteration"] = iteration
    ctx.state["review_result"] = {"passed": not issues, "issues": issues, "iteration": iteration}
    print(f"[composition_review] iteration={iteration}/{MAX_ITERATIONS} issues={len(issues)}", flush=True)
    if not issues or iteration >= MAX_ITERATIONS:
        ctx.actions.escalate = True
