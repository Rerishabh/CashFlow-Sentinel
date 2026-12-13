import type { ReactNode } from "react";
import {
  AlertTriangle,
  BookOpen,
  Building2,
  CheckSquare,
  ClipboardCheck,
  CopyCheck,
  FileWarning,
  FolderSearch,
  History,
  LayoutDashboard,
  LogOut,
  Radar,
  Receipt,
  ShieldCheck,
  Sparkles,
  Users,
} from "lucide-react";
import { useAuth } from "../context/AuthContext";
import type { NavItem, NavigationSectionId } from "../types/dashboard";

interface DashboardLayoutProps {
  activeSection: NavigationSectionId;
  onSelectSection: (section: NavigationSectionId) => void;
  headerRight: ReactNode;
  children: ReactNode;
}

const NAV_ITEMS: NavItem[] = [
  { id: "overview", label: "Dashboard Overview" },
  { id: "intelligence", label: "Intelligence Engine" },
  { id: "investigations", label: "Investigations" },
  { id: "decisions", label: "Decision Recommendations" },
  { id: "approvals", label: "Finance Approvals" },
  { id: "validations", label: "Catalyst Validation" },
  { id: "zia", label: "Zia Advisory" },
  { id: "zoho-books", label: "Zoho Books (Read-Only)" },
  { id: "execution-readiness", label: "Execution Readiness" },
  { id: "audit-trail", label: "Audit Trail" },
  { id: "users", label: "User Management" },
  { id: "duplicate-payments", label: "Duplicate Payments", stageLabel: "Stage 6+" },
  { id: "overpayments", label: "Overpayments", stageLabel: "Stage 6+" },
  { id: "invoice-disputes", label: "Invoice Disputes", stageLabel: "Stage 6+" },
  { id: "credit-notes", label: "Credit Notes", stageLabel: "Stage 6+" },
];

const NAV_ICONS: Record<NavigationSectionId, typeof LayoutDashboard> = {
  overview: LayoutDashboard,
  intelligence: Radar,
  investigations: FolderSearch,
  decisions: ClipboardCheck,
  approvals: CheckSquare,
  validations: ShieldCheck,
  zia: Sparkles,
  "zoho-books": BookOpen,
  "execution-readiness": ShieldCheck,
  users: Users,
  "duplicate-payments": CopyCheck,
  overpayments: AlertTriangle,
  "invoice-disputes": FileWarning,
  "credit-notes": Receipt,
  "audit-trail": History,
};

export function DashboardLayout({
  activeSection,
  onSelectSection,
  headerRight,
  children,
}: DashboardLayoutProps) {
  const { user, logout, hasPermission } = useAuth();
  const visibleNavItems = NAV_ITEMS.filter((item) => {
    if (item.id === "users") return hasPermission("manage:users");
    if (item.id === "audit-trail") return hasPermission("read:audit_events");
    if (item.id === "approvals") return hasPermission("read:approvals");
    if (item.id === "validations") return hasPermission("read:validations");
    if (item.id === "zia") return hasPermission("read:zia_insights");
    if (item.id === "zoho-books") return hasPermission("read:zoho_books");
    if (item.id === "execution-readiness") return hasPermission("read:execution_intents");
    return true;
  });

  return (
    <div className="flex min-h-screen bg-slate-50 text-slate-900">
      {/* Sidebar */}
      <aside className="hidden w-72 shrink-0 flex-col border-r border-slate-200 bg-white lg:flex">
        <div className="border-b border-slate-200 px-6 py-5">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-indigo-600 text-white shadow-xs">
              <ShieldCheck className="h-5 w-5" />
            </div>
            <div>
              <span className="block text-base font-bold tracking-tight text-slate-900">
                CashFlow Sentinel
              </span>
              <span className="block text-xs font-medium text-indigo-600">
                Financial Operations
              </span>
            </div>
          </div>

          <div className="mt-4 flex items-center gap-2 rounded-lg border border-blue-100 bg-blue-50/70 px-3 py-2 text-xs text-slate-700">
            <Building2 className="h-4 w-4 shrink-0 text-indigo-600" />
            <span className="truncate font-semibold">Apex Logistics Pvt. Ltd.</span>
          </div>
        </div>

        <nav className="flex-1 space-y-1 px-3 py-4" aria-label="Sidebar Navigation">
          {visibleNavItems.map((item) => {
            const Icon = NAV_ICONS[item.id];
            const isActive = activeSection === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => onSelectSection(item.id)}
                className={`flex w-full items-center justify-between rounded-lg px-3 py-2.5 text-left text-sm font-medium transition ${
                  isActive
                    ? "bg-indigo-50 text-indigo-700"
                    : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
                }`}
              >
                <span className="flex items-center gap-3">
                  <Icon
                    className={`h-4 w-4 ${isActive ? "text-indigo-600" : "text-slate-400"}`}
                  />
                  <span>{item.label}</span>
                </span>
                {item.stageLabel && (
                  <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold text-slate-500">
                    {item.stageLabel}
                  </span>
                )}
              </button>
            );
          })}
        </nav>

        <div className="space-y-3 border-t border-slate-200 p-4">
          {user && (
            <div className="rounded-lg border border-slate-200 bg-white p-3">
              <div className="flex items-center justify-between gap-2">
                <span className="truncate text-xs font-semibold text-slate-900">
                  {user.full_name}
                </span>
                <span className="rounded bg-indigo-50 px-1.5 py-0.5 text-[10px] font-semibold text-indigo-700">
                  {user.role}
                </span>
              </div>
              <p className="mt-0.5 truncate text-[11px] text-slate-500">{user.email}</p>
              <button
                type="button"
                onClick={() => void logout()}
                className="mt-2.5 inline-flex w-full items-center justify-center gap-1.5 rounded-md border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs font-medium text-slate-700 transition hover:border-rose-200 hover:bg-rose-50 hover:text-rose-700"
              >
                <LogOut className="h-3.5 w-3.5" />
                <span>Sign out</span>
              </button>
            </div>
          )}

          <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
            <p className="text-[11px] font-semibold tracking-wide text-slate-500 uppercase">
              Control Principle
            </p>
            <p className="mt-1 text-xs leading-relaxed text-slate-700">
              Zia recommends. Catalyst validates. Finance authorizes. Zoho executes.
            </p>
          </div>
        </div>
      </aside>

      {/* Main Content */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-10 border-b border-slate-200 bg-white/95 px-6 py-4 backdrop-blur-xs">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div>
              <div className="flex items-center gap-2 lg:hidden">
                <ShieldCheck className="h-5 w-5 text-indigo-600" />
                <span className="text-sm font-bold text-slate-900">CashFlow Sentinel</span>
                <span className="text-xs text-slate-400">•</span>
                <span className="text-xs font-medium text-slate-600">
                  Apex Logistics Pvt. Ltd.
                </span>
              </div>
              <h1 className="text-lg font-semibold tracking-tight text-slate-900">
                Financial Operations Command Center
              </h1>
              <p className="text-xs text-slate-500">
                Stage 1 Foundation — Read-only preview with demo metrics
              </p>
            </div>

            {headerRight}
          </div>
        </header>

        <main className="flex-1 px-6 py-6">{children}</main>
      </div>
    </div>
  );
}
