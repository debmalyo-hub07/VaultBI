"use client";

import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { PasswordField } from "@/components/auth/PasswordField";
import { ApiClientError, changeMembership } from "@/lib/api-client";
import type { AdminUserRecord, Membership, MembershipAction } from "@/lib/types";

export const actions: Record<Membership, MembershipAction[]> = {
  pending: ["approve", "remove"], approved: ["suspend", "remove"],
  suspended: ["restore", "remove"], removed: ["reopen"],
};

const effects = {
  approve: "Grant Executive Viewer access to aggregate reports. Assign other roles separately.",
  suspend: "End current sessions and block sign-in. The existing role is retained.",
  restore: "Restore access with the previous role. The member must sign in again.",
  remove: "End sessions and remove workspace access. The account and history remain. Returning members need fresh approval as Executive Viewers.",
  reopen: "Return this account to pending review. Access stays blocked until approval.",
};

export function MembershipDialog({ user, action, close, saved }: {
  user: AdminUserRecord; action: MembershipAction; close: () => void; saved: (state: Membership) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const id = useId();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const element = dialog.current!;
    element.showModal();
    return () => element.close();
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || user.membership_revision === undefined) return;
    const form = event.currentTarget;
    const data = new FormData(form);
    const reason = String(data.get("reason")).trim();
    if (!reason) return setError("Enter a reason for this change.");
    setBusy(true);
    setError("");
    try {
      const result = await changeMembership(user.user_id, action, user.membership_revision, String(data.get("password")), reason);
      saved(result.membership);
    } catch (failure) {
      setError(failure instanceof ApiClientError ? failure.message : "Could not update access. Refresh the directory and try again.");
      setBusy(false);
    } finally {
      (form.elements.namedItem("password") as HTMLInputElement).value = "";
    }
  }

  return (
    <dialog ref={dialog} aria-labelledby={id} onCancel={event => busy ? event.preventDefault() : close()}
      className="prompt-dialog m-auto w-[calc(100%-2rem)] max-w-md rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-card)] text-[var(--text-primary)] backdrop:bg-black/65">
      <form onSubmit={submit} className="space-y-4 p-6 text-sm">
        <h2 id={id} className="text-lg font-semibold">{action[0].toUpperCase() + action.slice(1)} membership</h2>
        <p className="break-words">{user.username} · {user.email}</p>
        <p className="text-[var(--text-secondary)]">{effects[action]}</p>
        <label className="block">Reason for the audit log
          <textarea name="reason" required maxLength={280} disabled={busy}
            className="mt-1 block w-full rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] p-3" />
        </label>
        <label htmlFor={id + "-password"}>Your current password</label>
        <PasswordField id={id + "-password"} name="password" required disabled={busy} autoComplete="current-password" maxLength={128} />
        {error && <p role="alert">{error}</p>}
        <div className="flex justify-end gap-3">
          <button type="button" disabled={busy} onClick={close}>Cancel</button>
          <button disabled={busy} className="rounded-xl bg-[var(--accent-primary)] px-4 py-3 font-semibold text-[var(--accent-primary-fg)]">
            {busy ? "Saving…" : "Confirm change"}
          </button>
        </div>
      </form>
    </dialog>
  );
}
