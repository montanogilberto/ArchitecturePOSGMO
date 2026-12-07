# PROJECT_CONTEXT.md — POS GMO AI Factory (Agent_POSGMO)

> **Read this file first, once per chat.** It summarizes what has been built so you
> don't re-scan the repo. Open other files **only** when a task needs them (pointers below).
> Long-form rules live in `CLAUDE.md` (root, ~30 KB) — read only the section you need.
> Snapshot: 2026-12-03 (last commit `e4b3549` 2026-11-25 "prd new feature").

## 1. What this repo is
An **autonomous software factory** (Google ADK + Gemini, Python) that turns a **PRD JSON**
into production modules for the POS GMO platform: SQL Server tables + stored procedures,
FastAPI backend module + route, Ionic React MVVM frontend, review, and GitHub PRs.
It does **not** contain the product code — it holds *knowledge files* describing it and
generates code into the product repos:

| Product repo | What | Layer |
|---|---|---|
| `smartloans_backend` | FastAPI on Azure App Service (`smartloadsbackend.azurewebsites.net`) | `modules/`, `routes_/`, `sql/`, `security/`, `observability/`, `esp32/` |
| `POSVending` | Ionic React + TS + Vite + Capacitor (Azure Static Web Apps) | `src/api`, `src/pages/{area}/{Module}/` |
| `LoanAgents_SmartLoans` | ADK conversational agents (WhatsApp, POS support chat) | `agents/` |
| smartloans app | P2P lending client app (reference for toast/UI rules) | — |

DB: Azure SQL Server, schema `dbo`, multi-tenant by `companyId`, **all writes via SPs** (`@pjsonfile`).

## 2. Repo map (only what matters)
```
CLAUDE.md                 full rules (tech stack, domains, payments, push, observability, UI rules)
Backend/  Frontend/  Database/  Agents/  Conventions/   ← knowledge files (mostly GENERATED)
posgmo-factory/           ← the factory code (run everything from here)
  orchestrator.py           CLI: python orchestrator.py tests/prd_<module>.json
  run_partial.py            re-run from a stage: --from database|frontend|reviewer --state last_state.json
  run_local_export.py / run_pr_export_only.py / run_composition.py / run_agentic_factory.py
  agents/agent.py           pipeline assembly (root_agent)
  agents/<name>/            agent.py + prompt.py + rules.py per agent
  prd_schema.py             PRDInput / SpecificationJSON (Pydantic)
  frontend_layout.py        ONLY source of frontend paths/imports
  naming.py                 module/plural/Module naming
  mcp_server/server.py      FastMCP knowledge tools
  knowledge_sync/           refreshes knowledge files from real repos + live DB
  debate_v2/                expert-panel debate → SOLUTION_PACKAGE.md (decoupled from factory)
  ecosystem_graph/          SQL deps / backend routes / frontend calls graph
  decision_registry/        ADR-001..004 (leadCapture tenant+dupes, factoryAccount tenant, promotionRedemption)
  plans/plan-2026-10-inventory.json   current execution plan (see §6)
  tests/prd_*.json          61 PRDs (inputs) + test_*.py
  local_export/<module>/    generated artifacts per module run
  docs/gmo-agentic-roadmap.md         canonical roadmap (FROZEN 2026-09-30)
  tickets/TICKET-00{1,2}.md           bugs investigated
prd-builder/agent.py      agentic PRD builder (ADK app)
```

## 3. Pipeline (`agents/agent.py`, SequentialAgent `posgmo_factory`)
```
0 host_architect → 1 prd_parser → 2 prd_enricher → 3 schema_analyst (LIVE DB)
→ 4 architect_stage (retry) → 5 decision_gate* → 5b spec_reconciler*
→ 6 generation_stage ∥ [database, backend_stage(retry), design_consistency]
→ 6b database_executor → 7 fixer* → 8 frontend_stage (skipped if PRD has no UI)
→ 8b feature_registry* (EXEC sp_uiFeatures_register) → 9 review_fix_loop (max 3:
   reviewer* → loop_exit → review_fixer) → 10 pr_stage (hard-gated, base = development)
```
`*` = deterministic, zero-LLM. Reviewer scores 0–100, must be ≥ 90.
Session keys: `specification`, `gate_result`, `spec_reconciliation`, `database_artifacts`,
`backend_artifacts`, `design_brief`, `frontend_artifacts`, `review_result`, `pr_result`.
Note: orchestrator monkey-patches gemini-2.0-flash → gemini-2.5-flash.

## 4. MCP knowledge tools (call these instead of reading big JSONs)
get_frontend_patterns, get_api_contracts, get_ui_patterns, get_component_catalog,
get_backend_patterns, get_backend_routes, get_sp_patterns, get_repo_conventions,
get_api_clients, get_frontend_features, get_backend_modules, get_firmware_catalog,
get_db_programmability, get_agents_catalog, get_visual_standard, get_customer_app_modules,
get_db_schema, get_table_list, get_table_columns, get_relationships_for_table,
get_generation_rules, get_domain_rules, get_decisions, get_decisions_for_module.
DB schema truth = `Database/structure_database.csv` + `sql_relationships.json`
(`sql_tables.json` is stale — ignore).

