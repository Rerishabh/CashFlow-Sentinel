import { useCallback, useEffect, useState } from "react";
import { AlertCircle, CheckCircle2, ClipboardCheck } from "lucide-react";
import { fetchDecisions } from "../services/investigationService";
import type { SeverityLevel } from "../types/intelligence";
import type { DecisionRecommendation } from "../types/investigation";

const RISK_BADGE: Record<SeverityLevel, string> = {
  critical: "border-rose-300 bg-rose-50 text-rose-800",
  high: "border-amber-300 bg-amber-50 text-amber-800",
  medium: "border-blue-200 bg-blue-50 text-blue-700",
  low: "border-slate-200 bg-slate-100 text-slate-700",
};

function formatInrFromPaise(paise: number | null): string {
  if (paise === null) {
    return "Unverified / Unavailable";
  }
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(paise / 100);
}

export function DecisionsPage() {
  const [decisions, setDecisions] = useState<DecisionRecommendation[]>([]);
  const [actionFilter, setActionFilter] = useState<string>("");
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const loadDecisions = useCallback(async (action: string, signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const data = await fetchDecisions(
        {
          page: 1,
          page_size: 50,
          decision_status: "pending_finance_review",
          recommended_action: action || undefined,
        },
        signal,
      );
      setDecisions(data.items);
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      setError(err instanceof Error ? err.message : "Failed to load decision recommendations");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void loadDecisions(actionFilter, controller.signal);
    return () => controller.abort();
  }, [loadDecisions, actionFilter]);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-amber-200 bg-amber-50/70 px-4 py-3 text-sm text-slate-800">
        <div className="flex items-center gap-3">
          <ClipboardCheck className="h-4 w-4 shrink-0 text-amber-700" />
          <div>
            <span className="font-semibold">Pending Finance Review Only:</span> Recommendations
            below are advisory outputs from the deterministic Decision Engine. No actions are
            approved or executed automatically.
          </div>
        </div>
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

      {/* Action Filter */}
      <div className="flex flex-wrap items-center gap-1.5">
        {[
          { value: "", label: "All Recommendations" },
          { value: "payment_verification", label: "Payment Verification" },
          { value: "refund_review", label: "Refund Review" },
          { value: "payment_reconciliation", label: "Payment Reconciliation" },
          { value: "collections_review", label: "Collections Review" },
          { value: "outstanding_balance_review", label: "Balance Review" },
          { value: "credit_note_review", label: "Credit-Note Review" },
        ].map((opt) => (
          <button
            key={opt.value || "all"}
            type="button"
            onClick={() => setActionFilter(opt.value)}
            className={`rounded-lg border px-3 py-1.5 text-xs font-medium transition ${
              actionFilter === opt.value
                ? "border-indigo-300 bg-indigo-50 text-indigo-700"
                : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
            }`}
          >
            {opt.label}
          </button>
        ))}
      </div>

      {loading ? (
        <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
          Loading recommendations...
        </div>
      ) : decisions.length === 0 ? (
        <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
          No pending decision recommendations found. Run Intelligence Analysis and Investigations
          first.
        </div>
      ) : (
        <div className="space-y-4">
          {decisions.map((dec) => (
            <article
              key={dec.decision_id}
              className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs"
            >
              <div className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-100 pb-4">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="rounded-md border border-indigo-200 bg-indigo-50 px-2.5 py-0.5 text-xs font-semibold text-indigo-700 uppercase">
                      {dec.recommended_action.replace(/_/g, " ")}
                    </span>
                    <span
                      className={`rounded-md border px-2 py-0.5 text-xs font-medium uppercase ${RISK_BADGE[dec.risk_level]}`}
                    >
                      Risk: {dec.risk_level}
                    </span>
                    <span className="rounded-md border border-amber-200 bg-amber-50 px-2 py-0.5 text-xs font-semibold text-amber-800">
                      Pending Finance Review
                    </span>
                  </div>
                  <p className="mt-2 font-mono text-xs text-slate-500">
                    {dec.decision_id} • Investigation: {dec.investigation_id} • Confidence:{" "}
                    {dec.confidence}
                  </p>
                </div>

                <div className="text-right">
                  <p className="text-xs font-semibold text-slate-500 uppercase">
                    Estimated Amount
                  </p>
                  <p className="mt-0.5 text-xl font-semibold text-slate-900 tabular-nums">
                    {formatInrFromPaise(dec.estimated_amount_paise)}
                  </p>
                </div>
              </div>

              {/* 5-Part Explainability */}
              <div className="mt-4 grid grid-cols-1 gap-4 text-xs md:grid-cols-2">
                <div>
                  <p className="font-semibold text-slate-700">What was detected</p>
                  <p className="mt-1 text-slate-600">{dec.explanation.what_detected}</p>
                </div>
                <div>
                  <p className="font-semibold text-slate-700">Why recommended</p>
                  <p className="mt-1 text-slate-600">{dec.explanation.why_recommended}</p>
                </div>
                <div>
                  <p className="font-semibold text-slate-700">Missing / Insufficient Information</p>
                  <p className="mt-1 text-slate-600">{dec.explanation.missing_information}</p>
                </div>
                <div>
                  <p className="font-semibold text-slate-700">
                    Supporting Detections &amp; Evidence
                  </p>
                  <div className="mt-1 flex flex-wrap gap-1">
                    {dec.supporting_detection_ids.map((id) => (
                      <span
                        key={id}
                        className="rounded border border-indigo-200 bg-indigo-50 px-1.5 py-0.5 font-mono text-[11px] text-indigo-700"
                      >
                        {id}
                      </span>
                    ))}
                    {dec.supporting_evidence.map((ev) => (
                      <span
                        key={ev}
                        className="rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 font-mono text-[11px] text-slate-700"
                      >
                        {ev}
                      </span>
                    ))}
                  </div>
                </div>
              </div>

              <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs">
                <p className="font-semibold text-slate-700">
                  Finance Verification Checklist Before Approval
                </p>
                <ul className="mt-1.5 space-y-1 text-slate-600">
                  {dec.explanation.finance_verification_checklist.map((step, idx) => (
                    <li key={idx} className="flex items-start gap-1.5">
                      <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-indigo-600" />
                      <span>{step}</span>
                    </li>
                  ))}
                </ul>
              </div>
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
