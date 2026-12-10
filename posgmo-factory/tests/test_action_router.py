"""ACTION_ROUTER (state-machine modules): PRD `actions` → decision gate picks
the pattern and publishes one name contract → reviewer checks the generated
SQL/backend against that same contract, and the CRUD fixer leaves it alone.

Regression for the loanPayment run (2026-11-20): the gate only knew CRUD_ONLY,
so a correct router SP was reviewed against sp_upsert/sp_all/sp_one rules and
blocked, and the generators disagreed on names (sp_loanPayments vs
modules/loanPayment.py vs /loanPayment).
"""
import json

import pytest

import decision_registry
from agents.decision_gate.rules import compute_gate_result
from agents.fixer.rules import fix_database
from agents.reviewer.rules import _check_backend, _check_database
from prd_schema import PRDInput

ACTIONS = ["declare", "confirm", "list"]


@pytest.fixture(autouse=True)
def _isolated_decision_registry(tmp_path, monkeypatch):
    monkeypatch.setattr(decision_registry, "_REGISTRY_DIR", tmp_path / "decision_registry")


def _prd(actions=ACTIONS) -> dict:
    endpoint = {"path": "/loanPayments", "method": "POST", "description": "router"}
    if actions:
        endpoint["actions"] = actions
    return PRDInput(
        module="loanPayment",
        description="Repayment declarations confirmed by the lender.",
        fields=[{"name": "amountMXN", "type": "decimal", "required": True}],
        backend={"endpoints": [endpoint]},
    ).model_dump()


def _state(prd: dict) -> dict:
    spec = {"module": "loanPayment", "description": prd["description"],
            "db": {"columns": [{"name": "amountMXN", "sql_type": "decimal(18,2)", "fk_table": None}]}}
    return {"specification": json.dumps(spec),
            "schema_analysis": json.dumps({"valid_fk_targets": []}),
            "prd_raw": json.dumps(prd)}


def _gate(actions=ACTIONS) -> dict:
    return compute_gate_result(_state(_prd(actions)))


# ── PRD schema ──────────────────────────────────────────────────────────────

def test_prd_actions_must_be_snake_case_and_unique():
    with pytest.raises(ValueError):
        _prd(["Declare"])
    with pytest.raises(ValueError):
        _prd(["declare", "declare"])


# ── decision gate ───────────────────────────────────────────────────────────

def test_gate_picks_action_router_and_publishes_plural_names():
    gate = _gate()
    assert gate["backend_pattern"] == "ACTION_ROUTER"
    assert gate["action_router"] == {
        "sp_name": "sp_loanPayments", "envelope_key": "loanPayments",
        "endpoint_path": "/loanPayments", "module_file": "modules/loanPayments.py",
        "route_file": "routes_/loanPayments.py", "handler": "loanPayments_sp",
        "actions": ACTIONS,
    }
    db_rules = " ".join(gate["mandatory_constraints"]["database"])
    assert "sp_all" not in db_rules and "action_router" in db_rules


def test_gate_without_actions_stays_crud():
    gate = _gate(actions=[])
    assert gate["backend_pattern"] == "CRUD_ONLY"
    assert gate["action_router"] is None


# ── reviewer ────────────────────────────────────────────────────────────────

GOOD_SQL = """
CREATE OR ALTER PROCEDURE [dbo].[sp_loanPayments] @pjsonfile NVARCHAR(MAX) AS
BEGIN
  SET NOCOUNT ON;
  BEGIN TRY
    DECLARE @action NVARCHAR(40) = JSON_VALUE(@pjsonfile, '$.loanPayments[0].action')
    DECLARE @companyId INT = JSON_VALUE(@pjsonfile, '$.loanPayments[0].companyId')
    IF @action = 'declare'
    BEGIN
      BEGIN TRANSACTION;
      INSERT INTO dbo.loanPayments (companyId) VALUES (@companyId);
      COMMIT TRANSACTION;
      SELECT (SELECT 1 AS ok FOR JSON PATH, WITHOUT_ARRAY_WRAPPER) AS [jsonResult]
    END
    ELSE IF @action = 'confirm'
      SELECT (SELECT 1 AS ok FOR JSON PATH, WITHOUT_ARRAY_WRAPPER) AS [jsonResult]
    ELSE IF @action = 'list'
      SELECT ISNULL((SELECT * FROM dbo.loanPayments WHERE companyId = @companyId FOR JSON PATH), '[]') AS [jsonResult]
  END TRY
  BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK;
    SELECT '{"error":"x"}' AS [jsonResult]
  END CATCH
END
"""
GOOD_TABLE = """IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'loanPayments')
CREATE TABLE [dbo].[loanPayments] (
  loanPaymentId INT IDENTITY(1,1) PRIMARY KEY, companyId INT NOT NULL,
  amountMXN DECIMAL(18,2) NOT NULL, created_At DATETIME2 NOT NULL DEFAULT GETUTCDATE(),
  updated_at DATETIME2 NULL)"""

