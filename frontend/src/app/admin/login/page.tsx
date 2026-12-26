"use client";

import { replacePortal } from "@/lib/auth-navigation";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { motion } from "motion/react";
import { ArrowRight, Loader2 } from "lucide-react";
import { VaultBrand } from "@/components/VaultBrand";
import { BackendReconnectCard } from "@/components/auth/BackendReconnectCard";
import { PasswordField } from "@/components/auth/PasswordField";
import { ApiClientError, fetchAdminSession, loginAdminAccount, verifyAdminLogin } from "@/lib/api-client";

export default function AdminLoginPage() {
  const router = useRouter();
  const [checking, setChecking] = useState(true);
  const [backendUnavailable, setBackendUnavailable] = useState(false);
  const [adminExists, setAdminExists] = useState(true);

  const [challenge, setChallenge] = useState<{ challenge_id: string; minutes: number } | null>(null);
  const [code, setCode] = useState("");
  const [identifier, setIdentifier] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void fetchAdminSession().then((s) => {
      if (cancelled) return;
      if (s.authenticated) {
        router.replace(new URLSearchParams(window.location.search).get("next") === "invitations" ? "/admin/invitations" : "/admin");
        return;
      }
      setBackendUnavailable(Boolean(s.backend_unavailable));
      setAdminExists(s.admin_exists ?? true);
      setChecking(false);
    });
    return () => {
      cancelled = true;
    };
  }, [router]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      if (!challenge) {
        const result = await loginAdminAccount({ identifier: identifier.trim(), password });
        if (result.status !== "verification_required" || !result.challenge_id) throw new Error();
        setPassword("");
        setChallenge(result);
        return;
      }
      const result = await verifyAdminLogin(challenge.challenge_id, code);
      if (result.status !== "authenticated") throw new Error();
      replacePortal(new URLSearchParams(window.location.search).get("next") === "invitations"
        ? "/admin/invitations" : "/admin");
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Unable to sign in to Admin Portal.");
    } finally {
      setLoading(false);
    }
  };

  if (backendUnavailable) {
    return <BackendReconnectCard portal="admin" portalLabel="Admin Console" recoveryHref="/admin/login" />;
  }

  return (
    <div className="auth-entry-surface flex min-h-dvh flex-col items-center justify-center px-4 py-10">
      <motion.div
        initial={{ opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.35 }}
        className="auth-entry-card surface-light w-full max-w-md rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-card)] p-6 sm:p-8"
      >
        <div className="mb-6 flex items-center justify-between">
          <Link href="/" className="flex items-center gap-2 text-sm font-bold text-[var(--text-primary)]">
            <VaultBrand />
            <span className="font-medium text-[var(--text-muted)]">Admin</span>
          </Link>
          <Link href="/login" className="text-xs text-[var(--text-muted)] hover:text-[var(--text-primary)]">
            User Portal
          </Link>
        </div>

        {checking ? (
          <div className="flex items-center justify-center py-12">
            <Loader2 className="h-6 w-6 motion-safe:animate-spin text-[var(--accent-primary)]" />
          </div>
        ) : !adminExists ? (
          <div className="space-y-4">
            <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4 text-xs">
              <div className="font-semibold text-[var(--accent-primary)]">No Admin Configured Yet</div>
              <p className="mt-1 text-[var(--text-secondary)]">
                A deployment operator needs to create the tenant&apos;s first administrator account.
              </p>
            </div>
            <Link
              href="/admin/setup"
              className="flex w-full items-center justify-center gap-2 rounded-xl bg-[var(--accent-primary)] py-2.5 text-sm font-semibold text-[var(--accent-primary-fg)] transition hover:bg-[var(--accent-primary-hover)]"
            >
              <span>View setup instructions</span>
              <ArrowRight className="h-4 w-4" />
            </Link>
          </div>
        ) : (
          <>
            <h1 className="text-xl font-bold tracking-tight text-[var(--text-primary)]">
              Administrator Sign In
            </h1>
            <p className="mt-1 text-xs text-[var(--text-muted)]">
              {challenge ? ("Enter the six-digit code sent to your account email. It expires in " + challenge.minutes + " min.")
                : "After your password, we’ll send a one-time code to your account email."}
            </p>

            <form onSubmit={handleSubmit} className="mt-5 space-y-4">
              {challenge ? <div className="space-y-2">
                <label htmlFor="admin-code">Sign-in code</label>
                <input id="admin-code" autoComplete="one-time-code" inputMode="numeric" required
                  maxLength={6} pattern="[0-9]{6}" value={code} autoFocus
                  onChange={e => setCode(e.target.value.replace(/[^0-9]/g, ""))}
                  className="w-full rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] p-3 text-center text-xl tracking-widest" />
                <button type="button" className="text-sm underline" disabled={loading}
                  onClick={() => { setChallenge(null); setCode(""); setError(""); }}>Restart sign-in for a new code</button>
              </div> : <>
              <div className="space-y-1.5">
                <label htmlFor="admin-id" className="text-xs font-medium text-[var(--text-secondary)]">
                  Admin Username or Email
                </label>
                <input
                  id="admin-id"
                  type="text"
                  required
                  autoComplete="username"
                  value={identifier}
                  onChange={(e) => setIdentifier(e.target.value)}
                  className="w-full rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3.5 py-2.5 text-sm outline-none focus:border-[var(--accent-primary)]"
                />
              </div>

              <div className="space-y-1.5">
                <label htmlFor="admin-pw" className="text-xs font-medium text-[var(--text-secondary)]">
                  Password
                </label>
                <PasswordField
                  id="admin-pw"
                  required
                  maxLength={128}
                  autoComplete="current-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                />
              </div>

              </>}
              {error && (
                <div role="alert" className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-3.5 py-2.5 text-xs text-[var(--accent-danger)]">
                  {error}
                </div>
              )}

              <button
                type="submit"
                disabled={loading}
                className="flex w-full items-center justify-center gap-2 rounded-xl bg-[var(--accent-primary)] py-2.5 text-sm font-semibold text-[var(--accent-primary-fg)] transition hover:bg-[var(--accent-primary-hover)] disabled:opacity-60 cursor-pointer"
              >
                {loading ? <Loader2 className="h-4 w-4 motion-safe:animate-spin" /> : <ArrowRight className="h-4 w-4" />}
                <span>{loading ? "Authenticating..." : challenge ? "Verify and sign in" : "Continue with password"}</span>
              </button>
            </form>
          </>
        )}
      </motion.div>
    </div>
  );
}
