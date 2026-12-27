"use client";

import { useState, type FormEvent } from "react";
import { ApiClientError, changePassword, resetPassword } from "@/lib/api-client";
import { PasswordField } from "./PasswordField";

const primary = "w-full rounded-xl bg-[var(--accent-primary)] px-4 py-3 font-semibold text-[var(--accent-primary-fg)] disabled:opacity-60";

export function PasswordForm({ email, admin = false, onSuccess, sending = false, onBusy }: {
  email?: string; admin?: boolean; onSuccess: () => void; sending?: boolean; onBusy?: (busy: boolean) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || sending) return;
    const form = event.currentTarget;
    const data = new FormData(form);
    const password = String(data.get("next"));
    if (password.trim().length < 10) return setError("Use at least 10 characters excluding outer spaces.");
    if (password !== data.get("repeat")) return setError("The new passwords do not match.");
    setBusy(true);
    onBusy?.(true);
    setError("");
    try {
      if (email) await resetPassword(email, String(data.get("code")), password);
      else await changePassword(admin, String(data.get("current")), password);
      form.reset();
      onSuccess();
    } catch (failure) {
      setError(failure instanceof ApiClientError ? failure.message : "Could not update the password. Try again.");
      form.reset();
      setBusy(false);
      onBusy?.(false);
    }
  }

  return (
    <form className="mt-4 space-y-3 text-sm" onSubmit={submit}>
      <fieldset className="space-y-3" disabled={sending || busy}>
        {email ? <>
          <input type="hidden" name="username" autoComplete="username" value={email} />
          <label htmlFor="reset-code">8-digit recovery code</label>
          <input id="reset-code" name="code" required inputMode="numeric" pattern="[0-9]{8}" maxLength={8}
            autoComplete="one-time-code" className="block w-full rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] p-3 tracking-widest" />
        </> : <>
          <label htmlFor="change-current">Current password</label>
          <PasswordField id="change-current" name="current" autoComplete="current-password" required maxLength={128} />
        </>}
        <label htmlFor="change-next">New password</label>
        <PasswordField id="change-next" name="next" autoComplete="new-password" minLength={10} maxLength={128} required />
        <label htmlFor="change-repeat">Confirm new password</label>
        <PasswordField id="change-repeat" name="repeat" autoComplete="new-password" minLength={10} maxLength={128} required />
        <p className="text-xs text-[var(--text-secondary)]">Use 10–128 characters. Updating your password signs you out on every device.</p>
        {error && <p role="alert" className="text-[var(--accent-danger)]">{error}</p>}
        <button type="submit" className={primary}>{busy ? "Updating…" : email ? "Reset password" : "Change password"}</button>
      </fieldset>
    </form>
  );
}
