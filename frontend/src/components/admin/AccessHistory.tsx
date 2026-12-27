"use client";

import { useEffect, useState, type FormEvent } from "react";
import { PasswordField } from "@/components/auth/PasswordField";
import { accessPage, ApiClientError, retryNotification, type AccessCursor } from "@/lib/api-client";

const control = "rounded-lg border border-[var(--border-strong)] bg-[var(--bg-card)] px-3 py-2 text-sm disabled:opacity-50";
const link = "min-h-8 text-[var(--accent-primary)] hover:underline";
const categories = ["membership", "role", "administrator", "invitation", "security", "notification"];
type Filters = Parameters<typeof accessPage>[0];
type Page = Awaited<ReturnType<typeof accessPage>>;

export function AccessHistory() {
  const [filters, setFilters] = useState<Filters>({});
  const [stack, setStack] = useState<AccessCursor[]>([]);
  const [page, setPage] = useState<Page>();
  const [error, setError] = useState(false);
  const [notice, setNotice] = useState("");
  const [confirm, setConfirm] = useState<string>();
  const [sending, setSending] = useState(false);
  const [search, setSearch] = useState("");
  const [person, setPerson] = useState("");

  useEffect(() => {
    let active = true;
    setPage(undefined);
    setError(false);
    setConfirm(undefined);
    accessPage({ ...filters, cursor: stack.at(-1) })
      .then(data => { if (active) setPage(data); })
      .catch(() => { if (active) setError(true); });
    return () => { active = false; };
  }, [filters, stack]);

  function apply(next: Filters, name = person) {
    setFilters(next);
    setPerson(name);
    setSearch(next.search ?? "");
    setStack([]);
    setNotice("");
  }

  async function retry(event: FormEvent<HTMLFormElement>, id: string) {
    event.preventDefault();
    if (sending) return;
    const password = String(new FormData(event.currentTarget).get("password"));
    event.currentTarget.reset();
    setSending(true);
    setNotice("");
    try {
      const result = await retryNotification(id, password);
      setNotice(result.delivery === "submitted" ? "Retry submitted to the email provider."
        : result.delivery === "development" ? "Simulation complete. No email sent." : "The retry failed. Check email settings.");
      setStack([]);
    } catch (err) {
      setNotice(err instanceof ApiClientError && [403, 409, 429].includes(err.status)
        ? err.message : "Could not confirm the retry. Refresh history before trying again.");
    } finally {
      setConfirm(undefined);
      setSending(false);
    }
  }

  return (
    <section aria-label="Workspace access history" className="min-w-0 space-y-4 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4">
      <h2 className="text-lg font-semibold">Access history</h2>
      <p className="text-sm text-[var(--text-muted)]">
        Review workspace decisions and account activity. Select a name to filter by that person.
        Submitted means the email provider accepted the request. Inbox delivery is unconfirmed.
      </p>
      <form onSubmit={e => { e.preventDefault(); apply({ ...filters, search: search.trim() }); }}>
        <fieldset disabled={sending} className="flex min-w-0 flex-wrap items-center gap-2">
          <input className={control + " min-w-0 flex-1 basis-44 max-sm:basis-full"} aria-label="Search history" placeholder="Name, action or status"
            maxLength={100} value={search} onChange={e => setSearch(e.target.value)} />
          <button className={control}>Search</button>
          <select aria-label="Activity type" className={control + " max-sm:flex-1"} value={filters.failed_only ? "failed" : filters.category ?? ""}
            onChange={e => apply({ ...filters, search, category: e.target.value === "failed" ? undefined : e.target.value || undefined,
              failed_only: e.target.value === "failed" })}>
            <option value="">All activity</option>
            {categories.map(c => <option key={c} value={c}>{c[0].toUpperCase() + c.slice(1)}</option>)}
            <option value="failed">Failed emails</option>
          </select>
          <button type="button" className={control} onClick={() => apply({}, "")}>Clear filters</button>
          <button type="button" className={control} onClick={() => apply(filters)}>Refresh history</button>
        </fieldset>
      </form>
      {person && <p className="break-all text-sm">{filters.actor_id ? "Actions by " : "Activity for "}{person}</p>}
      {notice && <p role="status">{notice}</p>}
      {error ? <p role="alert">Could not load access history. Refresh history to try again.</p>
        : !page ? <p role="status">Loading activity…</p>
        : !page.events.length ? <p role="status">No matching activity.</p>
        : <ol className="divide-y divide-[var(--border-subtle)]">
          {page.events.map(item => (
            <li key={item.id} className="space-y-1 py-3 text-sm [overflow-wrap:anywhere]">
              <div className="flex flex-wrap justify-between gap-1">
                <strong>{item.action}</strong>
                <time className="text-xs text-[var(--text-muted)]" dateTime={item.at}>{new Date(item.at).toLocaleString()}</time>
              </div>
              <div className="flex flex-wrap gap-x-4 gap-y-1">
                {item.member && item.member_id && <span>For <button className={link} disabled={sending}
                  onClick={() => apply({ ...filters, member_id: item.member_id!, actor_id: undefined }, item.member!)}>{item.member}</button></span>}
                {item.actor && item.actor_id && <span>By <button className={link} disabled={sending}
                  onClick={() => apply({ ...filters, actor_id: item.actor_id!, member_id: undefined }, item.actor!)}>{item.actor}</button></span>}
                {item.recipient && <span>To {item.recipient}</span>}
                {item.current && <span>{item.previous && item.previous.replaceAll("_", " ") + " → "}{item.current.replaceAll("_", " ")}</span>}
                {item.revision != null && <span>Revision {item.revision}</span>}
              </div>
              {item.reason && <details><summary className="cursor-pointer">Decision reason</summary><p>{item.reason}</p></details>}
              {item.retry_id && (confirm === item.retry_id
                ? <form className="max-w-sm space-y-2 pt-2" onSubmit={e => retry(e, item.retry_id!)}>
                    <label htmlFor="retry-password">Current password</label>
                    <PasswordField id="retry-password" name="password" required disabled={sending} autoComplete="current-password" maxLength={128} />
                    <button className={control} disabled={sending}>Confirm retry</button>
                    <button type="button" className="ml-3" disabled={sending} onClick={() => setConfirm(undefined)}>Cancel</button>
                  </form>
                : <button className={link} disabled={sending} onClick={() => setConfirm(item.retry_id!)}>Retry email</button>)}
            </li>
          ))}
        </ol>}
      {(stack.length > 0 || page?.next) && <nav aria-label="History pages" className="flex items-center justify-between">
        <button className={control} disabled={!stack.length || sending} onClick={() => setStack(stack.slice(0, -1))}>Newer</button>
        <span>Page {stack.length + 1}</span>
        <button className={control} disabled={!page?.next || sending} onClick={() => page?.next && setStack([...stack, page.next])}>Older</button>
      </nav>}
    </section>
  );
}
