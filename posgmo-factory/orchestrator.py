"""
POS GMO AI Factory — Root Orchestrator

Pipeline:
    PRDInput JSON 
        → root_agent (SequentialAgent: Architect → Database → Backend → Frontend → Reviewer → PR)

Usage:
    python orchestrator.py tests/prd_supplier.json
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

from dotenv import load_dotenv


from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai.types import Content, Part

from knowledge_sync import run_before_factory
from agents import root_agent
from prd_schema import PRDInput
from composition_schema import is_composition
from pipeline_diagnostics import classify_event, summarize as summarize_diagnostics
from agent_contracts import ContractTracker, summarize as summarize_contracts
from llm_usage import UsageTracker, format_summary as format_usage
from naming import pluralize
from artifact_contracts import (
    check_backend_endpoint_completeness,
    check_backend_duplicate_error_propagation,
    check_frontend_duplicate_error_handling,
)

load_dotenv()

# ---------------------------------------------------------------------------
# Runner Configuration
# ---------------------------------------------------------------------------

_session_service = InMemorySessionService()

_runner = Runner(
    agent=root_agent,
    app_name="posgmo_factory",
    session_service=_session_service,
)


# Which env vars supply the PR Agent's target repo pair, keyed by deployment
# target. "pos" (default) preserves existing behavior exactly — POSVending /
# smartloans_backend. "commercial" routes commercial-platform modules
# (organization, projects, pricingPlan, factoryRun, factoryAccount, ...) to
# their own repos instead, so pr_agent never pushes commercial-platform code
# into the POS retail codebase. Single source of truth for this file — see
# the matching dict in agents/prd_parser/rules.py, which MUST agree with this
# one (store_prd_context runs after this and re-derives the same keys; if the
# two disagree, prd_parser_agent silently overwrites whatever target this
# function picked).
_REPO_ENV_VARS = {
    "pos": ("GITHUB_REPO_NAME", "GITHUB_BACKEND_REPO_NAME"),
    "commercial": ("GITHUB_COMMERCIAL_FRONTEND_REPO", "GITHUB_COMMERCIAL_BACKEND_REPO"),
}


def _gh_repo_slug(env_var: str) -> str:
    """Extract 'owner/repo' from a full GitHub URL or a bare slug stored in an env var."""
    raw = os.getenv(env_var, "")
    # Strip trailing .git and leading https://github.com/
    raw = raw.rstrip("/").removesuffix(".git")
    if "github.com/" in raw:
        raw = raw.split("github.com/", 1)[1]
    return raw


def _build_session_state(prd: PRDInput, target: str = "pos") -> dict[str, str]:
    """
    Build required ADK template context for agent instruction placeholders.

    target: "pos" (default) or "commercial" — selects which repo-pair env
    vars PR Agent targets. See _REPO_ENV_VARS.
    """
    module = prd.module or ""
    module_capitalized = module[:1].upper() + module[1:] if module else ""

    # Intentamos extraer un parent del PRD si existe, de lo contrario dejamos fallback vacío
    # Esto evita romper los formateadores de strings si el prompt usa {parent}
    parent_val = getattr(prd, "parent", "") or ""
    parent_capitalized = parent_val[:1].upper() + parent_val[1:] if parent_val else ""

    frontend_env, backend_env = _REPO_ENV_VARS.get(target, _REPO_ENV_VARS["pos"])
    frontend_repo = _gh_repo_slug(frontend_env)
    backend_repo  = _gh_repo_slug(backend_env)

    return {
        # Mapeos estándar del módulo
        "module": module,
        "Module": module_capitalized,
        "plural": pluralize(module),
        "id": f"{module}Id",

        # Mapeos de base de datos / tablas
        "table": pluralize(module_capitalized),
        "Table": pluralize(module_capitalized),

        # Contexto jerárquico (Solución al KeyError: 'parent')
        "parent": parent_val,
        "Parent": parent_capitalized,

        # Llaves genéricas adicionales por si otros agentes las buscan en el prompt
        "description": getattr(prd, "description", "") or "",

        # Raw PRD, guaranteed present regardless of whether prd_enricher_agent's
        # LLM call succeeds (it fails on a sizable fraction of runs — see
        # docs/experiment1-leadCapture-evaluation.md). decision_gate_agent reads
        # this directly for checks (e.g. tenant-model classification) that must
        # not depend on a flaky upstream agent to even see the PRD's own text.
        "prd_raw": json.dumps(prd.model_dump()),

        # Deployment target ("pos" | "commercial") — the single source of
        # truth downstream agents (store_prd_context) must read rather than
        # re-deriving from hardcoded env var names, or the two can drift.
        "target_repo": target,

        # GitHub repo slugs (owner/repo) derived from env vars — used by PR Agent
        "GITHUB_FRONTEND_REPO": frontend_repo,
        "GITHUB_BACKEND_REPO":  backend_repo,

        # Pipeline artifact keys — seeded as empty JSON so json.loads() never crashes
        # on a key that a previous agent hasn't written yet.
        "schema_analysis":    "{}",
        "specification":      "{}",
        "gate_result":        "{}",
        "database_artifacts": "{}",
        "backend_artifacts":  "{}",
        "frontend_artifacts": "{}",
        "design_brief":       "{}",
        "review_result":      "{}",

        # Placeholders usados como literales en instrucciones de agentes
        # (evita KeyError durante inject_session_state cuando aparezcan {col}, etc.)
        "col": "col",
        "fk_table": "fk_table",
        "fk_column": "fk_column",
        "loading": "loading",
        "error": "error",
        "BASE_URL": "BASE_URL",
        "GITHUB_REPO_OWNER": os.getenv("GITHUB_REPO_OWNER", ""),
        "GITHUB_REPO_NAME": os.getenv("GITHUB_REPO_NAME", ""),
        "GITHUB_TOKEN": os.getenv("GITHUB_TOKEN", ""),
    }


async def run_factory(prd_dict: dict, user_id: str = "factory", target: str = "pos") -> dict:
    """
    Runs the full generation pipeline for a PRD using the pre-built root_agent.

    target: "pos" (default) or "commercial" — see _build_session_state.
    """
    prd = PRDInput.model_validate(prd_dict)
    # Refresh knowledge from the real repos + live DB first, so generation
    # follows the CURRENT architecture/style (best-effort, never blocks).
    await asyncio.to_thread(run_before_factory)

    session = await _session_service.create_session(
        app_name="posgmo_factory",
        user_id=user_id,
        state=_build_session_state(prd, target=target),
    )

    message = Content(
        role="user",
        parts=[Part(text=json.dumps(prd.model_dump()))],
    )

    diagnostics: list[dict] = []
    contracts = ContractTracker()
    usage = UsageTracker()
    async for event in _runner.run_async(
        user_id=user_id,
        session_id=session.id,
        new_message=message,
    ):
        contracts.observe(event)
        usage.observe(event)
        flagged = classify_event(event)
        if flagged:
            diagnostics.append(flagged)
            print(
                f"[diagnostics] {flagged['kind']} in {flagged['agent']}: "
                f"{flagged.get('error_message') or flagged.get('error_code')}",
                flush=True,
            )
        if event.is_final_response() and event.content:
            pass

    updated = await _session_service.get_session(
        app_name="posgmo_factory",
        user_id=user_id,
        session_id=session.id,
    )
    result = dict(updated.state)
    result["pipeline_diagnostics"] = diagnostics
    result["pipeline_diagnostics_summary"] = summarize_diagnostics(diagnostics)
    result["llm_usage"] = usage.summary()
    print(format_usage(result["llm_usage"]), flush=True)

    contract_report = contracts.finalize(result)
    result["contract_report"] = contract_report
    result["contract_report_summary"] = summarize_contracts(contract_report)
    for entry in contract_report:
        if entry["verdict"] != "SATISFIED":
            print(f"[contract] {entry['verdict']} — {entry.get('detail', entry['agent'])}", flush=True)

    # Artifact contract: did backend_artifacts actually implement every custom
    # endpoint the PRD asked for? Separate question from "did backend_agent
    # execute" (contract_report above) -- see artifact_contracts.py for why
    # this needed its own check (Experiment 5: backend_agent succeeded and
    # produced valid code, but silently omitted both custom endpoints).
    be_artifact = None
    raw_be = result.get("backend_artifacts", "")
    if isinstance(raw_be, str) and raw_be.strip():
        body = raw_be.strip()
        if body.startswith("```"):
            body = "\n".join(l for l in body.splitlines() if not l.strip().startswith("```")).strip()
        try:
            be_artifact = json.loads(body)
        except json.JSONDecodeError:
            be_artifact = None
    elif isinstance(raw_be, dict):
        be_artifact = raw_be

    endpoint_completeness = check_backend_endpoint_completeness(prd.model_dump(), be_artifact)
    result["backend_endpoint_completeness"] = endpoint_completeness
    if endpoint_completeness["status"] != "SATISFIED":
        print(f"[artifact-contract] {endpoint_completeness['status']} — {endpoint_completeness['detail']}", flush=True)

    # Observable ADR-002 (duplicate_policy) behavior -- see artifact_contracts.py.
    fe_artifact = None
    raw_fe = result.get("frontend_artifacts", "")
    if isinstance(raw_fe, str) and raw_fe.strip():
        body = raw_fe.strip()
        if body.startswith("```"):
            body = "\n".join(l for l in body.splitlines() if not l.strip().startswith("```")).strip()
        try:
            fe_artifact = json.loads(body)
        except json.JSONDecodeError:
            fe_artifact = None
    elif isinstance(raw_fe, dict):
        fe_artifact = raw_fe

    # These two checks only mean something for a module that actually has a
    # duplicate_policy decision recorded (leadCapture/ADR-002's shape) --
    # running them unconditionally on every module reported a false
    # ARTIFACT_FAILURE on organization, which was never asked to implement
    # this behavior at all and has no such decision. Gate on
    # gate_result.applicable_decisions rather than assume relevance.
    has_duplicate_policy_decision = False
    raw_gate = result.get("gate_result", "")
    gate_dict = raw_gate if isinstance(raw_gate, dict) else None
    if gate_dict is None and isinstance(raw_gate, str) and raw_gate.strip():
        body = raw_gate.strip()
        if body.startswith("```"):
            body = "\n".join(l for l in body.splitlines() if not l.strip().startswith("```")).strip()
        try:
            gate_dict = json.loads(body)
        except json.JSONDecodeError:
            gate_dict = None
    if gate_dict:
        has_duplicate_policy_decision = any(
            (d.get("topic") or "").lower() == "duplicate_policy"
            for d in (gate_dict.get("applicable_decisions") or [])
        )

    if has_duplicate_policy_decision:
        backend_dup = check_backend_duplicate_error_propagation(be_artifact)
        frontend_dup = check_frontend_duplicate_error_handling(fe_artifact)
    else:
        backend_dup = {"status": "N/A", "detail": "No duplicate_policy decision recorded for this module -- nothing to check."}
        frontend_dup = {"status": "N/A", "detail": "No duplicate_policy decision recorded for this module -- nothing to check."}
    result["backend_duplicate_error_propagation"] = backend_dup
    result["frontend_duplicate_error_handling"] = frontend_dup
    for label, check in (("backend", backend_dup), ("frontend", frontend_dup)):
        if check["status"] not in ("SATISFIED", "N/A"):
            print(f"[artifact-contract] {label} duplicate-handling {check['status']} — {check['detail']}", flush=True)

    return result


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("prd_path", type=Path)
    parser.add_argument("--target", choices=sorted(_REPO_ENV_VARS), default="pos")
    parsed = parser.parse_args()

    prd_data = json.loads(parsed.prd_path.read_text(encoding="utf-8"))

    # A composition PRD has no table: it runs its own pipeline (run_composition.py).
    if is_composition(prd_data):
        import sys
        from run_composition import main as run_composition_main
        sys.exit(run_composition_main([str(parsed.prd_path)]))

    result = asyncio.run(run_factory(prd_data, target=parsed.target))

    # Save state for partial re-runs: python run_partial.py --from database --state last_state.json
    state_path = Path("last_state.json")
    state_path.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    print(f"Session state saved → {state_path}", flush=True)

    print("\n=== FACTORY RESULT ===")
    print(json.dumps(result, indent=2, default=str))