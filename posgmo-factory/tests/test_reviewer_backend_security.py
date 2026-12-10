"""Security checks in the ACTION_ROUTER reviewer (agents/reviewer/backend_security.py).

Regression for the 2026-11-25 clientCompanyLink / customerProfileHistory runs: both passed
review with an unguarded route that forwarded the body (so the body chose companyId and the
acting user), `return {"error": str(e)}`, ERROR_MESSAGE() in the SP and a SELECT of
`updated_at`, which the live table doesn't have. Fixtures are synthetic (working rule 5).
"""
import ast

from agents.reviewer import backend_security as sec
from agents.reviewer.rules import _check_backend, _check_database
from tests.test_action_router import GOOD_MODULE, GOOD_ROUTE, GOOD_SQL, GOOD_TABLE, _backend, _gate, _spec

UNGUARDED = '''from fastapi import APIRouter
from modules.links import links_sp

router = APIRouter()


@router.post("/links")
async def links(json: dict):
    payload = json.get("links", [{}])[0] if isinstance(json.get("links"), list) else json
    return await links_sp(payload)
'''

# The reviewed shape: guard, explicit fields, ids from the token, helpers that take the actor.
REVIEWED = '''from fastapi import APIRouter, Depends, HTTPException
from modules.links import ENTITY, COMPANY, links_sp
from routes_.policies import _company, _id
from security.loan_access import LoanActor, loan_actor, require, single_row

router = APIRouter()


def token_source(actor):
    return actor.client_id


@router.post("/links")
def links(json: dict, actor: LoanActor = Depends(loan_actor)):
    row = single_row(json, ENTITY)
    action = row.get("action")
    require(bool(token_source(actor)))
    fields = {"action": action, "companyId": COMPANY}
    fields.update(sourceClientId=token_source(actor), actorUserId=actor.user_id)
    if action == "one":
        fields["linkId"] = _id(row, "linkId")
    other = {"action": action, "companyId": _company(actor, row)}
    for key in ("a", "b"):
        if row.get(key) is not None:
            fields[key] = _id(row, key)
    return links_sp(fields) if other else None
'''


def _route(body: str, signature: str = "json: dict, actor: LoanActor = Depends(loan_actor)") -> str:
    return ("from fastapi import Depends\nfrom modules.links import links_sp\n"
            "from security.loan_access import LoanActor, loan_actor\n\n"
            f"@router.post('/links')\nasync def links({signature}):\n"
            + "".join(f"    {line}\n" for line in body.strip().splitlines()))


# ── routes ──────────────────────────────────────────────────────────────────

def test_unguarded_route_that_forwards_the_body_fails():
    issues = sec.route_issues(UNGUARDED)
    assert any("no auth guard" in i for i in issues)
    assert any("passes the request body to the module" in i for i in issues)


def test_reviewed_route_passes():
    assert sec.route_issues(REVIEWED) == []
    assert sec.route_issues(GOOD_ROUTE) == []


def test_depends_on_something_outside_security_is_not_a_guard():
    src = _route("return await links_sp({'action': 'list'})", "json: dict, x = Depends(get_db)")
    assert any("no auth guard" in i for i in sec.route_issues(src))


def test_identity_keys_never_come_from_the_body():
    row = "row = json['links'][0]\n"
    for line in ("p = {'action': 'list', 'companyId': row.get('companyId')}",
                 "p = {'linkedByUserId': row['linkedByUserId']}",
                 "p = {}\np['actorUserId'] = row['userId']",
                 "p = {}\np.update(companyId=int(row['companyId']))"):
        issues = sec.route_issues(_route(row + line + "\nreturn await links_sp(p)"))
        assert any("from the request body" in i for i in issues), line
    # Other fields may come from the body; the actor validates a body-chosen company.
    ok = row + "p = {'companyId': pick(actor, row), 'note': row.get('note'), 'actorUserId': actor.user_id}"
    assert sec.route_issues(_route(ok + "\nreturn await links_sp(p)")) == []


def test_spreading_the_body_fails():
    src = _route("p = {**json['links'][0], 'companyId': 1}\nreturn await links_sp(p)")
    assert any("spreads the body" in i for i in sec.route_issues(src))


# ── exception text ──────────────────────────────────────────────────────────

