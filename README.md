# CashFlow Sentinel

AI-assisted financial operations intelligence platform for **Apex Logistics Pvt. Ltd.**


---

<p align="center">
  <img src="https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white" />
  <img src="https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white" />
  <img src="https://img.shields.io/badge/Pydantic-E92063?style=for-the-badge&logo=pydantic&logoColor=white" />
  <img src="https://img.shields.io/badge/SQLAlchemy-D71F00?style=for-the-badge&logo=sqlalchemy&logoColor=white" />
  <img src="https://img.shields.io/badge/SQLite-003B57?style=for-the-badge&logo=sqlite&logoColor=white" />
  <img src="https://img.shields.io/badge/PostgreSQL-4169E1?style=for-the-badge&logo=postgresql&logoColor=white" />
  <img src="https://img.shields.io/badge/React-61DAFB?style=for-the-badge&logo=react&logoColor=black" />
  <img src="https://img.shields.io/badge/TypeScript-3178C6?style=for-the-badge&logo=typescript&logoColor=white" />
  <img src="https://img.shields.io/badge/Vite-646CFF?style=for-the-badge&logo=vite&logoColor=white" />
  <img src="https://img.shields.io/badge/Tailwind_CSS-06B6D4?style=for-the-badge&logo=tailwindcss&logoColor=white" />
  <img src="https://img.shields.io/badge/Pytest-0A9EDC?style=for-the-badge&logo=pytest&logoColor=white" />
  <img src="https://img.shields.io/badge/Vitest-6E9F18?style=for-the-badge&logo=vitest&logoColor=white" />
</p>

---

> **Core Architectural Principle:**
> *"Zia recommends. Catalyst validates. Finance authorizes. Zoho executes."*

## Verified Milestone & Safety Status

- **Verified Checkpoint:** `stage-8e6b-approved` (commit `77ae6d3`), with `main` updated through commit `88e00e4`.
- **Offline Automated Verification:** **303** passing backend Pytest tests (including SQLite schema compatibility coverage) and **28** passing frontend Vitest tests, with clean `tsc -b` typechecking and a clean Vite production build. Zoho sandbox HTTP integration tests use `httpx.MockTransport` to avoid live API calls.
- **Offline vs. Live Verification:** All Zoho Books HTTP/OAuth tests run strictly offline against `httpx.MockTransport`. Live sandbox verification has **not** yet been executed and remains gated behind [docs/zoho_sandbox_jan4_verification_runbook.md](docs/zoho_sandbox_jan4_verification_runbook.md).
- **Fail-Closed Sandbox Posture:** `ZOHO_SANDBOX_ENABLED=false`, `ZOHO_SANDBOX_WRITE_ENABLED=false`, and `ZOHO_SANDBOX_ALLOWED_ACTIONS=""` by default. Live Zoho financial writes remain disabled by default.

## Architecture & Implemented Capabilities

- **Backend (`backend/`):** Python, FastAPI, Pydantic v2 (`ConfigDict(extra="forbid")`), SQLAlchemy, SQLite/PostgreSQL advisory locking, Pytest.
- **Frontend (`frontend/`):** React, TypeScript, Vite, Tailwind CSS, Vitest.
- **Zoho Books Sandbox Governance (`backend/app/integrations/zoho/`):**
  - **Stage 8E.5A:** Isolated sandbox OAuth token refresh, host-validated sandbox HTTP transport, action allowlist, and write kill-switch enforcement.
  - **Stage 8E.5B:** Governed draft credit-note execution (`POST /creditnotes`, draft-only) and read-only `UNCERTAIN` execution attempt reconciliation.
  - **Stage 8E.6A:** Read-only sandbox customer mapping sync (`GET /contacts`) with strict `page_context` pagination validation and non-fallthrough customer resolution.
  - **Stage 8E.6B:** Customer-aware, fail-closed India GST configuration readiness (`zoho_sandbox_gst_customer_code`, `zoho_sandbox_gst_treatment`, `zoho_sandbox_gst_no`, `zoho_sandbox_place_of_supply`, `zoho_sandbox_tax_id`, `zoho_sandbox_hsn_or_sac`).
- **Database Initialization (`backend/app/database/init_db.py`):** `init_db()` runs an idempotent schema compatibility check on existing `detection_results` tables to ensure `is_active` (with index `ix_detection_results_is_active`) and `resolved_at` exist without altering existing records.

### Category Findings Views (`frontend/src/pages/CategoryFindingsPage.tsx`)

The four sidebar category views wire directly to live Intelligence Engine data without placeholder lock screens:

- **Duplicate Payments:** Filtered to `RULE_1_DUPLICATE_PAYMENT`.
- **Overpayments:** Filtered to `RULE_2_OVERPAYMENT`.
- **Credit Notes:** Filtered to `RULE_6_CREDIT_NOTE_OPPORTUNITY`.
- **Invoice Disputes:** Displays a truthful empty state explaining that no standalone detection rule is currently configured (dispute-backed credit-note opportunities are evaluated in **Intelligence Engine** and **Credit Notes**).

