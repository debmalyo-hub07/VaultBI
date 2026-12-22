"use client";

import { useEffect, useState, type FormEvent } from "react";
import { ShieldCheck } from "lucide-react";
import { ApiClientError, fetchGoogleAccount, setGoogleAccountPassword, startGoogleSignIn } from "@/lib/api-client";
import { PasswordField } from "./PasswordField";

type AccountStatus = Awaited<ReturnType<typeof fetchGoogleAccount>>;

export function GoogleAccountControls() {
  const [account, setAccount] = useState<AccountStatus | null>(null);
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    let active = true;
    const result = new URLSearchParams(window.location.search).get("google");

    if (result === "failed") setError("Google verification did not finish. Confirm that you chose the correct Google account and try again.");
    void fetchGoogleAccount().then((status) => {
      if (!active) return;
      setAccount(status);
      if (result === "linked" && status.linked) setNotice("Google is linked to your VaultBI account.");
    }).catch(() => {
      if (active) setError("Could not load your Google sign-in settings. Refresh the page to retry.");
    });
    return () => { active = false; };
  }, []);

  async function authorize(intent: "link" | "password") {
    setBusy(true);
    setError("");
    try {
      await startGoogleSignIn(intent, intent === "link" ? password : undefined);
    } catch (failure) {
      setError(failure instanceof ApiClientError ? failure.message : "Could not open Google sign-in.");
      setBusy(false);
    }
  }

  async function savePassword(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (password !== confirmPassword) {
      setError("The passwords must match.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      await setGoogleAccountPassword(password);
      setAccount((current) => current && { ...current, has_password: true, password_ready: false });
      setPassword("");
      setConfirmPassword("");
      setNotice("Password set. You can now sign in with your email and password or Google.");
    } catch (failure) {
      setError(failure instanceof ApiClientError ? failure.message : "Could not set your password.");
      if (failure instanceof ApiClientError && [400, 403, 409].includes(failure.status)) {
        setAccount((current) => current && { ...current, password_ready: false });
        setPassword("");
        setConfirmPassword("");
      }
    } finally {
      setBusy(false);
    }
  }

  if (!account?.enabled && !error) return null;
  return (
    <section className="profile-card" aria-labelledby="profile-google-title">
      <h2 id="profile-google-title"><ShieldCheck size={17} aria-hidden /> Sign-in methods</h2>
      {account?.enabled && (account.linked ? (
        <div className="profile-form">
          <p>Google is linked. {account.has_password ? "Email and password are also available." : "Set a password to enable email and password sign-in."}</p>
          {!account.has_password && !account.password_ready && (
            <button type="button" className="profile-action profile-secondary" disabled={busy} onClick={() => void authorize("password")}>
              {busy ? "Opening Google…" : "Verify with Google to set a password"}
            </button>
          )}
          {!account.has_password && account.password_ready && (
            <form className="profile-form" onSubmit={savePassword}>
              <label htmlFor="google-new-password">New password (at least 10 characters)</label>
              <PasswordField id="google-new-password" autoComplete="new-password" required minLength={10} maxLength={128}
                value={password} onChange={(event) => setPassword(event.target.value)} />
              <label htmlFor="google-confirm-password">Confirm password</label>
              <PasswordField id="google-confirm-password" autoComplete="new-password" required minLength={10} maxLength={128}
                value={confirmPassword} onChange={(event) => setConfirmPassword(event.target.value)} />
              <button type="submit" className="profile-action profile-primary" disabled={busy}>{busy ? "Saving…" : "Set password"}</button>
            </form>
          )}
        </div>
      ) : (
        <form className="profile-form" onSubmit={(event) => { event.preventDefault(); void authorize("link"); }}>
          <p>Link the Google account that uses your verified VaultBI email.</p>
          <label htmlFor="google-current-password">Current VaultBI password</label>
          <PasswordField id="google-current-password" required autoComplete="current-password" maxLength={128}
            value={password} onChange={(event) => setPassword(event.target.value)} />
          <button type="submit" className="profile-action profile-secondary" disabled={busy || !password}>
            {busy ? "Opening Google…" : "Link Google account"}
          </button>
        </form>
      ))}
      {notice && <p role="status" className="profile-success">{notice}</p>}
      {error && <p role="alert" className="profile-error">{error}</p>}
    </section>
  );
}
