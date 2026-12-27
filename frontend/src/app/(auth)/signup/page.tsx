"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowRight, Loader2 } from "lucide-react";
import { AuthPortalShell } from "@/components/auth/AuthPortalShell";
import { GoogleContinue } from "@/components/auth/GoogleContinue";
import { PasswordField } from "@/components/auth/PasswordField";
import { ApiClientError, fetchSession, signupAccount } from "@/lib/api-client";

export default function SignupPage() {
  const router = useRouter();
  const [username, setUsername] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void fetchSession().then((s) => {
      if (!cancelled && s.authenticated) {
        router.replace("/workspace");
      }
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
      const cleanEmail = email.trim();
      const res = await signupAccount({ username: username.trim(), email: cleanEmail, password });
      const delivery = res.otp_delivery ? `&delivery=${encodeURIComponent(res.otp_delivery)}` : "";
      router.push(`/verify-otp?ref=${encodeURIComponent(res.verification_ref)}${delivery}`);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Unable to create account.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <AuthPortalShell
      mode="signup"
      title="Create your account"
      subtitle="Invited? Use the exact email on your invitation. Verify it with a 6-digit code or Google, then wait for workspace approval."
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        <div className="space-y-1.5">
          <label htmlFor="username" className="text-xs font-medium text-[var(--text-secondary)]">
            Username
          </label>
          <input
            id="username"
            type="text"
            required
            minLength={3}
            autoComplete="username"
            maxLength={64}
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            className="w-full rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3.5 py-2.5 text-sm outline-none transition focus:border-[var(--accent-primary)]"
          />
        </div>

        <div className="space-y-1.5">
          <label htmlFor="email" className="text-xs font-medium text-[var(--text-secondary)]">
            Work Email
          </label>
          <input
            id="email"
            type="email"
            autoComplete="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className="w-full rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3.5 py-2.5 text-sm outline-none transition focus:border-[var(--accent-primary)]"
          />
        </div>

        <div className="space-y-1.5">
          <label htmlFor="password" className="text-xs font-medium text-[var(--text-secondary)]">
            Password (min 10 characters)
          </label>
          <PasswordField
            id="password"
            required
            maxLength={128}
            minLength={10}
            autoComplete="new-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </div>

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
          <span>{loading ? "Sending Verification Code..." : "Continue"}</span>
        </button>
        <p className="text-xs leading-relaxed text-[var(--text-muted)]">
          Pilot information · <Link href="/legal/terms" className="underline">Terms of use</Link>
          {" · "}<Link href="/legal/privacy" className="underline">Privacy &amp; cookies</Link>
        </p>
      </form>
      <GoogleContinue intent="signup" />
    </AuthPortalShell>
  );
}
