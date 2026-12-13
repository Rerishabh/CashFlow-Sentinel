import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Lock,
  Play,
  RefreshCw,
  ShieldAlert,
} from "lucide-react";
import { useAuth } from "../context/AuthContext";
import {
  dispatchSandboxExecution,
  fetchExecutionAttempts,
  fetchExecutionIntents,
  markExecutionAttemptUncertain,
  prepareExecutionIntents,
  reconcileExecutionAttempt,
} from "../services/executionService";
import type {
  ExecutionAttempt,
  ExecutionAttemptStatus,
  ExecutionIntent,
  ExecutionIntentStatus,
} from "../types/execution";

function formatInr(paise: number | null): string {
  if (paise === null) {
    return "Unverified / Unavailable (null)";
  }
  return `₹${(paise / 100).toLocaleString("en-IN", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

const INTENT_BADGE: Record<ExecutionIntentStatus, string> = {
  READY_FOR_EXECUTION: "border-emerald-200 bg-emerald-50 text-emerald-700",
  BLOCKED: "border-amber-200 bg-amber-50 text-amber-800",
  STALE_INVALIDATED: "border-rose-200 bg-rose-50 text-rose-700",
  CANCELLED: "border-slate-200 bg-slate-100 text-slate-600",
};

const ATTEMPT_BADGE: Record<ExecutionAttemptStatus, string> = {
  PENDING: "border-blue-200 bg-blue-50 text-blue-700",
  IN_PROGRESS: "border-indigo-200 bg-indigo-50 text-indigo-700",
  SUCCEEDED: "border-emerald-200 bg-emerald-50 text-emerald-700",
  FAILED: "border-rose-200 bg-rose-50 text-rose-700",
  UNCERTAIN: "border-amber-300 bg-amber-50 text-amber-900",
  RECONCILED_SUCCEEDED: "border-emerald-300 bg-emerald-50 text-emerald-800",
  RECONCILED_FAILED: "border-slate-300 bg-slate-100 text-slate-700",
};

export function ExecutionReadinessPage() {
  const { hasPermission } = useAuth();
  const canPrepare = hasPermission("prepare:execution_intents");
  const canExecute = hasPermission("execute:execution_intents");
  const canReconcile = hasPermission("reconcile:execution_intents");

  const [intents, setIntents] = useState<ExecutionIntent[]>([]);
  const [attempts, setAttempts] = useState<ExecutionAttempt[]>([]);
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [loading, setLoading] = useState<boolean>(true);
  const [running, setRunning] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const [confirmDispatch, setConfirmDispatch] = useState<ExecutionIntent | null>(null);
  const [reconcilingAttempt, setReconcilingAttempt] = useState<ExecutionAttempt | null>(null);
  const [reconcileTarget, setReconcileTarget] = useState<
    "RECONCILED_SUCCEEDED" | "RECONCILED_FAILED"
  >("RECONCILED_FAILED");
  const [reconcileNotes, setReconcileNotes] = useState<string>("");
  const [reconcileExtRef, setReconcileExtRef] = useState<string>("");

  const [markingUncertainAttempt, setMarkingUncertainAttempt] =
    useState<ExecutionAttempt | null>(null);
  const [recoveryNotes, setRecoveryNotes] = useState<string>("");
  const [evidenceReference, setEvidenceReference] = useState<string>("");
  const [recoveryExtRef, setRecoveryExtRef] = useState<string>("");

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [intentResp, attemptResp] = await Promise.all([
        fetchExecutionIntents({
          page: 1,
          page_size: 50,
          status: statusFilter || undefined,
        }),
        fetchExecutionAttempts({ page: 1, page_size: 50 }),
      ]);
      setIntents(intentResp.items);
      setAttempts(attemptResp.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load execution data.");
    } finally {
      setLoading(false);
    }
  }, [statusFilter]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const handlePrepare = async () => {
    setRunning(true);
    setError(null);
    setMessage(null);
    try {
      const res = await prepareExecutionIntents();
      setMessage(
        `Pre-flight evaluation completed: ${res.ready_count} ready, ${res.blocked_count} blocked, ${res.stale_invalidated_count} stale-invalidated.`,
      );
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to run execution preparation.");
    } finally {
      setRunning(false);
    }
  };

  const handleConfirmDispatch = async () => {
    if (!confirmDispatch) return;
    setRunning(true);
    setError(null);
    setMessage(null);
    try {
      const attempt = await dispatchSandboxExecution({
        intent_id: confirmDispatch.intent_id,
        recommendation_version: confirmDispatch.recommendation_version,
        snapshot_digest: confirmDispatch.snapshot_digest,
      });
      setMessage(
        `Sandbox dispatch ${attempt.attempt_id} finished with status ${attempt.status}.`,
      );
      setConfirmDispatch(null);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sandbox dispatch failed.");
      setConfirmDispatch(null);
      await loadData();
    } finally {
      setRunning(false);
    }
  };

  const handleSubmitReconcile = async () => {
    if (!reconcilingAttempt) return;
    if (reconcileNotes.trim().length < 3) {
      setError("Reconciliation notes (at least 3 characters) are required.");
      return;
    }
    setRunning(true);
    setError(null);
    setMessage(null);
    try {
      const updated = await reconcileExecutionAttempt(reconcilingAttempt.attempt_id, {
        target_status: reconcileTarget,
        reconciliation_notes: reconcileNotes.trim(),
        external_reference_id: reconcileExtRef.trim() || undefined,
      });
      setMessage(`Attempt ${updated.attempt_id} reconciled to ${updated.status}.`);
      setReconcilingAttempt(null);
      setReconcileNotes("");
      setReconcileExtRef("");
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Reconciliation failed.");
    } finally {
      setRunning(false);
    }
  };

  const handleSubmitMarkUncertain = async () => {
    if (!markingUncertainAttempt) return;
    if (recoveryNotes.trim().length < 5) {
      setError("Recovery notes (at least 5 characters) are required.");
      return;
    }
    if (evidenceReference.trim().length < 3) {
      setError("Supporting evidence reference (at least 3 characters) is required.");
      return;
    }
    setRunning(true);
    setError(null);
    setMessage(null);
    try {
      const updated = await markExecutionAttemptUncertain(
        markingUncertainAttempt.attempt_id,
        {
          recovery_notes: recoveryNotes.trim(),
          evidence_reference: evidenceReference.trim(),
          external_reference_id: recoveryExtRef.trim() || undefined,
        },
      );
      setMessage(
        `Attempt ${updated.attempt_id} marked UNCERTAIN for reconciliation.`,
      );
      setMarkingUncertainAttempt(null);
      setRecoveryNotes("");
      setEvidenceReference("");
      setRecoveryExtRef("");
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to mark attempt UNCERTAIN.");
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold text-slate-900">
            Execution Readiness &amp; Sandbox Ledger
          </h2>
          <p className="mt-1 text-sm text-slate-600">
            Controlled pre-flight preparation (Stage 8D) and sandbox execution ledger (Stage
            8E.4). Strictly sandbox-gated; live production writes are disabled.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <select
            aria-label="Filter by readiness status"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-medium text-slate-700"
          >
            <option value="">All Statuses</option>
            <option value="READY_FOR_EXECUTION">READY_FOR_EXECUTION</option>
            <option value="BLOCKED">BLOCKED</option>
            <option value="STALE_INVALIDATED">STALE_INVALIDATED</option>
            <option value="CANCELLED">CANCELLED</option>
          </select>

          {canPrepare && (
            <button
              type="button"
              onClick={() => void handlePrepare()}
              disabled={running}
              className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-semibold text-white shadow-xs transition hover:bg-indigo-700 disabled:opacity-60"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${running ? "animate-spin" : ""}`} />
              {running ? "Processing..." : "Run Pre-Flight Preparation"}
            </button>
          )}
        </div>
      </div>

      <div className="flex items-center gap-2 rounded-lg border border-blue-200 bg-blue-50 px-4 py-2.5 text-xs text-blue-900">
        <Lock className="h-4 w-4 shrink-0 text-blue-600" />
        <span>
          Execution requires valid Finance Approval, current Catalyst VALID outcome, matching
          version/digest confirmation binding, and sandbox mode enabled.
        </span>
      </div>

      {message && (
        <div className="flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-xs text-emerald-800">
          <CheckCircle2 className="h-4 w-4 shrink-0" />
          <span>{message}</span>
        </div>
      )}

      {error && (
        <div className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-4 py-2.5 text-xs text-rose-800">
          <AlertCircle className="h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {confirmDispatch && (
        <div
          role="dialog"
          aria-label="Confirm Sandbox Dispatch"
          className="rounded-xl border border-indigo-200 bg-indigo-50/70 p-4"
        >
          <h3 className="text-sm font-bold text-slate-900">Confirm Sandbox Dispatch</h3>
          <p className="mt-1 text-xs text-slate-700">
            Dispatching <span className="font-mono">{confirmDispatch.intent_id}</span> (
            {confirmDispatch.action_type}, {formatInr(confirmDispatch.amount_paise)}, v
            {confirmDispatch.recommendation_version}).
          </p>
          <p className="mt-1 truncate font-mono text-[11px] text-slate-500">
            Digest: {confirmDispatch.snapshot_digest}
          </p>
          <div className="mt-3 flex gap-2">
            <button
              type="button"
              onClick={() => void handleConfirmDispatch()}
              disabled={running}
              className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700"
            >
              Confirm Sandbox Dispatch
            </button>
            <button
              type="button"
              onClick={() => setConfirmDispatch(null)}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700"
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {markingUncertainAttempt && (
        <div
          role="dialog"
          aria-label="Confirm Manual Stranded Recovery"
          className="rounded-xl border border-amber-300 bg-amber-50/80 p-4"
        >
          <h3 className="text-sm font-bold text-slate-900">
            Confirm Manual Recovery to UNCERTAIN ({markingUncertainAttempt.attempt_id})
          </h3>
          <p className="mt-1 text-xs text-slate-700">
            This transitions a stranded IN_PROGRESS attempt to UNCERTAIN without retrying or
            marking it succeeded/failed.
          </p>
          <div className="mt-3 grid gap-3 sm:grid-cols-2">
            <label className="text-xs font-medium text-slate-700">
              Evidence Reference (required)
              <input
                type="text"
                aria-label="Evidence Reference"
                value={evidenceReference}
                onChange={(e) => setEvidenceReference(e.target.value)}
                placeholder="EV-RECOVERY-001"
                className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
              />
            </label>
            <label className="text-xs font-medium text-slate-700">
              Observed External Reference (optional)
              <input
                type="text"
                aria-label="Observed External Reference"
                value={recoveryExtRef}
                onChange={(e) => setRecoveryExtRef(e.target.value)}
                placeholder="ZOHO-SBX-..."
                className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
              />
            </label>
          </div>
          <label className="mt-3 block text-xs font-medium text-slate-700">
            Recovery Notes (required)
            <textarea
              aria-label="Recovery Notes"
              value={recoveryNotes}
              onChange={(e) => setRecoveryNotes(e.target.value)}
              rows={2}
              className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
            />
          </label>
          <div className="mt-3 flex gap-2">
            <button
              type="button"
              onClick={() => void handleSubmitMarkUncertain()}
              disabled={running}
              className="rounded-lg bg-amber-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-amber-800"
            >
              Confirm Mark Uncertain
            </button>
            <button
              type="button"
              onClick={() => setMarkingUncertainAttempt(null)}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700"
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {reconcilingAttempt && (
        <div
          role="dialog"
          aria-label="Reconcile Uncertain Attempt"
          className="rounded-xl border border-amber-200 bg-amber-50/70 p-4"
        >
          <h3 className="text-sm font-bold text-slate-900">
            Reconcile UNCERTAIN Attempt ({reconcilingAttempt.attempt_id})
          </h3>
          <div className="mt-3 grid gap-3 sm:grid-cols-2">
            <label className="text-xs font-medium text-slate-700">
              Resolution Status
              <select
                aria-label="Resolution Status"
                value={reconcileTarget}
                onChange={(e) =>
                  setReconcileTarget(
                    e.target.value as "RECONCILED_SUCCEEDED" | "RECONCILED_FAILED",
                  )
                }
                className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
              >
                <option value="RECONCILED_FAILED">RECONCILED_FAILED</option>
                <option value="RECONCILED_SUCCEEDED">RECONCILED_SUCCEEDED</option>
              </select>
            </label>
            <label className="text-xs font-medium text-slate-700">
              External Zoho Reference ID (optional)
              <input
                type="text"
                value={reconcileExtRef}
                onChange={(e) => setReconcileExtRef(e.target.value)}
                placeholder="ZOHO-SBX-..."
                className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
              />
            </label>
          </div>
          <label className="mt-3 block text-xs font-medium text-slate-700">
            Reconciliation Notes (required)
            <textarea
              aria-label="Reconciliation Notes"
              value={reconcileNotes}
              onChange={(e) => setReconcileNotes(e.target.value)}
              rows={2}
              className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
            />
          </label>
          <div className="mt-3 flex gap-2">
            <button
              type="button"
              onClick={() => void handleSubmitReconcile()}
              disabled={running}
              className="rounded-lg bg-amber-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-amber-800"
            >
              Submit Reconciliation
            </button>
            <button
              type="button"
              onClick={() => setReconcilingAttempt(null)}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700"
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {loading ? (
        <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
          Loading execution intents and ledger...
        </div>
      ) : (
        <>
          <section className="space-y-4">
            <h3 className="text-sm font-semibold text-slate-800">
              Execution Intents ({intents.length})
            </h3>
            {intents.length === 0 ? (
              <div className="rounded-xl border border-slate-200 bg-white p-6 text-center text-sm text-slate-500">
                No execution intents found.
              </div>
            ) : (
              intents.map((intent) => (
                <div
                  key={intent.intent_id}
                  className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-xs font-semibold text-slate-900">
                          {intent.intent_id}
                        </span>
                        <span
                          className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${INTENT_BADGE[intent.status]}`}
                        >
                          {intent.status}
                        </span>
                        <span className="rounded-md bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-700">
                          {intent.action_type}
                        </span>
                      </div>
                      <p className="mt-1 text-xs text-slate-600">
                        Decision: <span className="font-mono">{intent.decision_id}</span> (v
                        {intent.recommendation_version}) · Amount:{" "}
                        <span className="font-semibold text-slate-900">
                          {formatInr(intent.amount_paise)}
                        </span>{" "}
                        ({intent.currency})
                      </p>
                    </div>

                    <div className="flex flex-col items-end gap-2">
                      <div className="text-right text-[11px] text-slate-500">
                        <div>
                          Approval:{" "}
                          <span className="font-mono text-slate-700">
                            {intent.approval_reference ?? "None"}
                          </span>
                        </div>
                        <div>
                          Validation:{" "}
                          <span className="font-mono text-slate-700">
                            {intent.validation_id ?? "None"}
                          </span>
                        </div>
                      </div>
                      {canExecute && intent.status === "READY_FOR_EXECUTION" && (
                        <button
                          type="button"
                          onClick={() => setConfirmDispatch(intent)}
                          className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700"
                        >
                          <Play className="h-3 w-3" />
                          Dispatch Sandbox
                        </button>
                      )}
                    </div>
                  </div>

                  {intent.blocking_reasons.length > 0 && (
                    <div className="mt-3 rounded-lg border border-amber-200 bg-amber-50/70 p-3">
                      <div className="flex items-center gap-1.5 text-xs font-semibold text-amber-900">
                        <ShieldAlert className="h-3.5 w-3.5" />
                        Blocking Reasons
                      </div>
                      <ul className="mt-1.5 list-disc space-y-1 pl-5 text-xs text-amber-800">
                        {intent.blocking_reasons.map((reason, idx) => (
                          <li key={idx}>{reason}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              ))
            )}
          </section>

          <section className="space-y-4">
            <h3 className="text-sm font-semibold text-slate-800">
              Execution Ledger Attempts ({attempts.length})
            </h3>
            {attempts.length === 0 ? (
              <div className="rounded-xl border border-slate-200 bg-white p-6 text-center text-sm text-slate-500">
                No execution attempts recorded yet.
              </div>
            ) : (
              attempts.map((att) => (
                <div
                  key={att.attempt_id}
                  className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-xs font-semibold text-slate-900">
                          {att.attempt_id}
                        </span>
                        <span
                          className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${ATTEMPT_BADGE[att.status]}`}
                        >
                          {att.status}
                        </span>
                        {att.recovery_records.some(
                          (r) => r.recovery_status === "PENDING_RECONCILIATION",
                        ) && (
                          <span className="rounded-full border border-amber-300 bg-amber-100 px-2 py-0.5 text-[11px] font-semibold text-amber-900">
                            Durable Recovery Pending
                          </span>
                        )}
                      </div>
                      <p className="mt-1 text-xs text-slate-600">
                        Intent: <span className="font-mono">{att.intent_id}</span> · Amount:{" "}
                        <span className="font-semibold text-slate-900">
                          {formatInr(att.amount_paise)}
                        </span>{" "}
                        · External Ref:{" "}
                        <span className="font-mono text-slate-800">
                          {att.external_reference_id ?? "None"}
                        </span>
                      </p>
                      {att.error_message && (
                        <p className="mt-1 text-xs text-rose-700">{att.error_message}</p>
                      )}
                      {att.reconciliation_notes && (
                        <p className="mt-1 text-xs text-slate-700">
                          Reconciliation: {att.reconciliation_notes}
                        </p>
                      )}
                    </div>

                    <div className="flex flex-wrap gap-2">
                      {canReconcile && att.status === "IN_PROGRESS" && (
                        <button
                          type="button"
                          onClick={() => setMarkingUncertainAttempt(att)}
                          className="rounded-lg border border-amber-400 bg-amber-50 px-3 py-1.5 text-xs font-semibold text-amber-900 hover:bg-amber-100"
                        >
                          Mark Uncertain
                        </button>
                      )}
                      {canReconcile && att.status === "UNCERTAIN" && (
                        <button
                          type="button"
                          onClick={() => {
                            setReconcilingAttempt(att);
                            setReconcileExtRef(att.external_reference_id ?? "");
                          }}
                          className="rounded-lg bg-amber-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-amber-700"
                        >
                          Reconcile
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              ))
            )}
          </section>
        </>
      )}
    </div>
  );
}
