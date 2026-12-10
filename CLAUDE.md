# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Development Commands

All commands run from `posgmo-factory/`:

```bash
# Install dependencies
pip install -e ".[dev]"

# Run the full factory pipeline against a PRD file
python orchestrator.py tests/prd_supplier.json

# One-time per clone/machine: create the underscore symlinks `adk web` needs
# (ADK requires app directory names to be valid Python identifiers; this
# repo's posgmo-factory/ and prd-builder/ have hyphens, so a plain
# `adk web` from the repo root will not find them without this step)
posgmo-factory/scripts/setup_dev_ui.sh

# Launch the ADK dev UI, then select "posgmo_factory" or "prd_builder" from
# the app dropdown (NOT the hyphenated names, which cannot load)
adk web

# Refresh the knowledge files from the real repos + live DB (also runs
# automatically before every Factory run; skip with FACTORY_SKIP_KNOWLEDGE_SYNC=1)
python -m knowledge_sync            # sync + drift report (knowledge_sync/last_report.md)
python -m knowledge_sync --check    # report drift only, write nothing

# Start the MCP knowledge server (stdio transport)
python -m mcp_server.server

# Start MCP server with HTTP transport
MCP_TRANSPORT=http python -m mcp_server.server

# Run all tests
pytest

# Run a single test file
pytest tests/test_prd_schema.py -v
```

**Required env vars** (`.env` in `posgmo-factory/`):
- `GOOGLE_API_KEY` — Gemini API key for ADK agents
- `GITHUB_TOKEN`, `GITHUB_REPO_OWNER`, `GITHUB_REPO_NAME` — for PR agent
- Any Azure / Twilio credentials the target backend modules use
- `POS_FRONTEND_REPO_PATH`, `BACKEND_REPO_PATH`, `AGENTS_REPO_PATH` — local checkouts read by `knowledge_sync` (defaults in `.env.example`)

## Factory Code Architecture (`posgmo-factory/`)

The factory itself is a **Google ADK** multi-agent pipeline written in Python:

- `orchestrator.py` — CLI entry point; creates an ADK `Runner` with `InMemorySessionService`, validates the PRD via `PRDInput`, builds session state (template variable map), and streams the pipeline.
- `prd_schema.py` — Pydantic models for PRD input (`PRDInput`) and Architect output (`SpecificationJSON`). `companyId` is always injected by SPs and must never appear in PRD fields.
- `agents/agent.py` — Assembles `root_agent` as a `SequentialAgent` in pipeline order (host_architect → prd_parser → schema_analyst → architect → decision_gate → spec_reconciler → generation [database ∥ backend ∥ design_consistency] → fixer → frontend → review/fix loop → pr).
- `agents/*.py` — One file per agent; each agent reads knowledge via MCP tools before generating artifacts and writes its output to ADK session state for the next agent.
- `mcp_server/server.py` — `FastMCP` server that exposes architecture knowledge files as callable tools. Resolves paths relative to the repo root (`KNOWLEDGE_ROOT = Path(__file__).parent.parent.parent`).

