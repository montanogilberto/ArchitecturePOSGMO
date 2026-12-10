"""OUTPUT ... INTO @scalar repair + ACTION_ROUTER file names from the gate.

Evidence: notificationAudience run 2026-11-20 -- sp_notificationAudiences failed
on SQL Server with error 1087 ("Must declare the table variable
@newOrUpdatedId"), and the reviewer's route_file auto_error looped 3 times
because nothing deterministic applied the gate's plural file names.
Synthetic module names only (factory working rule 5). No LLM, no live DB.
"""
import json
from unittest.mock import patch

from agents.database.output_into_fix import fix_output_into_scalar
from agents.database_executor.rules import merge_execution_result
from agents.fixer.rules import fix_backend, fix_database

BROKEN_SP = """CREATE OR ALTER PROCEDURE [dbo].[sp_widgetTags] @pjsonfile NVARCHAR(MAX) AS
BEGIN
        DECLARE @newOrUpdatedId INT;

        MERGE dbo.widgetTags AS target
        USING (SELECT @companyId AS companyId) AS source
        ON (target.companyId = source.companyId)
        WHEN NOT MATCHED THEN
            INSERT (companyId) VALUES (source.companyId)
        OUTPUT INSERTED.widgetTagId INTO @newOrUpdatedId;

        SELECT @newOrUpdatedId AS widgetTagId;
END"""


def test_scalar_output_into_becomes_table_variable():
    fixed, fixes = fix_output_into_scalar(BROKEN_SP)
    assert len(fixes) == 1
    assert "DECLARE @newOrUpdatedId INT;" in fixed  # scalar kept for the SELECT below
    assert "DECLARE @newOrUpdatedId_out TABLE (value INT);" in fixed
    assert "OUTPUT INSERTED.widgetTagId INTO @newOrUpdatedId_out (value);" in fixed
    assert "SELECT TOP 1 @newOrUpdatedId = value FROM @newOrUpdatedId_out;" in fixed
    assert "INTO @newOrUpdatedId;" not in fixed
    # the copy into the scalar happens after the MERGE, before it is read
    assert fixed.index("FROM @newOrUpdatedId_out;") < fixed.index("SELECT @newOrUpdatedId AS widgetTagId")


def test_fix_is_idempotent():
    once, _ = fix_output_into_scalar(BROKEN_SP)
    twice, fixes = fix_output_into_scalar(once)
    assert twice == once and fixes == []


def test_real_table_variable_is_left_alone():
    sql = ("DECLARE @ids TABLE (id INT);\n"
           "INSERT INTO dbo.t (x) OUTPUT INSERTED.id INTO @ids VALUES (1);")
    assert fix_output_into_scalar(sql) == (sql, [])


def test_output_into_with_column_list_is_left_alone():
    sql = ("DECLARE @ids TABLE (id INT);\n"
           "INSERT INTO dbo.t (x) OUTPUT INSERTED.id INTO @ids (id) VALUES (1);")
    assert fix_output_into_scalar(sql) == (sql, [])


def test_empty_sql_is_noop():
    assert fix_output_into_scalar("") == ("", [])


def test_executor_repairs_sql_before_executing(monkeypatch):
    """The executor runs ahead of fixer_agent, so it must repair first."""
    monkeypatch.delenv("FACTORY_SKIP_DB_EXECUTION", raising=False)
    artifact = {"create_table": "CREATE TABLE dbo.widgetTags (x INT);", "sp_action_router": BROKEN_SP}
    with patch("agents.database_executor.rules.execute_sql_on_server",
               return_value={"success": True, "details": []}) as mock_exec:
        result = merge_execution_result({"database_artifacts": json.dumps(artifact)})
    executed_sp = mock_exec.call_args.args[1]
    assert "INTO @newOrUpdatedId_out (value)" in executed_sp
    assert result["sp_action_router"] == executed_sp


def test_executor_repairs_sql_even_when_execution_is_skipped(monkeypatch):
    """With the skip flag the SQL goes to the PR: it must be the repaired one."""
    monkeypatch.setenv("FACTORY_SKIP_DB_EXECUTION", "1")
    artifact = {"create_table": "CREATE TABLE dbo.widgetTags (x INT);", "sp_action_router": BROKEN_SP}
    with patch("agents.database_executor.rules.execute_sql_on_server") as mock_exec:
        result = merge_execution_result({"database_artifacts": json.dumps(artifact)})
        mock_exec.assert_not_called()
    assert "INTO @newOrUpdatedId_out (value)" in result["sp_action_router"]


def test_fix_database_repairs_action_router_sp():
    gate = {"backend_pattern": "ACTION_ROUTER", "_module": "widgetTag"}
    artifacts, fixes = fix_database({"create_table": "CREATE TABLE t (x INT);", "sp_action_router": BROKEN_SP}, gate)
    assert any("OUTPUT INTO scalar" in f for f in fixes)
    assert "INTO @newOrUpdatedId_out (value)" in artifacts["sp_action_router"]


def test_fix_backend_applies_gate_contract_file_names():
    gate = {
        "backend_pattern": "ACTION_ROUTER",
        "_module": "widgetTag",
        "action_router": {"module_file": "modules/widgetTags.py", "route_file": "routes_/widgetTags.py"},
    }
    be = {
        "module_file": {"path": "modules/widgetTags.py", "content": "def widgetTags_sp(json_file): pass\n"},
        "route_file": {"path": "routes_/widgetTag.py", "content": "from modules.widgetTags import widgetTags_sp\n"},
    }
    fixed, fixes = fix_backend(be, gate)
    assert fixed["route_file"]["path"] == "routes_/widgetTags.py"
    assert fixed["module_file"]["path"] == "modules/widgetTags.py"
    assert fixes == ["route_file path routes_/widgetTag.py → routes_/widgetTags.py (gate contract)"]


def test_fix_backend_leaves_crud_paths_to_the_crud_rules():
    gate = {"backend_pattern": "CRUD_ONLY", "_module": "widgetTag",
            "action_router": {"route_file": "routes_/widgetTags.py"}}
    be = {"module_file": {"path": "modules/widgetTags.py", "content": ""},
          "route_file": {"path": "routes_/widgetTag.py", "content": ""}}
    fixed, _ = fix_backend(be, gate)
    assert fixed["route_file"]["path"] == "routes_/widgetTag.py"
