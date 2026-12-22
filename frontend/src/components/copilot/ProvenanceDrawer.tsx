"use client";

import { useEffect, useRef, useState } from "react";
import { Copy, Download, ReceiptText, X } from "lucide-react";
import type { ProvenanceData } from "@/lib/types";

interface ProvenanceDrawerProps {
  provenance: ProvenanceData | null;
  canExportCsv: boolean;
  apiBase?: "/api/proxy" | "/api/admin";
  onClose: () => void;
}

export function ProvenanceDrawer({
  provenance,
  canExportCsv,
  apiBase = "/api/proxy",
  onClose,
}: ProvenanceDrawerProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const open = provenance !== null;
  const [copyNotice, setCopyNotice] = useState("");

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!open || !dialog) return;
    const trigger = document.activeElement;
    dialog.showModal();
    dialog.querySelector("button")?.focus();
    return () => {
      dialog.close();
      if (trigger instanceof HTMLElement && trigger.isConnected) trigger.focus();
    };
  }, [open]);

  if (!provenance) return null;

  const close = () => {
    setCopyNotice("");
    onClose();
  };

  const copyFingerprint = async () => {
    try {
      await navigator.clipboard.writeText(provenance.sql_hash_sha256);
      setCopyNotice("SQL fingerprint copied.");
    } catch {
      setCopyNotice("Select and copy the fingerprint manually.");
    }
  };

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="execution-receipt-title"
      onCancel={(event) => {
        event.preventDefault();
        close();
      }}
      className="receipt-dialog fixed inset-y-0 right-0 left-auto m-0 h-dvh max-h-none w-full max-w-md border-l border-[var(--border-strong)] bg-[var(--bg-card)] p-0 text-[var(--text-primary)] shadow-2xl backdrop:bg-black/60"
    >
      <div className="flex min-h-full flex-col">
        <header className="sticky top-0 flex items-center justify-between gap-3 border-b border-[var(--border-subtle)] bg-[var(--bg-surface)] px-4 py-3 sm:px-5">
          <h2 id="execution-receipt-title" className="flex items-center gap-2 font-semibold">
            <ReceiptText className="h-4 w-4 text-[var(--accent-primary)]" aria-hidden />
            Execution receipt
          </h2>
          <button type="button" onClick={close} aria-label="Close execution receipt"
            className="press-feedback rounded-lg border border-[var(--border-subtle)] p-2 text-[var(--text-secondary)] hover:bg-[var(--bg-elevated)]">
            <X className="h-4 w-4" aria-hidden />
          </button>
        </header>

        <div className="space-y-5 p-4 text-sm sm:p-5">
          <dl className="space-y-4">
            <div>
              <dt className="text-xs font-semibold text-[var(--text-muted)]">Analysis</dt>
              <dd className="mt-1 text-[var(--text-primary)]">{provenance.plain_english_sql}</dd>
            </div>
            {provenance.date_window_label && (
              <div><dt className="text-xs font-semibold text-[var(--text-muted)]">Reporting window</dt><dd>{provenance.date_window_label}</dd></div>
            )}
            {!!provenance.source_views?.length && (
              <div><dt className="text-xs font-semibold text-[var(--text-muted)]">Data sources</dt><dd className="break-words">{provenance.source_views.join(", ")}</dd></div>
            )}
            {provenance.executed_at && (
              <div>
                <dt className="text-xs font-semibold text-[var(--text-muted)]">Executed at</dt>
                <dd><time dateTime={provenance.executed_at}>{new Date(provenance.executed_at).toLocaleString()}</time></dd>
              </div>
            )}
            {provenance.provider && (
              <div><dt className="text-xs font-semibold text-[var(--text-muted)]">Planning model</dt><dd className="break-words">{[provenance.provider, provenance.model].filter(Boolean).join(" · ")}</dd></div>
            )}
            <div className="grid grid-cols-2 gap-3">
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-3">
                <dt className="text-xs text-[var(--text-muted)]">Rows returned</dt>
                <dd className="font-mono font-semibold tabular-nums">{provenance.row_count}</dd>
              </div>
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-3">
                <dt className="text-xs text-[var(--text-muted)]">Database runtime</dt>
                <dd className="font-mono font-semibold tabular-nums">{provenance.db_execution_ms} ms</dd>
              </div>
            </div>
          </dl>

          <details className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3 py-2.5">
            <summary className="cursor-pointer text-xs font-semibold">Audit fingerprints</summary>
            <dl className="mt-3 space-y-3 text-xs text-[var(--text-secondary)]">
              <div><dt>Audit ID</dt><dd className="break-all font-mono">{provenance.audit_id}</dd></div>
              <div>
                <dt>SQL SHA-256</dt><dd className="break-all font-mono">{provenance.sql_hash_sha256}</dd>
                <button type="button" onClick={() => void copyFingerprint()}
                  className="press-feedback mt-2 inline-flex items-center gap-1.5 rounded-md border border-[var(--border-subtle)] px-2 py-1.5">
                  <Copy className="h-3 w-3" aria-hidden /> Copy SQL fingerprint
                </button>
                {copyNotice && <p className="mt-1" role="status">{copyNotice}</p>}
              </div>
              {provenance.result_sha256 && <div><dt>Result CSV SHA-256</dt><dd className="break-all font-mono">{provenance.result_sha256}</dd></div>}
              {typeof provenance.provider_latency_ms === "number" && <div><dt>Planning request</dt><dd>{provenance.provider_latency_ms} ms</dd></div>}
            </dl>
          </details>

          {canExportCsv && provenance.can_export_csv && (
            <div className="space-y-2">
              <p className="text-xs text-[var(--text-muted)]">The CSV contains the saved result from this execution.</p>
              <a href={`${apiBase}/chat/runs/${encodeURIComponent(provenance.audit_id)}/export.csv`} download
                className="press-feedback inline-flex w-full items-center justify-center gap-2 rounded-xl bg-[var(--accent-primary)] px-4 py-2.5 text-xs font-semibold text-[var(--accent-primary-fg)]">
                <Download className="h-4 w-4" aria-hidden /> Download audited CSV
              </a>
            </div>
          )}
        </div>
      </div>
    </dialog>
  );
}
