"""Backend/data-only modules get no frontend, no review penalty, no frontend PR.

Evidence: notificationAudience run 2026-11-20 -- a PRD with has_list_view=false,
has_detail_view=false and no frontend hints still produced a page, and pr_agent
blocked on patch_app_tsx ("IonItemDivider 'Administración' not found").
Synthetic names only (factory working rule 5). No LLM, no GitHub, no DB.
"""
import json
from types import SimpleNamespace

from agents.pr import rules as pr_rules
from agents.reviewer.rules import run_review
from agents.ui_scope import (
    frontend_blocked_for,
    is_frontend_skipped,
    module_has_ui,
    skipped_frontend_artifacts,
)

NO_UI_PRD = {"module": "widgetTag", "has_list_view": False, "has_detail_view": False, "frontend": None}
FRONT, BACK = "owner/front", "owner/back"


def _skipped_state():
    return {"frontend_artifacts": json.dumps(skipped_frontend_artifacts()),
            "GITHUB_FRONTEND_REPO": FRONT, "GITHUB_BACKEND_REPO": BACK}


# ── module_has_ui ────────────────────────────────────────────────────────────

def test_no_list_no_detail_no_hints_has_no_ui():
    assert module_has_ui(json.dumps(NO_UI_PRD)) is False


def test_list_view_default_true_keeps_ui():
    assert module_has_ui(json.dumps({"module": "widgetTag"})) is True


def test_detail_view_keeps_ui():
    assert module_has_ui({**NO_UI_PRD, "has_detail_view": True}) is True


def test_frontend_hints_keep_ui():
    assert module_has_ui({**NO_UI_PRD, "frontend": {"pageRoute": "/widget-tags"}}) is True
    assert module_has_ui({**NO_UI_PRD, "frontend": {"components": [{"name": "Step1"}]}}) is True


def test_unreadable_prd_keeps_todays_behaviour():
    assert module_has_ui("") is True
    assert module_has_ui("not json") is True


def test_only_the_explicit_marker_counts_as_skipped():
    assert is_frontend_skipped(json.dumps(skipped_frontend_artifacts())) is True
    assert is_frontend_skipped("{}") is False
    assert is_frontend_skipped("") is False


# ── PR tools ─────────────────────────────────────────────────────────────────

def test_frontend_repo_calls_are_refused_when_skipped():
    assert frontend_blocked_for(_skipped_state(), FRONT)["status"] == "skipped"


def test_backend_repo_calls_still_allowed_when_skipped():
    assert frontend_blocked_for(_skipped_state(), BACK) is None


def test_nothing_refused_when_frontend_exists():
    state = {"frontend_artifacts": json.dumps({"page_file": {"content": "x"}}), "GITHUB_FRONTEND_REPO": FRONT}
    assert frontend_blocked_for(state, FRONT) is None


def test_patch_app_tsx_refuses_without_calling_github(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("GitHub must not be called")
    monkeypatch.setattr(pr_rules.httpx, "get", boom)
    monkeypatch.setattr(pr_rules.httpx, "put", boom)
    ctx = SimpleNamespace(state=_skipped_state())
    result = pr_rules.patch_app_tsx(FRONT, "feat/widgetTag-module", "import X from './X';",
                                    "<PrivateRoute />", "<IonItem />", "Administración", tool_context=ctx)
    assert result["status"] == "skipped"


def test_github_push_file_refuses_frontend_but_not_backend(monkeypatch):
    opened = []

    class FakeClient:
        """Stands in for httpx.Client: records that GitHub would be called."""
        def __init__(self, *a, **k):
            opened.append(True)

        def __enter__(self):
            raise RuntimeError("stop before any request")

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(pr_rules.httpx, "Client", FakeClient)
    ctx = SimpleNamespace(state=_skipped_state())
    front = pr_rules.github_push_file(FRONT, "b", "src/api/x.ts", "x", "m", tool_context=ctx)
    assert front["status"] == "skipped" and opened == []
    try:
        pr_rules.github_push_file(BACK, "b", "modules/x.py", "x", "m", tool_context=ctx)
    except RuntimeError:
        pass
    assert opened == [True]  # the backend push reached the GitHub client


# ── reviewer ─────────────────────────────────────────────────────────────────

def test_reviewer_marks_skipped_frontend_not_applicable_never_missing():
    state = {
        "gate_result": json.dumps({"status": "APPROVED", "tier": "TIER_1_CATALOG"}),
        "specification": json.dumps({"module": "widgetTag"}),
        "database_artifacts": "{}",
        "backend_artifacts": "{}",
        "frontend_artifacts": json.dumps(skipped_frontend_artifacts()),
        "module": "widgetTag",
    }
    ctx = SimpleNamespace(state=state, actions=SimpleNamespace(escalate=None))
    result = run_review(ctx)
    result = json.loads(result) if isinstance(result, str) else result
    assert result["scores"]["frontend"] is None
    assert result["not_applicable"] == ["frontend"]
    assert "frontend" not in result["missing_artifacts"]
    assert not any(i["artifact"] == "frontend" for i in result["issues"])
    # database/backend are still empty here, so the run must not pass
    assert result["passed"] is False


def test_reviewer_still_reports_empty_frontend_as_missing():
    state = {
        "gate_result": json.dumps({"status": "APPROVED"}),
        "specification": json.dumps({"module": "widgetTag"}),
        "database_artifacts": "{}", "backend_artifacts": "{}", "frontend_artifacts": "{}",
        "module": "widgetTag",
    }
    ctx = SimpleNamespace(state=state, actions=SimpleNamespace(escalate=None))
    result = run_review(ctx)
    result = json.loads(result) if isinstance(result, str) else result
    assert "frontend" in result["missing_artifacts"]
    assert result.get("not_applicable") == []
