"""Composition PRDs: schema, gate, reviewer, export. No LLM, no DB, no network."""
import copy
import json

import pytest

from agents.composition import rules
from agents.composition.agent import build_composition_agent
from agents.deterministic_stage import _ToolContextShim
from composition_schema import CompositionPRD, is_composition
from run_composition import export, main

PRD = {
    "kind": "composition", "module": "demoFacade", "description": "Facade used by these tests.",
    "guard": {"module": "security.loan_access", "name": "loan_actor"},
    "composes": [{"module": "items", "functions": ["items_sp"]}, {"module": "later", "functions": ["later_sp"]}],
    "endpoints": [
        {"method": "GET", "path": "/demo/profile/{clientId}", "function": "demo_profile",
         "description": "Reads the profile.", "access": "titular", "uses": ["items"]},
        {"method": "POST", "path": "/demo/later", "function": "demo_later",
         "description": "Not available yet.", "access": "titular", "uses": ["later"], "enabled": False}],
    "acceptance": ["refuses others"],
}
MODULE = '''
from fastapi.responses import JSONResponse
from modules.items import items_sp

async def demo_profile(json_file: dict):
    return await items_sp({"action": "list"})

async def demo_later(json_file: dict):
    return JSONResponse(content={"error": {"code": "NOT_AVAILABLE"}}, status_code=503)
'''
ROUTE = '''
from fastapi import APIRouter, Depends
from modules.demoFacade import demo_profile, demo_later
from security.loan_access import loan_actor
from security.rate_limit import rate_limit, field
router = APIRouter()

@router.get("/demo/profile/{clientId}")
async def profile(clientId: int, actor=Depends(loan_actor)):
    return await demo_profile({"clientId": clientId, "actor": actor})

@router.post("/demo/later", dependencies=[Depends(rate_limit("demo", per_ip=1, per_target=1, window=1, target=field("x")))])
async def later(json: dict, actor=Depends(loan_actor)):
    return await demo_later({**json, "actor": actor})
'''
TESTS = "import unittest\nclass T(unittest.TestCase):\n    def test_refuses_others(self):\n        pass\n"


def prd(**changes):
    return CompositionPRD.model_validate({**copy.deepcopy(PRD), **changes})


@pytest.fixture
def backend(tmp_path):
    for name, text in {"modules/items.py": "async def items_sp(payload):\n    pass\n",
                       "security/loan_access.py": "async def loan_actor(request):\n    pass\n",
                       "security/rate_limit.py": "", "routes_/other.py": ""}.items():
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(text)
    return tmp_path


def artifacts(module=MODULE, route=ROUTE, tests=TESTS):
    return {"module_file": {"path": "modules/demoFacade.py", "content": module},
            "route_file": {"path": "routes_/demoFacade.py", "content": route},
            "tests_file": {"path": "tests/test_demo_facade.py", "content": tests}}


def issues(backend, **kw):
    return rules.review(prd(), rules.compute_gate(prd(), backend), artifacts(**kw))


# schema
def test_kind_is_what_selects_the_pipeline():
    assert is_composition(PRD) and not is_composition({"module": "supplier", "fields": []})


@pytest.mark.parametrize("change", [
    {"fields": []}, {"database": {}}, {"guard": {"module": "modules.x", "name": "y"}}, {"acceptance": []},
    {"composes": [{"module": "items", "functions": ["items_sp"]}]},   # endpoint uses undeclared "later"
    {"composes": PRD["composes"] + [{"module": "unused", "functions": ["f"]}]},
])
def test_schema_rejects(change):
    with pytest.raises(ValueError):
        prd(**change)


# gate
def test_gate_approves_and_ignores_modules_of_disabled_endpoints(backend):
    gate = rules.compute_gate(prd(), backend)
    assert gate["status"] == "APPROVED" and gate["allowed_modules"] == {"items": ["items_sp"]}


def test_gate_blocks_missing_module_function_and_guard(backend):
    (backend / "modules/items.py").write_text("def other():\n    pass\n")
    assert rules.compute_gate(prd(), backend)["status"] == "BLOCKED"
    (backend / "modules/items.py").unlink()
    (backend / "security/loan_access.py").write_text("")
    problems = " ".join(rules.compute_gate(prd(), backend)["problems"])
    assert "modules/items.py does not exist" in problems and "Guard" in problems


def test_gate_blocks_a_route_collision(backend):
    (backend / "routes_/other.py").write_text(
        'router = APIRouter(prefix="/demo")\n@router.get("/profile/{id}")\nasync def x():\n    pass\n')
    assert "already exists in routes_/other.py" in rules.compute_gate(prd(), backend)["reason"]


