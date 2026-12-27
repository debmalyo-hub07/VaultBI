"use client";

import Link from "next/link";
import { useState } from "react";
import { AuthPortalShell } from "@/components/auth/AuthPortalShell";
import { PasswordForm } from "@/components/auth/PasswordForm";
import { requestRecovery } from "@/lib/api-client";

export default function RecoverPage() {
  const [email, setEmail] = useState("");
  const [requests, setRequests] = useState(0);
  const [done, setDone] = useState(false);
  const [sending, setSending] = useState(false);
  const [updating, setUpdating] = useState(false);
  const [error, setError] = useState("");

  async function send() {
    if (sending) return;
    setSending(true);
    setError("");
    try {
      await requestRecovery(email.trim());
      setRequests(n => n + 1);
    } catch {
      setError("Could not request a code. Please try again.");
    } finally {
      setSending(false);
    }
  }

  return (
    <AuthPortalShell mode="verify" title={done ? "Password updated" : requests ? "Check your inbox" : "Recover your account"}
      subtitle={done ? "Your previous sessions have ended. Sign in with your new password." : requests
        ? "If this account is eligible, use the latest code sent to your email. Check your spam folder too."
        : "Forgot your username? You can sign in with your email. To reset your password, enter your registered email."}>
      {!done && <div className="space-y-4 text-sm">
        {requests ? <>
          <p role="status">{requests > 1 ? "New code requested for " : "Code requested for "}<b className="block [overflow-wrap:anywhere]">{email}</b></p>
          <PasswordForm key={requests} email={email.trim()} sending={sending} onBusy={setUpdating} onSuccess={() => setDone(true)} />
          <div className="flex justify-between text-[var(--accent-primary)]">
            <button disabled={sending || updating} onClick={send}>{sending ? "Requesting…" : "Resend code"}</button>
            <button disabled={sending || updating} onClick={() => { setRequests(0); setError(""); }}>Change email</button>
          </div>
        </> : <form className="space-y-3" onSubmit={event => { event.preventDefault(); void send(); }}>
          <label htmlFor="recover-email">Account email</label>
          <input id="recover-email" type="email" autoComplete="email" required value={email} disabled={sending}
            onChange={e => setEmail(e.target.value)} className="block w-full rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] p-3" />
          <button disabled={sending} className="w-full rounded-xl bg-[var(--accent-primary)] p-3 font-semibold text-[var(--accent-primary-fg)]">
            {sending ? "Requesting…" : "Send recovery code"}
          </button>
        </form>}
        {error && <p role="alert">{error}</p>}
        <p className="text-xs text-[var(--text-secondary)]">Google-only account? Sign in with Google and set your first password in Profile. If you lost mailbox access, contact your workspace support team.</p>
      </div>}
      <Link href="/login" className="mt-5 block text-center text-sm text-[var(--accent-primary)] hover:underline">Back to sign in</Link>
    </AuthPortalShell>
  );
}
