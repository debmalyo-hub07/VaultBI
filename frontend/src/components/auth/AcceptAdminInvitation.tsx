"use client";

import { replacePortal } from "@/lib/auth-navigation";

import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { acceptAdminInvitation, fetchInvitationDetails, fetchSession, logoutAccount } from "@/lib/api-client";
import { AuthPortalShell } from "./AuthPortalShell";
import { PasswordField } from "./PasswordField";

export function AcceptAdminInvitation() {
  const inviteToken = useRef("");
  const [existingAccount, setExistingAccount] = useState<boolean | null>(null);
  const [userActive, setUserActive] = useState(false);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [retry, setRetry] = useState(0);
  const [sessionUnavailable, setSessionUnavailable] = useState(false);

  useEffect(() => {
    if (!inviteToken.current) {
      inviteToken.current = window.location.hash.slice(1);
      if (inviteToken.current) window.history.replaceState(window.history.state, "", window.location.pathname);
    }
    if (!/^[A-Za-z0-9_-]{43}$/.test(inviteToken.current)) {
      setError("Open the invitation link sent to your email.");
      return;
    }
    let current = true;
    void Promise.all([fetchInvitationDetails(inviteToken.current), fetchSession()]).then(([invite, session]) => {
      if (!current) return;
      if (session.backend_unavailable) {
        setSessionUnavailable(true);
        setError("Could not check your workspace session. Try again.");
        return;
      }
      setExistingAccount(invite.existing_account);
      setUserActive(session.authenticated);
    }).catch((failure) => {
      if (current) setError(failure instanceof Error ? failure.message : "Could not check the invitation.");
    });
    return () => { current = false; };
  }, [retry]);

  async function accept(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await acceptAdminInvitation(inviteToken.current, password, existingAccount ? undefined : username);
      inviteToken.current = "";
      replacePortal("/admin/login");
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not accept the invitation.");
    } finally {
      setPassword("");
      setBusy(false);
    }
  }

  async function signOut() {
    setBusy(true);
    setError("");
    try {
      await logoutAccount();
      setUserActive(false);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not sign out. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthPortalShell mode="verify" title="Accept admin invitation"
      subtitle="Confirm the invited account, then sign in through the Admin portal.">
      <div className="space-y-4">
        {error && <p role="alert" className="text-sm text-[var(--accent-danger)]">{error}</p>}
        {sessionUnavailable && (
          <button type="button" onClick={() => {
            setError("");
            setSessionUnavailable(false);
            setRetry((n) => n + 1);
          }}>Retry invitation check</button>
        )}
        {existingAccount === null && !error && <p role="status" className="text-sm">Checking invitation…</p>}
        {existingAccount !== null && (userActive ? <>
          <p className="text-sm text-[var(--text-secondary)]">Sign out of your current workspace to accept this invitation.</p>
          <button type="button" onClick={() => void signOut()} disabled={busy}
            className="rounded-xl border border-[var(--border-strong)] px-4 py-2 text-sm">Sign out of workspace</button>
        </> : <form onSubmit={accept} className="space-y-4">
          {!existingAccount && <label className="block space-y-1 text-sm">Choose a username
            <input required autoComplete="username" minLength={3} maxLength={64} value={username}
              onChange={(event) => setUsername(event.target.value)}
              className="w-full rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3.5 py-2.5" />
          </label>}
          <label htmlFor="accept-invitation-password" className="block text-sm">
            {existingAccount ? "Password for the invited account" : "Choose a password (at least 10 characters)"}
          </label>
          <PasswordField id="accept-invitation-password" required minLength={existingAccount ? 1 : 10} maxLength={128}
            autoComplete={existingAccount ? "current-password" : "new-password"}
            value={password} onChange={(event) => setPassword(event.target.value)} />
          <button type="submit" disabled={busy}
            className="rounded-xl bg-[var(--accent-primary)] px-4 py-2 text-sm font-semibold text-[var(--accent-primary-fg)] disabled:opacity-50">
            {busy ? "Accepting…" : "Accept invitation"}
          </button>
        </form>)}
        <Link href="/admin/login" className="text-xs text-[var(--accent-primary)] underline">Admin sign-in</Link>
      </div>
    </AuthPortalShell>
  );
}
