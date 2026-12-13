import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  ClipboardCheck,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { ApiError } from "../services/apiClient";
import {
  approveDecision,
  fetchApprovals,
  rejectDecision,
} from "../services/governanceService";
import {
  fetchDecisions,
  fetchInvestigations,
} from "../services/investigationService";
import type { FinanceApproval } from "../types/governance";
import type {
  DecisionRecommendation,
  Investigation,
} from "../types/investigation";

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

function getApprovalDisplayStatus(
  decision: DecisionRecommendation,
  approvalsForDecision: FinanceApproval[],
): { label: string; badgeClass: string } {
  const latestActive = approvalsForDecision.find((a) => a.status === "active");
  if (latestActive) {
    if (latestActive.outcome === "approved") {
      if (latestActive.is_stale) {
        return {
          label: "Stale Approval",
          badgeClass: "border-amber-300 bg-amber-50 text-amber-800",
        };
      }
      if (latestActive.is_valid) {
        return {
          label: "Active & Valid",
          badgeClass: "border-emerald-200 bg-emerald-50 text-emerald-700",
        };
      }
      return {
        label: "Invalidated",
        badgeClass: "border-rose-200 bg-rose-50 text-rose-700",
      };
    }
    return {
      label: "Rejected",
      badgeClass: "border-rose-200 bg-rose-50 text-rose-800",
    };
  }

  if (approvalsForDecision.some((a) => a.status === "invalidated")) {
    if (decision.decision_status === "pending_finance_review") {
      return {
        label: "Pending Review (Prior Invalidated)",
        badgeClass: "border-amber-200 bg-amber-50 text-amber-800",
      };
    }
  }

  if (decision.decision_status === "superseded") {
    return {
      label: "Superseded",
      badgeClass: "border-slate-200 bg-slate-100 text-slate-600",
    };
  }

  return {
    label: "Pending Finance Review",
    badgeClass: "border-indigo-200 bg-indigo-50 text-indigo-700",
  };
}