def _leaks(handler_body: str) -> list[int]:
    src = "try:\n    f()\nexcept Exception as e:\n" + "".join(f"    {l}\n" for l in handler_body.splitlines())
    return sec.exception_text_leaks(ast.parse(src))


def test_exception_text_never_leaves_the_handler():
    for body in ('return {"error": str(e)}', "print(e)", 'raise HTTPException(500, detail=f"{e}")',
                 "return JSONResponse({'error': repr(e)}, 500)", "msg = e.args[0]"):
        assert _leaks(body), body
    for body in ("print(type(e).__name__)", "raise RuntimeError('x') from e",
                 'return {"error": "Error interno", "code": "INTERNAL"}'):
        assert _leaks(body) == [], body


def test_reviewer_fails_the_generated_module_and_route():
    module = GOOD_MODULE.replace("    finally:", "    except Exception as e:\n        return {\"error\": str(e)}\n    finally:")
    msgs = [i.message for i in _check_backend(_backend(module=module, route=UNGUARDED.replace("links", "loanPayments")),
                                              _spec(), _gate()) if i.severity == "auto_error"]
    assert any("exception text" in m for m in msgs)
    assert any("no auth guard" in m for m in msgs)
    assert any("passes the request body" in m for m in msgs)


def test_identity_header_fails():
    route = GOOD_ROUTE.replace('"actorUserId": actor.user_id', '"actorUserId": request.headers["X-User-Id"]')
    msgs = [i.message for i in _check_backend(_backend(route=route), _spec(), _gate())]
    assert any("X-*-Id" in m for m in msgs)


# ── SQL ─────────────────────────────────────────────────────────────────────

LIVE = {"table_details": [{"table": "loanPayments",
                           "columns": ["loanPaymentId (int  PK)", "companyId (int)", "amountMXN (decimal)",
                                       "created_At (datetime)"]}]}


def _db_msgs(sp: str, schema=None) -> list[str]:
    return [i.message for i in _check_database({"create_table": GOOD_TABLE, "sp_action_router": sp},
                                               _spec(), _gate(), schema) if i.severity == "auto_error"]


def test_good_sp_passes_with_and_without_the_live_table():
    assert _db_msgs(GOOD_SQL) == []
    assert _db_msgs(GOOD_SQL, LIVE) == []


def test_error_message_is_never_returned():
    sp = GOOD_SQL.replace("SELECT '{\"error\":\"x\"}'", "SELECT '{\"error\":\"' + ERROR_MESSAGE() + '\"}'")
    assert any("ERROR_MESSAGE" in m for m in _db_msgs(sp))
    assert not any("ERROR_MESSAGE" in m for m in _db_msgs(GOOD_SQL.replace("BEGIN CATCH", "BEGIN CATCH -- no ERROR_MESSAGE()")))


def test_a_column_the_live_table_lacks_fails():
    # GOOD_TABLE declares updated_at; the live table doesn't have it, so IF NOT EXISTS skips the DDL.
    sp = GOOD_SQL.replace("SELECT * FROM dbo.loanPayments",
                          "SELECT loanPaymentId, CONVERT(NVARCHAR, updated_at, 127) AS updated_at FROM dbo.loanPayments")
    assert any("updated_at" in m and "live table" in m for m in _db_msgs(sp, LIVE))
    assert _db_msgs(sp) == []  # no live table: the generated DDL has it
    # A variable of the same name is not the column.
    assert _db_msgs(GOOD_SQL.replace("BEGIN TRY", "BEGIN TRY DECLARE @updated_at DATETIME = GETUTCDATE()"), LIVE) == []


def test_insert_and_update_columns_must_exist():
    sp = GOOD_SQL.replace("INSERT INTO dbo.loanPayments (companyId)", "INSERT INTO dbo.loanPayments (companyId, ghost)")
    sp = sp.replace("VALUES (@companyId)", "VALUES (@companyId, 1)")
    assert any("ghost" in m for m in _db_msgs(sp))
    sp = GOOD_SQL.replace("ELSE IF @action = 'confirm'",
                          "ELSE IF @action = 'confirm' UPDATE dbo.loanPayments SET amountMXN = 1, phantom = 2 WHERE companyId = @companyId")
    msgs = _db_msgs(sp, LIVE)
    assert any("phantom" in m for m in msgs) and not any("amountMXN" in m for m in msgs)
