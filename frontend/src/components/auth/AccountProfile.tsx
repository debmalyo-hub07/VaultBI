"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowLeft, BadgeCheck, CircleAlert, IdCard, Mail, Moon, PenLine, Phone, ShieldCheck, Sun, UserRound } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { accountInitials, roleNames } from "@/lib/account-identity";
import { ApiClientError, fetchAccountProfile, saveAccountProfile, type AccountProfile as Profile } from "@/lib/api-client";
import { useTheme } from "@/components/theme-provider";
import { VaultBrand } from "@/components/VaultBrand";
import { SessionActivity } from "./SessionActivity";
import { AdminSecurity } from "./AdminSecurity";
import { PasswordForm } from "./PasswordForm";
import { GoogleAccountControls } from "./GoogleAccountControls";

export function AccountProfile({ admin = false }: { admin?: boolean }) {
  const router = useRouter();
  const { theme, toggleTheme } = useTheme();
  const [profile, setProfile] = useState<Profile | null>(null);
  const [displayName, setDisplayName] = useState("");
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const [saving, setSaving] = useState(false);
  const [loadVersion, setLoadVersion] = useState(0);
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
  }, [admin, loadVersion]);

  const dirty = Boolean(profile && displayName.trim() !== (profile.display_name ?? ""));
  const name = profile?.display_name || profile?.username || "";

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!dirty || saving) return;
    setSaving(true);
    setSaved(false);
    setError("");
    try {
      const next = await saveAccountProfile(admin, displayName);
      setProfile(next);
      setDisplayName(next.display_name ?? "");
      setSaved(true);
      router.refresh();
    } catch (failure) {
      setError(failure instanceof ApiClientError ? failure.message : "Could not save your profile.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="profile-surface" aria-labelledby="account-profile-title">
      {!admin && <SessionActivity expectedRole={profile?.role} />}
      {!admin && (
        <div className="profile-topbar">
          <Link href="/" aria-label="VaultBI home"><VaultBrand size={32} /></Link>
          <button type="button" className="profile-icon-button" onClick={toggleTheme}
            aria-label={theme === "dark" ? "Switch to Aurora" : "Switch to Midnight"}>
            {theme === "dark" ? <Sun size={17} aria-hidden /> : <Moon size={17} aria-hidden />}
          </button>
        </div>
      )}
      <div className="profile-shell">
        {!admin && <Link href="/workspace" className="profile-back"><ArrowLeft size={16} aria-hidden /> Back to workspace</Link>}
        <header className="profile-title">
          <h1 id="account-profile-title">Profile</h1>
        </header>
        {!profile ? (
          <div className="profile-card">
            {error ? (
              <div className="space-y-3">
                <p role="alert" className="profile-error"><CircleAlert size={16} aria-hidden /> {error}</p>
                <button type="button" className="profile-action profile-secondary"
                  onClick={() => { setError(""); setLoadVersion((version) => version + 1); }}>Retry profile</button>
              </div>
            ) : <p role="status" className="text-sm text-[var(--text-secondary)]">Loading your profile…</p>}
          </div>
        ) : (
          <div className="profile-panel">
            <div className="profile-identity">
              <span className="profile-avatar" aria-hidden>{accountInitials(name) || <UserRound size={28} />}</span>
              <div className="min-w-0">
                <h2>{name}</h2>
                <span className="profile-role"><ShieldCheck size={15} aria-hidden /> {roleNames[profile.role]}</span>
              </div>
            </div>
            <div className="profile-grid">
              <section className="profile-card" aria-labelledby="appearance-title">
                <h2 id="appearance-title"><PenLine size={17} aria-hidden /> Personal details</h2>
                <form onSubmit={save} className="profile-form" aria-busy={saving}>
                  <label htmlFor="profile-display-name">Display name</label>
                  <input id="profile-display-name" autoComplete="nickname" maxLength={80} value={displayName}
                    aria-describedby="profile-name-help" disabled={saving}
                    onChange={(event) => { setDisplayName(event.target.value); setSaved(false); setError(""); }}
                    className="profile-input" />
                  <p id="profile-name-help">Leave it blank to show your username in your profile and navigation.</p>
                  <div className="profile-actions">
                    <button type="submit" disabled={saving || !dirty} className="profile-action profile-primary">
                      {saving ? "Saving…" : "Save display name"}
                    </button>
                    {dirty && (
                      <button type="button" disabled={saving} className="profile-action profile-secondary"
                        onClick={() => { setDisplayName(profile.display_name ?? ""); setError(""); }}>Discard changes</button>
                    )}
                  </div>
                  {saved && <p role="status" className="profile-success"><BadgeCheck size={16} aria-hidden /> Display name saved.</p>}
                  {error && <p role="alert" className="profile-error"><CircleAlert size={16} aria-hidden /> {error}</p>}
                </form>
              </section>
              <section className="profile-card" aria-labelledby="account-details-title">
                <h2 id="account-details-title"><IdCard size={18} aria-hidden /> Account details</h2>
                <dl className="profile-details">
                  <div>
                    <dt><UserRound size={16} aria-hidden /> Username</dt>
                    <dd>{profile.username}</dd>
                  </div>
                  <div>
                    <dt><Mail size={16} aria-hidden /> Email</dt>
                    <dd>
                      <span>{profile.email}</span>
                      <span className={`profile-verification ${profile.is_verified ? "profile-success" : "profile-verification-warning"}`}>
                        {profile.is_verified ? <BadgeCheck size={15} aria-hidden /> : <CircleAlert size={15} aria-hidden />}
                        {profile.is_verified ? "Verified" : "Unverified"}
                      </span>
                    </dd>
                  </div>
                  <div>
                    <dt><Phone size={16} aria-hidden /> Phone</dt>
                    <dd className="profile-unavailable">Phone verification unavailable</dd>
                  </div>
                </dl>
              </section>
            </div>
            <details className="profile-card">
              <summary className="cursor-pointer font-semibold">Getting started with your role</summary>
              <p className="mt-3 text-sm text-[var(--text-secondary)]">{{
                admin: "Review pending members in Users & Access. Verify each person's workspace eligibility before approving. Use Governance to review paused queries.",
                executive_viewer: "Begin with aggregate trends in Overview. Ask Copilot how settled volume changed over the last 30 days. Small cohorts may be withheld.",
                finance_analyst: "Check the currency and date range in Overview. Ask Copilot for daily settled USD volume, then inspect the receipt before reconciling totals.",
                compliance_officer: "Start with a time-bounded dispute summary in Copilot. Review the query receipt and filters before investigating a risk signal.",
              }[profile.role]}</p>
            </details>
            {profile.has_password && (
              <details className="profile-card">
                <summary className="cursor-pointer font-semibold">Change password</summary>
                <PasswordForm admin={admin} onSuccess={() => window.location.replace(admin ? "/" : "/login")} />
              </details>
            )}
            {admin ? <AdminSecurity /> : <GoogleAccountControls />}
          </div>
        )}
      </div>
    </section>
  );
}
