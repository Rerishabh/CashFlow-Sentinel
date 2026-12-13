import { useCallback, useEffect, useState, type FormEvent } from "react";
import { AlertCircle, ShieldAlert, UserPlus, Users } from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { ApiError } from "../services/apiClient";
import {
  createUserAccount,
  fetchUsers,
  updateUserAccount,
  updateUserStatus,
} from "../services/userService";
import type { UserRecord, UserRole } from "../types/auth";

const ROLE_LABELS: Record<UserRole, string> = {
  OPS_ADMIN: "Ops Admin",
  SUPPORT_AGENT: "Support Agent",
  FINANCE_APPROVER: "Finance Approver",
};

export function UsersPage() {
  const { user: currentUser, hasPermission } = useAuth();
  const canManageUsers = hasPermission("manage:users");

  const [users, setUsers] = useState<UserRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionMsg, setActionMsg] = useState<string | null>(null);

  // Create form state
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState<UserRole>("SUPPORT_AGENT");
  const [creating, setCreating] = useState(false);

  const loadUsers = useCallback(async (signal?: AbortSignal) => {
    if (!canManageUsers) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const data = await fetchUsers({ page: 1, page_size: 100 }, signal);
      setUsers(data.items);
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      setError(err instanceof Error ? err.message : "Failed to load user accounts");
    } finally {
      setLoading(false);
    }
  }, [canManageUsers]);

  useEffect(() => {
    const controller = new AbortController();
    void loadUsers(controller.signal);
    return () => controller.abort();
  }, [loadUsers]);

  if (!canManageUsers) {
    return (
      <div
        role="alert"
        className="mx-auto max-w-xl rounded-xl border border-rose-200 bg-rose-50 p-6 text-center"
      >
        <ShieldAlert className="mx-auto h-8 w-8 text-rose-600" />
        <h2 className="mt-3 text-base font-semibold text-rose-900">Access Restricted</h2>
        <p className="mt-1 text-sm text-rose-800">
          Only <strong>OPS_ADMIN</strong> users can access User Management.
        </p>
      </div>
    );
  }

  const handleCreateUser = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setActionMsg(null);
    setCreating(true);
    try {
      const created = await createUserAccount({
        full_name: fullName,
        email,
        password,
        role,
        is_active: true,
      });
      setFullName("");
      setEmail("");
      setPassword("");
      setRole("SUPPORT_AGENT");
      setActionMsg(`Created user ${created.email} (${created.role}).`);
      await loadUsers();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to create user");
    } finally {
      setCreating(false);
    }
  };

  const handleToggleStatus = async (target: UserRecord) => {
    setError(null);
    setActionMsg(null);
    try {
      const updated = await updateUserStatus(target.user_id, !target.is_active);
      setActionMsg(
        `${updated.email} is now ${updated.is_active ? "active" : "inactive"}.`,
      );
      await loadUsers();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update user status");
    }
  };

  const handleRoleChange = async (target: UserRecord, newRole: UserRole) => {
    if (newRole === target.role) return;
    setError(null);
    setActionMsg(null);
    try {
      const updated = await updateUserAccount(target.user_id, { role: newRole });
      setActionMsg(`Updated ${updated.email} role to ${updated.role}.`);
      await loadUsers();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update user role");
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center gap-3 rounded-xl border border-blue-200 bg-blue-50/70 px-4 py-3 text-sm text-slate-700">
        <Users className="h-4 w-4 shrink-0 text-indigo-600" />
        <div>
          <span className="font-semibold text-slate-900">User Management (OPS_ADMIN):</span>{" "}
          Manage role-based accounts. Self-deactivation and last-admin lockout are blocked
          server-side.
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

      {actionMsg && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800">
          {actionMsg}
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
        {/* Create User Form */}
        <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <div className="flex items-center gap-2">
            <UserPlus className="h-4 w-4 text-indigo-600" />
            <h2 className="text-base font-semibold text-slate-900">Create User</h2>
          </div>

          <form onSubmit={(e) => void handleCreateUser(e)} className="mt-4 space-y-3.5">
            <div>
              <label htmlFor="new-fullname" className="block text-xs font-semibold text-slate-700">
                Full Name
              </label>
              <input
                id="new-fullname"
                type="text"
                required
                minLength={2}
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm outline-none focus:border-indigo-500"
              />
            </div>

            <div>
              <label htmlFor="new-email" className="block text-xs font-semibold text-slate-700">
                Email Address
              </label>
              <input
                id="new-email"
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm outline-none focus:border-indigo-500"
              />
            </div>

            <div>
              <label htmlFor="new-password" className="block text-xs font-semibold text-slate-700">
                Password (min 8 chars)
              </label>
              <input
                id="new-password"
                type="password"
                required
                minLength={8}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm outline-none focus:border-indigo-500"
              />
            </div>

            <div>
              <label htmlFor="new-role" className="block text-xs font-semibold text-slate-700">
                Role
              </label>
              <select
                id="new-role"
                value={role}
                onChange={(e) => setRole(e.target.value as UserRole)}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm outline-none focus:border-indigo-500"
              >
                <option value="SUPPORT_AGENT">SUPPORT_AGENT</option>
                <option value="FINANCE_APPROVER">FINANCE_APPROVER</option>
                <option value="OPS_ADMIN">OPS_ADMIN</option>
              </select>
            </div>

            <button
              type="submit"
              disabled={creating}
              className="w-full rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white shadow-xs transition hover:bg-indigo-700 disabled:opacity-60"
            >
              {creating ? "Creating..." : "Create User Account"}
            </button>
          </form>
        </section>

        {/* Users Table */}
        <section className="rounded-xl border border-slate-200 bg-white shadow-xs xl:col-span-2">
          <div className="border-b border-slate-200 px-5 py-4">
            <h2 className="text-base font-semibold text-slate-900">User Directory</h2>
          </div>

          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
              <thead className="bg-slate-50/80 text-xs font-semibold tracking-wide text-slate-500 uppercase">
                <tr>
                  <th className="px-5 py-3">User</th>
                  <th className="px-5 py-3">Role</th>
                  <th className="px-5 py-3">Status</th>
                  <th className="px-5 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 bg-white">
                {loading ? (
                  <tr>
                    <td colSpan={4} className="px-5 py-8 text-center text-slate-500">
                      Loading users...
                    </td>
                  </tr>
                ) : (
                  users.map((u) => {
                    const isSelf = currentUser?.user_id === u.user_id;
                    return (
                      <tr key={u.user_id} className="hover:bg-blue-50/20">
                        <td className="px-5 py-3.5">
                          <div className="font-semibold text-slate-900">
                            {u.full_name}{" "}
                            {isSelf && (
                              <span className="ml-1 rounded bg-indigo-50 px-1.5 py-0.5 text-[10px] font-semibold text-indigo-700">
                                You
                              </span>
                            )}
                          </div>
                          <div className="text-xs text-slate-500">{u.email}</div>
                        </td>
                        <td className="px-5 py-3.5">
                          <select
                            aria-label={`Role for ${u.email}`}
                            value={u.role}
                            onChange={(e) =>
                              void handleRoleChange(u, e.target.value as UserRole)
                            }
                            className="rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs font-medium text-slate-800"
                          >
                            <option value="SUPPORT_AGENT">{ROLE_LABELS.SUPPORT_AGENT}</option>
                            <option value="FINANCE_APPROVER">
                              {ROLE_LABELS.FINANCE_APPROVER}
                            </option>
                            <option value="OPS_ADMIN">{ROLE_LABELS.OPS_ADMIN}</option>
                          </select>
                        </td>
                        <td className="px-5 py-3.5">
                          <span
                            className={`inline-flex rounded-full border px-2.5 py-0.5 text-xs font-medium ${
                              u.is_active
                                ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                                : "border-slate-200 bg-slate-100 text-slate-600"
                            }`}
                          >
                            {u.is_active ? "Active" : "Inactive"}
                          </span>
                        </td>
                        <td className="px-5 py-3.5 text-right">
                          <button
                            type="button"
                            onClick={() => void handleToggleStatus(u)}
                            className="rounded-lg border border-slate-200 bg-white px-3 py-1 text-xs font-medium text-slate-700 transition hover:border-indigo-200 hover:bg-indigo-50 hover:text-indigo-700"
                          >
                            {u.is_active ? "Deactivate" : "Activate"}
                          </button>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </section>
      </div>
    </div>
  );
}
