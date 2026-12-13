import { useEffect, useState } from "react";
import { CloudOff, Link2 } from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { fetchZohoStatus, type ZohoConnectionStatus } from "../services/zohoService";

const STATE_STYLES: Record<ZohoConnectionStatus["connection_state"], string> = {
  ready: "border-emerald-200 bg-emerald-50 text-emerald-700",
  not_configured: "border-amber-200 bg-amber-50 text-amber-800",
  reconnect_required: "border-rose-200 bg-rose-50 text-rose-700",
  disabled: "border-slate-200 bg-slate-100 text-slate-600",
};

export function ZohoStatusBadge() {
  const { hasPermission } = useAuth();
  const canRead = hasPermission("read:zoho_status");
  const [status, setStatus] = useState<ZohoConnectionStatus | null>(null);

  useEffect(() => {
    if (!canRead) return;
    const controller = new AbortController();
    fetchZohoStatus(controller.signal)
      .then((data) => {
        if (data && typeof data.connection_state === "string") {
          setStatus(data);
        }
      })
      .catch(() => {
        // Non-blocking status pill
      });
    return () => controller.abort();
  }, [canRead]);

  if (!canRead || !status) {
    return null;
  }

  const label =
    status.connection_state === "ready"
      ? `Zoho Ready (.${status.region ?? "in"})`
      : status.connection_state === "not_configured"
        ? "Zoho Not Configured"
        : status.connection_state === "reconnect_required"
          ? "Zoho Reconnect Required"
          : "Zoho Disabled";

  return (
    <div
      className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium ${STATE_STYLES[status.connection_state]}`}
      title={status.message}
    >
      {status.connection_state === "disabled" ? (
        <CloudOff className="h-3.5 w-3.5" />
      ) : (
        <Link2 className="h-3.5 w-3.5" />
      )}
      <span>{label}</span>
    </div>
  );
}
