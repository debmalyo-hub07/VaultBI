"use client";

import { useState, type FormEvent } from "react";
import { PasswordField } from "@/components/auth/PasswordField";
import {
  ApiClientError, listMemberInvitations, revokeMemberInvite, sendMemberInvite, type MemberInvitations,
} from "@/lib/api-client";

export function MemberInvitationsPanel() {
  const [open, setOpen] = useState(false);
  const [directory, setDirectory] = useState<MemberInvitations>();
  const [target, setTarget] = useState<MemberInvitations["invitations"][number]>();
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [filter, setFilter] = useState("");

  async function refresh() {
    setError("");
    setBusy(true);
    try {
      const updated = await listMemberInvitations();
      setDirectory(updated);
      setTarget(previous => updated.invitations.find(item => item.id === previous?.id && item.status === "pending"));
    } catch {
      setDirectory(undefined);
      setError("Could not load invitations. Refresh the list.");
    } finally {
      setBusy(false);
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = event.currentTarget;
    const data = new FormData(form);
    const password = String(data.get("password"));
    form.reset();
    setBusy(true);
    setError("");
    setNotice("");
    try {
      if (target) {
        await revokeMemberInvite(target.id, password);
        setNotice("Invitation revoked. This does not change existing memberships.");
        setTarget(undefined);
      } else {
        const result = await sendMemberInvite(String(data.get("email")).trim(), password);
        setNotice({
          submitted: "Invitation submitted for delivery. It expires in 48 hours.",
          failed: "Invitation is active but delivery failed. Check mail settings and retry from Access history.",
          development: "Invitation created in development mode. No email sent.",
        }[result.delivery]);
      }
      await refresh();
    } catch (failure) {
      setError(failure instanceof ApiClientError ? failure.message : "Could not update invitations. Refresh before retrying.");
      setBusy(false);
    }
  }

  const entries = directory?.invitations.filter(item => item.email.toLowerCase().includes(filter.trim().toLowerCase()));
  return (
    <section className="rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-card)] p-4 text-sm">
      <button type="button" aria-expanded={open} disabled={busy} className="flex w-full items-center justify-between text-left font-semibold"
        onClick={() => {
          setOpen(!open); setTarget(undefined); setNotice(""); setFilter("");
          if (!open) void refresh();
        }}>
        Member invitations <span className="text-xs text-[var(--accent-primary)]">{open ? "Close" : "Invite a member"}</span>
      </button>
      {open && <div className="mt-4 space-y-4">
        <div className="flex items-start justify-between gap-3">
          <p className="text-[var(--text-secondary)]">
            {directory && <strong>{directory.invite_only ? "Invitation required. " : "Open registration. Revoking an invitation does not close public signup. "}</strong>}
            Members verify their email or Google account, then wait for approval as Executive Viewers.
          </p>
          <button type="button" disabled={busy} className="text-[var(--accent-primary)]" onClick={refresh}>Refresh</button>
        </div>
        {directory && <form key={target?.id ?? "new"} onSubmit={submit}
          className="grid items-end gap-3 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto]">
          {target ? <div className="break-all">Revoke invitation for <strong>{target.email}</strong>?
            <button type="button" disabled={busy} className="ml-2 underline" onClick={() => setTarget(undefined)}>Cancel</button>
          </div> : <label>Member email
            <input name="email" type="email" required disabled={busy} autoComplete="off"
              className="mt-1 block w-full rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 py-2.5" />
          </label>}
          <div><label htmlFor="invite-password">Your current password</label>
            <PasswordField id="invite-password" name="password" required disabled={busy} autoComplete="current-password" maxLength={128} />
          </div>
          <button disabled={busy} className="rounded-xl bg-[var(--accent-primary)] px-4 py-2.5 font-medium text-[var(--accent-primary-fg)]">
            {busy ? "Working…" : target ? "Confirm revocation" : "Send invitation"}
          </button>
        </form>}
        {notice && <p role="status">{notice}</p>}
        {error && <p role="alert" className="text-[var(--accent-danger)]">{error}</p>}
        {directory && <>
          <input type="search" aria-label="Filter invitations" placeholder="Filter by email" value={filter}
            onChange={event => setFilter(event.target.value)} className="w-full sm:max-w-sm rounded-lg border border-[var(--border-strong)] bg-transparent px-3 py-2" />
          <ul className="max-h-64 divide-y divide-[var(--border-subtle)] overflow-auto">
            {entries?.map(item => <li key={item.id} className="flex flex-wrap items-center gap-3 py-3">
              <span className="min-w-0 flex-1 basis-44 break-all">{item.email}</span>
              <span className="capitalize">{item.status === "accepted" ? "Verified · review in directory" : item.status}</span>
              {item.status === "pending" && <>
                <span className="text-xs text-[var(--text-secondary)]">Expires {new Date(item.expires_at).toLocaleString()}</span>
                <button disabled={busy} type="button" className="underline" aria-label={"Revoke invitation for " + item.email}
                  onClick={() => { setTarget(item); setError(""); setNotice(""); }}>Revoke</button>
              </>}
            </li>)}
          </ul>
          {!entries?.length && <p>No matching invitations.</p>}
        </>}
      </div>}
    </section>
  );
}
