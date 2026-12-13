import { Activity, Database, RefreshCw } from "lucide-react";
import type { HealthStatus } from "../types/dashboard";

interface SystemStatusIndicatorProps {
  health: HealthStatus | null;
  loading: boolean;
  error: string | null;
  onRefresh: () => void;
}

export function SystemStatusIndicator({
  health,
  loading,
  error,
  onRefresh,
}: SystemStatusIndicatorProps) {
  const isHealthy = health?.status === "healthy" && !error;
  const isDegraded = health?.status === "degraded" && !error;

  const badgeStyle = isHealthy
    ? "bg-emerald-50 text-emerald-700 border-emerald-200"
    : isDegraded
      ? "bg-amber-50 text-amber-700 border-amber-200"
      : "bg-slate-100 text-slate-700 border-slate-300";

  const dotStyle = isHealthy
    ? "bg-emerald-500"
    : isDegraded
      ? "bg-amber-500"
      : "bg-slate-400";

  const statusLabel = loading
    ? "Checking API..."
    : isHealthy
      ? "API & DB Healthy"
      : isDegraded
        ? "API Degraded"
        : "Backend Offline";

  return (
    <div className="flex flex-wrap items-center gap-2.5">
      <div
        className={`inline-flex items-center gap-2 rounded-full border px-3 py-1.5 text-xs font-medium ${badgeStyle}`}
        role="status"
        aria-live="polite"
      >
        <span className={`h-2 w-2 rounded-full ${dotStyle}`} />
        <Activity className="h-3.5 w-3.5" />
        <span>{statusLabel}</span>
        {health && !error && (
          <span className="hidden items-center gap-1 border-l border-current/20 pl-2 sm:inline-flex">
            <Database className="h-3 w-3" />
            <span>{health.database}</span>
          </span>
        )}
      </div>

      <button
        type="button"
        onClick={onRefresh}
        disabled={loading}
        className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 shadow-xs transition hover:border-indigo-200 hover:bg-indigo-50/50 hover:text-indigo-700 disabled:opacity-50"
        title="Refresh system health"
      >
        <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
        <span>Refresh</span>
      </button>
    </div>
  );
}
