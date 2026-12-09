"use client";

import React, { Suspense, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { CheckCircle2, Loader2, RefreshCw } from "lucide-react";
import { AuthPortalShell } from "@/components/auth/AuthPortalShell";
import { OtpSixDigitInput } from "@/components/auth/OtpSixDigitInput";
import { ApiClientError, resendOtpCode, verifyOtpCode } from "@/lib/api-client";

function VerifyOtpForm() {
  const router = useRouter();
  const params = useSearchParams();
  const reference = params.get("ref");
  const [email, setEmail] = useState("");
  const verification = reference ? { verification_ref: reference } : { email: email.trim() };
  const [delivery, setDelivery] = useState<string | null>(params.get("delivery"));
  const [otp, setOtp] = useState("");
  const [cooldown, setCooldown] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [resending, setResending] = useState(false);

  useEffect(() => {
    if (cooldown <= 0) return;
    const t = window.setTimeout(() => setCooldown((c) => Math.max(0, c - 1)), 1000);
    return () => window.clearTimeout(t);
  }, [cooldown]);

  const handleVerify = async (e: React.FormEvent) => {
    e.preventDefault();
    if (otp.length !== 6) {
      setError("Enter the complete 6-digit verification code.");
      return;
    }
    setError(null);
    setStatusMsg(null);
    setLoading(true);
    try {
      await verifyOtpCode({ ...verification, otp_code: otp });
      setStatusMsg("Email verified. Returning to sign in…");
      window.setTimeout(() => router.push("/login"), 900);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Verification failed.");
    } finally {
      setLoading(false);
    }
  };

  const handleResend = async () => {
    if ((!reference && !email.trim()) || cooldown > 0 || resending) return;
    setError(null);
    setStatusMsg(null);
    setResending(true);
    try {
      const res = await resendOtpCode(verification);
      const mode = res.otp_delivery ?? delivery;
      if (mode) setDelivery(mode);
      setCooldown(60);
      setStatusMsg(
        mode === "console"
          ? "Dev mode active: 6-digit OTP printed in your FastAPI backend terminal ([DEV EMAIL OTP])."
          : "A fresh 6-digit code has been sent to your email inbox.",
      );
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Unable to resend code.");
    } finally {
      setResending(false);
    }
  };

  return (
    <form onSubmit={handleVerify} className="space-y-5">
      {!reference && <div className="space-y-1.5">
        <label htmlFor="otp-email" className="text-xs font-medium text-[var(--text-secondary)]">
          Account Email
        </label>
        <input
          id="otp-email"
          type="email"
          required
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          autoComplete="email"
          className="w-full rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3.5 py-2.5 text-sm outline-none transition focus:border-[var(--accent-primary)]"
        />
      </div>}
      {reference && <button type="button" className="text-xs text-[var(--accent-primary)] underline"
        onClick={() => router.replace("/verify-otp")}>Enter account email instead</button>}

      <div className="space-y-2">
        <label className="text-xs font-medium text-[var(--text-secondary)] block">
          6-Digit Verification Code
        </label>
        <OtpSixDigitInput value={otp} onChange={setOtp} disabled={loading} hasError={Boolean(error)} />
      </div>

      {error && (
        <div role="alert" className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-3.5 py-2.5 text-xs text-[var(--accent-danger)]">
          {error}
        </div>
      )}

      {delivery === "console" && !statusMsg && (
        <div className="rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3.5 py-2.5 text-xs text-[var(--accent-warn)]">
          <strong>Development code</strong> · Check the backend terminal for your one-time code.
        </div>
      )}

      {statusMsg && (
        <div role="status" className="status-success flex items-center gap-2 rounded-xl px-3.5 py-2.5 text-xs">
          <CheckCircle2 className="h-4 w-4 shrink-0" />
          <span>{statusMsg}</span>
        </div>
      )}

      <button
        type="submit"
        disabled={loading}
        className="flex w-full items-center justify-center gap-2 rounded-xl bg-[var(--accent-primary)] py-2.5 text-sm font-semibold text-[var(--accent-primary-fg)] transition hover:bg-[var(--accent-primary-hover)] disabled:opacity-60 cursor-pointer"
      >
        {loading && <Loader2 className="h-4 w-4 motion-safe:animate-spin" />}
        <span>{loading ? "Verifying Code..." : "Verify Account"}</span>
      </button>

      <div className="flex items-center justify-between text-xs text-[var(--text-muted)]">
        <button
          type="button"
          onClick={handleResend}
          disabled={cooldown > 0 || resending}
          className="inline-flex items-center gap-1.5 font-medium text-[var(--accent-primary)] disabled:text-[var(--text-muted)] cursor-pointer"
        >
          <RefreshCw className="h-3.5 w-3.5" />
          <span>{cooldown > 0 ? `Resend in ${cooldown}s` : "Resend Code"}</span>
        </button>
        <Link href="/login" className="hover:text-[var(--text-primary)]">
          Return to Sign In
        </Link>
      </div>
    </form>
  );
}

export default function VerifyOtpPage() {
  return (
    <AuthPortalShell
      mode="verify"
      title="Confirm your email"
      subtitle="Enter the 6-digit one-time verification code sent to your address."
    >
      <Suspense fallback={<div className="py-8 text-center text-sm text-[var(--text-muted)]">Loading...</div>}>
        <VerifyOtpForm />
      </Suspense>
    </AuthPortalShell>
  );
}
