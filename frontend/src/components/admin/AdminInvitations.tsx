"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { PasswordField } from "@/components/auth/PasswordField";
import {
  createAdminInvitation, fetchAdminInvitations, fetchAdminUsers, manageAdminInvitation, removeAdminAccess,
  type AdminInvitation,
} from "@/lib/api-client";
import type { AdminUserRecord } from "@/lib/types";

const input = "w-full rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3.5 py-2.5 text-sm";
const button = "rounded-xl border border-[var(--border-strong)] px-3 py-2 text-sm hover:border-[var(--accent-primary)] disabled:opacity-50";
const primary = "rounded-xl bg-[var(--accent-primary)] px-4 py-2 text-sm font-semibold text-[var(--accent-primary-fg)] disabled:opacity-50";

export function AdminInvitations({ adminUserId }: { adminUserId: string }) {
  const [invitations, setInvitations] = useState<AdminInvitation[]>([]);
  const [users, setUsers] = useState<AdminUserRecord[]>([]);
  const [mode, setMode] = useState("existing");
  const [search, setSearch] = useState("");
  const [target, setTarget] = useState("");
  const [email, setEmail] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [reason, setReason] = useState("");
  const [password, setPassword] = useState("");
  const [confirmation, setConfirmation] = useState<{ id: string; action: "resend" | "revoke" | "remove"; email: string } | null>(null);
  const [confirmPassword, setConfirmPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [developmentLink, setDevelopmentLink] = useState("");

  const load = useCallback(async () => {
    try {
      const [nextInvitations, nextUsers] = await Promise.all([fetchAdminInvitations(), fetchAdminUsers()]);
      setInvitations(nextInvitations);
      setUsers(nextUsers);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not load admin invitations.");
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => { void load(); }, [load]);

  const eligible = users.filter((user) => user.role !== "admin" && user.is_active && user.is_verified &&
    (user.membership ?? "approved") === "approved" &&
    `${user.username} ${user.email}`.toLowerCase().includes(search.trim().toLowerCase()));
  const selected = eligible.find((user) => user.user_id === target);

  function changeRecipient(id = "") {
    setTarget(id);
    setPassword("");
    setNotice("");
    setDevelopmentLink("");
  }

  async function issue(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || (mode === "existing" && !selected)) return;
    setBusy(true);
    setError("");
    setNotice("");
    setDevelopmentLink("");
    try {
      const recipient = mode === "existing" ? { target_user_id: target } : { email, display_name: displayName };
      const result = await createAdminInvitation({ ...recipient, reason, password });
      setDevelopmentLink(result.development_link ?? "");
      setNotice(result.development_link ? "Development invitation created." : "Invitation sent.");
      setReason("");
      await load();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not issue the invitation.");
    } finally {
      setPassword("");
      setBusy(false);
    }
  }

  async function handleConfirmation(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!confirmation) return;
    setBusy(true);
    setError("");
    setNotice("");
    setDevelopmentLink("");
    try {
      if (confirmation.action === "remove") {
        await removeAdminAccess(confirmation.id, confirmPassword);
        setNotice("Administrator access removed. The account is now an Executive Viewer.");
      } else {
        const result = await manageAdminInvitation(confirmation.id, confirmation.action, confirmPassword);
        setDevelopmentLink(result.development_link ?? "");
        setNotice(confirmation.action === "revoke" ? "Invitation revoked." : "Replacement invitation issued.");
      }
      setConfirmation(null);
      await load();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not update administrator access.");
    } finally {
      setConfirmPassword("");
      setBusy(false);
    }
  }

  return (
    <div className="mx-auto max-w-5xl space-y-6 px-5 py-8">
      <header>
        <h1 className="text-2xl font-bold">Admin Invitations</h1>
        <p className="mt-1 text-sm text-[var(--text-secondary)]">Invite a verified account or email a new administrator. Each invitation expires after 24 hours.</p>
      </header>
      {error && <p role="alert" className="text-sm text-[var(--accent-danger)]">{error}</p>}
      {notice && <p role="status" className="text-sm text-[var(--accent-success)]">{notice}</p>}
      {developmentLink && <p className="text-sm">
        <a href={developmentLink} target="_blank" rel="noreferrer" className="text-[var(--accent-primary)] underline">Open private development invitation</a>
        <span className="ml-2 text-[var(--text-muted)]">Console delivery.</span>
      </p>}
      <form onSubmit={issue} className="space-y-4 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-5">
        <label className="block space-y-1 text-sm">Recipient type
          <select disabled={busy} value={mode} onChange={(event) => {
            setMode(event.target.value);
            changeRecipient();
          }} className={input}>
            <option value="existing">Existing verified account</option>
            <option value="new">New account by email</option>
          </select>
        </label>
        {mode === "existing" ? <>
          <label className="block space-y-1 text-sm">Find by username or email
            <input type="search" disabled={busy} value={search} onChange={(event) => { setSearch(event.target.value); changeRecipient(); }} className={input} />
          </label>
          <label className="block space-y-1 text-sm">Account
            <select required disabled={busy} value={selected?.user_id ?? ""} onChange={(event) => changeRecipient(event.target.value)} className={input}>
              <option value="">{loading ? "Loading accounts…" : "Choose an account"}</option>
              {eligible.map((user) => <option key={user.user_id} value={user.user_id}>{user.username} · {user.email}</option>)}
            </select>
          </label>
          {selected && <p className="text-sm text-[var(--text-secondary)]">{selected.username} · {selected.email} · {selected.role.replaceAll("_", " ")} → Administrator</p>}
        </> : <>
          <label className="block space-y-1 text-sm">Recipient email
            <input type="email" required disabled={busy} value={email} onChange={(event) => { setEmail(event.target.value); changeRecipient(); }} className={input} />
          </label>
          <label className="block space-y-1 text-sm">Display name (optional)
            <input maxLength={80} value={displayName} onChange={(event) => setDisplayName(event.target.value)} className={input} />
          </label>
        </>}
        <label className="block space-y-1 text-sm">Audit reason
          <textarea required maxLength={280} value={reason} onChange={(event) => setReason(event.target.value)} className={input} />
        </label>
        <label htmlFor="invite-admin-password" className="block text-sm">Confirm your current password</label>
        <PasswordField id="invite-admin-password" required maxLength={128} autoComplete="current-password"
          value={password} onChange={(event) => setPassword(event.target.value)} />
        <button type="submit" className={primary} disabled={busy || (mode === "existing" && !selected)}>Issue admin invitation</button>
      </form>
      <section className="space-y-3">
        <h2 className="text-lg font-semibold">Invitations</h2>
        {loading && <p role="status" className="text-sm text-[var(--text-secondary)]">Loading invitations…</p>}
        {!loading && invitations.length === 0 && !error && <p className="text-sm text-[var(--text-secondary)]">No invitations issued.</p>}
        {invitations.map((invitation) => <article key={invitation.id}
          className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--border-subtle)] p-3 text-sm">
          <div className="min-w-0 break-words">
            <p>{invitation.email} · <span className="capitalize">{invitation.status}</span></p>
            <p className="mt-1 text-xs text-[var(--text-muted)]">{invitation.reason} · Expires {new Date(invitation.expires_at).toLocaleString()}</p>
          </div>
          {invitation.status !== "accepted" && <div className="flex gap-2">
            {invitation.status === "pending" && <button type="button" className={button} onClick={() => {
              setConfirmPassword(""); setConfirmation({ id: invitation.id, email: invitation.email, action: "revoke" });
            }}>Revoke</button>}
            <button type="button" className={button} onClick={() => {
              setConfirmPassword(""); setConfirmation({ id: invitation.id, email: invitation.email, action: "resend" });
            }}>Resend</button>
          </div>}
        </article>)}
      </section>
      <section className="space-y-3">
        <h2 className="text-lg font-semibold">Administrator access</h2>
        {users.filter((user) => user.role === "admin").map((user) => <div key={user.user_id}
          className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--border-subtle)] p-3 text-sm">
          <p>{user.username} · {user.email}</p>
          {user.user_id !== adminUserId && <button type="button" className={button} onClick={() => {
            setConfirmPassword(""); setConfirmation({ id: user.user_id, email: user.email, action: "remove" });
          }}>Remove admin access</button>}
        </div>)}
      </section>
      {confirmation && <form onSubmit={handleConfirmation} className="space-y-3 rounded-xl border border-[var(--border-strong)] p-4">
        <p className="text-sm">
          {confirmation.action === "remove" ? "Remove admin access and return this account to Executive Viewer?"
            : confirmation.action === "revoke" ? "Revoke this invitation?" : "Issue a replacement invitation and invalidate the old link?"}
          {" "}{confirmation.email}
        </p>
        <label htmlFor="invite-action-password" className="block text-sm">Confirm your current password</label>
        <PasswordField id="invite-action-password" required maxLength={128} autoComplete="current-password"
          value={confirmPassword} onChange={(event) => setConfirmPassword(event.target.value)} />
        <div className="flex gap-2">
          <button type="submit" className={primary} disabled={busy}>Confirm</button>
          <button type="button" className={button} disabled={busy} onClick={() => { setConfirmPassword(""); setConfirmation(null); }}>Cancel</button>
        </div>
      </form>}
    </div>
  );
}
