"""Does this module have a screen? One deterministic answer for the pipeline.

A module whose PRD asks for no list view, no detail view and gives no frontend
hints (no pageRoute, no components) is backend/data only -- e.g.
notificationAudience, a side table the push module reads. Before this, the
frontend agent generated a page for it anyway and pr_agent tried to add a menu
item to App.tsx, which blocked the PR ("IonItemDivider 'Administración' not
found", notificationAudience run 2026-11-20) -- and would have put an unused
page in the wrong app.

The decision is made here, from the PRD, never by an LLM (factory working
rule 2). The frontend stage records it as SKIPPED_FRONTEND in
frontend_artifacts; the reviewer reads that as "not applicable" (never as
missing, never as passed-by-default), and the PR tools refuse to touch the
frontend repo.
"""
from __future__ import annotations

import json
from typing import AsyncGenerator, Any

from google.adk.agents import BaseAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event, EventActions

SKIP_REASON = "PRD declares no UI: has_list_view=false, has_detail_view=false, no frontend hints"


def _as_dict(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def module_has_ui(prd_raw: Any) -> bool:
    """True unless the PRD explicitly opts out of every screen.

    Defaults follow PRDInput (has_list_view=True), so an unreadable or empty
    PRD keeps today's behaviour: the frontend is generated."""
    prd = _as_dict(prd_raw)
    if not prd:
        return True
    if prd.get("has_list_view", True) or prd.get("has_detail_view", False):
        return True
    frontend = prd.get("frontend") or {}
    return bool(frontend.get("pageRoute") or frontend.get("components"))


def skipped_frontend_artifacts() -> dict:
    return {"skipped": True, "reason": SKIP_REASON}


def is_frontend_skipped(raw: Any) -> bool:
    return _as_dict(raw).get("skipped") is True


def frontend_blocked_for(state: Any, repo: str | None = None) -> dict | None:
    """For PR tools: a refusal dict when this run has no frontend, else None.

    With `repo`, only refuses calls aimed at the frontend repo (the backend PR
    still goes through the same tools)."""
    state = state or {}
    if not is_frontend_skipped(state.get("frontend_artifacts")):
        return None
    if repo is not None and repo != state.get("GITHUB_FRONTEND_REPO"):
        return None
    return {"status": "skipped", "detail": f"frontend not generated for this module -- {SKIP_REASON}"}


class FrontendScopeStage(BaseAgent):
    """Runs the wrapped frontend stage only when the module has a UI;
    otherwise writes SKIPPED_FRONTEND without any LLM call."""

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        if module_has_ui(ctx.session.state.get("prd_raw")):
            async for event in self.sub_agents[0].run_async(ctx):
                yield event
            return
        print(f"[{self.name}] frontend skipped: {SKIP_REASON}", flush=True)
        yield Event(
            author=self.name,
            actions=EventActions(state_delta={"frontend_artifacts": json.dumps(skipped_frontend_artifacts())}),
        )
