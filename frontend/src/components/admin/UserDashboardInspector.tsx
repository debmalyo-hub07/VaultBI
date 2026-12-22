"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { motion } from "motion/react";
import { Activity, MessageSquare, RefreshCw, Shield, Users } from "lucide-react";
import { ApiClientError, fetchAdminUserDashboard } from "@/lib/api-client";
import type { AdminUserRecord, UserDashboardPayload } from "@/lib/types";
import { DataResultsTable } from "@/components/copilot/DataResultsTable";
import { KpiBentoGrid } from "@/components/copilot/KpiBentoGrid";
import { VegaChartCard } from "@/components/copilot/VegaChartCard";

interface UserDashboardInspectorProps {
  users: AdminUserRecord[];
  selectedUserId: string | null;
  onSelectUser: (userId: string) => void;
}

export function UserDashboardInspector({
  users,
  selectedUserId,
  onSelectUser,
}: UserDashboardInspectorProps) {
  const latest = useRef(0);
  const [payload, setPayload] = useState<UserDashboardPayload | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadDashboard = useCallback(async (userId: string) => {
    const id = ++latest.current;
    setPayload(null);
    setLoading(true);
    setError(null);
    try {
      const data = await fetchAdminUserDashboard(userId);
      if (id !== latest.current) return;
      if (data.user.user_id !== userId) throw new Error("Unexpected dashboard user");
      setPayload(data);
    } catch (err) {
      if (id !== latest.current) return;
      setError(err instanceof ApiClientError ? err.message : "Failed to load user dashboard.");
    } finally {
      if (id === latest.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!selectedUserId && users.length > 0) {
      onSelectUser(users[0].user_id);
      return;
    }
    if (selectedUserId) {
      void loadDashboard(selectedUserId);
      return () => { latest.current++; };
    }
    setLoading(false);
    setError(null);
    setPayload(null);
  }, [loadDashboard, onSelectUser, selectedUserId, users]);

  return (
    <div className="mx-auto max-w-6xl space-y-5 p-4 sm:p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold tracking-tight">User-Wise BI Dashboards</h1>
          <p className="text-xs text-[var(--text-muted)]">
            Inspect any tenant account&apos;s scoped 30-day KPIs, threads, and governance audit runs without leaving the Admin Portal.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <div className="flex items-center gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-card)] px-3 py-1.5">
            <Users className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
            <select
              aria-label="Select user dashboard"
              value={selectedUserId ?? ""}
              onChange={(e) => onSelectUser(e.target.value)}
              className="bg-transparent text-xs font-medium text-[var(--text-primary)] outline-none"
            >
              {users.map((u) => (
                <option key={u.user_id} value={u.user_id} className="bg-[var(--bg-card)]">
                  {u.username} ({u.role})
                </option>
              ))}
            </select>
          </div>

          {selectedUserId && (
            <button
              type="button"
              onClick={() => void loadDashboard(selectedUserId)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-card)] px-3 py-2 text-xs font-medium text-[var(--text-secondary)] hover:border-[var(--border-strong)] cursor-pointer"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "motion-safe:animate-spin" : ""}`} />
              <span>Refresh</span>
            </button>
          )}
        </div>
      </div>

      {error && (
        <div role="alert" className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-[var(--accent-danger)]">
          {error}
        </div>
      )}

      {loading && (
        <div className="space-y-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {[0, 1, 2, 3].map((i) => (
              <div
                key={i}
                className="h-24 motion-safe:animate-pulse rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-card)]"
              />
            ))}
          </div>
          <div className="h-64 motion-safe:animate-pulse rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)]" />
        </div>
      )}

      {!loading && payload && payload.user.user_id === selectedUserId && (
        <motion.div
          key={payload.user.user_id}
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.25 }}
          className="space-y-5"
        >
          {/* User Identity & Scoped Capability Banner */}
          <div className="grid grid-cols-1 gap-3 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4 sm:grid-cols-4">
            <div>
              <div className="text-[11px] uppercase tracking-wider text-[var(--text-muted)]">User</div>
              <div className="mt-1 text-sm font-semibold text-[var(--text-primary)]">{payload.user.username}</div>
              <div className="font-mono text-[11px] text-[var(--text-muted)]">{payload.user.email}</div>
            </div>
            <div>
              <div className="text-[11px] uppercase tracking-wider text-[var(--text-muted)]">Assigned Role</div>
              <div className="mt-1 inline-flex items-center gap-1.5 rounded-full bg-[color-mix(in_srgb,var(--accent-primary)_14%,transparent)] px-2.5 py-0.5 font-mono text-xs text-[var(--accent-primary)]">
                <Shield className="h-3 w-3" />
                <span>{payload.capability.role}</span>
              </div>
              <div className="mt-1 font-mono text-[11px] text-[var(--text-muted)]">
                DB role: {payload.capability.db_role}
              </div>
            </div>
            <div>
              <div className="text-[11px] uppercase tracking-wider text-[var(--text-muted)]">Session State</div>
              <div className="mt-1 text-sm font-semibold text-[var(--text-primary)]">
                {payload.user.active_session_count} active session
                {payload.user.active_session_count === 1 ? "" : "s"}
              </div>
              <div className="text-[11px] text-[var(--text-muted)]">
                CSV export: {payload.capability.can_export_csv ? "Enabled" : "Restricted"}
              </div>
            </div>
            <div>
              <div className="text-[11px] uppercase tracking-wider text-[var(--text-muted)]">Snapshot Time</div>
              <div className="mt-1 font-mono text-sm font-semibold text-[var(--text-primary)]">
                {payload.overview.db_execution_ms} ms
              </div>
              <div className="text-[11px] text-[var(--text-muted)]">
                {payload.capability.allowed_views.length} authorized views
              </div>
            </div>
          </div>

          <KpiBentoGrid cards={payload.overview.kpi_cards} />

          {payload.overview.vega_lite_spec && (
            <VegaChartCard spec={payload.overview.vega_lite_spec} />
          )}

          {payload.overview.rows.length > 0 && (
            <DataResultsTable columns={payload.overview.columns} rows={payload.overview.rows} />
          )}

          {/* User-Wise Conversations & Audit Trail */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4">
              <div className="mb-3 flex items-center gap-2">
                <MessageSquare className="h-4 w-4 text-[var(--accent-primary)]" />
                <h2 className="text-sm font-semibold">Recent Chat Threads ({payload.recent_threads.length})</h2>
              </div>
              {payload.recent_threads.length === 0 ? (
                <p className="text-xs text-[var(--text-muted)]">No conversations recorded for this user yet.</p>
              ) : (
                <div className="space-y-2">
                  {payload.recent_threads.map((t) => (
                    <div
                      key={t.thread_id}
                      className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3 py-2.5"
                    >
                      <div className="truncate text-xs font-medium text-[var(--text-primary)]">{t.title}</div>
                      <div className="mt-0.5 font-mono text-[10px] text-[var(--text-muted)]">
                        Updated {new Date(t.updated_at).toLocaleString()}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4">
              <div className="mb-3 flex items-center gap-2">
                <Activity className="h-4 w-4 text-[var(--accent-info)]" />
                <h2 className="text-sm font-semibold">
                  Recent Query Runs ({payload.recent_audit_runs.length})
                </h2>
              </div>
              {payload.recent_audit_runs.length === 0 ? (
                <p className="text-xs text-[var(--text-muted)]">No executed or audited BI runs recorded yet.</p>
              ) : (
                <div className="space-y-2">
                  {payload.recent_audit_runs.map((run) => (
                    <div
                      key={run.audit_id}
                      className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3 py-2.5"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="truncate text-xs font-medium text-[var(--text-primary)]">
                          {run.question_redacted}
                        </span>
                        <span className="shrink-0 rounded-full bg-emerald-500/15 px-2 py-0.5 font-mono text-[10px] text-[var(--accent-primary)]">
                          {run.gate_decision}
                        </span>
                      </div>
                      <div className="mt-1 flex items-center gap-3 font-mono text-[10px] text-[var(--text-muted)]">
                        <span>{run.row_count} rows</span>
                        {run.execution_ms !== null && <span>{run.execution_ms.toFixed(1)} ms</span>}
                        <span>{new Date(run.created_at).toLocaleString()}</span>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </motion.div>
      )}
    </div>
  );
}
