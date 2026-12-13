import { useCallback, useEffect, useState } from "react";
import { AlertCircle, CheckCircle2, Info, Sparkles } from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { ApiError } from "../services/apiClient";
import {
  fetchDecisions,
  fetchInvestigations,
} from "../services/investigationService";
import {
  explainDecision,
  explainInvestigation,
  fetchZiaInsights,
} from "../services/ziaService";
import type {
  DecisionRecommendation,
  Investigation,
} from "../types/investigation";
import type { ZiaInsight } from "../types/zia";

export function ZiaInsightsPage() {
  const { hasPermission } = useAuth();
  const canGenerate = hasPermission("generate:zia_insights");

  const [insights, setInsights] = useState<ZiaInsight[]>([]);
  const [decisions, setDecisions] = useState<DecisionRecommendation[]>([]);
  const [investigations, setInvestigations] = useState<Investigation[]>([]);
  const [targetType, setTargetType] = useState<"decision_recommendation" | "investigation">(
    "decision_recommendation",
  );
  const [selectedTargetId, setSelectedTargetId] = useState<string>("");
  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadAll = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const [insData, decData, invData] = await Promise.all([
        fetchZiaInsights({ page: 1, page_size: 50, current_only: true }, signal),
        fetchDecisions({ page: 1, page_size: 50 }, signal),
        fetchInvestigations({ page: 1, page_size: 50 }, signal),
      ]);
      setInsights(insData.items);
      setDecisions(decData.items);
      setInvestigations(invData.items);
      setSelectedTargetId((prev) => {
        if (prev) return prev;
        return decData.items[0]?.decision_id ?? invData.items[0]?.investigation_id ?? "";
      });
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      setError(err instanceof Error ? err.message : "Failed to load Zia insights");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void loadAll(controller.signal);
    return () => controller.abort();
  }, [loadAll]);

  const handleGenerate = async () => {
    if (!selectedTargetId) return;
    setGenerating(true);
    setError(null);
    try {
      if (targetType === "decision_recommendation") {
        await explainDecision(selectedTargetId);
      } else {
        await explainInvestigation(selectedTargetId);
      }
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to generate Zia explanation");
    } finally {
      setGenerating(false);
    }
  };

  const targetOptions =
    targetType === "decision_recommendation"
      ? decisions.map((d) => ({
          id: d.decision_id,
          label: `${d.decision_id} (${d.recommended_action})`,
        }))
      : investigations.map((i) => ({
          id: i.investigation_id,
          label: `${i.investigation_id} (${i.priority})`,
        }));

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start gap-3 rounded-xl border border-indigo-200 bg-indigo-50/70 px-4 py-3 text-sm text-slate-700">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-indigo-600" />
        <div>
          <span className="font-semibold text-slate-900">
            Zia Advisory Intelligence (Read-Only Narrative):
          </span>{" "}
          All Zia explanations are grounded strictly in deterministic Stage 3–6 records.{" "}
          <strong>Zia never authorizes Finance approvals or executes Zoho operations.</strong>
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

      {canGenerate && (
        <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <div className="flex flex-wrap items-end gap-3">
            <div>
              <label className="block text-xs font-semibold text-slate-700">Target Type</label>
              <select
                aria-label="Target Type"
                value={targetType}
                onChange={(e) => {
                  const next = e.target.value as "decision_recommendation" | "investigation";
                  setTargetType(next);
                  setSelectedTargetId(
                    next === "decision_recommendation"
                      ? decisions[0]?.decision_id ?? ""
                      : investigations[0]?.investigation_id ?? "",
                  );
                }}
                className="mt-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs"
              >
                <option value="decision_recommendation">Decision Recommendation</option>
                <option value="investigation">Investigation</option>
              </select>
            </div>

            <div className="min-w-64 flex-1">
              <label className="block text-xs font-semibold text-slate-700">Target Record</label>
              <select
                aria-label="Target Record"
                value={selectedTargetId}
                onChange={(e) => setSelectedTargetId(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 font-mono text-xs"
              >
                {targetOptions.map((opt) => (
                  <option key={opt.id} value={opt.id}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>

            <button
              type="button"
              disabled={generating || !selectedTargetId}
              onClick={() => void handleGenerate()}
              className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white shadow-xs transition hover:bg-indigo-700 disabled:opacity-60"
            >
              <Sparkles className="h-4 w-4" />
              <span>{generating ? "Generating..." : "Generate Zia Explanation"}</span>
            </button>
          </div>
        </section>
      )}

      {loading ? (
        <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
          Loading Zia advisory insights...
        </div>
      ) : insights.length === 0 ? (
        <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
          No current Zia insights generated yet. Select a target above and click{" "}
          <strong>Generate Zia Explanation</strong>.
        </div>
      ) : (
        <div className="space-y-4">
          {insights.map((ins) => (
            <article
              key={ins.insight_id}
              className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs"
            >
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 pb-3">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="rounded-md border border-indigo-200 bg-indigo-50 px-2 py-0.5 text-[11px] font-semibold text-indigo-700 uppercase">
                      Advisory Only
                    </span>
                    <span
                      className={`rounded-md border px-2 py-0.5 text-[11px] font-semibold ${
                        ins.grounding_status === "GROUNDED"
                          ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                          : "border-amber-200 bg-amber-50 text-amber-800"
                      }`}
                    >
                      {ins.grounding_status}
                    </span>
                    {ins.validation_outcome && (
                      <span className="rounded-md border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] font-medium text-slate-700">
                        Catalyst: {ins.validation_outcome}
                      </span>
                    )}
                  </div>
                  <p className="mt-1.5 font-mono text-xs text-slate-500">
                    {ins.insight_id} • Target: {ins.target_id} • Provider: {ins.provider_name}
                  </p>
                </div>
              </div>

              <p className="mt-3 text-sm leading-relaxed text-slate-800">{ins.narrative}</p>

              <div className="mt-4 space-y-1.5 text-xs">
                <p className="font-semibold text-slate-700">Validated Claims</p>
                {ins.validated_claims.map((c, idx) => (
                  <div
                    key={idx}
                    className="flex items-start gap-2 rounded-lg border border-slate-100 bg-slate-50 px-3 py-2"
                  >
                    <CheckCircle2
                      className={`mt-0.5 h-3.5 w-3.5 shrink-0 ${
                        c.verified ? "text-emerald-600" : "text-amber-600"
                      }`}
                    />
                    <div>
                      <span className="text-slate-800">{c.statement}</span>
                      <span className="ml-2 text-[10px] font-semibold uppercase text-slate-500">
                        [{c.verified ? "Verified" : "Unverified"}]
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
