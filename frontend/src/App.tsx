import { useCallback, useEffect, useState } from "react";
import { SystemStatusIndicator } from "./components/SystemStatusIndicator";
import { ZohoStatusBadge } from "./components/ZohoStatusBadge";
import { AuthProvider, useAuth } from "./context/AuthContext";
import { DashboardLayout } from "./layouts/DashboardLayout";
import { ApprovalsPage } from "./pages/ApprovalsPage";
import { AuditTrailPage } from "./pages/AuditTrailPage";
import { CategoryFindingsPage } from "./pages/CategoryFindingsPage";
import { DashboardOverviewPage } from "./pages/DashboardOverviewPage";
import { DecisionsPage } from "./pages/DecisionsPage";
import { ExecutionReadinessPage } from "./pages/ExecutionReadinessPage";
import { IntelligencePage } from "./pages/IntelligencePage";
import { InvestigationsPage } from "./pages/InvestigationsPage";
import { LoginPage } from "./pages/LoginPage";
import { UsersPage } from "./pages/UsersPage";
import { ValidationsPage } from "./pages/ValidationsPage";
import { ZiaInsightsPage } from "./pages/ZiaInsightsPage";
import { ZohoBooksPage } from "./pages/ZohoBooksPage";
import { fetchSystemHealth } from "./services/healthService";
import type { HealthStatus, NavigationSectionId } from "./types/dashboard";

function AppContent() {
  const { user, loading: authLoading } = useAuth();
  const [activeSection, setActiveSection] = useState<NavigationSectionId>("overview");
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [loadingHealth, setLoadingHealth] = useState<boolean>(true);
  const [healthError, setHealthError] = useState<string | null>(null);

  const loadHealth = useCallback(async (signal?: AbortSignal) => {
    setLoadingHealth(true);
    setHealthError(null);
    try {
      const data = await fetchSystemHealth(signal);
      setHealth(data);
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      setHealth(null);
      setHealthError(err instanceof Error ? err.message : "Unable to reach backend");
    } finally {
      setLoadingHealth(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void loadHealth(controller.signal);
    return () => controller.abort();
  }, [loadHealth]);

  if (authLoading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 text-sm text-slate-600">
        Verifying session...
      </div>
    );
  }

  if (!user) {
    return (
      <LoginPage
        health={health}
        loadingHealth={loadingHealth}
        healthError={healthError}
        onRefreshHealth={() => void loadHealth()}
      />
    );
  }

  return (
    <DashboardLayout
      activeSection={activeSection}
      onSelectSection={setActiveSection}
      headerRight={
        <div className="flex flex-wrap items-center gap-2.5">
          <ZohoStatusBadge />
          <SystemStatusIndicator
            health={health}
            loading={loadingHealth}
            error={healthError}
            onRefresh={() => void loadHealth()}
          />
        </div>
      }
    >
      {activeSection === "intelligence" ? (
        <IntelligencePage />
      ) : activeSection === "investigations" ? (
        <InvestigationsPage />
      ) : activeSection === "decisions" ? (
        <DecisionsPage />
      ) : activeSection === "approvals" ? (
        <ApprovalsPage />
      ) : activeSection === "validations" ? (
        <ValidationsPage />
      ) : activeSection === "zia" ? (
        <ZiaInsightsPage />
      ) : activeSection === "zoho-books" ? (
        <ZohoBooksPage />
      ) : activeSection === "execution-readiness" ? (
        <ExecutionReadinessPage />
      ) : activeSection === "audit-trail" ? (
        <AuditTrailPage />
      ) : activeSection === "users" ? (
        <UsersPage />
      ) : activeSection === "duplicate-payments" ||
        activeSection === "overpayments" ||
        activeSection === "invoice-disputes" ||
        activeSection === "credit-notes" ? (
        <CategoryFindingsPage
          categoryId={activeSection}
          onOpenIntelligence={() => setActiveSection("intelligence")}
        />
      ) : (
        <DashboardOverviewPage
          activeSection={activeSection}
          onReturnToOverview={() => setActiveSection("overview")}
        />
      )}
    </DashboardLayout>
  );
}

export function App() {
  return (
    <AuthProvider>
      <AppContent />
    </AuthProvider>
  );
}

export default App;
