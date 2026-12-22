"use client";

import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { ArrowRight, KeyRound, ShieldCheck, X } from "lucide-react";
import { PasswordField } from "@/components/auth/PasswordField";
import { ApiClientError, requestAdminRoleApproval, updateAdminUserRole } from "@/lib/api-client";
import type { AdminUserRecord } from "@/lib/types";

export const WORKSPACE_ROLES = [
  { value: "executive_viewer", label: "Executive Viewer", impact: "Aggregate financial reporting." },
  { value: "finance_analyst", label: "Finance Analyst", impact: "Settlements, transactions, ledgers, and permitted CSV exports." },
  { value: "compliance_officer", label: "Compliance Officer", impact: "Disputes, risk signals, permitted CSV exports, and approval review." },
] as const;

export type WorkspaceRole = (typeof WORKSPACE_ROLES)[number]["value"];
const confirmationPhrase = "APPROVE";
const control = "w-full rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3.5 py-2.5 text-sm";
const primary = "press-feedback min-h-11 rounded-xl bg-[var(--accent-primary)] px-4 py-2 text-sm font-semibold text-[var(--accent-primary-fg)] disabled:opacity-50";

export function RoleChangeDialog({ user, onClose, onSuccess }: {
  user: AdminUserRecord;
  onClose: () => void;
  onSuccess: (role: WorkspaceRole) => void;
}) {
  const id = useId();
  const dialog = useRef<HTMLDialogElement>(null);
  const codeInput = useRef<HTMLInputElement>(null);
  const isWorking = useRef(false);
  const [role, setRole] = useState<WorkspaceRole | "">("");
  const [password, setPassword] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [challenge, setChallenge] = useState<Awaited<ReturnType<typeof requestAdminRoleApproval>> | null>(null);
  const [code, setCode] = useState("");
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  const from = WORKSPACE_ROLES.find(({ value }) => value === user.role);
  const to = WORKSPACE_ROLES.find(({ value }) => value === role);
  const ready = Boolean(role && (challenge ? code.length === 6 && confirmation === confirmationPhrase : password));

  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    const trigger = document.activeElement;
    element.showModal();
    return () => {
      element.close();
      if (trigger instanceof HTMLElement && trigger.isConnected) trigger.focus();
    };
  }, []);

  useEffect(() => {
    if (challenge) codeInput.current?.focus();
  }, [challenge]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (isWorking.current || !role || !ready) return;
    isWorking.current = true;
    setWorking(true);
    setError("");
    try {
      if (challenge) {
        await updateAdminUserRole(user.user_id, challenge.challenge_id, code, confirmation);
        onSuccess(role);
      } else {
        setChallenge(await requestAdminRoleApproval(user.user_id, role, user.role, password));
      }
    } catch (failure) {
      if (failure instanceof ApiClientError && failure.status === 410) {
        setChallenge(null);
        setCode("");
        setConfirmation("");
      }
      setError(failure instanceof ApiClientError ? failure.message : "The role change could not be verified.");
    } finally {
      isWorking.current = false;
      setWorking(false);
      setPassword("");
    }
  }

  return (
    <dialog ref={dialog} aria-labelledby={`${id}-title`}
      onCancel={(event) => { event.preventDefault(); if (!isWorking.current) onClose(); }}
      className="prompt-dialog m-auto max-h-[90dvh] w-[calc(100%-1.5rem)] max-w-xl overflow-auto rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-card)] text-[var(--text-primary)] shadow-2xl backdrop:bg-black/65">
      <header className="sticky top-0 z-10 flex items-start justify-between gap-3 border-b border-[var(--border-subtle)] bg-[var(--bg-card)] p-4 sm:px-6">
        <div className="min-w-0">
          <h2 id={`${id}-title`} className="flex items-center gap-2 text-lg font-semibold"><ShieldCheck size={19} aria-hidden /> Change workspace role</h2>
          <p className="mt-1 break-all text-sm text-[var(--text-muted)]">{user.username} · {user.email}</p>
        </div>
        <button type="button" aria-label="Close role change" disabled={working} onClick={onClose}
          className="rounded-lg p-2 text-[var(--text-secondary)] hover:bg-[var(--bg-elevated)]"><X size={17} aria-hidden /></button>
      </header>
      <form onSubmit={(event) => void submit(event)} className="space-y-4 p-4 sm:px-6">
        {challenge ? (
          <div className="space-y-3">
            <p className="flex items-center gap-2 text-sm font-semibold"><KeyRound size={17} aria-hidden /> Enter your one-time code</p>
            <p className="text-sm text-[var(--text-secondary)]">
              {challenge.delivery === "console" ? "In development, the code appears in the private backend terminal."
                : "Enter the six-digit code sent to your verified administrator email."} It expires in five minutes.
            </p>
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="space-y-1">
                <label htmlFor={`${id}-code`} className="block text-sm font-medium">Verification code</label>
                <input ref={codeInput} id={`${id}-code`} inputMode="numeric" autoComplete="one-time-code" maxLength={6}
                  value={code} disabled={working} onChange={(event) => setCode(event.target.value.replace(/[^0-9]/g, ""))}
                  className={`${control} font-mono tracking-[.22em]`} />
              </div>
              <div className="space-y-1">
                <label htmlFor={`${id}-confirm`} className="block text-sm font-medium">Retype <strong>{confirmationPhrase}</strong> to confirm</label>
                <input id={`${id}-confirm`} value={confirmation} autoComplete="off" autoCapitalize="characters" spellCheck={false}
                  maxLength={32} disabled={working} onChange={(event) => setConfirmation(event.target.value)} className={control} />
              </div>
            </div>
            <button type="button" disabled={working} className="block text-sm text-[var(--accent-primary)] hover:underline"
              onClick={() => { setChallenge(null); setCode(""); setConfirmation(""); setError(""); }}>Request a new code</button>
          </div>
        ) : (
          <>
            <fieldset>
              <legend className="mb-2 text-sm font-semibold">New role</legend>
              <div className="grid gap-2">
                {WORKSPACE_ROLES.map((option) => (
                  <label key={option.value} className="flex items-start gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-3 text-sm has-[:checked]:border-[var(--accent-primary)] has-[:checked]:bg-[var(--bg-elevated)] hover:border-[var(--border-strong)]">
                    <input type="radio" name={`${id}-role`} value={option.value} checked={role === option.value}
                      disabled={working || user.role === option.value} onChange={() => setRole(option.value)}
                      className="mt-1 accent-[var(--accent-primary)]" />
                    <span>
                      <span className="font-semibold">{option.label}</span>
                      {user.role === option.value && <span className="ml-2 text-xs text-[var(--text-muted)]">Current role</span>}
                      <span className="mt-0.5 block text-xs text-[var(--text-secondary)]">{option.impact}</span>
                    </span>
                  </label>
                ))}
              </div>
            </fieldset>
            {to && (
              <div className="space-y-1">
                <label htmlFor={`${id}-password`} className="text-sm font-medium">Current admin password</label>
                <PasswordField id={`${id}-password`} autoComplete="current-password" maxLength={128} value={password}
                  disabled={working} onChange={(event) => setPassword(event.target.value)} />
              </div>
            )}
          </>
        )}
        {to && (
          <div className="space-y-1 rounded-xl bg-[var(--bg-elevated)] p-3 text-xs text-[var(--text-secondary)]">
            <p className="flex flex-wrap items-center gap-2 font-semibold text-[var(--text-primary)]">
              {from?.label} <ArrowRight size={13} aria-label="to" /> {to.label}
            </p>
            <p>The user’s existing sessions will end when you apply the change. Their new workspace loads after sign-in.</p>
          </div>
        )}
        {error && <p role="alert" className="text-sm text-[var(--accent-danger)]">{error}</p>}
        <div className="flex flex-wrap justify-end gap-2">
          <button type="button" onClick={onClose} disabled={working}
            className="min-h-11 rounded-xl border border-[var(--border-subtle)] px-4 text-sm hover:bg-[var(--bg-elevated)]">Cancel</button>
          <button type="submit" className={primary}
            disabled={working || !ready}>
            {challenge ? (working ? "Verifying…" : "Verify and apply") : (working ? "Sending…" : "Send verification code")}
          </button>
        </div>
      </form>
    </dialog>
  );
}
