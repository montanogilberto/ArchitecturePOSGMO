"""Deterministic repair: `OUTPUT ... INTO @scalar` -> table variable.

SQL Server only accepts a TABLE variable after `OUTPUT ... INTO`. The LLM
database generator writes

    DECLARE @newOrUpdatedId INT;
    MERGE ... OUTPUT INSERTED.notificationAudienceId INTO @newOrUpdatedId;

which fails with error 1087 "Must declare the table variable" (evidence:
notificationAudience run 2026-11-20, sp_notificationAudiences). This rewrites
it to the shape SQL Server accepts:

    DECLARE @newOrUpdatedId INT;
    DECLARE @newOrUpdatedId_out TABLE (value INT);
    MERGE ... OUTPUT INSERTED.notificationAudienceId INTO @newOrUpdatedId_out (value);
    SELECT TOP 1 @newOrUpdatedId = value FROM @newOrUpdatedId_out;

Only a variable DECLAREd with a scalar type is touched; `OUTPUT ... INTO` a
real table variable is left alone. Zero LLM, pure text -> text.
"""
from __future__ import annotations

import re

_OUTPUT_INTO = re.compile(
    r"OUTPUT\s+(?P<cols>INSERTED\.\w+)\s+INTO\s+@(?P<var>\w+)(?!\w)(?!\s*\()",
    re.IGNORECASE,
)


def _scalar_declaration(sql: str, var: str) -> re.Match | None:
    """`DECLARE @var <type>` with a non-TABLE type, ending the line or at `;`/`=`."""
    return re.search(
        rf"DECLARE\s+@{re.escape(var)}\s+(?P<type>(?!TABLE\b)[A-Za-z]+(?:\s*\([^)]*\))?)[^\n;]*;?",
        sql,
        re.IGNORECASE,
    )


def fix_output_into_scalar(sql: str) -> tuple[str, list[str]]:
    """Return (sql, fixes). Unchanged sql and [] when there is nothing to fix."""
    if not sql:
        return sql, []
    fixes: list[str] = []
    while True:
        m = next(
            (m for m in _OUTPUT_INTO.finditer(sql) if _scalar_declaration(sql, m.group("var"))),
            None,
        )
        if not m:
            break
        var = m.group("var")
        out_var = f"{var}_out"
        decl = _scalar_declaration(sql, var)
        sql_type = decl.group("type").strip()
        end = sql.find(";", m.end())
        if end == -1:
            break  # no statement terminator: leave it for the reviewer

        # Back to front so earlier offsets stay valid.
        sql = (
            sql[: end + 1]
            + f"\n        SELECT TOP 1 @{var} = value FROM @{out_var};"
            + sql[end + 1 :]
        )
        sql = sql[: m.start()] + f"OUTPUT {m.group('cols')} INTO @{out_var} (value)" + sql[m.end() :]
        sql = (
            sql[: decl.end()]
            + f"\n        DECLARE @{out_var} TABLE (value {sql_type});"
            + sql[decl.end() :]
        )
        fixes.append(f"OUTPUT INTO scalar @{var} -> table variable @{out_var} (SQL Server error 1087)")
    return sql, fixes
