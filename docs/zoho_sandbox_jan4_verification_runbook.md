# Zoho Books Sandbox Verification Runbook (January 4)

## 0. Pre-Flight Security Invariants
- **Default Kill Switches:** Keep `ZOHO_SANDBOX_ENABLED=false`, `ZOHO_SANDBOX_WRITE_ENABLED=false`, and `ZOHO_SANDBOX_ALLOWED_ACTIONS=""` when idle.
- **Strict Sandbox Isolation:** Use only `ZOHO_SANDBOX_*` credentials, `ZOHO_SANDBOX_ORGANIZATION_ID`, and `ZOHO_SANDBOX_ALLOWED_HOSTS`. Never fall back to production `ZOHO_*` credentials or `ZOHO_BOOKS_ORG_ID`.
- **Repository Isolation:** Execute exclusively from the CashFlow Sentinel repository; never reuse tokens, org IDs, or scripts from any hackathon repository.
- **Draft-Only Guarantee:** All Stage 8E.5B/8E.6B executions create `is_draft=true` (`status == "draft"`) credit notes only.

---

## Step 1: Read-Only OAuth Refresh & Sandbox Customer Sync
1. Set:
   - `ZOHO_SANDBOX_ENABLED=true`
   - `ZOHO_SANDBOX_WRITE_ENABLED=false`
   - `ZOHO_SANDBOX_ALLOWED_ACTIONS=sandbox_customer_sync`
2. Trigger read-only customer sync (`FINANCE_APPROVER` or `OPS_ADMIN`):
   ```http
   POST /api/v1/integrations/zoho/books/sandbox/customers/sync
   ```
3. Verify:
   - HTTP `200`, `fetch_status == "success"`, `organization_id == ZOHO_SANDBOX_ORGANIZATION_ID`.
   - `ZohoSyncCheckpoint.last_successful_cursor` updated for `(ZOHO_SANDBOX_ORGANIZATION_ID, "customers")`.
   - Target customer has an unambiguous `ZohoExternalMapping` (`external_status == "active"`, `is_deleted_in_zoho == false`).

---

## Step 2: Five-Part Read-Only India GST & API Evidence Check
Inspect the sandbox organization and record **Source + Exact Value** for each item before enabling any write:

| Check | Item | Expected Source | Recorded Value |
|---|---|---|---|
| (a) | Organization GST configuration | Zoho Books UI / `GET /settings/preferences` (manual read-only check) | `_` |
| (b) | Target customer `gst_treatment` & `gst_no` | Zoho Books UI / `GET /contacts` response | `_` |
| (c) | Available `tax_id`s (CGST/SGST/IGST) | Zoho Books UI / `GET /settings/taxes` (manual read-only check) | `_` |
| (d) | Applicable `hsn_or_sac` codes | Zoho Books UI / Item/Service setup | `_` |
| (e) | `GET /creditnotes` pagination & `reference_number` filter | `credit_note_review` (`GET /creditnotes?reference_number=...`) | `_` |

> **Note:** `GET /creditnotes` lists credit notes and pagination metadata (`page_context`), not organization GST settings. If India-edition GST fields are required by the sandbox org, configure `ZOHO_SANDBOX_GST_CUSTOMER_CODE` plus the matching `ZOHO_SANDBOX_GST_*` values for that single target customer only.

---

## Step 3A: Single Controlled Draft Credit-Note Execution
1. Confirm Finance approval (`Stage 5B`), Catalyst `VALID` (`Stage 6`), and `READY_FOR_EXECUTION` intent (`Stage 8D`).
2. Temporarily set:
   - `ZOHO_SANDBOX_WRITE_ENABLED=true`
   - `ZOHO_SANDBOX_ALLOWED_ACTIONS=credit_note_review,create_draft_credit_note`
3. Dispatch a single execution (`FINANCE_APPROVER` only):
   ```http
   POST /api/v1/executions/dispatch
   ```
4. Verify:
   - HTTP `200`, `status == "SUCCEEDED"`, `external_reference_id` is non-empty, and remote Zoho Books credit note has `code == 0`, an auto-generated `creditnote_number`, and `status == "draft"`.
5. **Immediately revert** `ZOHO_SANDBOX_WRITE_ENABLED=false` and `ZOHO_SANDBOX_ALLOWED_ACTIONS=credit_note_review`, then confirm the draft credit note via read-only `GET /creditnotes`.

---

## Step 3B: Controlled `UNCERTAIN` Attempt Reconciliation
> **Safety Rule:** NEVER retry or manufacture a potentially successful `POST /creditnotes` call to create an `UNCERTAIN` attempt.

1. Keep `ZOHO_SANDBOX_WRITE_ENABLED=false` and `ZOHO_SANDBOX_ALLOWED_ACTIONS=credit_note_review`.
2. Using a local `UNCERTAIN` test `ExecutionAttempt` record whose `intent_id`, `amount_paise`, `currency="INR"`, and mapped `customer_id` match the already-created draft from Step 3A, run (`FINANCE_APPROVER` only):
   ```http
   POST /api/v1/executions/{attempt_id}/reconcile-sandbox
   ```
3. Verify:
   - HTTP `200`, `status == "RECONCILED_SUCCEEDED"`, and `external_reference_id` equals the draft `creditnote_id` from Step 3A.
   - `AuditEvent` recorded with operator identity and zero secrets.
4. Revert `ZOHO_SANDBOX_ENABLED=false` and `ZOHO_SANDBOX_ALLOWED_ACTIONS=""` upon completion.