GOOD_MODULE = '''from fastapi.responses import JSONResponse
from databases import connection
import json


def _sp(payload: dict):
    conn = cursor = None
    try:
        conn = connection()
        cursor = conn.cursor()
        cursor.execute("EXEC [dbo].[sp_loanPayments] @pjsonfile = %s", (json.dumps({"loanPayments": [payload]}),))
        row = cursor.fetchone()
        raw = row[0] if row and row[0] else "null"
        return json.loads(raw)
    finally:
        if cursor: cursor.close()
        if conn: conn.close()


async def loanPayments_sp(payload: dict):
    result = _sp(payload)
    if isinstance(result, dict) and "error" in result:
        return JSONResponse(content=result, status_code=400)
    return JSONResponse(content=result, status_code=200)
'''
GOOD_ROUTE = '''from fastapi import APIRouter, Depends
from modules.loanPayments import loanPayments_sp
from security.loan_access import LoanActor, loan_actor, require, single_row

router = APIRouter()


def _company(actor: LoanActor, row: dict) -> int:
    company_id = row.get("companyId")
    require(actor.is_staff(company_id))
    return company_id


@router.post("/loanPayments", description="""
actions: declare, confirm, list
""")
async def loanPayments(json: dict, actor: LoanActor = Depends(loan_actor)):
    row = single_row(json, "loanPayments")
    payload = {"action": row.get("action"), "companyId": _company(actor, row), "actorUserId": actor.user_id}
    if row.get("amountMXN") is not None:
        payload["amountMXN"] = row["amountMXN"]
    return await loanPayments_sp(payload)
'''


def _spec() -> dict:
    return {"module": "loanPayment", "db": {"columns": []}}


def _backend(module_path="modules/loanPayments.py", route_path="routes_/loanPayments.py",
             module=GOOD_MODULE, route=GOOD_ROUTE) -> dict:
    return {"module_file": {"path": module_path, "content": module},
            "route_file": {"path": route_path, "content": route}, "docs_files": []}


def _errors(issues):
    return [i.message for i in issues if i.severity != "warning"]


def test_reviewer_accepts_a_correct_router_module():
    gate = _gate()
    assert _errors(_check_database({"create_table": GOOD_TABLE, "sp_action_router": GOOD_SQL}, _spec(), gate)) == []
    assert _errors(_check_backend(_backend(), _spec(), gate)) == []


def test_reviewer_flags_missing_and_extra_actions():
    sql = GOOD_SQL.replace("'confirm'", "'approve'")
    msgs = _errors(_check_database({"create_table": GOOD_TABLE, "sp_action_router": sql}, _spec(), _gate()))
    assert any("missing action branch" in m and "confirm" in m for m in msgs)
    assert any("not in the PRD" in m and "approve" in m for m in msgs)


def test_reviewer_flags_crud_scaffold_and_missing_company_filter():
    sql = (GOOD_SQL.replace("NVARCHAR(40) = JSON_VALUE(@pjsonfile, '$.loanPayments[0].action')",
                            "INT = TRY_CONVERT(INT, JSON_VALUE(@pjsonfile, '$.loanPayments[0].action'))")
                   .replace("WHERE companyId = @companyId", ""))
    msgs = _errors(_check_database({"create_table": GOOD_TABLE, "sp_action_router": sql}, _spec(), _gate()))
    assert any("action=1/2/3" in m for m in msgs)
    assert any("companyId = @companyId" in m for m in msgs)


def test_reviewer_flags_singular_names_from_the_2026_11_20_run():
    be = _backend(module_path="modules/loanPayment.py", route_path="routes_/loanPayment.py",
                  route=GOOD_ROUTE.replace('"/loanPayments"', '"/loanPayment"'))
    msgs = _errors(_check_backend(be, _spec(), _gate()))
    assert any("modules/loanPayments.py" in m for m in msgs)
    assert any("routes_/loanPayments.py" in m for m in msgs)
    assert any("POST /loanPayments" in m for m in msgs)


def test_router_sql_does_not_get_crud_or_datetime_rules():
    msgs = _errors(_check_database({"create_table": GOOD_TABLE, "sp_action_router": GOOD_SQL}, _spec(), _gate()))
    assert not any("sp_upsert" in m or "sp_all" in m or "DATETIME2" in m for m in msgs)


# ── fixer ───────────────────────────────────────────────────────────────────

def test_crud_fixer_leaves_router_artifacts_untouched():
    gate = dict(_gate(), _module="loanPayment")
    db = {"create_table": GOOD_TABLE, "sp_action_router": GOOD_SQL}
    fixed, fixes = fix_database(dict(db), gate)
    assert fixed == db and fixes == []
