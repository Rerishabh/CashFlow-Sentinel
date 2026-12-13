import { useCallback, useEffect, useState } from "react";
import { AlertCircle, History } from "lucide-react";
import { fetchAuditEvents } from "../services/governanceService";
import type { AuditEvent } from "../types/governance";

const OUTCOME_BADGE: Record<AuditEvent["outcome"], string> = {
  allowed: "border-emerald-200 bg-emerald-50 text-emerald-700",
  denied: "border-rose-200 bg-rose-50 text-rose-700",
  recorded: "border-blue-200 bg-blue-50 text-blue-700",
};

export function AuditTrailPage() {
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [outcomeFilter, setOutcomeFilter] = useState("");
  const [entityTypeFilter, setEntityTypeFilter] = useState("");
  const [eventTypeFilter, setEventTypeFilter] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadEvents = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const data = await fetchAuditEvents(
          {
            page,
            page_size: 20,
            outcome: outcomeFilter || undefined,
            entity_type: entityTypeFilter || undefined,
            event_type: eventTypeFilter || undefined,
          },
          signal,
        );
        setEvents(data.items);
        setTotalPages(Math.max(1, data.total_pages));
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") {
          return;
        }
        setError(err instanceof Error ? err.message : "Failed to load audit events");
      } finally {
        setLoading(false);
      }
    },
    [page, outcomeFilter, entityTypeFilter, eventTypeFilter],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadEvents(controller.signal);
    return () => controller.abort();
  }, [loadEvents]);

  return (
    <div className="space-y-6">
      <div className="flex items-center gap-3 rounded-xl border border-blue-200 bg-blue-50/70 px-4 py-3 text-sm text-slate-700">
        <History className="h-4 w-4 shrink-0 text-indigo-600" />
        <div>
          <span className="font-semibold text-slate-900">Immutable Audit Trail (Read-Only):</span>{" "}
          Append-only governance log protected by ORM and database-level triggers.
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

      <section className="rounded-xl border border-slate-200 bg-white shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-4">
          <h2 className="text-base font-semibold text-slate-900">Audit Events</h2>

          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label="Filter by outcome"
              value={outcomeFilter}
              onChange={(e) => {
                setPage(1);
                setOutcomeFilter(e.target.value);
              }}
              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
            >
              <option value="">All Outcomes</option>
              <option value="allowed">Allowed</option>
              <option value="denied">Denied</option>
              <option value="recorded">Recorded</option>
            </select>

            <select
              aria-label="Filter by entity type"
              value={entityTypeFilter}
              onChange={(e) => {
                setPage(1);
                setEntityTypeFilter(e.target.value);
              }}
              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
            >
              <option value="">All Entities</option>
              <option value="decision_recommendation">Decision Recommendation</option>
              <option value="approval">Approval</option>
              <option value="investigation">Investigation</option>
            </select>

            <select
              aria-label="Filter by event type"
              value={eventTypeFilter}
              onChange={(e) => {
                setPage(1);
                setEventTypeFilter(e.target.value);
              }}
              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
            >
              <option value="">All Event Types</option>
              <option value="decision.approved">decision.approved</option>
              <option value="decision.rejected">decision.rejected</option>
              <option value="decision.approval_invalidated">decision.approval_invalidated</option>
              <option value="decision.duplicate_approval_blocked">
                decision.duplicate_approval_blocked
              </option>
              <option value="decision.unauthorized_attempt">decision.unauthorized_attempt</option>
            </select>
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
            <thead className="bg-slate-50/80 text-xs font-semibold tracking-wide text-slate-500 uppercase">
              <tr>
                <th className="px-5 py-3">Timestamp</th>
                <th className="px-5 py-3">Actor / Role</th>
                <th className="px-5 py-3">Event Type</th>
                <th className="px-5 py-3">Entity</th>
                <th className="px-5 py-3">Outcome</th>
                <th className="px-5 py-3">Summary</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 bg-white">
              {loading ? (
                <tr>
                  <td colSpan={6} className="px-5 py-8 text-center text-slate-500">
                    Loading audit events...
                  </td>
                </tr>
              ) : events.length === 0 ? (
                <tr>
                  <td colSpan={6} className="px-5 py-8 text-center text-slate-500">
                    No audit events match the selected filters.
                  </td>
                </tr>
              ) : (
                events.map((ev) => (
                  <tr key={ev.event_id} className="hover:bg-blue-50/20">
                    <td className="px-5 py-3 font-mono text-xs text-slate-500 tabular-nums">
                      {ev.created_at}
                    </td>
                    <td className="px-5 py-3 text-xs">
                      <div className="font-medium text-slate-900">
                        {ev.actor_email ?? "SYSTEM"}
                      </div>
                      <div className="text-[11px] text-slate-500">{ev.actor_role ?? "SYSTEM"}</div>
                    </td>
                    <td className="px-5 py-3 font-mono text-xs text-indigo-700">
                      {ev.event_type}
                    </td>
                    <td className="px-5 py-3 text-xs">
                      <div className="text-slate-500">{ev.entity_type}</div>
                      <div className="font-mono text-slate-900">{ev.entity_id}</div>
                    </td>
                    <td className="px-5 py-3">
                      <span
                        className={`inline-flex rounded-md border px-2 py-0.5 text-xs font-medium uppercase ${OUTCOME_BADGE[ev.outcome]}`}
                      >
                        {ev.outcome}
                      </span>
                    </td>
                    <td className="max-w-md px-5 py-3 text-xs text-slate-700">{ev.summary}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        <div className="flex items-center justify-between border-t border-slate-200 px-5 py-3 text-xs text-slate-600">
          <span>
            Page {page} of {totalPages}
          </span>
          <div className="flex gap-2">
            <button
              type="button"
              disabled={page <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              className="rounded-lg border border-slate-200 bg-white px-3 py-1 font-medium disabled:opacity-50"
            >
              Previous
            </button>
            <button
              type="button"
              disabled={page >= totalPages}
              onClick={() => setPage((p) => p + 1)}
              className="rounded-lg border border-slate-200 bg-white px-3 py-1 font-medium disabled:opacity-50"
            >
              Next
            </button>
          </div>
        </div>
      </section>
    </div>
  );
}
