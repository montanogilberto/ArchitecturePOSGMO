"""Reviewer: a writing router SP must send unique-key errors to dbo.sp_duplicateKeyError."""
from agents.reviewer.rules import _check_action_router_sql

GATE = {"action_router": {"actions": ["create"], "sp_name": "sp_thing", "envelope_key": "things"}}
BASE = """CREATE OR ALTER PROCEDURE dbo.sp_thing @pjsonfile NVARCHAR(MAX) AS BEGIN
BEGIN TRY
  IF @action = 'create' BEGIN
    INSERT INTO dbo.things (companyId, name) VALUES (@companyId, @name);
    SELECT (SELECT 1 AS id FROM dbo.things WHERE companyId = @companyId FOR JSON PATH) AS [jsonResult];
  END
END TRY
BEGIN CATCH
  {catch}
  SELECT (SELECT 'Error interno' AS error, 'INTERNAL' AS code FOR JSON PATH) AS [jsonResult];
END CATCH
END"""


def _warnings(sp):
    issues = _check_action_router_sql({"sp_action_router": sp}, GATE, tenant_independent=False)
    return [i.message for i in issues if "sp_duplicateKeyError" in i.message]


def test_a_writing_sp_without_the_duplicate_branch_is_warned():
    assert _warnings(BASE.format(catch=""))


def test_the_duplicate_branch_satisfies_it():
    catch = "IF ERROR_NUMBER() IN (2601, 2627) BEGIN EXEC dbo.sp_duplicateKeyError; RETURN; END;"
    assert not _warnings(BASE.format(catch=catch))
