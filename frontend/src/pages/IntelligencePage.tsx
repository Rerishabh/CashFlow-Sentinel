import { useCallback, useEffect, useState } from "react";
import { AlertCircle, Info, Play, ShieldAlert } from "lucide-react";
import {
  fetchIntelligenceResults,
  fetchIntelligenceSummary,
  runIntelligenceScan,
} from "../services/intelligenceService";
import type {
  DetectionResult,
  IntelligenceSummary,
  SeverityLevel,
} from "../types/intelligence";

const RULE_FILTER_OPTIONS: { value: string; label: string }[] = [
  { value: "", label: "All Categories" },
  { value: "RULE_1_DUPLICATE_PAYMENT", label: "Duplicate Payments" },
  { value: "RULE_2_OVERPAYMENT", label: "Overpayments" },
  { value: "RULE_3_UNDERPAYMENT", label: "Underpayments" },
  { value: "RULE_4_UNMATCHED_PAYMENT", label: "Unmatched Payments" },
  { value: "RULE_5_OVERDUE_INVOICE", label: "Overdue Invoices" },
  { value: "RULE_6_CREDIT_NOTE_OPPORTUNITY", label: "Credit-Note Opportunities" },
];

const SEVERITY_BADGE_CLASSES: Record<SeverityLevel, string> = {
  critical: "border-rose-300 bg-rose-50 text-rose-800",
  high: "border-amber-300 bg-amber-50 text-amber-800",
  medium: "border-blue-200 bg-blue-50 text-blue-700",
  low: "border-slate-200 bg-slate-100 text-slate-700",
};

function formatInrFromPaise(paise: number): string {
  const rupees = paise / 100;
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(rupees);
}

