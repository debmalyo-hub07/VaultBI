"use client";

import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";
import { ApiClientError, fetchAccountProfile, saveAccountProfile, type AccountProfile as Profile } from "@/lib/api-client";
import { SessionActivity } from "./SessionActivity";

const roleNames = {
  executive_viewer: "Executive Viewer", finance_analyst: "Finance Analyst",
  compliance_officer: "Compliance Officer", admin: "Administrator",
};

export function AccountProfile({ admin = false }: { admin?: boolean }) {
  const [profile, setProfile] = useState<Profile | null>(null);
  const [displayName, setDisplayName] = useState("");
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    let current = true;
    void fetchAccountProfile(admin).then((data) => {
      if (current) {
        setProfile(data);
        setDisplayName(data.display_name ?? "");
      }
    }).catch((failure) => {
      if (current) setError(failure instanceof ApiClientError ? failure.message : "Could not load your profile.");
    });
    return () => { current = false; };
  }, [admin]);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    setSaved(false);
    setError("");
    try {
      const next = await saveAccountProfile(admin, displayName);
      setProfile(next);
      setDisplayName(next.display_name ?? "");
      setSaved(true);
    } catch (failure) {
      setError(failure instanceof ApiClientError ? failure.message : "Could not save your profile.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="mx-auto max-w-2xl space-y-5 px-5 py-8">
      {!admin && <SessionActivity />}
      {!admin && <Link href="/workspace" className="text-sm text-[var(--accent-primary)]">Back to workspace</Link>}
      <h1 className="text-2xl font-bold tracking-tight">Profile</h1>
      {error && <p role="alert" className="text-sm text-[var(--accent-danger)]">{error}</p>}
      {!profile && !error && <p role="status" className="text-sm text-[var(--text-secondary)]">Loading your profile…</p>}
      {profile && <div className="surface-light space-y-6 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-5">
        <dl className="grid gap-4 text-sm sm:grid-cols-2">
          {[
            ["Username", profile.username], ["Email", `${profile.email} · ${profile.is_verified ? "Verified" : "Unverified"}`],
            ["Assigned role", roleNames[profile.role]], ["Phone", "Phone verification unavailable"],
          ].map(([label, value]) => <div key={label} className="min-w-0">
            <dt className="text-xs text-[var(--text-muted)]">{label}</dt>
            <dd className="mt-1 break-words">{value}</dd>
          </div>)}
        </dl>
        <form onSubmit={save} className="space-y-3">
          <label className="block text-sm" htmlFor="profile-display-name">Display name</label>
          <input id="profile-display-name" autoComplete="nickname" maxLength={80} value={displayName}
            onChange={(event) => { setDisplayName(event.target.value); setSaved(false); }}
            className="w-full rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3.5 py-2.5 text-sm" />
          <button type="submit" disabled={saving || displayName.trim() === (profile.display_name ?? "")}
            className="rounded-xl bg-[var(--accent-primary)] px-4 py-2 text-sm font-semibold text-[var(--accent-primary-fg)] disabled:opacity-50">
            {saving ? "Saving…" : "Save display name"}
          </button>
          {saved && <p role="status" className="text-sm text-[var(--accent-success)]">Display name saved.</p>}
        </form>
      </div>}
    </section>
  );
}