For the three rule-backed categories, the view fetches active findings (`is_active=True` by default) from `GET /api/v1/intelligence/results`, paginates across all result pages, aggregates exact integer-paise INR exposure totals and severity breakdowns (`critical`, `high`, `medium`, `low`), and renders finding details and recommended actions.

## Project Structure

```text
CashFlow-Sentinel/
|-- backend/
|   |-- app/
|   |   |-- api/v1/          # Versioned API endpoints (auth, financials, governance, executions, zoho)
|   |   |-- core/            # Config, RBAC, security, structured error handling
|   |   |-- database/        # SQLAlchemy engine, session, DB initialization
|   |   |-- integrations/
|   |   |   +-- zoho/        # Read-only sync, sandbox OAuth/HTTP/governance, credit note & customer sync
|   |   |-- models/          # SQLAlchemy ORM models (financial, investigation, governance, execution, zoho)
|   |   |-- schemas/         # Pydantic v2 request/response schemas
|   |   |-- services/        # Intelligence, investigation, decision, approval, Catalyst, Zia, execution
|   |   +-- main.py          # FastAPI entry point
|   |-- tests/               # Pytest suite (303 offline tests)
|   |-- pytest.ini
|   +-- requirements.txt
|-- frontend/
|   |-- src/
|   |   |-- components/      # Reusable UI components
|   |   |-- layouts/         # Dashboard shell and sidebar layout
|   |   |-- pages/           # Application pages (Intelligence, Category Findings, Approvals, Validations, Zia, Zoho, Executions)
|   |   |-- services/        # Typed API client
|   |   +-- types/           # TypeScript interfaces
|   |-- tests/               # Vitest suite (28 tests)
|   +-- package.json
|-- docs/
|   |-- architecture.md
|   +-- zoho_sandbox_jan4_verification_runbook.md
|-- .env.example
|-- .gitignore
+-- README.md
```

## Quick Start & Offline Verification (Windows PowerShell)

### 1. Backend

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Health check: `GET http://127.0.0.1:8000/api/v1/health`

### 2. Frontend

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173` in your browser.

### Access Control & User Provisioning (RBAC)

Public self-registration is intentionally disabled. User accounts and role assignments are controlled by authorized administrators to preserve separation of duties.

- **`OPS_ADMIN`:** Manages user accounts and roles (`POST /api/v1/users`, `GET /api/v1/users`, status/role updates with last-admin lockout protection), runs intelligence/investigations/validations, prepares execution intents, views audit events, and triggers read-only Zoho sync; cannot approve/reject decisions or dispatch/reconcile executions.
- **`SUPPORT_AGENT`:** Read-only access across financials, intelligence, investigations, decisions, approvals, validations, Zia insights, Zoho Books previews, and execution intents.
- **`FINANCE_APPROVER`:** Approves or rejects decision recommendations, views audit events, runs validations and read-only Zoho sync, prepares execution intents, and dispatches/reconciles sandbox executions; cannot manage user accounts.

For local development, seed the fictional demo financial dataset and development user accounts from `backend/`:

```powershell
cd backend
.\.venv\Scripts\python.exe -m app.database.seed_demo
.\.venv\Scripts\python.exe -m app.database.seed_users
```

- `seed_users` refuses to run when `ENVIRONMENT=production`. It reads `DEV_OPS_ADMIN_PASSWORD`, `DEV_SUPPORT_PASSWORD`, and `DEV_APPROVER_PASSWORD` if set, or generates one-time random passwords via `secrets.token_urlsafe(12)` and prints `[CREATED] email=... role=... password=...` to `stdout`. Existing accounts are skipped (`[SKIP]`) without overwriting passwords.
- `seed_demo` is idempotent (existing demo records are preserved and skipped), and does not include an `ENVIRONMENT=production` guard, so run it only against local/development databases.
- Additional users are provisioned by an authenticated `OPS_ADMIN` via `POST /api/v1/users`.

### 3. Running Offline Tests & Builds

Backend:
```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -q
```

Frontend:
```powershell
cd frontend
npm test -- --run
npx tsc -b
npm run build
```

## Gated Sandbox Verification Runbook & Checkpoint History

[docs/zoho_sandbox_jan4_verification_runbook.md](docs/zoho_sandbox_jan4_verification_runbook.md) is a **gated sandbox verification runbook** scheduled for the January 4, 2027 Zoho One test window (not a completed live integration test). It separates read-only customer sync and five-part India GST evidence gathering from a single controlled draft credit-note execution and `UNCERTAIN` attempt reconciliation.

| Checkpoint Tag | Commit | Summary |
|---|---|---|
| `stage-8e5b-approved` | `5f361ed` | Sandbox draft credit-note execution & read-only reconciliation |
| `stage-8e6a-approved` | `32adeac` | Read-only sandbox customer mapping sync |
| `stage-8e6b-approved` | `77ae6d3` | Customer-aware India GST readiness & Jan 4 verification runbook |
