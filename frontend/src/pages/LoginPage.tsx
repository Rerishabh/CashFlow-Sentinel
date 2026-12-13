import { useState, type FormEvent } from "react";
import { AlertCircle, Building2, Lock, ShieldCheck } from "lucide-react";
import { SystemStatusIndicator } from "../components/SystemStatusIndicator";
import { useAuth } from "../context/AuthContext";
import { ApiError } from "../services/apiClient";
import type { HealthStatus } from "../types/dashboard";

interface LoginPageProps {
  health: HealthStatus | null;
  loadingHealth: boolean;
  healthError: string | null;
  onRefreshHealth: () => void;
}

export function LoginPage({
  health,
  loadingHealth,
  healthError,
  onRefreshHealth,
}: LoginPageProps) {
  const { login, sessionNotice, clearSessionNotice } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    clearSessionNotice();
    setSubmitting(true);
    try {
      await login(email, password);
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError("Unable to sign in. Please verify your connection and credentials.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="flex min-h-screen flex-col bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white px-6 py-4">
        <div className="mx-auto flex max-w-5xl items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-indigo-600 text-white shadow-xs">
              <ShieldCheck className="h-5 w-5" />
            </div>
            <div>
              <span className="block text-sm font-bold text-slate-900">CashFlow Sentinel</span>
              <span className="block text-xs text-slate-500">Apex Logistics Pvt. Ltd.</span>
            </div>
          </div>

          <SystemStatusIndicator
            health={health}
            loading={loadingHealth}
            error={healthError}
            onRefresh={onRefreshHealth}
          />
        </div>
      </header>

      <main className="flex flex-1 items-center justify-center px-4 py-12">
        <div className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-8 shadow-xs">
          <div className="flex items-center gap-2 rounded-lg border border-blue-100 bg-blue-50/70 px-3 py-2 text-xs text-slate-700">
            <Building2 className="h-4 w-4 shrink-0 text-indigo-600" />
            <span className="font-semibold">Apex Logistics Pvt. Ltd.</span>
          </div>

          <h1 className="mt-5 text-xl font-bold tracking-tight text-slate-900">
            Sign in to CashFlow Sentinel
          </h1>
          <p className="mt-1 text-xs text-slate-500">
            Role-based access control for financial operations.
          </p>

          {(sessionNotice || error) && (
            <div
              role="alert"
              className="mt-4 flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2.5 text-xs text-rose-800"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
              <span>{error || sessionNotice}</span>
            </div>
          )}

          <form onSubmit={(e) => void handleSubmit(e)} className="mt-5 space-y-4">
            <div>
              <label
                htmlFor="login-email"
                className="block text-xs font-semibold text-slate-700"
              >
                Work Email
              </label>
              <input
                id="login-email"
                type="email"
                required
                autoComplete="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="name@apexlogistics.local"
                className="mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 outline-none transition focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100"
              />
            </div>

            <div>
              <label
                htmlFor="login-password"
                className="block text-xs font-semibold text-slate-700"
              >
                Password
              </label>
              <input
                id="login-password"
                type="password"
                required
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Enter your password"
                className="mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 outline-none transition focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100"
              />
            </div>

            <button
              type="submit"
              disabled={submitting}
              className="inline-flex w-full items-center justify-center gap-2 rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white shadow-xs transition hover:bg-indigo-700 disabled:opacity-60"
            >
              <Lock className="h-4 w-4" />
              <span>{submitting ? "Signing in..." : "Sign in"}</span>
            </button>
          </form>

          <p className="mt-6 border-t border-slate-100 pt-4 text-center text-[11px] text-slate-500">
            Zia recommends. Catalyst validates. Finance authorizes. Zoho executes.
          </p>
        </div>
      </main>
    </div>
  );
}
