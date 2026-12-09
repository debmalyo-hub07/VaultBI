"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { motion } from "motion/react";
import {
  Activity,
  ArrowUpRight,
  Bot,
  Cpu,
  Database,
  Mail,
  Radio,
  RefreshCw,
  ShieldAlert,
  Users,
} from "lucide-react";
import { ApiClientError, fetchAdminTelemetry } from "@/lib/api-client";
import type { AdminTelemetryPayload } from "@/lib/types";
import { KpiBentoGrid } from "@/components/copilot/KpiBentoGrid";
import { VegaChartCard } from "@/components/copilot/VegaChartCard";

function keepUnchangedChart<T>(previous: T | undefined, next: T): T {
  return previous && JSON.stringify(previous) === JSON.stringify(next) ? previous : next;
}

export function AdminOverviewConsole() {
  const [telemetry, setTelemetry] = useState<AdminTelemetryPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [liveEnabled, setLiveEnabled] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const activeRequest = useRef<AbortController | null>(null);

  const loadTelemetry = useCallback(async (background = false) => {
    if (activeRequest.current || document.hidden) return;
    const request = new AbortController();
    activeRequest.current = request;
    if (!background) setLoading(true);
    else setRefreshing(true);
    try {
      const data = await fetchAdminTelemetry(request.signal);
      if (request.signal.aborted) return;
      setTelemetry((previous) => ({
        ...data,
        overview: {
          ...data.overview,
          vega_lite_spec: keepUnchangedChart(previous?.overview.vega_lite_spec, data.overview.vega_lite_spec),
        },
        query_volume_bar_spec: keepUnchangedChart(previous?.query_volume_bar_spec, data.query_volume_bar_spec),
      }));
      setError(null);
      setLastUpdated(new Date());
    } catch (err) {
      if (!request.signal.aborted) setError(err instanceof ApiClientError ? err.message : "Unable to load admin telemetry.");
    } finally {
      if (activeRequest.current === request) {
        activeRequest.current = null;
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, []);

  useEffect(() => {
    void loadTelemetry(false);
    return () => {
      activeRequest.current?.abort();
      activeRequest.current = null;
    };
  }, [loadTelemetry]);

  useEffect(() => {
    if (!liveEnabled) return;
    const update = () => { if (!document.hidden) void loadTelemetry(true); };
    const id = window.setInterval(update, 15000);
    document.addEventListener("visibilitychange", update);
    return () => {
      window.clearInterval(id);
      document.removeEventListener("visibilitychange", update);
    };
  }, [liveEnabled, loadTelemetry]);

  if (loading && !telemetry) {
    return (
      <div className="mx-auto max-w-7xl space-y-5 p-4 sm:p-6">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {[0, 1, 2, 3].map((i) => (
            <div
              key={i}
              className="h-24 motion-safe:animate-pulse rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)]"
            />
          ))}
        </div>
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <div className="h-72 motion-safe:animate-pulse rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)]" />
          <div className="h-72 motion-safe:animate-pulse rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)]" />
        </div>
      </div>
    );
  }

  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.25 }}
      className="mx-auto max-w-7xl space-y-6 p-4 sm:p-6"
    >
      {/* Top Action & Live Pulse Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold tracking-tight">Executive Command Center</h1>
          <p className="text-xs text-[var(--text-muted)]">
            Real-time acquiring KPIs, query governance bars, active portal sessions, and model health.
          </p>
          {lastUpdated && <p className="mt-1 text-xs text-[var(--text-muted)]">
            Last updated <time dateTime={lastUpdated.toISOString()}>{lastUpdated.toLocaleTimeString()}</time>
            {error ? " · Showing last successful data" : ""}
          </p>}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setLiveEnabled((v) => !v)}
            aria-pressed={liveEnabled}
            className={`inline-flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs font-medium transition cursor-pointer ${
              liveEnabled
                ? "border-emerald-500/40 bg-emerald-500/10 text-[var(--accent-primary)]"
                : "border-[var(--border-subtle)] bg-[var(--bg-card)] text-[var(--text-muted)]"
            }`}
          >
            <Radio className="h-3.5 w-3.5" />
            <span>{liveEnabled ? "Live Telemetry (15s)" : "Live Paused"}</span>
          </button>

          <button
            type="button"
            onClick={() => void loadTelemetry(true)}
            disabled={refreshing || loading}
            aria-busy={refreshing}
            className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-card)] px-3 py-1.5 text-xs font-medium text-[var(--text-secondary)] hover:border-[var(--border-strong)] cursor-pointer"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "motion-safe:animate-spin" : ""}`} />
            <span>Refresh</span>
          </button>

          <Link
            href="/admin/copilot"
            className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--accent-primary)] px-3.5 py-1.5 text-xs font-semibold text-[var(--accent-primary-fg)] hover:bg-[var(--accent-primary-hover)]"
          >
            <Bot className="h-3.5 w-3.5" />
            <span>Ask Admin Copilot</span>
          </Link>
        </div>
      </div>

      {error && (
        <div role="status" className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-[var(--accent-danger)]">
          {error}
        </div>
      )}

      {telemetry && (
        <>
          {/* Platform Command Cards */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4">
              <div className="flex items-center justify-between text-xs text-[var(--text-muted)]">
                <span>Active Users & Sessions</span>
                <Users className="h-4 w-4 text-[var(--accent-primary)]" />
              </div>
              <div className="mt-2 flex items-baseline gap-2">
                <span className="font-mono text-2xl font-bold tabular-nums">
                  {telemetry.user_summary.total_users}
                </span>
                <span className="font-mono text-xs text-[var(--accent-primary)]">
                  {telemetry.user_summary.active_sessions} live sessions
                </span>
              </div>
              <div className="mt-1 text-[11px] text-[var(--text-muted)]">
                {telemetry.user_summary.verified_users} verified accounts
              </div>
            </div>

            <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4">
              <div className="flex items-center justify-between text-xs text-[var(--text-muted)]">
                <span>BI Queries & Latency</span>
                <Activity className="h-4 w-4 text-[var(--accent-info)]" />
              </div>
              <div className="mt-2 flex items-baseline gap-2">
                <span className="font-mono text-2xl font-bold tabular-nums">
                  {telemetry.query_telemetry.total_runs}
                </span>
                <span className="font-mono text-xs text-[var(--text-secondary)]">
                  avg {telemetry.query_telemetry.avg_execution_ms} ms
                </span>
              </div>
              <div className="mt-1 text-[11px] text-[var(--text-muted)]">
                {telemetry.governance_summary.chat_threads_count} memory threads saved
              </div>
            </div>

            <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4">
              <div className="flex items-center justify-between text-xs text-[var(--text-muted)]">
                <span>Model Training Examples</span>
                <Cpu className="h-4 w-4 text-indigo-400" />
              </div>
              <div className="mt-2 flex items-baseline gap-2">
                <span className="font-mono text-2xl font-bold tabular-nums">
                  {telemetry.governance_summary.golden_examples_count}
                </span>
                <span className="font-mono text-xs text-indigo-400">Golden SQL</span>
              </div>
              <div className="mt-1 text-[11px] text-[var(--text-muted)]">
                AST-verified RAG examples active
              </div>
            </div>

            <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4">
              <div className="flex items-center justify-between text-xs text-[var(--text-muted)]">
                <span>Governance & OTP Health</span>
                <ShieldAlert className="h-4 w-4 text-[var(--accent-warn)]" />
              </div>
              <div className="mt-2 flex items-baseline gap-2">
                <span className="font-mono text-2xl font-bold tabular-nums">
                  {telemetry.governance_summary.pending_approvals}
                </span>
                <span className="font-mono text-xs text-[var(--accent-warn)]">pending HITL</span>
              </div>
              <div className="mt-1 text-[11px] text-[var(--text-muted)]">
                OTP:{" "}
                <span className="font-mono text-[var(--text-primary)]">
                  {telemetry.email_otp_status.provider}
                </span>{" "}
                ({telemetry.email_otp_status.configured ? "Ready" : "Keys needed"})
              </div>
            </div>
          </div>

          {/* 30-Day Financial BI Snapshot Cards */}
          <KpiBentoGrid cards={telemetry.overview.kpi_cards} />

          {/* Dual Live Dynamic Line & Bar Analytics Charts */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {telemetry.overview.vega_lite_spec && (
              <VegaChartCard spec={telemetry.overview.vega_lite_spec} />
            )}
            {telemetry.query_volume_bar_spec && (
              <VegaChartCard spec={telemetry.query_volume_bar_spec} />
            )}
          </div>

          {/* 4 Compact Drill-Down Bento Panels */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {/* Mini Panel 1: Recent Query Governance Feed */}
            <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4">
              <div className="mb-3 flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <Activity className="h-4 w-4 text-[var(--accent-primary)]" />
                  <h2 className="text-sm font-semibold">Live Query Audit Stream</h2>
                </div>
                <Link
                  href="/admin/governance"
                  className="inline-flex items-center gap-1 text-xs font-medium text-[var(--accent-primary)] hover:underline"
                >
                  <span>Open Governance</span>
                  <ArrowUpRight className="h-3.5 w-3.5" />
                </Link>
              </div>
              {telemetry.recent_audit_runs.length === 0 ? (
                <p className="text-xs text-[var(--text-muted)]">No queries audited yet.</p>
              ) : (
                <div className="space-y-2">
                  {telemetry.recent_audit_runs.slice(0, 5).map((r) => (
                    <div
                      key={r.audit_id}
                      className="flex items-center justify-between gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3 py-2 text-xs"
                    >
                      <div className="min-w-0">
                        <div className="truncate font-medium text-[var(--text-primary)]">
                          {r.question_redacted}
                        </div>
                        <div className="mt-0.5 font-mono text-[10px] text-[var(--text-muted)]">
                          {r.username} ({r.user_role}) · {r.row_count} rows
                          {r.execution_ms !== null ? ` · ${r.execution_ms} ms` : ""}
                        </div>
                      </div>
                      <span className="shrink-0 rounded-full bg-emerald-500/15 px-2 py-0.5 font-mono text-[10px] text-[var(--accent-primary)]">
                        {r.gate_decision}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Mini Panel 2: Role Distribution & User Dashboard Jump */}
            <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4">
              <div className="mb-3 flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <Users className="h-4 w-4 text-indigo-400" />
                  <h2 className="text-sm font-semibold">Tenant Role & Access Distribution</h2>
                </div>
                <Link
                  href="/admin/users"
                  className="inline-flex items-center gap-1 text-xs font-medium text-[var(--accent-primary)] hover:underline"
                >
                  <span>Inspect Users</span>
                  <ArrowUpRight className="h-3.5 w-3.5" />
                </Link>
              </div>
              <div className="grid grid-cols-2 gap-2.5">
                {Object.entries(telemetry.user_summary.role_counts).map(([roleName, cnt]) => (
                  <div
                    key={roleName}
                    className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-3"
                  >
                    <div className="font-mono text-[11px] text-[var(--text-muted)]">{roleName}</div>
                    <div className="mt-1 font-mono text-lg font-bold tabular-nums">{cnt}</div>
                  </div>
                ))}
              </div>
            </div>

            {/* Mini Panel 3: Data Ingestion Pipeline Status */}
            <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4">
              <div className="mb-3 flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <Database className="h-4 w-4 text-[var(--accent-info)]" />
                  <h2 className="text-sm font-semibold">Verified Data & Training Feeds</h2>
                </div>
                <Link
                  href="/admin/model-studio"
                  className="inline-flex items-center gap-1 text-xs font-medium text-[var(--accent-primary)] hover:underline"
                >
                  <span>Model Studio</span>
                  <ArrowUpRight className="h-3.5 w-3.5" />
                </Link>
              </div>
              <div className="space-y-2">
                {telemetry.recent_ingestion_runs.slice(0, 4).map((run) => (
                  <div
                    key={run.run_id}
                    className="flex items-center justify-between rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3 py-2 text-xs"
                  >
                    <div>
                      <span className="font-mono font-medium text-[var(--text-primary)]">
                        {run.source_name}
                      </span>
                      <span className="ml-2 text-[11px] text-[var(--text-muted)]">
                        {run.record_count} committed
                      </span>
                    </div>
                    <span className="rounded-full bg-emerald-500/15 px-2 py-0.5 font-mono text-[10px] text-[var(--accent-primary)]">
                      {run.status}
                    </span>
                  </div>
                ))}
              </div>
            </div>

            {/* Mini Panel 4: Email OTP & Copilot Shortcut */}
            <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4 flex flex-col justify-between gap-3">
              <div>
                <div className="mb-2 flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <Mail className="h-4 w-4 text-[var(--accent-warn)]" />
                    <h2 className="text-sm font-semibold">Email OTP Delivery Channel</h2>
                  </div>
                  <Link
                    href="/admin/governance"
                    className="inline-flex items-center gap-1 text-xs font-medium text-[var(--accent-primary)] hover:underline"
                  >
                    <span>Test & Diagnose</span>
                    <ArrowUpRight className="h-3.5 w-3.5" />
                  </Link>
                </div>
                <p className="text-xs text-[var(--text-secondary)]">
                  Active provider:{" "}
                  <code className="rounded bg-[var(--bg-surface)] px-1.5 py-0.5 font-mono text-[var(--accent-primary)]">
                    {telemetry.email_otp_status.provider}
                  </code>
                  {telemetry.email_otp_status.sender_email
                    ? ` · Sender: ${telemetry.email_otp_status.sender_email}`
                    : " · Set EMAIL_OTP_PROVIDER=brevo in .env for real inbox delivery."}
                </p>
              </div>
              <div className="flex flex-wrap gap-2">
                <Link
                  href="/admin/copilot"
                  className="rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 py-2 text-xs font-medium hover:border-[var(--accent-primary)]"
                >
                  Open Admin AI Copilot
                </Link>
                <Link
                  href="/admin/model-studio"
                  className="rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 py-2 text-xs font-medium hover:border-[var(--accent-primary)]"
                >
                  Curate Golden SQL Training
                </Link>
              </div>
            </div>
          </div>
        </>
      )}
    </motion.div>
  );
}
