"""Composition pipeline: generate -> deterministic review, at most 3 times.

Separate from root_agent on purpose: every stage there assumes a table
(architect, database, executor, feature registry). No PR agent here either --
output goes to local_export/ for a person to review and apply.
"""
from google.adk.agents import Agent, LoopAgent

from agents.composition.prompt import INSTRUCTION
from agents.composition.rules import MAX_ITERATIONS, run_review
from agents.deterministic_stage import DeterministicToolStage
from agents.models import CODE_MODEL
from agents.retry import RetryUntilUsable, has_backend_files, retry_notice
from agents.state_injection import with_state


def _instruction(ctx):
    base = with_state(INSTRUCTION, ["prd_raw", "gate_result", "composed_sources",
                                    "backend_artifacts", "review_result"])(ctx)
    return base + retry_notice(ctx.state, "composition_agent")


def build_composition_agent() -> LoopAgent:
    writer = Agent(
        name="composition_agent",
        description="Writes a facade over existing backend modules.",
        model=CODE_MODEL,
        instruction=_instruction,
        include_contents="none",
        tools=[],
        output_key="backend_artifacts",
    )
    return LoopAgent(
        name="composition_loop",
        max_iterations=MAX_ITERATIONS,
        sub_agents=[
            RetryUntilUsable(name="composition_stage", sub_agents=[writer],
                             output_key="backend_artifacts", is_usable=has_backend_files),
            DeterministicToolStage(name="composition_review", fn=run_review),
        ],
    )
