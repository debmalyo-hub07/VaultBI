"use client";

import React, { useCallback, useEffect, useState } from "react";
import { motion } from "motion/react";
import { CheckCircle2, Mail, RefreshCw, Send, ShieldAlert } from "lucide-react";
import { ApiClientError, fetchAdminTelemetry, sendAdminTestOtp } from "@/lib/api-client";
import type { AdminTelemetryPayload } from "@/lib/types";
import { ReviewQueuePanel } from "@/components/governance/ReviewQueuePanel";

interface GovernanceAuditPanelProps {
  defaultEmail: string;
}

export function GovernanceAuditPanel({ defaultEmail }: GovernanceAuditPanelProps) {
  const [telemetry, setTelemetry] = useState<AdminTelemetryPayload | null>(null);
  const [testEmail, setTestEmail] = useState(defaultEmail);
  const [sendingOtp, setSendingOtp] = useState(false);
  const [otpResult, setOtpResult] = useState<string | null>(null);
  const [otpError, setOtpError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      setTelemetry(await fetchAdminTelemetry());
    } catch {
      // ignore if review queue reports details
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const handleTestOtp = async (e: React.FormEvent) => {
    e.preventDefault();
    setSendingOtp(true);
    setOtpError(null);
    setOtpResult(null);
    try {
      const res = await sendAdminTestOtp(testEmail.trim() || undefined);
      setOtpResult(`Sent via ${res.provider} (${res.receipt}) to ${res.recipient}.`);
    } catch (err) {
      setOtpError(err instanceof ApiClientError ? err.message : "Failed to dispatch test OTP.");
    } finally {
      setSendingOtp(false);
    }
  };

  return (
    <div className="space-y-6 pb-8">
      <ReviewQueuePanel apiBase="/api/admin" />

      {/* Brevo / Email OTP Health & Test Card */}
      <div className="mx-auto max-w-5xl px-4 sm:px-6 space-y-5">
        <motion.div
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-5 space-y-4"
        >
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-amber-500/15 text-[var(--accent-warn)]">
                <Mail className="h-4 w-4" />
              </div>
              <div>
                <h2 className="text-sm font-bold">Email OTP Delivery & Brevo Diagnostics</h2>
                <p className="text-xs text-[var(--text-muted)]">
                  Active provider:{" "}
                  <code className="font-mono text-[var(--text-primary)]">
                    {telemetry?.email_otp_status.provider ?? "..."}
                  </code>{" "}
                  ·{" "}
                  {telemetry?.email_otp_status.configured
                    ? "Credentials present"
                    : "Configure EMAIL_OTP_PROVIDER=brevo, BREVO_API_KEY, BREVO_SENDER_EMAIL in .env"}
                </p>
              </div>
            </div>
            <button
              type="button"
              onClick={() => void loadData()}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3 py-1.5 text-xs text-[var(--text-secondary)] cursor-pointer"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "motion-safe:animate-spin" : ""}`} />
              <span>Check Health</span>
            </button>
          </div>

          <form onSubmit={handleTestOtp} className="flex flex-wrap items-center gap-2.5">
            <input
              type="email"
              value={testEmail}
              onChange={(e) => setTestEmail(e.target.value)}
              placeholder="recipient@company.com"
              className="flex-1 min-w-[220px] rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3.5 py-2 text-xs outline-none focus:border-[var(--accent-primary)]"
            />
            <button
              type="submit"
              disabled={sendingOtp}
              className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--accent-primary)] px-4 py-2 text-xs font-semibold text-[var(--accent-primary-fg)] hover:bg-[var(--accent-primary-hover)] disabled:opacity-60 cursor-pointer"
            >
              <Send className="h-3.5 w-3.5" />
              <span>{sendingOtp ? "Sending..." : "Send Test OTP"}</span>
            </button>
          </form>

          {otpResult && (
            <div role="status" className="status-success flex items-center gap-2 rounded-xl p-3 text-xs">
              <CheckCircle2 className="h-4 w-4 shrink-0" />
              <span>{otpResult}</span>
            </div>
          )}
          {otpError && (
            <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-[var(--accent-danger)]">
              {otpError}
            </div>
          )}
        </motion.div>

        {/* Query Audit Feed */}
        {telemetry && (
          <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] overflow-hidden">
            <div className="flex items-center gap-2 border-b border-[var(--border-subtle)] px-4 py-3">
              <ShieldAlert className="h-4 w-4 text-[var(--accent-primary)]" />
              <h2 className="text-sm font-semibold">Recent Tenant Query Audit Log</h2>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-[var(--border-subtle)] text-[var(--text-muted)]">
                  <tr>
                    <th className="px-4 py-2.5">User</th>
                    <th className="px-4 py-2.5">Redacted Question</th>
                    <th className="px-4 py-2.5">Gate Decision</th>
                    <th className="px-4 py-2.5">Rows / Latency</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-subtle)]">
                  {telemetry.recent_audit_runs.map((run) => (
                    <tr key={run.audit_id} className="hover:bg-[var(--bg-elevated)]">
                      <td className="px-4 py-2.5 font-mono text-[11px]">
                        {run.username} ({run.user_role})
                      </td>
                      <td className="px-4 py-2.5 max-w-md truncate">{run.question_redacted}</td>
                      <td className="px-4 py-2.5">
                        <span className="rounded-full bg-emerald-500/15 px-2 py-0.5 font-mono text-[10px] text-[var(--accent-primary)]">
                          {run.gate_decision}
                        </span>
                      </td>
                      <td className="px-4 py-2.5 font-mono text-[11px] text-[var(--text-muted)]">
                        {run.row_count} rows{run.execution_ms !== null ? ` · ${run.execution_ms} ms` : ""}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
