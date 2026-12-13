import { Info, Lock } from "lucide-react";
import { KpiCard } from "../components/KpiCard";
import { RecentActivityTable } from "../components/RecentActivityTable";
import type {
  DemoActivityItem,
  KpiCardItem,
  NavigationSectionId,
} from "../types/dashboard";

interface DashboardOverviewPageProps {
  activeSection: NavigationSectionId;
  onReturnToOverview: () => void;
}

const DEMO_KPIS: KpiCardItem[] = [
  {
    id: "duplicate-alerts",
    title: "Duplicate Payment Alerts",
    value: "3",
    subtitle: "Potential double-billed entries",
    trendLabel: "₹1,42,500 at risk",
    isDemo: true,
  },
  {
    id: "overpayment-exposure",
    title: "Overpayment Exposure",
    value: "₹68,200",
    subtitle: "Across 2 freight vendor bills",
    trendLabel: "Needs validation",
    isDemo: true,
  },
  {
    id: "open-disputes",
    title: "Open Invoice Disputes",
    value: "4",
    subtitle: "Rate & detention variances",
    trendLabel: "2 high priority",
    isDemo: true,
  },
  {
    id: "credit-notes",
    title: "Credit-Note Opportunities",
    value: "₹94,000",
    subtitle: "Eligible SLA & rebate claims",
    trendLabel: "5 draft candidates",
    isDemo: true,
  },
];

const DEMO_ACTIVITY: DemoActivityItem[] = [
  {
    id: "act-1",
    timestamp: "2026-12-13 14:20 IST",
    category: "Duplicate Payment",
    reference: "INV-APX-2026-8841",
    vendor: "Deccan Freight Carriers Pvt. Ltd.",
    amount: "₹84,500.00",
    stageStatus: "Demo — Awaiting Finance Review",
  },
  {
    id: "act-2",
    timestamp: "2026-12-13 13:05 IST",
    category: "Overpayment",
    reference: "BILL-TRN-2026-4419",
    vendor: "Western Corridor Fleet Services",
    amount: "₹42,200.00",
    stageStatus: "Demo — Rule Flagged",
  },
  {
    id: "act-3",
    timestamp: "2026-12-13 11:40 IST",
    category: "Invoice Dispute",
    reference: "INV-APX-2026-8790",
    vendor: "Kaveri Container Lines",
    amount: "₹1,15,000.00",
    stageStatus: "Demo — Awaiting Finance Review",
  },
  {
    id: "act-4",
    timestamp: "2026-12-12 17:55 IST",
    category: "Credit Note",
    reference: "CN-CAND-2026-0192",
    vendor: "Horizon Cold Chain Logistics",
    amount: "₹36,000.00",
    stageStatus: "Demo — Drafted",
  },
];

export function DashboardOverviewPage({
  activeSection,
  onReturnToOverview,
}: DashboardOverviewPageProps) {
  if (activeSection !== "overview") {
    return (
      <div className="mx-auto max-w-3xl rounded-xl border border-slate-200 bg-white p-8 text-center shadow-xs">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-indigo-50 text-indigo-600">
          <Lock className="h-5 w-5" />
        </div>
        <h2 className="mt-4 text-lg font-semibold text-slate-900">
          Module Scheduled for Stage 2+
        </h2>
        <p className="mt-2 text-sm text-slate-600">
          This workspace is currently in <strong>Stage 1 (Project Foundation)</strong>. Live Zoho
          integrations, Catalyst validation rules, and write-enabled approval actions are
          intentionally disabled.
        </p>
        <button
          type="button"
          onClick={onReturnToOverview}
          className="mt-5 inline-flex items-center rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white shadow-xs transition hover:bg-indigo-700"
        >
          Return to Dashboard Overview
        </button>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* Safety / Demo Notice Banner */}
      <div className="flex items-start gap-3 rounded-xl border border-blue-200 bg-blue-50/70 px-4 py-3 text-sm text-slate-700">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-indigo-600" />
        <div>
          <span className="font-semibold text-slate-900">Stage 1 Sandbox Mode:</span> All KPI
          cards and activity rows below display <strong>static demo data</strong> for{" "}
          <strong>Apex Logistics Pvt. Ltd.</strong> No live Zoho services, AI inference, or
          financial write operations are active.
        </div>
      </div>

      {/* KPI Grid */}
      <section aria-label="Key Performance Indicators">
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {DEMO_KPIS.map((item) => (
            <KpiCard key={item.id} item={item} />
          ))}
        </div>
      </section>

      {/* Recent Activity */}
      <RecentActivityTable items={DEMO_ACTIVITY} />
    </div>
  );
}