export function ApprovalsPage() {
  const { hasPermission } = useAuth();
  const canApprove = hasPermission("approve:decisions");
  const canReject = hasPermission("reject:decisions");

  const [decisions, setDecisions] = useState<DecisionRecommendation[]>([]);
  const [investigationsById, setInvestigationsById] = useState<
    Record<string, Investigation>
  >({});
  const [approvals, setApprovals] = useState<FinanceApproval[]>([]);
  const [selectedDecision, setSelectedDecision] =
    useState<DecisionRecommendation | null>(null);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);

  // Modal state
  const [confirmMode, setConfirmMode] = useState<"approve" | "reject" | null>(null);
  const [reasonInput, setReasonInput] = useState("");
  const [validationError, setValidationError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const loadData = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const [decData, invData, aprData] = await Promise.all([
        fetchDecisions({ page: 1, page_size: 100 }, signal),
        fetchInvestigations({ page: 1, page_size: 100 }, signal),
        fetchApprovals({ page: 1, page_size: 100 }, signal),
      ]);
      const invMap: Record<string, Investigation> = {};
      for (const inv of invData.items) {
        invMap[inv.investigation_id] = inv;
      }
      setInvestigationsById(invMap);
      setDecisions(decData.items);
      setApprovals(aprData.items);
      setSelectedDecision((prev) =>
        prev
          ? decData.items.find((d) => d.decision_id === prev.decision_id) ??
            decData.items[0] ??
            null
          : decData.items[0] ?? null,
      );
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      setError(err instanceof Error ? err.message : "Failed to load Finance approvals");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void loadData(controller.signal);
    return () => controller.abort();
  }, [loadData]);

  const openModal = (mode: "approve" | "reject") => {
    setConfirmMode(mode);
    setReasonInput("");
    setValidationError(null);
    setError(null);
    setFeedback(null);
  };

  const handleConfirmSubmit = async () => {
    if (!selectedDecision || !confirmMode) return;
    setValidationError(null);
    setError(null);

    if (confirmMode === "reject" && !reasonInput.trim()) {
      setValidationError("A non-empty rejection reason is required.");
      return;
    }

    setSubmitting(true);
    try {
      if (confirmMode === "approve") {
        const res = await approveDecision(selectedDecision.decision_id, {
          expected_version: selectedDecision.recommendation_version,
          expected_snapshot_digest: selectedDecision.snapshot_digest,
          reason: reasonInput.trim() || undefined,
        });
        setFeedback(
          `Approved ${res.decision_id} (v${res.recommendation_version}) — Ref: ${res.approval_reference}`,
        );
      } else {
        const res = await rejectDecision(selectedDecision.decision_id, {
          expected_version: selectedDecision.recommendation_version,
          expected_snapshot_digest: selectedDecision.snapshot_digest,
          reason: reasonInput.trim(),
        });
        setFeedback(
          `Rejected ${res.decision_id} (v${res.recommendation_version}) — Ref: ${res.approval_reference}`,
        );
      }
      setConfirmMode(null);
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Authorization submission failed");
      setConfirmMode(null);
    } finally {
      setSubmitting(false);
    }
  };

  const selectedApprovals = selectedDecision
    ? approvals.filter((a) => a.decision_id === selectedDecision.decision_id)
    : [];
  const selectedInv = selectedDecision
    ? investigationsById[selectedDecision.investigation_id]
    : undefined;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-blue-200 bg-blue-50/70 px-4 py-3 text-sm text-slate-700">
        <div className="flex items-center gap-3">
          <ShieldCheck className="h-4 w-4 shrink-0 text-indigo-600" />
          <div>
            <span className="font-semibold text-slate-900">Finance Authorization Gate:</span>{" "}
            {canApprove
              ? "You are authorized as FINANCE_APPROVER to approve or reject pending recommendations. No Zoho execution occurs in Stage 5B.2."
              : "Read-only view. Only active FINANCE_APPROVER users can approve or reject recommendations."}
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

      {feedback && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800">
          {feedback}
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
        {/* Decisions List */}
        <section className="rounded-xl border border-slate-200 bg-white shadow-xs xl:col-span-2">
          <div className="border-b border-slate-200 px-5 py-4">
            <h2 className="text-base font-semibold text-slate-900">
              Recommendations &amp; Approval Queue
            </h2>
          </div>

          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
              <thead className="bg-slate-50/80 text-xs font-semibold tracking-wide text-slate-500 uppercase">
                <tr>
                  <th className="px-5 py-3">Decision / Action</th>
                  <th className="px-5 py-3">Customer / Invoice</th>
                  <th className="px-5 py-3 text-right">Amount</th>
                  <th className="px-5 py-3">Ver</th>
                  <th className="px-5 py-3">Approval Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 bg-white">
                {loading ? (
                  <tr>
                    <td colSpan={5} className="px-5 py-8 text-center text-slate-500">
                      Loading recommendations...
                    </td>
                  </tr>
                ) : decisions.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="px-5 py-8 text-center text-slate-500">
                      No decision recommendations found.
                    </td>
                  </tr>
                ) : (
                  decisions.map((dec) => {
                    const decApprovals = approvals.filter(
                      (a) => a.decision_id === dec.decision_id,
                    );
                    const statusMeta = getApprovalDisplayStatus(dec, decApprovals);
                    const inv = investigationsById[dec.investigation_id];
                    const isSelected = selectedDecision?.decision_id === dec.decision_id;

                    return (
                      <tr
                        key={dec.decision_id}
                        onClick={() => setSelectedDecision(dec)}
                        className={`cursor-pointer transition ${
                          isSelected ? "bg-indigo-50/50" : "hover:bg-blue-50/30"
                        }`}
                      >
                        <td className="px-5 py-3.5">
                          <div className="font-semibold text-slate-900 uppercase">
                            {dec.recommended_action.replace(/_/g, " ")}
                          </div>
                          <div className="mt-0.5 font-mono text-[11px] text-slate-500">
                            {dec.decision_id}
                          </div>
                        </td>
                        <td className="px-5 py-3.5 text-xs text-slate-700">
                          <div className="font-medium">
                            {inv?.customer_reference ?? "Unmatched"}
                          </div>
                          <div className="font-mono text-[11px] text-slate-500">
                            {inv?.invoice_references.join(", ") || "No Invoice"}
                          </div>
                        </td>
                        <td className="px-5 py-3.5 text-right font-semibold text-slate-900 tabular-nums">
                          {formatInrFromPaise(dec.estimated_amount_paise)}
                        </td>
                        <td className="px-5 py-3.5 font-mono text-xs text-slate-600">
                          v{dec.recommendation_version}
                        </td>
                        <td className="px-5 py-3.5">
                          <span
                            className={`inline-flex rounded-md border px-2 py-0.5 text-xs font-medium ${statusMeta.badgeClass}`}
                          >
                            {statusMeta.label}
                          </span>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </section>

        {/* Decision Detail & Actions */}
        <aside className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <div className="flex items-center gap-2">
            <ClipboardCheck className="h-4 w-4 text-indigo-600" />
            <h2 className="text-base font-semibold text-slate-900">Decision Detail</h2>
          </div>

          {!selectedDecision ? (
            <p className="mt-4 text-sm text-slate-500">
              Select a recommendation to review its explanation, snapshot, and approval history.
            </p>
          ) : (
            <div className="mt-4 space-y-4 text-xs">
              <div>
                <p className="font-semibold text-slate-500 uppercase">Decision ID</p>
                <p className="mt-0.5 font-mono font-semibold text-slate-900">
                  {selectedDecision.decision_id}
                </p>
                <p className="mt-1 text-slate-600">
                  Customer: <strong>{selectedInv?.customer_reference ?? "Unmatched"}</strong> •
                  Invoice:{" "}
                  <strong>{selectedInv?.invoice_references.join(", ") || "None"}</strong>
                </p>
              </div>

              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                <p className="font-semibold text-slate-700">
                  {selectedDecision.recommended_action.replace(/_/g, " ").toUpperCase()}
                </p>
                <p className="mt-1 text-lg font-semibold text-slate-900 tabular-nums">
                  {formatInrFromPaise(selectedDecision.estimated_amount_paise)}
                </p>
                <p className="mt-1 font-mono text-[10px] break-all text-slate-500">
                  v{selectedDecision.recommendation_version} • Digest:{" "}
                  {selectedDecision.snapshot_digest}
                </p>
              </div>

              <div>
                <p className="font-semibold text-slate-700">What was detected</p>
                <p className="mt-0.5 text-slate-600">
                  {selectedDecision.explanation.what_detected}
                </p>
              </div>

              <div>
                <p className="font-semibold text-slate-700">Why recommended</p>
                <p className="mt-0.5 text-slate-600">
                  {selectedDecision.explanation.why_recommended}
                </p>
              </div>

              <div>
                <p className="font-semibold text-slate-700">Missing information</p>
                <p className="mt-0.5 text-slate-600">
                  {selectedDecision.explanation.missing_information}
                </p>
              </div>

              <div>
                <p className="font-semibold text-slate-700">
                  Supporting Detections &amp; Evidence
                </p>
                <div className="mt-1 flex flex-wrap gap-1">
                  {selectedDecision.supporting_detection_ids.map((id) => (
                    <span
                      key={id}
                      className="rounded border border-indigo-200 bg-indigo-50 px-1.5 py-0.5 font-mono text-[11px] text-indigo-700"
                    >
                      {id}
                    </span>
                  ))}
                  {selectedDecision.supporting_evidence.map((ev) => (
                    <span
                      key={ev}
                      className="rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 font-mono text-[11px] text-slate-700"
                    >
                      {ev}
                    </span>
                  ))}
                </div>
              </div>

              <div>
                <p className="font-semibold text-slate-700">Finance Verification Checklist</p>
                <ul className="mt-1 space-y-1 text-slate-600">
                  {selectedDecision.explanation.finance_verification_checklist.map((step, i) => (
                    <li key={i} className="flex items-start gap-1.5">
                      <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-indigo-600" />
                      <span>{step}</span>
                    </li>
                  ))}
                </ul>
              </div>

              {/* Action Buttons (FINANCE_APPROVER only, pending_finance_review only) */}
              {selectedDecision.decision_status === "pending_finance_review" &&
                (canApprove || canReject) && (
                  <div className="flex gap-2 border-t border-slate-200 pt-3">
                    {canApprove && (
                      <button
                        type="button"
                        onClick={() => openModal("approve")}
                        className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-2 text-xs font-semibold text-white transition hover:bg-emerald-700"
                      >
                        <CheckCircle2 className="h-3.5 w-3.5" />
                        <span>Approve</span>
                      </button>
                    )}
                    {canReject && (
                      <button
                        type="button"
                        onClick={() => openModal("reject")}
                        className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-lg border border-rose-300 bg-rose-50 px-3 py-2 text-xs font-semibold text-rose-700 transition hover:bg-rose-100"
                      >
                        <XCircle className="h-3.5 w-3.5" />
                        <span>Reject</span>
                      </button>
                    )}
                  </div>
                )}

              {/* Existing Approval History */}
              <div className="border-t border-slate-200 pt-3">
                <p className="font-semibold text-slate-700">Approval History</p>
                {selectedApprovals.length === 0 ? (
                  <p className="mt-1 text-slate-400">No approval records yet.</p>
                ) : (
                  <ul className="mt-2 space-y-2">
                    {selectedApprovals.map((apr) => (
                      <li
                        key={apr.approval_reference}
                        className="rounded-lg border border-slate-200 bg-slate-50 p-2.5"
                      >
                        <div className="flex items-center justify-between font-semibold">
                          <span className="font-mono text-slate-900">
                            {apr.approval_reference}
                          </span>
                          <span className="uppercase text-slate-700">
                            {apr.outcome} ({apr.status})
                          </span>
                        </div>
                        <p className="mt-0.5 text-slate-600">
                          v{apr.recommendation_version} •{" "}
                          {apr.reviewer_email ?? apr.reviewer_role} • Valid:{" "}
                          {apr.is_valid ? "Yes" : "No"}
                        </p>
                        {apr.reason && (
                          <p className="mt-1 text-slate-700">Reason: {apr.reason}</p>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          )}
        </aside>
      </div>

      {/* Explicit Confirmation / Rejection Modal */}
      {confirmMode && selectedDecision && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="approval-dialog-title"
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4"
        >
          <div className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-6 shadow-lg">
            <h3 id="approval-dialog-title" className="text-base font-bold text-slate-900">
              {confirmMode === "approve"
                ? "Confirm Finance Approval"
                : "Reject Recommendation"}
            </h3>

            <div className="mt-3 rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs">
              <p>
                <strong>Decision:</strong> {selectedDecision.decision_id}
              </p>
              <p className="mt-1">
                <strong>Action:</strong>{" "}
                {selectedDecision.recommended_action.replace(/_/g, " ").toUpperCase()}
              </p>
              <p className="mt-1">
                <strong>Exact Amount:</strong>{" "}
                {formatInrFromPaise(selectedDecision.estimated_amount_paise)} (read-only)
              </p>
              <p className="mt-1">
                <strong>Version:</strong> v{selectedDecision.recommendation_version}
              </p>
            </div>

            <div className="mt-4">
              <label
                htmlFor="approval-reason-input"
                className="block text-xs font-semibold text-slate-700"
              >
                {confirmMode === "reject"
                  ? "Rejection Reason (required)"
                  : "Authorization Note (optional)"}
              </label>
              <textarea
                id="approval-reason-input"
                rows={3}
                value={reasonInput}
                onChange={(e) => setReasonInput(e.target.value)}
                placeholder={
                  confirmMode === "reject"
                    ? "Provide clear justification for rejecting..."
                    : "Optional verification note..."
                }
                className="mt-1.5 w-full rounded-lg border border-slate-300 p-2.5 text-sm outline-none focus:border-indigo-500"
              />
              {validationError && (
                <p role="alert" className="mt-1 text-xs font-medium text-rose-600">
                  {validationError}
                </p>
              )}
            </div>

            <div className="mt-5 flex justify-end gap-2">
              <button
                type="button"
                disabled={submitting}
                onClick={() => setConfirmMode(null)}
                className="rounded-lg border border-slate-200 bg-white px-4 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={submitting}
                onClick={() => void handleConfirmSubmit()}
                className={`rounded-lg px-4 py-2 text-xs font-semibold text-white disabled:opacity-60 ${
                  confirmMode === "approve"
                    ? "bg-emerald-600 hover:bg-emerald-700"
                    : "bg-rose-600 hover:bg-rose-700"
                }`}
              >
                {submitting
                  ? "Submitting..."
                  : confirmMode === "approve"
                    ? "Confirm Approval"
                    : "Confirm Rejection"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
