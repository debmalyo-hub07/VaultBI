"use client";

import { useEffect, useRef, useState } from "react";
import { Command, PencilLine, Search, X } from "lucide-react";

interface CommandPaletteProps {
  open: boolean;
  prompts: string[];
  onClose: () => void;
  onSelectPrompt: (prompt: string) => void;
}

export function CommandPalette({ open, prompts, onClose, onSelectPrompt }: CommandPaletteProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [query, setQuery] = useState("");
  const matching = prompts.filter((prompt) => prompt.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()));
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!open) {
      setQuery("");
      return;
    }
    if (!dialog) return;
    const trigger = document.activeElement;
    dialog.showModal();
    const search = dialog.querySelector<HTMLInputElement>("input[type=search]");
    (search ?? dialog.querySelector("button"))?.focus({ preventScroll: true });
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
      className="prompt-dialog surface-light m-auto w-[92%] max-w-xl rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4 text-[var(--text-primary)] shadow-2xl backdrop:bg-black/55 sm:p-5"
    >
      <div className="flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
        <h2 id="quick-financial-prompts" className="flex items-center gap-2 text-sm font-semibold">
          <Command className="h-3.5 w-3.5 text-[var(--accent-primary)]" aria-hidden />
          Financial prompts
        </h2>
        <button type="button" onClick={onClose} aria-label="Close financial prompts"
          className="rounded-md p-2 text-[var(--text-muted)] hover:text-[var(--text-primary)]">
          <X className="h-4 w-4" aria-hidden />
        </button>
      </div>
      <p className="mt-3 text-sm text-[var(--text-muted)]">Choose a question to add it to your draft.</p>
      {prompts.length > 0 && (
        <label className="prompt-search mt-3">
          <Search size={16} aria-hidden />
          <input type="search" aria-label="Find a starter prompt" value={query}
            onChange={(event) => setQuery(event.target.value)} placeholder="Search prompts" />
        </label>
      )}
      <div className="prompt-options mt-2 space-y-1.5">
        {!matching.length && <p role="status" className="p-2 text-xs text-[var(--text-muted)]">
          {prompts.length ? "No prompts match your search." : "No starter prompts are available."}
        </p>}
        {matching.map((prompt) => (
          <button
            key={prompt}
            type="button"
            onClick={() => {
              onClose();
              onSelectPrompt(prompt);
            }}
            className="press-feedback flex min-h-11 w-full items-center justify-between gap-3 rounded-xl px-3.5 py-2.5 text-left text-sm text-[var(--text-secondary)] hover:bg-[var(--bg-elevated)] hover:text-[var(--text-primary)]"
          >
            <span>{prompt}</span>
            <PencilLine className="h-4 w-4 shrink-0 text-[var(--accent-primary)]" aria-hidden />
          </button>
        ))}
      </div>
    </dialog>
  );
}
