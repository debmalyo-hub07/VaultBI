"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Check, ClipboardList, Clock, RefreshCw, ShieldCheck, X } from "lucide-react";
import { ApiClientError, decideApproval, fetchApprovals } from "@/lib/api-client";
import type { ApprovalRecord } from "@/lib/types";

interface ReviewQueuePanelProps {
  apiBase?: "/api/proxy" | "/api/admin";
  onPendingCountChange?: (count: number) => void;
  complianceWorkspace?: boolean;
}

const STATUS_LABEL: Record<ApprovalRecord["status"], string> = {
  pending: "Needs review", approved: "Approved", rejected: "Rejected", executed: "Executed", expired: "Expired",
};

const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });

export function ReviewQueuePanel({
  apiBase = "/api/proxy",
  onPendingCountChange,
  complianceWorkspace = false,
}: ReviewQueuePanelProps) {
  const [approvals, setApprovals] = useState<ApprovalRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [loaded, setLoaded] = useState(false);
  const [view, setView] = useState<"pending" | "history">("pending");
  const [reasonById, setReasonById] = useState<Record<string, string>>({});
  const [busyId, setBusyId] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [decisionError, setDecisionError] = useState<string | null>(null);
  const [decisionNotice, setDecisionNotice] = useState<string | null>(null);
  const refreshInFlight = useRef(false);
  const decisionInFlight = useRef(false);
  const pending = approvals.filter((item) => item.status === "pending");
  const history = approvals.filter((item) => item.status !== "pending");
  const visible = complianceWorkspace ? (view === "pending" ? pending : history) : approvals;

  const loadApprovals = useCallback(async () => {
    if (refreshInFlight.current) return;
    refreshInFlight.current = true;
    setLoading(true);
    setLoadError(null);
    try {
      const list = await fetchApprovals(apiBase);
      setApprovals(list);
      setLoaded(true);
      onPendingCountChange?.(list.filter((a) => a.status === "pending").length);
    } catch (err) {
      if (err instanceof ApiClientError && (err.status === 401 || err.status === 403)) {
        setApprovals([]);
        setLoaded(false);
        onPendingCountChange?.(0);
      }
      setLoadError(err instanceof ApiClientError ? err.message : "Unable to load review queue.");
    } finally {
      refreshInFlight.current = false;
      setLoading(false);
    }
  }, [apiBase, onPendingCountChange]);

  useEffect(() => {
    void loadApprovals();
  }, [loadApprovals]);

  const handleDecision = async (approvalId: string, decision: "approve" | "reject") => {
    if (refreshInFlight.current || decisionInFlight.current || loadError) return;
    decisionInFlight.current = true;
    setBusyId(approvalId);
    setDecisionError(null);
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
      setReasonById(({ [approvalId]: _submitted, ...remaining }) => remaining);
      await loadApprovals();
    } catch (err) {
      setDecisionError(err instanceof ApiClientError ? err.message : "Failed to submit decision.");
      if (err instanceof ApiClientError && [401, 403, 409, 410].includes(err.status)) await loadApprovals();
    } finally {
      decisionInFlight.current = false;
      setBusyId(null);
    }
  };

  return (
    <section aria-labelledby="review-queue-title" className="mx-auto max-w-5xl space-y-5 px-4 py-6 sm:px-8 sm:py-10">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 id="review-queue-title" className="flex items-center gap-3 text-2xl font-bold tracking-tight sm:text-4xl">
            {complianceWorkspace && <ShieldCheck size={26} className="text-[var(--accent-primary)]" aria-hidden />}
            {complianceWorkspace ? "Compliance review" : "Secondary Governance Queue"}
          </h1>
          <p className="mt-2 text-sm text-[var(--text-muted)]">
            Review paused analyses before execution and inspect the evidence behind recorded decisions.
          </p>
        </div>
        <button
          type="button"
          disabled={loading || busyId !== null}
          onClick={() => void loadApprovals()}
          className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-card)] px-3 py-2 text-xs font-medium text-[var(--text-secondary)] hover:border-[var(--border-strong)] cursor-pointer"
        >
          <RefreshCw aria-hidden className={`h-3.5 w-3.5 ${loading ? "motion-safe:animate-spin" : ""}`} />
          <span>{loading ? "Refreshing…" : "Refresh"}</span>
        </button>
      </div>

      {complianceWorkspace && (
        <div role="group" aria-label="Review queue view" className="inline-flex flex-wrap gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-1">
          <button type="button" aria-pressed={view === "pending"} onClick={() => setView("pending")}
            className="rounded-lg px-3 py-2 text-sm aria-pressed:bg-[var(--bg-elevated)]">Needs review{loaded && ` (${pending.length})`}</button>
          <button type="button" aria-pressed={view === "history"} onClick={() => setView("history")}
            className="rounded-lg px-3 py-2 text-sm aria-pressed:bg-[var(--bg-elevated)]">Recent decisions{loaded && ` (${history.length})`}</button>
        </div>
      )}

      {(loadError || decisionError) && (
        <div role="alert" className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-3 text-sm text-[var(--accent-danger)]">
          {loadError && <p>{loadError}{loaded && " Showing the last loaded requests. Refresh before deciding."}</p>}
          {decisionError && <p>{decisionError}</p>}
        </div>
      )}

      {decisionNotice && (
        <div role="status" className="rounded-2xl border border-[var(--accent-primary)] bg-[var(--bg-card)] p-4">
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
        </div>
      )}

      <div className="space-y-3" aria-busy={loading}>
        {loading && !loaded && <p role="status" className="text-sm text-[var(--text-muted)]">Loading review requests…</p>}
        {!loading && loaded && visible.length === 0 && (
          <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-8 text-center text-sm text-[var(--text-muted)]">
            <ClipboardList size={22} aria-hidden className="mx-auto mb-3" />
            {complianceWorkspace && view === "history" ? "No recent decisions in this workspace." : "No analyses are waiting for review."}
          </div>
        )}

        {visible.map((item) => (
          <article
            key={item.approval_id}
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
                <Clock aria-hidden className="h-3 w-3" />
                {STATUS_LABEL[item.status]}
              </span>
              <time dateTime={item.created_at} className="text-xs text-[var(--text-muted)]">Requested {dateFormat.format(new Date(item.created_at))}</time>
            </div>

            <h2 className="break-words text-lg font-semibold text-[var(--text-primary)]">
              {item.question_redacted}
            </h2>
            <div className="text-xs text-[var(--text-secondary)]">{item.trigger_reason}</div>
            <details className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-3 text-sm">
              <summary className="cursor-pointer font-medium">Review evidence</summary>
              <dl className="mt-3 grid gap-3 text-xs sm:grid-cols-2">
                <div><dt className="text-[var(--text-muted)]">Estimated query cost</dt><dd>{item.explain_total_cost.toLocaleString()}</dd></div>
                <div><dt className="text-[var(--text-muted)]">Estimated rows</dt><dd>{item.explain_plan_rows.toLocaleString()}</dd></div>
                <div className="sm:col-span-2"><dt className="text-[var(--text-muted)]">SQL fingerprint</dt><dd className="break-all font-mono">{item.sql_hash_sha256}</dd></div>
                {item.decided_at && <div><dt className="text-[var(--text-muted)]">Decision recorded</dt><dd><time dateTime={item.decided_at}>{dateFormat.format(new Date(item.decided_at))}</time></dd></div>}
                {item.decision_reason && <div><dt className="text-[var(--text-muted)]">Decision note</dt><dd className="break-words">{item.decision_reason}</dd></div>}
                {item.result_audit_id && <div className="sm:col-span-2"><dt className="text-[var(--text-muted)]">Execution receipt ID</dt><dd className="break-all font-mono">{item.result_audit_id}</dd></div>}
              </dl>
            </details>

            {item.status === "pending" && (
              <div className="flex flex-col gap-2.5 pt-2 sm:flex-row sm:items-center">
                <label className="flex min-w-0 flex-1 flex-col gap-1 text-xs text-[var(--text-muted)]">
                  Audit note (optional)
                  <input
                    type="text"
                    maxLength={500}
                    disabled={busyId !== null || loading || Boolean(loadError)}
                    value={reasonById[item.approval_id] ?? ""}
                    onChange={(e) =>
                      setReasonById((prev) => ({ ...prev, [item.approval_id]: e.target.value }))
                    }
                    className="flex-1 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 py-2 text-xs outline-none focus:border-[var(--accent-primary)]"
                  />
                </label>
                <div className="flex flex-wrap gap-2 sm:self-end">
                  <button
                    type="button"
                    disabled={busyId !== null || loading || Boolean(loadError)}
                    onClick={() => void handleDecision(item.approval_id, "approve")}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--accent-primary)] px-4 py-2 text-xs font-semibold text-[var(--accent-primary-fg)] hover:bg-[var(--accent-primary-hover)] disabled:opacity-50 cursor-pointer"
                  >
                    <Check className="h-3.5 w-3.5" />
                    <span>Approve &amp; Run</span>
                  </button>
                  <button
                    type="button"
                    disabled={busyId !== null || loading || Boolean(loadError)}
                    onClick={() => void handleDecision(item.approval_id, "reject")}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-4 py-2 text-xs font-semibold text-[var(--text-secondary)] hover:border-rose-500/50 hover:text-[var(--accent-danger)] disabled:opacity-50 cursor-pointer"
                  >
                    <X className="h-3.5 w-3.5" />
                    <span>Reject</span>
                  </button>
                </div>
              </div>
            )}
          </article>
        ))}
      </div>
    </section>
  );
}
