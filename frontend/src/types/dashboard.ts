export interface HealthStatus {
  status: "healthy" | "degraded";
  service: string;
  company: string;
  version: string;
  environment: string;
  database: "connected" | "disconnected";
  timestamp: string;
}

export type NavigationSectionId =
  | "overview"
  | "intelligence"
  | "investigations"
  | "decisions"
  | "approvals"
  | "validations"
  | "zia"
  | "zoho-books"
  | "execution-readiness"
  | "users"
  | "duplicate-payments"
  | "overpayments"
  | "invoice-disputes"
  | "credit-notes"
  | "audit-trail";

export interface NavItem {
  id: NavigationSectionId;
  label: string;
  stageLabel?: string;
}

export interface KpiCardItem {
  id: string;
  title: string;
  value: string;
  subtitle: string;
  trendLabel: string;
  isDemo: true;
}

export interface DemoActivityItem {
  id: string;
  timestamp: string;
  category: "Duplicate Payment" | "Overpayment" | "Invoice Dispute" | "Credit Note";
  reference: string;
  vendor: string;
  amount: string;
  stageStatus: "Demo — Awaiting Finance Review" | "Demo — Rule Flagged" | "Demo — Drafted";
}
