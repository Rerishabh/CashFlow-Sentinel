import { useCallback, useEffect, useState } from "react";
import { AlertCircle, FolderSearch, Play } from "lucide-react";
import {
  fetchInvestigations,
  fetchInvestigationSummary,
  runInvestigations,
} from "../services/investigationService";
import type { SeverityLevel } from "../types/intelligence";
import type { Investigation, InvestigationSummary } from "../types/investigation";

const PRIORITY_BADGE: Record<SeverityLevel, string> = {
  critical: "border-rose-300 bg-rose-50 text-rose-800",
  high: "border-amber-300 bg-amber-50 text-amber-800",
  medium: "border-blue-200 bg-blue-50 text-blue-700",
  low: "border-slate-200 bg-slate-100 text-slate-700",
};

export function InvestigationsPage() {
  const [summary, setSummary] = useState<InvestigationSummary | null>(null);
  const [investigations, setInvestigations] = useState<Investigation[]>([]);
  const [selected, setSelected] = useState<Investigation | null>(null);
  const [priorityFilter, setPriorityFilter] = useState<string>("");
  const [loading, setLoading] = useState<boolean>(true);
  const [running, setRunning] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(async (priority: string, signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const [sumData, listData] = await Promise.all([
        fetchInvestigationSummary(signal),
        fetchInvestigations(
          { page: 1, page_size: 50, priority: priority || undefined },
          signal,
        ),
      ]);
      setSummary(sumData);
      setInvestigations(listData.items);
      setSelected((prev) =>
        prev
          ? listData.items.find((i) => i.investigation_id === prev.investigation_id) ??
            listData.items[0] ??
            null
          : listData.items[0] ?? null,
      );
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      setError(err instanceof Error ? err.message : "Failed to load investigations");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void loadData(priorityFilter, controller.signal);
    return () => controller.abort();
  }, [loadData, priorityFilter]);

  const handleRun = async () => {
    setRunning(true);
    setError(null);
    try {
      await runInvestigations();
      await loadData(priorityFilter);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to run investigation engine");
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* Header / Action Bar */}
      <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-blue-200 bg-blue-50/70 px-4 py-3 text-sm text-slate-700">
        <div className="flex items-center gap-3">
          <FolderSearch className="h-4 w-4 shrink-0 text-indigo-600" />
          <div>
            <span className="font-semibold text-slate-900">Investigation Workspace:</span> Groups
            active intelligence findings by customer and invoice. No financial writes are performed.
          </div>
        </div>

        <button
          type="button"
          onClick={() => void handleRun()}
          disabled={running}
          className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white shadow-xs transition hover:bg-indigo-700 disabled:opacity-60"
        >
          <Play className="h-4 w-4" />
          <span>{running ? "Grouping..." : "Run Investigations"}</span>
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

      {/* Summary KPIs */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <p className="text-xs font-semibold tracking-wide text-slate-500 uppercase">
            Total Investigations
          </p>
          <p className="mt-2 text-2xl font-semibold text-slate-900 tabular-nums">
            {summary?.total_investigations ?? 0}
          </p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <p className="text-xs font-semibold tracking-wide text-slate-500 uppercase">
            Open Investigations
          </p>
          <p className="mt-2 text-2xl font-semibold text-slate-900 tabular-nums">
            {summary?.open_investigations ?? 0}
          </p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <p className="text-xs font-semibold tracking-wide text-slate-500 uppercase">
            Pending Decisions
          </p>
          <p className="mt-2 text-2xl font-semibold text-indigo-700 tabular-nums">
            {summary?.pending_decisions ?? 0}
          </p>
        </div>
      </div>

      {/* Main Split: List + Details */}
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
        <section className="rounded-xl border border-slate-200 bg-white shadow-xs xl:col-span-2">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-4">
            <h2 className="text-base font-semibold text-slate-900">Investigations</h2>
            <div className="flex flex-wrap gap-1.5">
              {["", "critical", "high", "medium", "low"].map((p) => (
                <button
                  key={p || "all"}
                  type="button"
                  onClick={() => setPriorityFilter(p)}
                  className={`rounded-lg border px-2.5 py-1 text-xs font-medium capitalize transition ${
                    priorityFilter === p
                      ? "border-indigo-300 bg-indigo-50 text-indigo-700"
                      : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                  }`}
                >
                  {p || "All Priorities"}
                </button>
              ))}
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
              <thead className="bg-slate-50/80 text-xs font-semibold tracking-wide text-slate-500 uppercase">
                <tr>
                  <th className="px-5 py-3">Investigation</th>
                  <th className="px-5 py-3">Customer / Invoice</th>
                  <th className="px-5 py-3">Priority</th>
                  <th className="px-5 py-3">Status</th>
                  <th className="px-5 py-3 text-right">Findings</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 bg-white">
                {loading ? (
                  <tr>
                    <td colSpan={5} className="px-5 py-8 text-center text-slate-500">
                      Loading investigations...
                    </td>
                  </tr>
                ) : investigations.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="px-5 py-8 text-center text-slate-500">
                      No investigations yet. Run Intelligence Analysis first, then click{" "}
                      <strong>Run Investigations</strong>.
                    </td>
                  </tr>
                ) : (
                  investigations.map((inv) => {
                    const isSelected = selected?.investigation_id === inv.investigation_id;
                    return (
                      <tr
                        key={inv.investigation_id}
                        onClick={() => setSelected(inv)}
                        className={`cursor-pointer transition ${
                          isSelected ? "bg-indigo-50/50" : "hover:bg-blue-50/30"
                        }`}
                      >
                        <td className="px-5 py-3.5 font-mono text-xs font-semibold text-slate-900">
                          <div>{inv.investigation_id}</div>
                          {inv.case_reference && (
                            <div className="mt-0.5 text-[11px] font-normal text-indigo-600">
                              Case: {inv.case_reference}
                            </div>
                          )}
                        </td>
                        <td className="px-5 py-3.5 text-xs text-slate-700">
                          <div className="font-medium">
                            {inv.customer_reference ?? "Unmatched Customer"}
                          </div>
                          <div className="mt-0.5 font-mono text-[11px] text-slate-500">
                            {inv.invoice_references.join(", ") || "No Invoice"}
                          </div>
                        </td>
                        <td className="px-5 py-3.5">
                          <span
                            className={`inline-flex rounded-md border px-2 py-0.5 text-xs font-medium uppercase ${PRIORITY_BADGE[inv.priority]}`}
                          >
                            {inv.priority}
                          </span>
                        </td>
                        <td className="px-5 py-3.5 text-xs text-slate-700">
                          {inv.investigation_status}
                        </td>
                        <td className="px-5 py-3.5 text-right font-semibold text-slate-900 tabular-nums">
                          {inv.detection_references.length}
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </section>

        {/* Investigation Details */}
        <aside className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <h2 className="text-base font-semibold text-slate-900">Investigation Details</h2>
          {!selected ? (
            <p className="mt-4 text-sm text-slate-500">
              Select an investigation to inspect linked records and supporting evidence.
            </p>
          ) : (
            <div className="mt-4 space-y-4 text-xs">
              <div>
                <p className="font-semibold text-slate-500 uppercase">Investigation ID</p>
                <p className="mt-1 font-mono text-sm font-semibold text-slate-900">
                  {selected.investigation_id}
                </p>
              </div>

              <div>
                <p className="font-semibold text-slate-500 uppercase">Linked Findings</p>
                <div className="mt-1.5 flex flex-wrap gap-1">
                  {selected.detection_references.map((ref) => (
                    <span
                      key={ref}
                      className="rounded border border-indigo-200 bg-indigo-50 px-1.5 py-0.5 font-mono text-[11px] text-indigo-700"
                    >
                      {ref}
                    </span>
                  ))}
                </div>
              </div>

              <div>
                <p className="font-semibold text-slate-500 uppercase">Related Payments</p>
                <p className="mt-1 font-mono text-slate-700">
                  {selected.payment_references.join(", ") || "None"}
                </p>
              </div>

              <div>
                <p className="font-semibold text-slate-500 uppercase">Related Disputes</p>
                <p className="mt-1 font-mono text-slate-700">
                  {selected.dispute_references.join(", ") || "None"}
                </p>
              </div>

              <div>
                <p className="font-semibold text-slate-500 uppercase">Supporting Evidence</p>
                <div className="mt-1.5 flex flex-wrap gap-1">
                  {selected.evidence_references.length === 0 ? (
                    <span className="text-slate-400">None</span>
                  ) : (
                    selected.evidence_references.map((ref) => (
                      <span
                        key={ref}
                        className="rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 font-mono text-[11px] text-slate-700"
                      >
                        {ref}
                      </span>
                    ))
                  )}
                </div>
              </div>
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}
