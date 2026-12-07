"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowRight, Loader2 } from "lucide-react";
import { AuthPortalShell } from "@/components/auth/AuthPortalShell";
import { ApiClientError, fetchSession, loginAccount } from "@/lib/api-client";

export default function LoginPage() {
  const router = useRouter();
  const [identifier, setIdentifier] = useState("");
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
      await loginAccount({ identifier: identifier.trim(), password });
      router.push("/workspace");
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Unable to sign in.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <AuthPortalShell
      mode="login"
      title="Sign in to your workspace"
      subtitle="Enter your account credentials to open your financial intelligence portal."
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        <div className="space-y-1.5">
          <label htmlFor="identifier" className="text-xs font-medium text-[var(--text-secondary)]">
            Username or Email
          </label>
          <input
            id="identifier"
            type="text"
            required
            autoComplete="username"
            value={identifier}
            onChange={(e) => setIdentifier(e.target.value)}
            placeholder="name@company.com"
            className="w-full rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3.5 py-2.5 text-sm outline-none transition focus:border-[var(--accent-primary)]"
          />
        </div>

        <div className="space-y-1.5">
          <label htmlFor="password" className="text-xs font-medium text-[var(--text-secondary)]">
            Password
          </label>
          <input
            id="password"
            type="password"
            required
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="Enter password"
            className="w-full rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3.5 py-2.5 text-sm outline-none transition focus:border-[var(--accent-primary)]"
          />
        </div>

        {error && (
          <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-3.5 py-2.5 text-xs text-[var(--accent-danger)]">
            {error}
          </div>
        )}

        <button
          type="submit"
          disabled={loading}
          className="flex w-full items-center justify-center gap-2 rounded-xl bg-[var(--accent-primary)] py-2.5 text-sm font-semibold text-[var(--accent-primary-fg)] transition hover:bg-[var(--accent-primary-hover)] disabled:opacity-60 cursor-pointer"
        >
          {loading ? <Loader2 className="h-4 w-4 motion-safe:animate-spin" /> : <ArrowRight className="h-4 w-4" />}
          <span>{loading ? "Signing In..." : "Sign In"}</span>
        </button>

        <div className="pt-1 text-center text-xs text-[var(--text-muted)]">
          Need to verify a pending code?{" "}
          <Link href="/verify-otp" className="text-[var(--accent-primary)] hover:underline">
            Verify Email OTP
          </Link>
        </div>
      </form>
    </AuthPortalShell>
  );
}
