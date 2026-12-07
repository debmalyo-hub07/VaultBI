"use client";

import { useEffect, useRef } from "react";
import { ArrowRight, Command, X } from "lucide-react";

interface CommandPaletteProps {
  open: boolean;
  prompts: string[];
  onClose: () => void;
  onSelectPrompt: (prompt: string) => void;
}

export function CommandPalette({ open, prompts, onClose, onSelectPrompt }: CommandPaletteProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!open || !dialog) return;
    const trigger = document.activeElement;
    dialog.showModal();
    return () => {
      dialog.close();
      if (trigger instanceof HTMLElement && trigger.isConnected) trigger.focus();
    };
  }, [open]);

  if (!open) return null;

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="quick-financial-prompts"
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
      className="receipt-dialog surface-light m-auto w-[92%] max-w-lg rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-card)] p-4 text-[var(--text-primary)] shadow-2xl backdrop:bg-black/55"
    >
      <div className="flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
        <h2 id="quick-financial-prompts" className="flex items-center gap-2 text-sm font-semibold">
          <Command className="h-3.5 w-3.5 text-[var(--accent-primary)]" aria-hidden />
          Financial prompts
        </h2>
        <button type="button" autoFocus onClick={onClose} aria-label="Close financial prompts"
          className="rounded-md p-2 text-[var(--text-muted)] hover:text-[var(--text-primary)]">
          <X className="h-4 w-4" aria-hidden />
        </button>
      </div>
      <div className="mt-3 space-y-1.5">
        {!prompts.length && <p className="p-2 text-xs text-[var(--text-muted)]">No starter prompts are available.</p>}
        {prompts.map((prompt) => (
          <button
            key={prompt}
            type="button"
            onClick={() => {
              onClose();
              onSelectPrompt(prompt);
            }}
            className="press-feedback flex w-full items-center justify-between gap-3 rounded-xl px-3.5 py-2.5 text-left text-xs text-[var(--text-secondary)] hover:bg-[var(--bg-elevated)] hover:text-[var(--text-primary)]"
          >
            <span>{prompt}</span>
            <ArrowRight className="h-3.5 w-3.5 shrink-0 text-[var(--accent-primary)]" aria-hidden />
          </button>
        ))}
      </div>
    </dialog>
  );
}
