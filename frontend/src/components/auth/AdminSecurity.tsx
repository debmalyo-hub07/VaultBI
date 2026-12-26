"use client";

import { useEffect, useState, type FormEvent } from "react";
import { getAdminSecurity, revokeAdminSessions, type SecurityOverview } from "@/lib/api-client";

export function AdminSecurity() {
  const [data, setData] = useState<SecurityOverview>();
  const [version, refresh] = useState(0);
  const [target, setTarget] = useState<string | null>(null);
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  useEffect(() => {
    let active = true;
    getAdminSecurity().then(result => { if (active) setData(result); })
      .catch(() => { if (active) setMessage("Could not load sessions. Refresh to try again."); });
    return () => { active = false; };
  }, [version]);

  async function revoke(e: FormEvent) {
    e.preventDefault();
    if (busy || target === null) return;
    setBusy(true);
    setMessage("");
    try {
      const result = await revokeAdminSessions(password, target || undefined);
      setMessage(result.revoked === 1 ? "One session ended." : result.revoked + " sessions ended.");
      setTarget(null);
      refresh(v => v + 1);
    } catch {
      setMessage("Could not end sessions. Check your password or sign in again.");
    } finally {
      setPassword("");
      setBusy(false);
    }
  }
  const date = (value: string) => new Date(value).toLocaleString();
  return <section className="profile-card space-y-4 p-5" aria-labelledby="security-title">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h2 id="security-title" className="text-lg font-semibold">Active sessions</h2>
      <button type="button" disabled={busy} className="underline" onClick={() => {
        setMessage(""); refresh(v => v + 1);
      }}>Refresh sessions</button>
    </div>
    {message && <p role="status">{message}</p>}
    {data && <>
      <p className="text-sm">Browser names are estimates. End any session you don’t recognize.</p>
      {data.sessions.map(s => <div key={s.id} className="flex flex-wrap items-center justify-between gap-3 border-t border-[var(--border-strong)] pt-3">
        <div><strong>{s.device}{s.current && " · This session"}</strong>
          <p className="text-sm">Started {date(s.created)}</p></div>
        {!s.current && <button type="button" disabled={busy} className="underline"
          aria-label={"End session for " + s.device + " started " + date(s.created)}
          onClick={() => { setPassword(""); setTarget(s.id); }}>End session</button>}
      </div>)}
      <button type="button" disabled={busy} className="profile-action profile-secondary" onClick={() => {
        setPassword(""); setTarget("");
      }}>End all other sessions</button>
      {target !== null && <form onSubmit={revoke} className="space-y-3">
        <p>{target ? "End the selected session?" : "End all other sessions and cancel pending sign-in codes?"}</p>
        <label htmlFor="security-password">Current password</label>
        <input required id="security-password" type="password" autoComplete="current-password" maxLength={128}
          className="block w-full rounded-lg border bg-transparent p-2" value={password}
          onChange={e => setPassword(e.target.value)} />
        <div className="flex flex-wrap gap-4">
          <button className="profile-action profile-secondary" disabled={busy}>Confirm sign-out</button>
          <button type="button" disabled={busy} onClick={() => { setPassword(""); setTarget(null); }}>Cancel</button>
        </div>
      </form>}
      <details><summary className="cursor-pointer font-semibold">Recent security activity</summary>
        <p className="my-2 text-sm">Up to 20 events from the past 30 days.</p>
        {data.events.map((item, i) => <p key={i} className="py-2 text-sm">{item.event} · {item.device}<br />{date(item.at)}</p>)}
      </details>
    </>}
  </section>;
}
