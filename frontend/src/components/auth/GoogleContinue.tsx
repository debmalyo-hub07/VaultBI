"use client";

import { useEffect, useState } from "react";
import Image from "next/image";
import { ApiClientError, fetchGoogleSignInStatus, startGoogleSignIn } from "@/lib/api-client";

export function GoogleContinue({ intent }: { intent: "login" | "signup" }) {
  const [enabled, setEnabled] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    const result = new URLSearchParams(window.location.search).get("google");
    if (result === "account") setError("If you have a VaultBI account, sign in with your password and link Google in Profile. New users can create an account with Google.");
    if (result === "failed") setError("Google sign-in could not be completed. Try again.");
    void fetchGoogleSignInStatus().then((status) => { if (active) setEnabled(status.enabled); }).catch(() => {});
    return () => { active = false; };
  }, []);

  async function authorize() {
    setError("");
    setBusy(true);
    try {
      await startGoogleSignIn(intent);
    } catch (failure) {
      setError(failure instanceof ApiClientError ? failure.message : "Google sign-in is unavailable. Try again.");
      setBusy(false);
    }
  }

  if (!enabled && !error) return null;
  return (
    <div className="mt-4 space-y-2 border-t border-[var(--border-subtle)] pt-4">
      {error && <p role="alert" className="text-sm text-[var(--accent-danger)]">{error}</p>}
      {enabled && (
        <button type="button" disabled={busy} onClick={() => void authorize()}
          className="flex min-h-10 w-full items-center justify-center gap-2.5 rounded-sm border border-[#747775] bg-white px-3 py-2 text-sm leading-5 font-medium text-[#1f1f1f] hover:bg-neutral-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent-primary)] disabled:opacity-60"
          style={{ fontFamily: '"Google Sans", Arial, sans-serif' }}>
          <Image src="/google-sign-in.png" alt="" width={18} height={18} unoptimized />
          {busy ? "Opening Google…" : intent === "signup" ? "Sign up with Google" : "Sign in with Google"}
        </button>
      )}
    </div>
  );
}
