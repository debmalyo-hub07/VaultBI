"use client";

import { useCallback, useEffect, useState } from "react";
import { motion } from "motion/react";
import { LayoutDashboard, RefreshCw } from "lucide-react";
import { ApiClientError, fetchAdminUsers, updateAdminUserRole } from "@/lib/api-client";
import type { AdminUserRecord } from "@/lib/types";

const ASSIGNABLE_ROLES: Array<{ value: AdminUserRecord["role"]; label: string }> = [
  { value: "executive_viewer", label: "Executive Viewer" },
  { value: "finance_analyst", label: "Finance Analyst" },
  { value: "compliance_officer", label: "Compliance Officer" },
  { value: "admin", label: "Administrator" },
];

interface TeamAccessPanelProps {
  currentAdminUserId?: string;
  onInspectUser?: (userId: string) => void;
  onUsersLoaded?: (users: AdminUserRecord[]) => void;
}

export function TeamAccessPanel({
  currentAdminUserId,
  onInspectUser,
  onUsersLoaded,
}: TeamAccessPanelProps) {
  const [users, setUsers] = useState<AdminUserRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [savingId, setSavingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadUsers = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const list = await fetchAdminUsers();
      setUsers(list);
      onUsersLoaded?.(list);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Unable to load users.");
    } finally {
      setLoading(false);
    }
  }, [onUsersLoaded]);

  useEffect(() => {
    void loadUsers();
  }, [loadUsers]);

  const handleRoleChange = async (userId: string, role: AdminUserRecord["role"]) => {
    setSavingId(userId);
    setError(null);
    try {
      await updateAdminUserRole(userId, role);
      setUsers((prev) => prev.map((u) => (u.user_id === userId ? { ...u, role } : u)));
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Failed to update role.");
    } finally {
      setSavingId(null);
    }
  };

  return (
    <div className="mx-auto max-w-5xl space-y-5 p-4 sm:p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold tracking-tight">Team Access Directory</h1>
          <p className="text-xs text-[var(--text-muted)]">
            Manage tenant workspace access assignments with full audit logging.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadUsers()}
          className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-card)] px-3 py-2 text-xs font-medium text-[var(--text-secondary)] hover:border-[var(--border-strong)] cursor-pointer"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "motion-safe:animate-spin" : ""}`} />
          <span>Refresh</span>
        </button>
      </div>

      {error && (
        <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-[var(--accent-danger)]">
          {error}
        </div>
      )}

      <motion.div
        initial={{ opacity: 0, y: 8 }}
        animate={{ opacity: 1, y: 0 }}
        className="overflow-x-auto rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)]"
      >
        <table className="w-full text-left text-xs">
          <thead className="border-b border-[var(--border-subtle)] text-[var(--text-muted)]">
            <tr>
              <th className="px-4 py-3 font-semibold uppercase tracking-wider text-[11px]">User</th>
              <th className="px-4 py-3 font-semibold uppercase tracking-wider text-[11px]">Email</th>
              <th className="px-4 py-3 font-semibold uppercase tracking-wider text-[11px]">Status</th>
              <th className="px-4 py-3 font-semibold uppercase tracking-wider text-[11px]">Access Level</th>
              {onInspectUser && (
                <th className="px-4 py-3 font-semibold uppercase tracking-wider text-[11px]">Dashboard</th>
              )}
            </tr>
          </thead>
          <tbody className="divide-y divide-[var(--border-subtle)]">
            {users.map((u) => {
              const isSelf = Boolean(currentAdminUserId && u.user_id === currentAdminUserId);
              return (
                <tr key={u.user_id} className="hover:bg-[var(--bg-elevated)]">
                  <td className="px-4 py-3 font-medium text-[var(--text-primary)]">
                    <div className="flex items-center gap-2">
                      <span>{u.username}</span>
                      {isSelf && (
                        <span className="rounded-full bg-indigo-500/15 px-2 py-0.5 font-mono text-[10px] text-indigo-400">
                          You
                        </span>
                      )}
                    </div>
                  </td>
                  <td className="px-4 py-3 font-mono text-[var(--text-secondary)]">{u.email}</td>
                  <td className="px-4 py-3">
                    <span
                      className={`rounded-full px-2.5 py-0.5 font-mono text-[11px] ${
                        u.is_verified && u.is_active
                          ? "status-success"
                          : "bg-amber-500/15 text-[var(--accent-warn)]"
                      }`}
                    >
                      {u.is_verified ? (u.is_active ? "Active" : "Disabled") : "Unverified"}
                    </span>
                  </td>
                  <td className="px-4 py-3">
                    <select
                      aria-label={`Access level for ${u.username}`}
                      disabled={savingId === u.user_id || isSelf}
                      title={isSelf ? "Active admin cannot modify their own role" : "Assign workspace role"}
                      value={u.role}
                      onChange={(e) =>
                        void handleRoleChange(u.user_id, e.target.value as AdminUserRecord["role"])
                      }
                      className="rounded-lg border border-[var(--border-strong)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-xs outline-none focus:border-[var(--accent-primary)] disabled:opacity-60"
                    >
                      {ASSIGNABLE_ROLES.map((r) => (
                        <option key={r.value} value={r.value}>
                          {r.label}
                        </option>
                      ))}
                    </select>
                  </td>
                  {onInspectUser && (
                    <td className="px-4 py-3">
                      <button
                        type="button"
                        onClick={() => onInspectUser(u.user_id)}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-[11px] font-medium text-[var(--text-primary)] transition hover:border-[var(--accent-primary)] cursor-pointer"
                      >
                        <LayoutDashboard className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
                        <span>View Dashboard</span>
                      </button>
                    </td>
                  )}
                </tr>
              );
            })}
          </tbody>
        </table>
      </motion.div>
    </div>
  );
}