## 5. Hard rules (summary — details in CLAUDE.md)
- New backend module = `sql/sp_{module}.sql` → `modules/{module}.py` (`EXEC sp_x @pjsonfile=%s`) → `routes_/{module}.py` → register in `main.py`. No raw SQL in routes.
- `companyId` never in PRD fields (SPs inject it). Module names camelCase.
- Frontend MVVM: `src/api/{module}Api.ts`, `pages/{area}/{Module}Page.tsx` (shell), `{Module}/{Module}View.tsx`, `{Module}Logic.ts`, `{Module}.css`.
- UI: Ionic components only, no inline styles, spinner on async, refetch in `useIonViewWillEnter`, theme tokens per company (`get_visual_standard`), **no alerts → IonToast** (colored, animated globally).
- Observability required: `timed_integration()`, `log_audit()`, `workflow_step()`; never log secrets/PII; don't regenerate the 4 log tables.
- Money: IN = Stripe only; OUT = SPEI first, Stripe Connect fallback. Push tags `user_{userId}` never clientId.
- Inventory: only `sp_inventory_post` writes stock; income/expense detail tables have triggers (side effects).
- WhatsApp: empty data → `NO REGISTRADO`, never null.
- Never read/copy `esp32/config.py` (real keys).

## 6. Working rules for Claude
1. Product repos win over this repo's rules → fix the rule.
2. Invariants go in deterministic stages (spec_reconciler / fixer / reviewer), not prompts.
3. Don't hand-edit generated knowledge files — fix `knowledge_sync/extractors.py`. Run `python -m knowledge_sync --check` before trusting knowledge.
4. Roadmap frozen: no new factory infra ahead of the Inventory slice.
5. Owner keeps uncommitted work here: commit with explicit paths (`git commit -- <paths>`), never `git add -A`.
6. **Done = full `pytest` passes**, report the count.
7. Tests must not assert facts about the live snapshot.

## 7. Status — what's been built
- K1–K5 knowledge groundwork DONE (Architecture RAG, Implementation RAG, PRD Builder, Full Factory Agent, Factory Experience).
- MVVM frontend generation, knowledge_sync 1.1 (modules, firmware, triggers), composition stage, ui_scope, visual-standard reviewer, action router, output_into_fix, PR gate → `development`.
- Modules generated/exported (local_export): adReferral, agent, agentCompanySetting, clientCompanyLink, clientContactPreference, companyFeature, companyPaymentAccount, customer* (EmailVerification, Guarantor, IncomeVerification, ProfileHistory, ProofDocument, VerificationEvidence), demandSignal, factoryRun/Artifact/RunUsage, locationHost, marketingAd, marketingLeadAttribution, monthClose, notificationDispatch, operationalNotice(+Template), prepaidWallet, pricingPlan, productConsumption, …
- PRDs written but not built include: companyBranding, transactionNotifications, transferEvidence (BLOCKED at gate).

**Uncommitted work (as of 2026-12-03):** `agents/reviewer/backend_security.py` + test, edits to backend/database prompts and reviewer rules, new PRDs loanPaperSignature / monthClose / platformFeeTransfer, local_export for customerEmailVerification / Guarantor / IncomeVerification / monthClose, generated customerProfileScore SP.

## 8. Current plan — Inventory slice (`plans/plan-2026-10-inventory.json`, approved 2026-11-04)
Goal: see stock, see movements, correct it, ask an agent about it.
- F1 ✅ PRD DB hints kept · F2 ✅ PRs target `development`
- F3 ⏳ add `agents` (LoanAgents_SmartLoans) as 3rd repo target · F4 ⏳ FactoryPlan Pydantic model
- T0 ⏳ write `tests/prd_inventoryMovement.json`, dry-run gate + reconciler (zero LLM)
- T1 sp_inventoryMovements → T2 backend module/route → T3 frontend MVVM (`pages/products/`, route `/inventory`) → T4 adjust/min-stock modals (roles per D2)
- T5 agent `pos_inventory_support` (READ + PROPOSE ADJUST_INVENTORY) → T6 posSupportChat topic → T7 frontend topic → T8 eval scenarios
- Open owner decisions: D4 opening physical count date, D5 minimum stock per product.

Other open items: RFC-009/010 `laundryWalletEntries` ledger not built; TICKET-002 root cause unknown.

## 9. Where to look for X (open only when needed)
| Need | File |
|---|---|
| Add/adjust an agent | `posgmo-factory/agents/<name>/{rules,prompt,agent}.py` |
| Pipeline order | `posgmo-factory/agents/agent.py` |
| PRD format | `posgmo-factory/prd_schema.py` + any `tests/prd_*.json` |
| Payments/push/observability detail | root `CLAUDE.md` sections of the same name |
| New company / customer app | `Frontend/customer_app_modules.json` + CLAUDE.md "Customer App" |
| Past decisions | `posgmo-factory/decision_registry/` |
| Run evidence | `posgmo-factory/docs/commercial-app-milestones.md` |

---
**Keep this file current:** after finishing a feature, update §7/§8 (one or two lines). Don't paste code here.
