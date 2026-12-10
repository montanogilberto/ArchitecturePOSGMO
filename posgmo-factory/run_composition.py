"""
Run a composition PRD ("kind": "composition").

    python run_composition.py path/to/prd.json --check   # gate only: no LLM, writes nothing
    python run_composition.py path/to/prd.json           # generate to local_export/<module>/

Never touches the DB, GitHub or the backend checkout (read-only). Files are
written only when the review passed. `python orchestrator.py` routes here too.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from agents.composition.rules import backend_root, compute_gate, read_sources  # noqa: E402
from agents.retry import parse_json_object  # noqa: E402
from composition_schema import CompositionPRD  # noqa: E402

EXPORT_ROOT = Path(__file__).parent / "local_export"


def export(prd: CompositionPRD, artifacts: dict, review: dict, root: Path = EXPORT_ROOT) -> list[Path]:
    """Writes the reviewed files. Paths were checked against the gate's, so an
    LLM-chosen path can't escape the export folder."""
    if review.get("passed") is not True:
        return []
    written = []
    for key in ("module_file", "route_file", "tests_file"):
        path = root / prd.module / artifacts[key]["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(artifacts[key]["content"], encoding="utf-8")
        written.append(path)
    return written


async def run_composition(prd_dict: dict, check_only: bool = False) -> dict:
    prd = CompositionPRD.model_validate(prd_dict)
    root = backend_root()
    gate = compute_gate(prd, root)
    result = {"module": prd.module, "gate_result": gate, "review_result": {"passed": False, "issues": []}, "files": []}
    if check_only or gate["status"] != "APPROVED":
        return result

    from google.adk.runners import Runner
    from google.adk.sessions import InMemorySessionService
    from google.genai.types import Content, Part
    from agents.composition.agent import build_composition_agent
    from llm_usage import UsageTracker

    sessions = InMemorySessionService()
    runner = Runner(agent=build_composition_agent(), app_name="posgmo_composition", session_service=sessions)
    session = await sessions.create_session(app_name="posgmo_composition", user_id="factory", state={
        "prd_raw": json.dumps(prd.model_dump(mode="json")),
        "gate_result": json.dumps(gate),
        "composed_sources": read_sources(prd, root),
        "backend_artifacts": "{}",
        "review_result": "{}",
    })
    usage = UsageTracker()
    async for event in runner.run_async(user_id="factory", session_id=session.id, new_message=Content(
            role="user", parts=[Part(text=f"Build the {prd.module} composition.")])):
        usage.observe(event)
    state = (await sessions.get_session(app_name="posgmo_composition", user_id="factory", session_id=session.id)).state
    artifacts = parse_json_object(state.get("backend_artifacts"))
    review = parse_json_object(state.get("review_result"))
    result.update(review_result=review, llm_usage=usage.summary(),
                  files=[str(p) for p in export(prd, artifacts, review)])
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("prd_path", type=Path)
    parser.add_argument("--check", action="store_true", help="gate only: no LLM, writes nothing")
    args = parser.parse_args(argv)
    result = asyncio.run(run_composition(json.loads(args.prd_path.read_text(encoding="utf-8")), args.check))
    gate = result["gate_result"]
    print(f"gate: {gate['status']}")
    for p in gate["problems"]:
        print(f"  - {p}")
    if args.check or gate["status"] != "APPROVED":
        return 0 if gate["status"] == "APPROVED" else 1
    review = result["review_result"]
    print(f"review: {'PASSED' if review.get('passed') else 'FAILED'}")
    for i in review.get("issues", []):
        print(f"  - {i}")
    for f in result["files"]:
        print(f"  wrote {f}")
    return 0 if review.get("passed") else 1


if __name__ == "__main__":
    sys.exit(main())
