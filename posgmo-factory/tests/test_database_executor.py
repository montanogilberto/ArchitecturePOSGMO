"""
database_executor_agent's deterministic merge logic — no LLM, no live DB
(execute_sql_on_server is mocked). See agents/database_executor/rules.py for
why this step exists: database_agent used to call execute_sql_on_server
itself as a tool taking four large SQL strings as arguments, which was
traced to its chronic MALFORMED_FUNCTION_CALL failures
(docs/experiment1-leadCapture-evaluation.md). Now database_agent only writes
SQL as text; this module executes it separately, as plain Python.
"""
import json
from unittest.mock import patch

from agents.database_executor.rules import merge_execution_result


def test_empty_database_artifacts_returns_empty():
    assert merge_execution_result({"database_artifacts": ""}) == {}
    assert merge_execution_result({"database_artifacts": "{}"}) == {}
    assert merge_execution_result({}) == {}


def test_non_crud_shape_is_left_untouched_no_execution_attempted():
    """BUSINESS_LOGIC/BLOB_UPLOAD artifacts aren't a shape the executor knows
    -- they must pass through unexecuted rather than crash or guess."""
    business_logic_artifact = {
        "create_table": "CREATE TABLE ...",
        "sp_data": "CREATE PROCEDURE sp_module_data ...",
        "sp_persist": "CREATE PROCEDURE sp_modules ...",
    }
    with patch("agents.database_executor.rules.execute_sql_on_server") as mock_exec:
        result = merge_execution_result({"database_artifacts": json.dumps(business_logic_artifact)})
        mock_exec.assert_not_called()
    assert result == business_logic_artifact
    assert "execution" not in result


def test_action_router_shape_executes_table_then_router_sp(monkeypatch):
    """ACTION_ROUTER (create_table + sp_action_router) is executed: the router
    SP takes the sp_upsert slot and the unused CRUD slots are empty."""
    monkeypatch.delenv("FACTORY_SKIP_DB_EXECUTION", raising=False)
    artifact = {"create_table": "CREATE TABLE dbo.loanPayments (x INT);",
                "sp_action_router": "CREATE OR ALTER PROCEDURE dbo.sp_loanPayments AS SELECT 1"}
    with patch("agents.database_executor.rules.execute_sql_on_server",
               return_value={"success": True, "details": []}) as mock_exec:
        result = merge_execution_result({"database_artifacts": json.dumps(artifact)})
        mock_exec.assert_called_once_with(artifact["create_table"], artifact["sp_action_router"], "", "")
    assert result["execution"] == {"success": True, "details": []}


def test_action_router_shape_respects_skip_flag(monkeypatch):
    monkeypatch.setenv("FACTORY_SKIP_DB_EXECUTION", "1")
    artifact = {"create_table": "CREATE TABLE t (x INT);", "sp_action_router": "CREATE PROCEDURE p AS SELECT 1"}
    with patch("agents.database_executor.rules.execute_sql_on_server") as mock_exec:
        result = merge_execution_result({"database_artifacts": json.dumps(artifact)})
        mock_exec.assert_not_called()
    assert result["execution"]["skipped"] is True


def test_crud_shape_executes_and_merges_result():
    artifact = {
        "create_table": "CREATE TABLE dbo.Foo (id INT);",
        "sp_upsert": "CREATE PROCEDURE sp_foos ...",
        "sp_all": "CREATE PROCEDURE sp_foos_all ...",
        "sp_one": "CREATE PROCEDURE sp_foos_one ...",
    }
    fake_result = {"success": True, "details": [{"status": "ok", "batch_preview": "CREATE TABLE..."}]}
    with patch("agents.database_executor.rules.execute_sql_on_server", return_value=fake_result) as mock_exec:
        result = merge_execution_result({"database_artifacts": json.dumps(artifact)})
        mock_exec.assert_called_once_with(
            artifact["create_table"], artifact["sp_upsert"], artifact["sp_all"], artifact["sp_one"],
        )
    assert result["execution"] == fake_result
    # Original SQL fields must survive untouched.
    for key in ("create_table", "sp_upsert", "sp_all", "sp_one"):
        assert result[key] == artifact[key]


def test_handles_markdown_fenced_json():
    artifact = {
        "create_table": "CREATE TABLE dbo.Foo (id INT);",
        "sp_upsert": "x", "sp_all": "y", "sp_one": "z",
    }
    fenced = "```json\n" + json.dumps(artifact) + "\n```"
    fake_result = {"success": True, "details": []}
    with patch("agents.database_executor.rules.execute_sql_on_server", return_value=fake_result):
        result = merge_execution_result({"database_artifacts": fenced})
    assert result["execution"] == fake_result


def test_skip_flag_never_touches_the_database(monkeypatch):
    """LOCAL_DB_* has pointed at the production DB: FACTORY_SKIP_DB_EXECUTION=1
    runs the pipeline with the SQL kept for review, never executed."""
    artifact = {"create_table": "CREATE TABLE dbo.Foo (id INT);", "sp_upsert": "CREATE PROCEDURE a",
                "sp_all": "CREATE PROCEDURE b", "sp_one": "CREATE PROCEDURE c"}
    monkeypatch.setenv("FACTORY_SKIP_DB_EXECUTION", "1")
    with patch("agents.database_executor.rules.execute_sql_on_server") as mock_exec:
        result = merge_execution_result({"database_artifacts": json.dumps(artifact)})
        mock_exec.assert_not_called()
    assert result["execution"]["skipped"] is True and result["execution"]["details"] == []
    assert result["create_table"] == artifact["create_table"]
