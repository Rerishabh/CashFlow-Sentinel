import { useCallback, useEffect, useState } from "react";
import { AlertCircle, BookOpen, RefreshCw } from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { ApiError } from "../services/apiClient";
import {
  fetchZohoCheckpoints,
  fetchZohoReconciliation,
  fetchZohoReconciliationHistory,
  fetchZohoStatus,
  runZohoIncrementalSync,
  runZohoReconciliation,
  type ZohoConnectionStatus,
  type ZohoReconciliationSummary,
  type ZohoSyncCheckpoint,
} from "../services/zohoService";

export function ZohoBooksPage() {
  const { hasPermission } = useAuth();
  const canSync = hasPermission("sync:zoho_books_readonly");

  const [connStatus, setConnStatus] = useState<ZohoConnectionStatus | null>(null);
  const [summary, setSummary] = useState<ZohoReconciliationSummary | null>(null);
  const [checkpoints, setCheckpoints] = useState<ZohoSyncCheckpoint[]>([]);
  const [history, setHistory] = useState<ZohoReconciliationSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const [st, rec, cps, hist] = await Promise.all([
        fetchZohoStatus(signal),
        fetchZohoReconciliation(signal),
        fetchZohoCheckpoints(signal).catch(() => []),
        fetchZohoReconciliationHistory({ page: 1, page_size: 10 }, signal).catch(() => ({
          items: [],
          total: 0,
        })),
      ]);
      setConnStatus(st);
      setSummary(rec);
      setCheckpoints(Array.isArray(cps) ? cps : []);
      setHistory(Array.isArray(hist?.items) ? hist.items : []);
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      setError(err instanceof Error ? err.message : "Failed to load Zoho Books data");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void loadData(controller.signal);
    return () => controller.abort();
  }, [loadData]);

  const handleRun = async () => {
    setRunning(true);
    setError(null);
    try {
      const res = await runZohoReconciliation();
      setSummary(res);
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to run read-only reconciliation");
    } finally {
      setRunning(false);
    }
  };

  const handleIncrementalSync = async () => {
    setRunning(true);
    setError(null);
    try {
      const res = await runZohoIncrementalSync();
      setSummary(res.reconciliation);
      setCheckpoints(res.checkpoints);
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to run incremental sync");
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-blue-200 bg-blue-50/70 px-4 py-3 text-sm text-slate-700">
        <div className="flex items-center gap-3">
          <BookOpen className="h-4 w-4 shrink-0 text-indigo-600" />
          <div>
            <span className="font-semibold text-slate-900">
              Zoho Books Read-Only Reconciliation:
            </span>{" "}
            Fetches Zoho Books records in read-only mode and compares against local records. Never
            modifies Zoho or overwrites local data.
          </div>
        </div>

        {canSync && (
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={running}
              onClick={() => void handleIncrementalSync()}
              className="inline-flex items-center gap-2 rounded-lg border border-indigo-200 bg-white px-3 py-2 text-xs font-semibold text-indigo-700 shadow-xs transition hover:bg-indigo-50 disabled:opacity-60"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${running ? "animate-spin" : ""}`} />
              <span>Run Incremental Sync</span>
            </button>
            <button
              type="button"
              disabled={running}
              onClick={() => void handleRun()}
              className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white shadow-xs transition hover:bg-indigo-700 disabled:opacity-60"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${running ? "animate-spin" : ""}`} />
              <span>{running ? "Comparing..." : "Run Read-Only Reconciliation"}</span>
            </button>
          </div>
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

      {/* Distinct Status Cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <p className="text-xs font-semibold text-slate-500 uppercase">Configuration State</p>
          <p className="mt-1.5 text-lg font-semibold text-slate-900">
            {connStatus?.configuration_state ?? "disabled"}
          </p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <p className="text-xs font-semibold text-slate-500 uppercase">Authentication State</p>
          <p className="mt-1.5 text-lg font-semibold text-slate-900">
            {summary?.authentication_state ?? connStatus?.authentication_state ?? "not_checked"}
          </p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <p className="text-xs font-semibold text-slate-500 uppercase">Fetch Status</p>
          <p className="mt-1.5 text-lg font-semibold text-slate-900">
            {summary?.fetch_status ?? "not_run"}
          </p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <p className="text-xs font-semibold text-slate-500 uppercase">Reconciliation Status</p>
          <p className="mt-1.5 text-lg font-semibold text-slate-900">
            {summary?.reconciliation_status ?? "not_run"}
          </p>
        </div>
      </div>

      {/* Discrepancies Table */}
      <section className="rounded-xl border border-slate-200 bg-white shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-5 py-4">
          <div>
            <h2 className="text-base font-semibold text-slate-900">
              Reconciliation Discrepancies ({summary?.discrepancy_count ?? 0})
            </h2>
            {summary?.last_successful_run_reference && (
              <p className="text-xs text-slate-500">
                Last successful run: {summary.last_successful_run_reference}
              </p>
            )}
          </div>
          {summary?.error_summary && (
            <span className="rounded-md border border-amber-200 bg-amber-50 px-2.5 py-1 text-xs text-amber-800">
              {summary.error_summary}
            </span>
          )}
        </div>

        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
            <thead className="bg-slate-50/80 text-xs font-semibold tracking-wide text-slate-500 uppercase">
              <tr>
                <th className="px-5 py-3">Type / Category</th>
                <th className="px-5 py-3">Local / Zoho ID</th>
                <th className="px-5 py-3">Local Value</th>
                <th className="px-5 py-3">Zoho Value</th>
                <th className="px-5 py-3 text-right">Diff (Paise)</th>
                <th className="px-5 py-3">Explanation</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 bg-white">
              {loading ? (
                <tr>
                  <td colSpan={6} className="px-5 py-8 text-center text-slate-500">
                    Loading Zoho Books reconciliation...
                  </td>
                </tr>
              ) : !summary || summary.discrepancies.length === 0 ? (
                <tr>
                  <td colSpan={6} className="px-5 py-8 text-center text-slate-500">
                    No discrepancies recorded.
                  </td>
                </tr>
              ) : (
                summary.discrepancies.map((d, idx) => (
                  <tr key={idx} className="hover:bg-blue-50/20">
                    <td className="px-5 py-3 text-xs">
                      <div className="font-semibold text-slate-900 uppercase">
                        {d.record_type}
                      </div>
                      <div className="font-mono text-[11px] text-indigo-600">{d.category}</div>
                    </td>
                    <td className="px-5 py-3 font-mono text-xs text-slate-700">
                      <div>Local: {d.local_identifier ?? "—"}</div>
                      <div className="text-slate-500">Zoho: {d.zoho_identifier ?? "—"}</div>
                    </td>
                    <td className="px-5 py-3 text-xs text-slate-700">{d.local_value ?? "—"}</td>
                    <td className="px-5 py-3 text-xs text-slate-700">{d.zoho_value ?? "—"}</td>
                    <td className="px-5 py-3 text-right font-mono text-xs font-semibold text-slate-900 tabular-nums">
                      {d.amount_difference_paise !== null ? d.amount_difference_paise : "—"}
                    </td>
                    <td className="max-w-xs px-5 py-3 text-xs text-slate-700">{d.explanation}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>

      {/* Sync Checkpoints & Reconciliation History */}
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
        <section className="rounded-xl border border-slate-200 bg-white shadow-xs">
          <div className="border-b border-slate-200 px-5 py-4">
            <h2 className="text-base font-semibold text-slate-900">Sync Checkpoints</h2>
          </div>
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
              <thead className="bg-slate-50/80 font-semibold text-slate-500 uppercase">
                <tr>
                  <th className="px-4 py-2.5">Entity</th>
                  <th className="px-4 py-2.5">Status</th>
                  <th className="px-4 py-2.5 text-right">Records</th>
                  <th className="px-4 py-2.5">Last Successful Cursor</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {checkpoints.length === 0 ? (
                  <tr>
                    <td colSpan={4} className="px-4 py-6 text-center text-slate-500">
                      No sync checkpoints recorded yet.
                    </td>
                  </tr>
                ) : (
                  checkpoints.map((cp) => (
                    <tr key={cp.entity_type}>
                      <td className="px-4 py-2.5 font-semibold text-slate-900">
                        {cp.entity_type}
                      </td>
                      <td className="px-4 py-2.5">{cp.fetch_status}</td>
                      <td className="px-4 py-2.5 text-right tabular-nums">{cp.records_fetched}</td>
                      <td className="px-4 py-2.5 font-mono text-[11px] text-slate-500">
                        {cp.last_successful_cursor ?? "—"}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </section>

        <section className="rounded-xl border border-slate-200 bg-white shadow-xs">
          <div className="border-b border-slate-200 px-5 py-4">
            <h2 className="text-base font-semibold text-slate-900">Reconciliation History</h2>
          </div>
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
              <thead className="bg-slate-50/80 font-semibold text-slate-500 uppercase">
                <tr>
                  <th className="px-4 py-2.5">Run Reference</th>
                  <th className="px-4 py-2.5">Fetch / Recon</th>
                  <th className="px-4 py-2.5 text-right">Discrepancies</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {history.length === 0 ? (
                  <tr>
                    <td colSpan={3} className="px-4 py-6 text-center text-slate-500">
                      No reconciliation runs yet.
                    </td>
                  </tr>
                ) : (
                  history.map((h) => (
                    <tr key={h.run_reference ?? Math.random()}>
                      <td className="px-4 py-2.5 font-mono font-semibold text-slate-900">
                        {h.run_reference}
                      </td>
                      <td className="px-4 py-2.5">
                        {h.fetch_status} / {h.reconciliation_status}
                      </td>
                      <td className="px-4 py-2.5 text-right tabular-nums">
                        {h.discrepancy_count}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </section>
      </div>
    </div>
  );
}
