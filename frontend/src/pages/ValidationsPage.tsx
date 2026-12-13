import { useCallback, useEffect, useState } from "react";
import { AlertCircle, Play, ShieldCheck } from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { ApiError } from "../services/apiClient";
import {
  fetchValidations,
  fetchValidationSummary,
  runCatalystValidations,
} from "../services/validationService";
import type { SeverityLevel } from "../types/intelligence";
import type {
  CatalystValidation,
  ValidationOutcome,
  ValidationSummary,
} from "../types/validation";

const OUTCOME_BADGE: Record<ValidationOutcome, string> = {
  VALID: "border-emerald-200 bg-emerald-50 text-emerald-700",
  INVALID: "border-rose-200 bg-rose-50 text-rose-700",
  NEEDS_REVIEW: "border-amber-200 bg-amber-50 text-amber-800",
};

const RISK_BADGE: Record<SeverityLevel, string> = {
  critical: "border-rose-300 bg-rose-50 text-rose-800",
  high: "border-amber-300 bg-amber-50 text-amber-800",
  medium: "border-blue-200 bg-blue-50 text-blue-700",
  low: "border-slate-200 bg-slate-100 text-slate-700",
};

function formatInrFromPaise(paise: number | null): string {
  if (paise === null) return "Unverified / Unavailable";
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(paise / 100);
}