export function IntelligencePage() {
  const [summary, setSummary] = useState<IntelligenceSummary | null>(null);
  const [results, setResults] = useState<DetectionResult[]>([]);
  const [selectedRule, setSelectedRule] = useState<string>("");
  const [loading, setLoading] = useState<boolean>(true);
  const [scanning, setScanning] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(async (ruleFilter: string, signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const [summaryData, resultsData] = await Promise.all([
        fetchIntelligenceSummary(signal),
        fetchIntelligenceResults(
          { page: 1, page_size: 100, rule_code: ruleFilter || undefined },
          signal,
        ),
      ]);
      setSummary(summaryData);
      setResults(resultsData.items);
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      setError(err instanceof Error ? err.message : "Failed to load intelligence data");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void loadData(selectedRule, controller.signal);
    return () => controller.abort();
  }, [loadData, selectedRule]);

  const handleRunAnalysis = async () => {
    setScanning(true);
    setError(null);
    try {
      await runIntelligenceScan();
      await loadData(selectedRule);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to run intelligence scan");
    } finally {
      setScanning(false);
    }
  };

  const severities: SeverityLevel[] = ["critical", "high", "medium", "low"];

  return (
    <div className="space-y-6">
      {/* Fictional Demo Data Notice */}
      <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-blue-200 bg-blue-50/70 px-4 py-3 text-sm text-slate-700">
        <div className="flex items-start gap-3">
          <Info className="mt-0.5 h-4 w-4 shrink-0 text-indigo-600" />
          <div>
            <span className="font-semibold text-slate-900">
              Deterministic Intelligence Engine (Fictional Demo Dataset):
            </span>{" "}
            Findings are computed from the seeded fictional database for{" "}
            <strong>Apex Logistics Pvt. Ltd.</strong> All actions are recommendations only; no
            automatic refunds or credit notes are executed.
          </div>
        </div>

        <button
          type="button"
          onClick={() => void handleRunAnalysis()}
          disabled={scanning}
          className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white shadow-xs transition hover:bg-indigo-700 disabled:opacity-60"
        >
          <Play className="h-4 w-4" />
          <span>{scanning ? "Running Analysis..." : "Run Analysis"}</span>
        </button>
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

      {/* Summary KPI Row */}
      <section aria-label="Intelligence Summary" className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-5">
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <div className="flex items-center justify-between">
            <p className="text-xs font-semibold tracking-wide text-slate-500 uppercase">
              Total Findings
            </p>
            <ShieldAlert className="h-4 w-4 text-indigo-600" />
          </div>
          <p className="mt-2 text-2xl font-semibold text-slate-900 tabular-nums">
            {summary?.total_findings ?? 0}
          </p>
          <p className="mt-1 text-xs text-slate-500">
            Exposure: {formatInrFromPaise(summary?.total_detected_amount_paise ?? 0)}
          </p>
        </div>

        {severities.map((sev) => (
          <div key={sev} className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <div className="flex items-center justify-between">
              <p className="text-xs font-semibold tracking-wide text-slate-500 uppercase">
                {sev} Severity
              </p>
              <span
                className={`rounded-md border px-2 py-0.5 text-[10px] font-semibold uppercase ${SEVERITY_BADGE_CLASSES[sev]}`}
              >
                {sev}
              </span>
            </div>
            <p className="mt-2 text-2xl font-semibold text-slate-900 tabular-nums">
              {summary?.by_severity[sev] ?? 0}
            </p>
            <p className="mt-1 text-xs text-slate-500">Demo dataset</p>
          </div>
        ))}
      </section>

      {/* Category Filter Bar */}
      <section className="rounded-xl border border-slate-200 bg-white shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-4">
          <div>
            <h2 className="text-base font-semibold text-slate-900">Investigation Results</h2>
            <p className="text-xs text-slate-500">
              {summary?.latest_scan
                ? `Latest scan: ${summary.latest_scan.scan_reference} (as of ${summary.latest_scan.as_of_date})`
                : "Click Run Analysis to scan the current database."}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Detection category filters">
            {RULE_FILTER_OPTIONS.map((opt) => {
              const active = selectedRule === opt.value;
              return (
                <button
                  key={opt.value || "all"}
                  type="button"
                  onClick={() => setSelectedRule(opt.value)}
                  className={`rounded-lg border px-3 py-1.5 text-xs font-medium transition ${
                    active
                      ? "border-indigo-300 bg-indigo-50 text-indigo-700"
                      : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50 hover:text-slate-900"
                  }`}
                >
                  {opt.label}
                </button>
              );
            })}
          </div>
        </div>

        {/* Results Table */}
        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
            <thead className="bg-slate-50/80 text-xs font-semibold tracking-wide text-slate-500 uppercase">
              <tr>
                <th scope="col" className="px-5 py-3">
                  Finding / Rule
                </th>
                <th scope="col" className="px-5 py-3">
                  Invoice / Case
                </th>
                <th scope="col" className="px-5 py-3">
                  Severity
                </th>
                <th scope="col" className="px-5 py-3 text-right">
                  Detected Amount
                </th>
                <th scope="col" className="px-5 py-3">
                  Evidence References
                </th>
                <th scope="col" className="px-5 py-3">
                  Recommended Action
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 bg-white">
              {loading ? (
                <tr>
                  <td colSpan={6} className="px-5 py-8 text-center text-sm text-slate-500">
                    Loading investigation results...
                  </td>
                </tr>
              ) : results.length === 0 ? (
                <tr>
                  <td colSpan={6} className="px-5 py-8 text-center text-sm text-slate-500">
                    No findings recorded yet. Click <strong>Run Analysis</strong> to evaluate
                    financial records.
                  </td>
                </tr>
              ) : (
                results.map((item) => (
                  <tr key={item.detection_id} className="align-top transition hover:bg-blue-50/30">
                    <td className="px-5 py-3.5">
                      <p className="font-semibold text-slate-900">{item.title}</p>
                      <p className="mt-0.5 font-mono text-[11px] text-indigo-600">
                        {item.rule_code}
                      </p>
                      <p className="mt-1 text-xs text-slate-600">{item.description}</p>
                    </td>
                    <td className="px-5 py-3.5 font-mono text-xs text-slate-700">
                      <div>{item.invoice_reference ?? "Unmatched"}</div>
                      {item.case_reference && (
                        <div className="mt-1 text-[11px] text-slate-500">
                          {item.case_reference}
                        </div>
                      )}
                    </td>
                    <td className="px-5 py-3.5">
                      <span
                        className={`inline-flex rounded-md border px-2 py-0.5 text-xs font-medium uppercase ${SEVERITY_BADGE_CLASSES[item.severity]}`}
                      >
                        {item.severity}
                      </span>
                      <p className="mt-1 text-[11px] text-slate-500">{item.confidence}</p>
                    </td>
                    <td className="px-5 py-3.5 text-right font-semibold text-slate-900 tabular-nums">
                      {formatInrFromPaise(item.detected_amount_paise)}
                    </td>
                    <td className="px-5 py-3.5">
                      {item.evidence_references.length === 0 ? (
                        <span className="text-xs text-slate-400">None</span>
                      ) : (
                        <div className="flex flex-wrap gap-1">
                          {item.evidence_references.map((ref) => (
                            <span
                              key={ref}
                              className="rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 font-mono text-[11px] text-slate-700"
                            >
                              {ref}
                            </span>
                          ))}
                        </div>
                      )}
                    </td>
                    <td className="max-w-xs px-5 py-3.5 text-xs text-slate-700">
                      {item.recommended_action}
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
