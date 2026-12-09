"use client";

import { useCallback, useEffect, useState } from "react";
import { motion } from "motion/react";
import { LayoutDashboard, RefreshCw } from "lucide-react";
import { ApiClientError, fetchAdminUsers, updateAdminUserRole } from "@/lib/api-client";
import type { AdminUserRecord } from "@/lib/types";

const ASSIGNABLE_ROLES = [
  { value: "executive_viewer", label: "Executive Viewer", impact: "Aggregate financial views. CSV exports and approvals are unavailable." },
  { value: "finance_analyst", label: "Finance Analyst", impact: "Settlement, transaction, and ledger views with permitted CSV exports." },
  { value: "compliance_officer", label: "Compliance Officer", impact: "Dispute and risk views, permitted CSV exports, and approval review." },
] as const;
type AssignableRole = (typeof ASSIGNABLE_ROLES)[number]["value"];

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
  const [draft, setDraft] = useState<{ user: AdminUserRecord; role: AssignableRole } | null>(null);
  const [notice, setNotice] = useState("");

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

  const handleRoleChange = async (user: AdminUserRecord, role: AssignableRole) => {
    setSavingId(user.user_id);
    setError(null);
    try {
      await updateAdminUserRole(user.user_id, role, user.role);
      setUsers((prev) => prev.map((row) => (row.user_id === user.user_id ? { ...row, role } : row)));
      setDraft(null);
      setNotice("Role changed. The user will need to sign in again.");
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Failed to update role.");
    } finally {
      setSavingId(null);
    }
  };
  const newRole = ASSIGNABLE_ROLES.find((role) => role.value === draft?.role);
  const oldRole = ASSIGNABLE_ROLES.find((role) => role.value === draft?.user.role);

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
        <div role="alert" className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-[var(--accent-danger)]">
          {error}
        </div>
      )}
      {notice && <p role="status" className="text-xs text-[var(--accent-success)]">{notice}</p>}
      {draft && newRole && <section role="region" aria-label="Confirm role change"
        className="space-y-2 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-card)] p-3 text-sm">
        <p>{draft.user.username} · {oldRole?.label} → {newRole.label}</p>
        <p className="text-xs text-[var(--text-secondary)]">{newRole.impact} Current sessions end when you apply this change.</p>
        <div className="flex gap-2">
          <button type="button" disabled={savingId !== null}
            className="rounded-lg bg-[var(--accent-primary)] px-3 py-2 text-xs text-[var(--accent-primary-fg)]"
            onClick={() => void handleRoleChange(draft.user, draft.role)}>Apply role change</button>
          <button type="button" disabled={savingId !== null} className="rounded-lg border px-3 py-2 text-xs" onClick={() => setDraft(null)}>Cancel</button>
        </div>
      </section>}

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
                    {u.role === "admin" ? <span>Administrator</span> : <select
                      aria-label={`Access level for ${u.username}`}
                      disabled={savingId !== null || isSelf}
                      title={isSelf ? "Active admin cannot modify their own role" : "Assign workspace role"}
                      value={draft?.user.user_id === u.user_id ? draft.role : u.role}
                      onChange={(event) => {
                        const role = event.target.value as AssignableRole;
                        setNotice("");
                        setDraft(role === u.role ? null : { user: u, role });
                      }}
                      className="rounded-lg border border-[var(--border-strong)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-xs outline-none focus:border-[var(--accent-primary)] disabled:opacity-60"
                    >
                      {ASSIGNABLE_ROLES.map((r) => (
                        <option key={r.value} value={r.value}>
                          {r.label}
                        </option>
                      ))}
                    </select>}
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