**Session state keys written by agents** (consumed by downstream agents):
- `specification` — Architect output (raw JSON; see Factory working rules #2)
- `gate_result` — Decision Gate tier + constraints; `spec_reconciliation` — what spec_reconciler corrected
- `database_artifacts` — SQL DDL + SPs; `backend_artifacts` — `modules/` + `routes_/` files
- `design_brief` — patterns from real MVVM pages; `frontend_artifacts` — api/page/view/logic/css files + App.tsx patches
- `review_result` — scores + issues; `pr_result` — PR links

**Monkey-patch note:** `orchestrator.py` patches `google.genai._api_client.BaseApiClient.async_request` to redirect `gemini-2.0-flash` calls to `gemini-2.5-flash`. Do not remove this unless the ADK default model is updated.

## What This Repo Is

This is the **POS GMO AI Factory** — an autonomous software factory that generates production-ready modules (frontend, backend, SQL, stored procedures, docs, tests, PRs) for the POS GMO platform while strictly following its existing architecture. The repo contains JSON/CSV knowledge files that agents must read before generating any code.

**Canonical roadmap:** `posgmo-factory/docs/gmo-agentic-roadmap.md` — moving GMO apps from deterministic (L1) to reasoning, proactive, self-improving (L6), with the Factory performing that transformation. Inventory is the first vertical slice.

**Architecture repository (source of truth):** https://github.com/montanogilberto/ArchitecturePOSGMO

## Tech Stack

**Frontend:** Ionic React + TypeScript, Vite bundler, Capacitor (mobile), deployed to Azure Static Web Apps.  
**Backend:** FastAPI (Python), deployed to Azure App Service at `https://smartloadsbackend.azurewebsites.net`.  
**Database:** SQL Server (Azure), accessed exclusively through stored procedures in `sql_logic/*.sql`.  
**Testing:** Vitest (unit), Cypress (e2e).  
**External integrations:** Azure Computer Vision, Azure Blob Storage, Twilio (WhatsApp/SMS), MercadoLibre OAuth, eBay OAuth.

## Backend Architecture

Three-layer pipeline:

1. **Ingress** — `main.py` + `routes_/*.py`: CORS, payload normalization, route registration.
2. **Business Logic** — `modules/*.py`: third-party API calls (Azure, Twilio, MercadoLibre, eBay), JSON serialization.
3. **Persistence** — stored procedures in `sql_logic/*.sql`: all DB mutations go through SPs; routes never issue raw SQL.

**Authentication:**
- User sessions: `sp_login` (DB-backed hash verification via `/login`).
- Worker-to-worker: shared secret via `security/worker_key.py` (`Depends(require_worker_key)`).
- MercadoLibre: PKCE OAuth flow, callback at `/mercadolibre/oauth/callback`.
- eBay: OAuth client-credentials / auth-code flow via `modules/ebay_auth.py`.

## Frontend Architecture

New modules follow the **MVVM feature layout** (POSVending's own CLAUDE.md §2; reference features `finance/Expenses`, `finance/Accounting`, `admin/Employees`). Paths come from `posgmo-factory/frontend_layout.py` — the single source of truth, enforced on every spec by `spec_reconciler` and checked by the reviewer:
```
src/api/{module}Api.ts                      # fetch-based API client with TypeScript interfaces — the only place fetch() appears
src/pages/{area}/{Module}Page.tsx           # router shell: imports the CSS + View, nothing else
src/pages/{area}/{Module}/{Module}View.tsx  # JSX only — const vm = use{Module}(); Header from components/layout + usePopovers
src/pages/{area}/{Module}/{Module}Logic.ts  # hook: all state/effects/API calls; exports type {Module}VM; useIonViewWillEnter + refreshBus
src/pages/{area}/{Module}/{Module}.css
```
`area` is an existing lowercase folder under `src/pages` (admin, finance, products, …), chosen by the architect.

Route guard uses roles: `Admin`, `Manager`, `Cashier`. Public routes: `/login` only.

**UI rules (established 2026-08, loans-folder migration — see `Frontend/frontend_ui_patterns.json.json` for examples):**
1. **Ionic components for every interactive element** — never raw `<button>/<input>/<select>/<label>/<img>` or clickable `<div>`; use `IonButton/IonInput/IonSelect/IonCheckbox/IonChip/IonAvatar/IonCard button/IonItem button` (native ripple, keyboards, a11y). Structural `div/p/span` for custom layout is fine.
2. **No inline styles** — every page owns its `.css`; dynamic values via class variants + CSS custom properties. Shadow components styled with `--background`/`--color` + `::part()`.
3. **Spinner on every async action** — button-level `IonSpinner` + disabled while awaiting (reference: LoanChatPage, LoanPaymentPage).
4. **Refetch on view re-enter** — Ionic keeps pages mounted; data pages must reload in `useIonViewWillEnter`, not only on mount.
5. **`APP_ENV` flag** (`src/utils/appEnv.ts`) — dev builds show a DEV badge in the Header and register devices with `appEnv` for `env_*` Hub tags.
6. **Visual standard by `companyId`** — colors, button shape, radii and font are data per company in `Frontend/company_visual_standards.json` (MCP `get_visual_standard`), never fixed in a page:
   - Pages use theme tokens only (`var(--ion-color-*)`, `var(--app-radius-*, fallback)`, `--ion-font-family`). No literal brand hex/radius/font, no `shape="round"` on text buttons, no styling `if` on a companyId.
   - Common principles: one button shape per company, semantic colors keep one meaning and carry a label, contrast ≥ 4.5:1, no uppercase buttons.
   - No approved entry for a companyId → neutral defaults; never borrow another company's brand.
   - Runtime storage is module `companyBranding` (`posgmo-factory/tests/prd_companyBranding.json`) — PRD written, not built.
   - Overrides patterns copied from older pages; the reviewer warns on violations (`agents/reviewer/visual_standard.py`).
7. **No alert dialogs** — never `IonAlert`, `useIonAlert`, `window.alert` or `window.confirm` in new or changed UI:
   - Result, error or short message → `IonToast` (`useToast`).
   - Short confirmation (exit, delete) → `IonToast` with `buttons` and no `duration` (it stays until answered); the confirm button starts the action once, and the trigger shows a spinner while it runs (rule 3).
   - Explanation, form, or a decision with several facts (money, KYC, contracts) → its own `IonPage` (or a notice on the page where it happens).
   - Toasts are styled by meaning, never plain grey: pass `color` (`success`/`danger`/`warning`, `light` for confirmations); the look (tinted card, colored edge, icon, solid action button) lives in one global file (reference: smartloans `src/theme/toast.css`), with no `ion-toast` rules in page CSS.
   - Toasts must move to catch attention: one slow slide-in with a small bounce (~1.2 s), set once for the app via `setupIonicReact({ toastEnter })` (reference: smartloans `src/utils/toastEnterAnimation.ts`); never per page, and a plain fade under `prefers-reduced-motion`.
   - Existing alerts migrate when their screen is touched.

## Business Domains

| Domain | Backend modules |
|---|---|
| POS & Cash Operations | `cashRegister`, `tickets`, `income`, `expenses` |
| Marketplace Aggregator | `unifiedProducts`, `productMatches`, `marketplaceOrders`, `opportunities`, `sellListings` |
| IoT & Laundry Machines | `IOT` (LED status, water tanks), `vending`, `laundry`, `laundryDevices`, `maintenancePredictor`; firmware in `esp32/` |
| Inventory & Recipes | `products`; ledger is database-first (see **Inventory**), no dedicated module yet |
| WhatsApp Assistant & Follow-up | `whatsappAssistant`, `whatsappCloud`, `whatsappReservations`, `whatsappChannels`, `whatsapp`, `clientContactPreferences` |
| ERP / HR | `employees`, `contractors`, `departaments`, `projects`, `employeeProjectAssignments` |
| P2P Lending Core | `loans`, `loanOffers`, `loanProposals`, `loanChat`, `creditScore` |
| Stripe Payments, Wallets & Automated Collection | `stripe_payments`, `automatedPayments`, `walletBalance`, `onboardingReminders`, `disbursement` (legacy/dormant) |
| SPEI Banking Rail (primary money-out) | `bankAccounts`, `transfers`, `stpProvider`, `walletTransactions` |
| Push Notifications & Client Comms | `pushNotifications`, `notificationDispatch`, `notificationPush`, `notificationUsage`, `azure_notifications`, `ticket_notifications`, `contact_email` |
| KYC, Biometric Verification & Legal Recovery | `clientFaceRecognitions`, `document_intelligence`, `signatureMatching`, `geocoding`, `digitalContracts`, `legalCases` |

## AI Features

- **OCR pipeline:** `modules/scannertext.py` → Azure ComputerVisionClient → GPT normalization.
- **Symptom diagnosis:** `modules/api_gpt.py`, endpoint `/symptoms` — structures natural-language symptom input into markdown diagnostic tables.
- **ID document extraction:** `modules/document_intelligence.py`, endpoint `/ocr` → Azure AI Document Intelligence (prebuilt ID model). Tesseract.js on the frontend (`src/utils/idOcr.ts`) is a client-side fallback, not backend-orchestrated.
- **Face liveness verification:** runs entirely client-side via `@vladmandic/face-api` (`src/utils/faceLiveness.ts`, `src/components/FaceLivenessCapture.tsx`) — 4-direction challenge + blink detection. Azure Face API / Face-Liveness-With-Verify was previously used and has been fully removed from the backend; do not reintroduce it.
- **Signature matching:** `modules/signatureMatching.py` — OpenCV (cv2) contour comparison between the ID's signature crop and the contract-acceptance signature capture.

## Database Conventions

- All tables are in the `dbo` schema on SQL Server.
- Multi-tenant isolation is via `companyId` on most domain tables.
- `cashRegisterSessions` / `cashRegisterMovements` track POS session lifecycle.
- `income` + `incomeDetails` + `incomeDetailOptions` form the sales receipt hierarchy.
- `unifiedProducts` is the master catalog; `productMatches` links marketplace listings to it.
- `tickets` stores receipt blobs (Azure Blob) and tracks WhatsApp/SMS delivery status.
- **Unique keys answer one generic error.** Every SP's CATCH checks
  `IF ERROR_NUMBER() IN (2601, 2627) BEGIN EXEC dbo.sp_duplicateKeyError; RETURN; END;` first. It returns
  `{"error":"Dato duplicado","code":"DUPLICATE","field":"<column>"}` (the index's last key column, never the
  value or ERROR_MESSAGE()); the backend's `modules/duplicateKey.py` shows "<campo> ya se encuentra registrado"
  (e.g. "Este email ya se encuentra registrado"), HTTP 409. No message per index. Any SP that writes must
  have this branch; the reviewer warns when it's missing. (2026-12-09: a 2601 reached the app as 503.)
- **`clients.email` is unique per company**: `UX_clients_companyId_email` (companyId, email) WHERE email IS
  NOT NULL — the same email may exist in another company (migration
  `sql/migrations/2026-12-09_clients_email_per_company.sql` replaces the old global `UX_clients_email_not_null`).
  Email checks always filter `companyId = @companyId`.

## Inventory

`inventoryStock` (balance) + `inventoryMovements` (ledger) are the only stock; `productDetails.stockQuantity` is frozen. `sp_inventory_post` is the one write path. Triggers post sales and purchases by themselves (`trg_incomeDetails_inventory`, `trg_expenseDetails_inventory`), and `trg_incomeDetails_consumption` / `trg_incomeDetailOptions_consumption` apply recipes from `productConsumptions`, so **writing those tables has side effects** (`get_db_programmability`). Only `products.trackInventory = 1` moves. Never write `inventoryStock` directly; `sp_inventory_list` and `sp_inventory_adjust` are unused and don't fit the `@pjsonfile` shape. Remaining work: `posgmo-factory/plans/plan-2026-10-inventory.json`; design in POSVending `docs/inventory-portions-design.md`.

## IoT & Laundry Machines

ESP32 controllers with a QR reader and Nextion screen (`smartloans_backend/esp32/`, catalog in `get_firmware_catalog`) call `/laundryDevices/heartbeat`, `quote`, `balance` and `authorize`. `quote` and `balance` never charge; `authorize` charges idempotently on `deviceId + requestId` and creates a ticket with `paymentMethod` `monedero`. The client QR is `GMO1.<companyId>.<clientId>.<firma>`, HMAC-signed server-side only (`/laundryDevices/clientQr`). Firmware is already on machines, so these endpoints must stay backward compatible. `esp32/config.py` holds real keys: git-ignored, never read or copy it.

**Open:** RFC-009/010 (approved) require a separate `laundryWalletEntries` ledger; it doesn't exist yet and usage still debits `walletTransactions`.

## WhatsApp Assistant

`whatsapp_reservations` answers customers; `whatsapp_topic` and `whatsapp_insights` feed the POS dashboard. The agent is never paused; it keeps answering after a hand-off. Empty business data must reach the agent as `NO REGISTRADO`, never null (Gemini invented an address from a null in production). A 200 from Meta means accepted, not delivered.

## Payments & Money Rails (2026-08)

Two rails, direction-dependent:

- **Money IN (deposits, cuota card payments): Stripe only.** A CLABE cannot be charged (SPEI is push-only), so until STP virtual CLABEs exist all deposits are card charges (Payment Element, card + OXXO).
- **Money OUT (loan disbursement, lender withdrawal): SPEI first, Stripe Connect Transfer second.** `/payments/disburse` debits the `walletTransactions` ledger, sends to the verified CLABE (mock STP until contract), auto-reverses on failure; handlers fall back to Stripe when SPEI isn't eligible.

**Rules the factory must preserve:**
- Wallet top-ups credit the **real net**: `confirm_payment_intent` reads the charge's `balance_transaction` (fee/net); the published MX formula (3.6% + $3 MXN + IVA 16%) is preview/fallback only. The client sees paid/fee/net on the amount step, card summary, receipt, success push and comprobante email.
- `POST /stripe/payment-intents/confirm` accepts `savePaymentMethod` → persists the card used via `sp_savedPaymentMethods` (same table `/automated-payments/saved-method` reads). Standalone card-saving uses the SetupIntent flow (`/automated-payments/setup-intent` → `save-method`).
- Every succeeded charge sends a **comprobante email** (folio = `stripeTransactions.transactionId`, Stripe reference, montos, comisión) via `modules.users._send_email` in a daemon thread — best-effort, never blocks the response.
- Frontend: the Stripe Payment Element must stay **mounted during `stripe.confirmPayment()`** — switching UI steps before the charge unmounts it and throws IntegrationError (frozen "Procesando…"). Show the processing screen only after the charge succeeds.
- Pending PRD: `transactionNotification` (per-channel money-movement confirmation record, `pending→sent→confirmed` via webhook) — `posgmo-factory/tests/prd_transactionNotifications.json`.

## Push Notifications

Azure Notification Hub. Installations are tagged `user_{userId}` — **never clientId** (the backend maps clientId→userId; wrong id yields empty tags with a silent "success") — plus `env_{appEnv}` (`dev`/`prod` device flag from `src/utils/appEnv.ts`, sent by `/registerDevice`).

- Sends always fire regardless of app state. FCM payloads target Android channel `push_notifications` (the app creates it at startup — importance 5; unknown channels drop silently) and carry `data.navigationRoute` for tap deep-links.
- iOS foreground display via `capacitor.config` → `PushNotifications.presentationOptions: ['badge','sound','alert']`; Android foreground mirrors the push through `LocalNotifications` (id must be int32, not `Date.now()`).
- `NotificationDeliveries` backs the per-user in-app inbox (`/myNotifications`); the system push and the inbox are parallel channels.

## Observability

Observability is a first-class layer, not ad-hoc logging. Goal: **every user action is reconstructable** for debugging, audit, regulatory compliance, fraud investigation, support and analytics. Hand-written infra (an intentional exception to the factory pipeline — the PRD model doesn't cover middleware).

**Correlation:** `workflowId` (one per business process — registration, loan application, payment; created at the start, reused by every step) + `correlationId` (one per HTTP request, links request → response → downstream integration calls). Identity comes from client-asserted `X-User-Id`/`X-Company-Id`/`X-Client-Id` headers — fine for observability, **never** for authorization.

**Four log tables** (`dbo`, already exist — do NOT regenerate; see `smartloans_backend/sql/sp_observability.sql`):
- `workflowLogs` — business process steps under one workflowId.
- `auditLogs` — who changed what (old → new); durable path.
- `applicationLogs` — technical + SECURITY events; one row auto-emitted per request.
- `integrationLogs` — external service calls (Stripe, Azure Face, Blob, Notification Hub, email/SMS, Document Intelligence).

**Backend framework** (`smartloans_backend/observability/`): `ObservabilityMiddleware` traces every request automatically; business code uses `log_workflow_step` / `workflow_step()` ctx mgr / `log_audit` / `log_application` / `log_integration` / `timed_integration()`. A background writer batches best-effort logs; audit + SECURITY are written synchronously. All log bodies are **redacted + size-capped** (passwords, tokens, OTP, CURP, base64 images → `***`).

**Frontend** propagates the trace: a global `window.fetch` interceptor (`src/utils/observability.ts`) stamps the `X-Correlation-Id`/`X-Workflow-Id`/identity/version headers on backend calls; `ObservabilityContext` manages `startWorkflow`/`endWorkflow`.

## Customer App & New Companies

The customer-facing app (reference implementation: **menuLaundy**, companyId 1) is broken down into modules in `Frontend/customer_app_modules.json` (MCP: `get_customer_app_modules`): session, home, receipts, client_qr, reservations, points, rewards_catalog, wallet, alerts, support_chat, whatsapp, gmo_apps — each with its route, files, endpoints, tables, dependencies, per-company data and what is still hardcoded for the laundry.

**When a new company comes in:**
1. **Delivery model** — `new_company_page` (no customer app yet: new Static Web App from the same code, its own `VITE_COMPANY_ID`) or `add_module_to_existing_page` (enable another module for a company that has one). Forking the code per company needs an ADR.
2. **Modules** — pick by key and add each one's `dependsOn`.
3. **Data** — collect `companyOnboarding.requiredData` + each module's `perCompanyData` up front, so nobody has to ask again.
4. **Hardcoded values** — a module's `hardcodedToday` items (laundry prices, hours, contact, reservation services/slots, low-balance threshold) must move to backend data before a second company uses that module. Each is a PRD, never a copy of the laundry's values.
5. **Switches** — one `dbo.companyFeatures` row per enabled `CUSTOMER_APP_*` key (missing row = disabled; the backend decides, never the frontend from a companyId). Not seeded yet, and the app doesn't read them yet — that's a `companyFeature` PRD.
6. Modules with `status: pending_backend` (today: `support_chat` → `/webSupportChat`) stay hidden until their endpoint ships.

`tests/test_customer_app_modules.py` fails when the file lists an endpoint that isn't in `Backend/backend_routes.json.json` (mark not-yet-built ones `"pending": true`).

## Agent Architecture

The generation pipeline is: **PRD → Architect Agent → Specification JSON → Database Agent + Backend Agent → Frontend Agent → Reviewer Agent → Pull Request**

| Agent | Responsibility | Output |
|---|---|---|
| **Architect** | Reads PRD + knowledge files, produces spec. Never writes code. | Specification JSON (`module`, `fields`, `relationships`, `frontend`, `backend`, `database`) |
| **Database** | Generates tables, indexes, FKs, stored procedures following POS GMO patterns | `.sql` |
| **Backend** | Generates Pydantic models, schemas, FastAPI routes with full docstrings + type hints | `models/`, `schemas/`, `routes/` |
| **Frontend** | Generates API client + MVVM page (shell, View, Logic, CSS) following Ionic design system | `src/api/`, `src/pages/{area}/` |
| **Reviewer** | Validates architecture compliance, naming, security, type safety | Score JSON with issues list |

**Every feature request must be expressed as a PRD JSON before agents consume it:**
```json
{ "module": "suppliers", "description": "...", "fields": [{ "name": "supplierName", "type": "string", "required": true }] }
```

## Core Rules

1. Never invent architecture — always reuse POS GMO patterns.
2. Always read MCP knowledge files before generating code.
3. Prefer consistency over creativity; follow SOLID and Clean Architecture.
4. Never issue raw SQL from routes — all DB mutations go through stored procedures.
5. Never invent a new database architecture.
6. Every generated module must be observable (see **Observability**): instrument business logic via the `observability` package — `timed_integration()` around external-service calls, `log_audit(...)` on data mutations, and `workflow_step(...)` for multi-step flows. Never write secrets, PII, or base64 into the log tables (the redactor enforces this — don't bypass it). Do NOT regenerate the four log tables or their SPs.

## Factory working rules (learned 2026-10 — knowledge_sync / MVVM work)

1. **The real repos are the authority, not this repo's hard-coded rules.** When a prompt or reviewer rule conflicts with `Conventions/repo_conventions.json` or the code in the product repos, the product repo wins — fix the rule. (Found: reviewer required `../components/Header` long after it moved to `components/layout/Header`; design_consistency sampled pages that no longer existed, so every design brief was empty.)
2. **Enforce invariants in a deterministic stage, never only in a prompt or Pydantic model.** `SpecificationJSON`'s validator is **not** run in the pipeline — the architect's raw JSON goes straight to generation. Anything that must hold goes in `spec_reconciler`, `fixer`, or `reviewer` (zero-LLM stages).
3. **One source per convention.** Frontend paths and import lines come only from `posgmo-factory/frontend_layout.py`; never re-type them in another file.
4. **Run `knowledge_sync --check` before trusting knowledge** in a manual session; it reads whatever branch each product repo has checked out — note it if that isn't `development`.
5. **Tests must not assert facts about the live snapshot that will change** (e.g. "no reward tables" broke when rewards shipped). Use synthetic names or fixture repos.
6. **Roadmap is frozen** (`docs/gmo-agentic-roadmap.md`): no new Factory infrastructure ahead of the Inventory slice; work that the slice needs is recorded as an inventory task.
7. **This repo often has the owner's in-progress work uncommitted.** Commit with an explicit path list (`git commit -- <paths>`), never `git add -A`; leave unrelated changes and staged deletions alone.
8. **Done = full `pytest` passes** (the factory's equivalent of type-check + build), with the count reported.

## Frontend Folder Structure

```text
src/
├── api/          # {module}Api.ts — fetch-based clients with TypeScript interfaces
├── components/
├── pages/        # {area}/{Module}Page.tsx shell + {area}/{Module}/ (View, Logic, .css)
├── contexts/
├── hooks/
├── utils/
└── types/
```

## Backend Folder Structure

The actual smartloans_backend layout (this supersedes the aspirational `models/schemas/routes/services/database` layout described in the original factory README — that structure was never adopted; the real repo has used the layout below since inception):

```text
smartloans_backend/
├── main.py           # FastAPI app assembly, router registration, APScheduler startup jobs
├── databases.py      # connection() + SafeCursor (pymssql/FreeTDS wrapper, see Database Conventions)
├── modules/          # {module}.py — business logic: third-party API calls, JSON (de)serialization,
│                      # calls into sql_logic/*.sql stored procedures via @pjsonfile
├── routes_/          # {module}.py — FastAPI APIRouter definitions (ingress only, no business logic)
├── sql/              # {module}.sql or sp_{module}.sql — DDL + stored procedures (see Core Rules #4)
└── security/          # worker_key.py and other auth/shared-secret helpers
```

New modules follow: `sql/sp_{module}.sql` → `modules/{module}.py` (imports `databases.connection`, calls `EXEC [dbo].[sp_{module}] @pjsonfile = %s`) → `routes_/{module}.py` (thin `APIRouter`, no raw SQL, delegates to the module function) → registered in `main.py`.

## Architecture Files Reference

| File | Contents |
|---|---|
| `Backend/backend_architecture.json.json` | Three-layer pipeline definitions |
| `Backend/backend_routes.json.json` | All FastAPI route paths and file mappings |
| `Backend/backend_models.json.json` | Pydantic request/response models |
| `Backend/backend_schemas.json.json` | Schema validation rules |
| `Backend/backend_stored_procedures.json.json` | SP catalog |
| `Backend/backend_authentication.json.json` | Auth flows |
| `Backend/backend_ai_features.json.json` | Azure AI / GPT integrations |
| `Backend/backend_business_domains.json.json` | Domain groupings |
| `Backend/backend_prompts.json.json` | GPT prompt templates |
| `Backend/backend_database.json.json` | SQL Server connection config + connection-resilience notes (not yet exposed via an MCP tool — read directly if needed) |
| `Frontend/frontend_knowledge.json` | Architecture, modules, API/page patterns |
| `Frontend/frontend_routes.json.json` | Page routes and role guards |
| `Frontend/frontend_components.json.json` | Shared component catalog |
| `Frontend/frontend_modules.json.json` | Module-level feature breakdown |
| `Frontend/frontend_ui_patterns.json.json` | UI conventions |
| `Frontend/frontend_api_contracts.json.json` | Request/response contracts |
| `Database/structure_database.csv` + `Database/sql_relationships.json` | **Live source of truth for DB schema** — read together by the `get_database_schema` MCP tool (format: schema,table,column,type,length,nullable,pk,fk) |
| `Database/ER_Diagram.csv` | Entity relationships |
| `Backend/backend_modules.json` | Every `modules/*.py`: route files, SPs, observability, size — **generated** (`get_backend_modules`) |
| `Backend/backend_firmware.json` | ESP32 firmware files and the endpoints each calls — **generated** (`get_firmware_catalog`) |
| `Database/db_programmability.json` | Live triggers and functions — **generated** (`get_db_programmability`) |
| `Frontend/frontend_api_clients.json` | Every `src/api/*.ts` client, its functions and the backend path each calls — **generated by `knowledge_sync`** |
| `Frontend/frontend_features.json` | `src/pages/{area}/{Feature}/` folders and whether each is MVVM — **generated** |
| `Agents/agents_catalog.json` | LoanAgents_SmartLoans agents: model, tools, PROPOSE vs read-only — **generated** |
| `Frontend/customer_app_modules.json` | Customer-app modules (reference: menuLaundy) + new-company onboarding rules — **curated** (`get_customer_app_modules`); update it in the same change as the module |
| `Conventions/repo_conventions.json` | Each repo's own rule doc + a real recent reference implementation per layer (frontend MVVM feature, backend module + migration, agent) — **generated**; served inside `get_frontend_patterns` / `get_backend_patterns` and via `get_repo_conventions` |
| `smartloans_backend/sql/sp_observability.sql` + `smartloans_backend/observability/` | Observability layer — the four log tables, insert/batch SPs, and the backend middleware/logger package (see **Observability**) |

**Knowledge sync:** `posgmo-factory/knowledge_sync/` keeps the files above current. Backend routes, SPs, schema CSV, relationships, frontend routes and components are refreshed from the repos/live DB: curated fields (descriptions, tags, roles) are preserved, moved files are tracked, and removed entries are marked `"stale": true` (MCP tools filter them out) rather than deleted. Don't hand-edit the generated files — fix the extractor instead. `knowledge_sync/manifest.json` records which repo commits the knowledge reflects.

Note: `Database/sql_tables.json` exists on disk but is **not read by any MCP tool** (`structure_database.csv` is canonical instead) — do not rely on it being current.
