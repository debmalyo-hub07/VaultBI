"use client";

import { useCallback, useEffect, useState } from "react";
import { motion } from "motion/react";
import { Check, Clock, RefreshCw, X } from "lucide-react";
import { ApiClientError, decideApproval, fetchApprovals } from "@/lib/api-client";
import type { ApprovalRecord } from "@/lib/types";

interface ReviewQueuePanelProps {
  apiBase?: "/api/proxy" | "/api/admin";
  onPendingCountChange?: (count: number) => void;
}

export function ReviewQueuePanel({
  apiBase = "/api/proxy",
  onPendingCountChange,
}: ReviewQueuePanelProps) {
  const [approvals, setApprovals] = useState<ApprovalRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [reasonById, setReasonById] = useState<Record<string, string>>({});
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [decisionNotice, setDecisionNotice] = useState<string | null>(null);

  const loadApprovals = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const list = await fetchApprovals(apiBase);
      setApprovals(list);
      onPendingCountChange?.(list.filter((a) => a.status === "pending").length);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Unable to load review queue.");
    } finally {
      setLoading(false);
    }
  }, [apiBase, onPendingCountChange]);

  useEffect(() => {
    void loadApprovals();
  }, [loadApprovals]);

  const handleDecision = async (approvalId: string, decision: "approve" | "reject") => {
    setBusyId(approvalId);
    setError(null);
    setDecisionNotice(null);
    try {
      const res = await decideApproval(
        approvalId,
        {
          decision,
          reason: reasonById[approvalId] ?? "",
        },
        apiBase,
      );
      if (res.status === "executed") setDecisionNotice("The result is available in the requester’s conversation.");
      if (res.status === "expired") setDecisionNotice("This request expired. The requester can submit a new analysis.");
      if (res.status === "rejected") setDecisionNotice("The rejection was recorded.");
      await loadApprovals();
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Failed to submit decision.");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="mx-auto max-w-5xl space-y-5 p-4 sm:p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold tracking-tight">Secondary Governance Queue</h1>
          <p className="text-xs text-[var(--text-muted)]">
            High-cost analytical scans paused for review prior to database execution.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadApprovals()}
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

      {decisionNotice && (
        <motion.div
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          className="space-y-4 rounded-2xl border border-[var(--accent-primary)] bg-[var(--bg-card)] p-5"
        >
          <div className="flex items-center justify-between">
            <span className="text-sm font-semibold text-[var(--accent-primary)]">
              {decisionNotice}
            </span>
            <button
              type="button"
              onClick={() => setDecisionNotice(null)}
              className="text-xs text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
            >
              Dismiss
            </button>
          </div>
        </motion.div>
      )}

      <div className="space-y-3">
        {!loading && approvals.length === 0 && (
          <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-8 text-center text-sm text-[var(--text-muted)]">
            No paused requests in your tenant queue.
          </div>
        )}

        {approvals.map((item) => (
          <motion.div
            key={item.approval_id}
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            className="surface-light space-y-3 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4 sm:p-5"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span
                className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 font-mono text-[11px] font-semibold ${
                  item.status === "pending"
                    ? "bg-amber-500/15 text-[var(--accent-warn)]"
                    : item.status === "executed"
                      ? "status-success"
                      : "bg-[var(--bg-elevated)] text-[var(--text-muted)]"
                }`}
              >
                <Clock className="h-3 w-3" />
                {item.status.toUpperCase()}
              </span>
              <span className="font-mono text-xs text-[var(--text-muted)]">
                Cost: {item.explain_total_cost.toLocaleString()} · Est. Rows: {item.explain_plan_rows.toLocaleString()}
              </span>
            </div>

            <div className="text-sm font-medium text-[var(--text-primary)]">
              {item.question_redacted}
            </div>
            <div className="text-xs text-[var(--text-secondary)]">{item.trigger_reason}</div>
            <div className="font-mono text-[11px] text-[var(--text-muted)]">
              Receipt Hash: {item.sql_hash_sha256}
            </div>

            {item.status === "pending" && (
              <div className="flex flex-col gap-2.5 pt-2 sm:flex-row sm:items-center">
                <input
                  type="text"
                  value={reasonById[item.approval_id] ?? ""}
                  onChange={(e) =>
                    setReasonById((prev) => ({ ...prev, [item.approval_id]: e.target.value }))
                  }
                  placeholder="Optional audit note..."
                  className="flex-1 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 py-2 text-xs outline-none focus:border-[var(--accent-primary)]"
                />
                <div className="flex gap-2">
                  <button
                    type="button"
                    disabled={busyId === item.approval_id}
                    onClick={() => void handleDecision(item.approval_id, "approve")}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--accent-primary)] px-4 py-2 text-xs font-semibold text-[var(--accent-primary-fg)] hover:bg-[var(--accent-primary-hover)] disabled:opacity-50 cursor-pointer"
                  >
                    <Check className="h-3.5 w-3.5" />
                    <span>Approve &amp; Run</span>
                  </button>
                  <button
                    type="button"
                    disabled={busyId === item.approval_id}
                    onClick={() => void handleDecision(item.approval_id, "reject")}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-4 py-2 text-xs font-semibold text-[var(--text-secondary)] hover:border-rose-500/50 hover:text-[var(--accent-danger)] disabled:opacity-50 cursor-pointer"
                  >
                    <X className="h-3.5 w-3.5" />
                    <span>Reject</span>
                  </button>
                </div>
              </div>
            )}
          </motion.div>
        ))}
      </div>
    </div>
  );
}