def test_gate_blocks_without_a_checkout(tmp_path):
    assert rules.compute_gate(prd(), tmp_path / "none")["status"] == "BLOCKED"


# reviewer
def test_clean_code_passes(backend):
    assert issues(backend) == []


@pytest.mark.parametrize("change, expected", [
    ({"module": MODULE + "\nfrom databases import connection\n"}, "not declared in composes"),
    ({"module": MODULE + "\nimport httpx\n"}, "not declared in composes"),
    ({"module": MODULE + "\nfrom modules.later import later_sp\n"}, "not declared in composes"),
    ({"module": MODULE + "\nfrom modules.items import secret_sp\n"}, "import only"),
    ({"module": MODULE.replace("await items_sp", "dict")}, "never calls modules.items"),
    ({"module": MODULE.replace("(json_file: dict)", "(json_file: dict, x=1)")}, "exactly one argument"),
    ({"module": MODULE.replace("status_code=503", "status_code=200")}, "must answer 503"),
    ({"module": MODULE + "\ndef f(json_file):\n    logger.info(json_file)\n"}, "logs request data"),
    ({"module": MODULE + "\ndef f(c):\n    c.execute('EXEC x')\n"}, "talks to the DB"),
    ({"module": MODULE + "\ndef f():\n    try:\n        pass\n    except Exception as e:\n        return str(e)\n"}, "exception text"),
    ({"module": "def ("}, "syntax error"),
    ({"route": ROUTE.replace("actor=Depends(loan_actor)", "actor=None", 1)}, "must take Depends(loan_actor)"),
    ({"route": ROUTE.replace('{**json, "actor": actor}', '{"actor": actor, **json}')}, "last"),
    ({"route": ROUTE.replace("rate_limit(\"demo\"", "Depends(\"demo\"")}, "rate_limit"),
    ({"route": ROUTE + '\n@router.post("/demo/extra")\nasync def e():\n    pass\n'}, "not in the PRD"),
    ({"route": ROUTE.replace("/demo/later", "/demo/other")}, "missing POST /demo/later"),
    ({"route": ROUTE + '\nH = "X-Company-Id"\n'}, "never identify the caller"),
    ({"tests": TESTS + "\nimport main\n"}, "real DB"),
    ({"tests": "x = 1\n"}, "0 tests for 1"),
])
def test_reviewer_catches(backend, change, expected):
    found = issues(backend, **change)
    assert any(expected in i for i in found), found


def test_reviewer_rejects_other_paths_and_outputs(backend):
    gate = rules.compute_gate(prd(), backend)
    bad = artifacts()
    bad["module_file"]["path"] = "../../main.py"
    bad["sql"] = "CREATE TABLE x"
    found = " ".join(rules.review(prd(), gate, bad))
    assert "path must be" in found and "no SQL" in found


def _stage(backend, arts, **state):
    ctx = _ToolContextShim({"prd_raw": json.dumps(PRD), "gate_result": json.dumps(rules.compute_gate(prd(), backend)),
                            "backend_artifacts": json.dumps(arts), **state})
    rules.run_review(ctx)
    return ctx


def test_review_stage_stops_on_pass_or_limit_and_fails_closed(backend):
    ok = _stage(backend, artifacts())
    assert ok.state["review_result"]["passed"] and ok.actions.escalate
    again = _stage(backend, {})
    assert not again.state["review_result"]["passed"] and not again.actions.escalate
    last = _stage(backend, {}, composition_iteration=rules.MAX_ITERATIONS - 1)
    assert not last.state["review_result"]["passed"] and last.actions.escalate


# export / CLI
def test_export_only_writes_reviewed_code(tmp_path):
    assert export(prd(), artifacts(), {"passed": False}, tmp_path) == []
    assert list(tmp_path.iterdir()) == []
    assert len(export(prd(), artifacts(), {"passed": True}, tmp_path)) == 3
    assert (tmp_path / "demoFacade/modules/demoFacade.py").is_file()


def test_cli_check_reports_the_gate(backend, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("BACKEND_REPO_PATH", str(backend))
    f = tmp_path / "prd.json"
    f.write_text(json.dumps(PRD))
    assert main([str(f), "--check"]) == 0
    (backend / "modules/items.py").unlink()
    assert main([str(f)]) == 1   # BLOCKED: no LLM call
    assert "run its own PRD first" in capsys.readouterr().out


def test_pipeline_has_no_database_frontend_or_pr_stage():
    def names(a):
        return [a.name, *(n for s in a.sub_agents for n in names(s))]
    assert names(build_composition_agent()) == [
        "composition_loop", "composition_stage", "composition_agent", "composition_review"]