export function ValidationsPage() {
  const { hasPermission } = useAuth();
  const canRun = hasPermission("run:validations");

  const [summary, setSummary] = useState<ValidationSummary | null>(null);
  const [validations, setValidations] = useState<CatalystValidation[]>([]);
  const [outcomeFilter, setOutcomeFilter] = useState<string>("");
  const [currentOnly, setCurrentOnly] = useState<boolean>(true);
  const [loading, setLoading] = useState<boolean>(true);
  const [running, setRunning] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const [sumData, listData] = await Promise.all([
          fetchValidationSummary(signal),
          fetchValidations(
            {
              page: 1,
              page_size: 50,
              validation_outcome: outcomeFilter || undefined,
              current_only: currentOnly,
            },
            signal,
          ),
        ]);
        setSummary(sumData);
        setValidations(listData.items);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") {
          return;
        }
        setError(err instanceof Error ? err.message : "Failed to load validations");
      } finally {
        setLoading(false);
      }
    },
    [outcomeFilter, currentOnly],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadData(controller.signal);
    return () => controller.abort();
  }, [loadData]);

  const handleRun = async () => {
    setRunning(true);
    setError(null);
    try {
      await runCatalystValidations();
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to run Catalyst validation");
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-blue-200 bg-blue-50/70 px-4 py-3 text-sm text-slate-700">
        <div className="flex items-center gap-3">
          <ShieldCheck className="h-4 w-4 shrink-0 text-indigo-600" />
          <div>
            <span className="font-semibold text-slate-900">Catalyst Validation Engine:</span>{" "}
            Deterministic cross-entity, amount, evidence, and approval-validity checks. Does
            not modify approvals or execute Zoho operations.
          </div>
        </div>

        {canRun && (
          <button
            type="button"
            onClick={() => void handleRun()}
            disabled={running}
            className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white shadow-xs transition hover:bg-indigo-700 disabled:opacity-60"
          >
            <Play className="h-4 w-4" />
            <span>{running ? "Validating..." : "Run Catalyst Validation"}</span>
          </button>
        )}
      </div>

      {error && (
        <div
          role="alert"
          className="flex items-center gap-2 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
        >
          <AlertCircle className="h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* Summary Cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-4">
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <p className="text-xs font-semibold tracking-wide text-slate-500 uppercase">
            Total Current
          </p>
          <p className="mt-2 text-2xl font-semibold text-slate-900 tabular-nums">
            {summary?.total_current ?? 0}
          </p>
        </div>
        <div className="rounded-xl border border-emerald-200 bg-white p-5 shadow-xs">
          <p className="text-xs font-semibold tracking-wide text-emerald-700 uppercase">VALID</p>
          <p className="mt-2 text-2xl font-semibold text-emerald-700 tabular-nums">
            {summary?.by_outcome.VALID ?? 0}
          </p>
        </div>
        <div className="rounded-xl border border-amber-200 bg-white p-5 shadow-xs">
          <p className="text-xs font-semibold tracking-wide text-amber-700 uppercase">
            NEEDS_REVIEW
          </p>
          <p className="mt-2 text-2xl font-semibold text-amber-700 tabular-nums">
            {summary?.by_outcome.NEEDS_REVIEW ?? 0}
          </p>
        </div>
        <div className="rounded-xl border border-rose-200 bg-white p-5 shadow-xs">
          <p className="text-xs font-semibold tracking-wide text-rose-700 uppercase">INVALID</p>
          <p className="mt-2 text-2xl font-semibold text-rose-700 tabular-nums">
            {summary?.by_outcome.INVALID ?? 0}
          </p>
        </div>
      </div>

      {/* Results Table */}
      <section className="rounded-xl border border-slate-200 bg-white shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-4">
          <h2 className="text-base font-semibold text-slate-900">Validation Results</h2>

          <div className="flex flex-wrap items-center gap-2">
            {["", "VALID", "NEEDS_REVIEW", "INVALID"].map((opt) => (
              <button
                key={opt || "all"}
                type="button"
                onClick={() => setOutcomeFilter(opt)}
                className={`rounded-lg border px-2.5 py-1 text-xs font-medium transition ${
                  outcomeFilter === opt
                    ? "border-indigo-300 bg-indigo-50 text-indigo-700"
                    : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                }`}
              >
                {opt || "All Outcomes"}
              </button>
            ))}

            <label className="ml-2 flex items-center gap-1.5 text-xs text-slate-600">
              <input
                type="checkbox"
                checked={!currentOnly}
                onChange={(e) => setCurrentOnly(!e.target.checked)}
              />
              <span>Include History</span>
            </label>
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
            <thead className="bg-slate-50/80 text-xs font-semibold tracking-wide text-slate-500 uppercase">
              <tr>
                <th className="px-5 py-3">Validation / Decision</th>
                <th className="px-5 py-3">Catalyst Outcome</th>
                <th className="px-5 py-3">Finance Approval Status</th>
                <th className="px-5 py-3">Risk</th>
                <th className="px-5 py-3 text-right">Amount</th>
                <th className="px-5 py-3">Findings &amp; Evidence</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 bg-white">
              {loading ? (
                <tr>
                  <td colSpan={6} className="px-5 py-8 text-center text-slate-500">
                    Loading validations...
                  </td>
                </tr>
              ) : validations.length === 0 ? (
                <tr>
                  <td colSpan={6} className="px-5 py-8 text-center text-slate-500">
                    No validation results found. Click{" "}
                    <strong>Run Catalyst Validation</strong>.
                  </td>
                </tr>
              ) : (
                validations.map((val) => (
                  <tr key={val.validation_id} className="align-top hover:bg-blue-50/20">
                    <td className="px-5 py-3.5 font-mono text-xs">
                      <div className="font-semibold text-slate-900">{val.validation_id}</div>
                      <div className="mt-0.5 text-[11px] text-slate-500">
                        {val.decision_id} (v{val.recommendation_version})
                      </div>
                      {val.is_stale && (
                        <span className="mt-1 inline-block rounded border border-amber-300 bg-amber-50 px-1.5 py-0.5 text-[10px] font-semibold text-amber-800">
                          Stale Snapshot
                        </span>
                      )}
                    </td>
                    <td className="px-5 py-3.5">
                      <span
                        className={`inline-flex rounded-md border px-2 py-0.5 text-xs font-semibold ${OUTCOME_BADGE[val.validation_outcome]}`}
                      >
                        {val.validation_outcome}
                      </span>
                    </td>
                    <td className="px-5 py-3.5 text-xs">
                      <div className="font-semibold text-slate-800">
                        {val.finance_authorized ? "Finance Authorized" : "Not Authorized"}
                      </div>
                      <div className="text-[11px] text-slate-500">
                        Status: {val.decision_status}
                      </div>
                    </td>
                    <td className="px-5 py-3.5">
                      <span
                        className={`inline-flex rounded-md border px-2 py-0.5 text-xs font-medium uppercase ${RISK_BADGE[val.risk_level]}`}
                      >
                        {val.risk_level}
                      </span>
                    </td>
                    <td className="px-5 py-3.5 text-right text-xs font-semibold text-slate-900 tabular-nums">
                      {formatInrFromPaise(val.validated_amount_paise)}
                    </td>
                    <td className="max-w-md px-5 py-3.5 text-xs text-slate-700">
                      <ul className="list-disc space-y-0.5 pl-4">
                        {val.findings.map((f, idx) => (
                          <li key={idx}>{f}</li>
                        ))}
                      </ul>
                      {val.missing_items.length > 0 && (
                        <p className="mt-1 text-amber-800">
                          Missing: {val.missing_items.join("; ")}
                        </p>
                      )}
                      {val.supporting_evidence.length > 0 && (
                        <div className="mt-1.5 flex flex-wrap gap-1">
                          {val.supporting_evidence.map((ev) => (
                            <span
                              key={ev}
                              className="rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 font-mono text-[11px]"
                            >
                              {ev}
                            </span>
                          ))}
                        </div>
                      )}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
