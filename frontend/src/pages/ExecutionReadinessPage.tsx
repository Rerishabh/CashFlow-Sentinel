import { useCallback, useEffect, useState } from "react";
import { AlertCircle, CheckCircle2, Lock, RefreshCw, ShieldAlert } from "lucide-react";
import { useAuth } from "../context/AuthContext";
import {
  fetchExecutionIntents,
  prepareExecutionIntents,
} from "../services/executionService";
import type { ExecutionIntent, ExecutionIntentStatus } from "../types/execution";

function formatInr(paise: number | null): string {
  if (paise === null) {
    return "Unverified / Unavailable (null)";
  }
  return `₹${(paise / 100).toLocaleString("en-IN", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

const STATUS_BADGE: Record<ExecutionIntentStatus, string> = {
  READY_FOR_EXECUTION: "border-emerald-200 bg-emerald-50 text-emerald-700",
  BLOCKED: "border-amber-200 bg-amber-50 text-amber-800",
  STALE_INVALIDATED: "border-rose-200 bg-rose-50 text-rose-700",
  CANCELLED: "border-slate-200 bg-slate-100 text-slate-600",
};

export function ExecutionReadinessPage() {
  const { hasPermission } = useAuth();
  const canPrepare = hasPermission("prepare:execution_intents");

  const [intents, setIntents] = useState<ExecutionIntent[]>([]);
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [loading, setLoading] = useState<boolean>(true);
  const [running, setRunning] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const loadIntents = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const resp = await fetchExecutionIntents({
        page: 1,
        page_size: 50,
        status: statusFilter || undefined,
      });
      setIntents(resp.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load execution intents.");
    } finally {
      setLoading(false);
    }
  }, [statusFilter]);

  useEffect(() => {
    void loadIntents();
  }, [loadIntents]);

  const handlePrepare = async () => {
    setRunning(true);
    setError(null);
    setMessage(null);
    try {
      const res = await prepareExecutionIntents();
      setMessage(
        `Pre-flight evaluation completed: ${res.ready_count} ready, ${res.blocked_count} blocked, ${res.stale_invalidated_count} stale-invalidated.`,
      );
      await loadIntents();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to run execution preparation.");
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold text-slate-900">
            Execution Readiness &amp; Preparation
          </h2>
          <p className="mt-1 text-sm text-slate-600">
            Controlled pre-flight eligibility gate (Stage 8D). No live Zoho writes or financial
            executions are permitted in this stage.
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
              {running ? "Evaluating..." : "Run Pre-Flight Preparation"}
            </button>
          )}
        </div>
      </div>

      <div className="flex items-center gap-2 rounded-lg border border-blue-200 bg-blue-50 px-4 py-2.5 text-xs text-blue-900">
        <Lock className="h-4 w-4 shrink-0 text-blue-600" />
        <span>
          Read-only preparation gate: intents require valid Finance Approval, current Catalyst
          VALID outcome, matching version/digest, and verified INR paise before Stage 8E sandbox
          execution.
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

      {loading ? (
        <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
          Loading execution-preparation intents...
        </div>
      ) : intents.length === 0 ? (
        <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
          No execution intents found.
        </div>
      ) : (
        <div className="space-y-4">
          {intents.map((intent) => (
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
                      className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${STATUS_BADGE[intent.status]}`}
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
              </div>

              <div className="mt-3 grid gap-2 rounded-lg bg-slate-50 p-3 text-[11px] text-slate-600 sm:grid-cols-2">
                <div className="truncate">
                  <span className="font-semibold text-slate-700">Snapshot Digest:</span>{" "}
                  <span className="font-mono">{intent.snapshot_digest}</span>
                </div>
                <div className="truncate">
                  <span className="font-semibold text-slate-700">Idempotency Key:</span>{" "}
                  <span className="font-mono">{intent.idempotency_key}</span>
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

              {intent.invalidation_reason && (
                <div className="mt-2 text-xs text-rose-700">
                  Invalidation reason: {intent.invalidation_reason}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
