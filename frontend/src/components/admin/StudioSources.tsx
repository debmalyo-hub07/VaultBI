"use client";

import { useEffect, useState, type FormEvent } from "react";
import { ArrowUpRight } from "lucide-react";
import { fetchStudioSources, registerStudioSource } from "@/lib/api-client";
import type { StudioSource, StudioSourceInput } from "@/lib/types";

const fields = [
  { key: "title", label: "Source title", max: 120 },
  { key: "publisher", label: "Publisher", max: 120 },
  { key: "source_url", label: "Public HTTPS URL", max: 2083, type: "url" },
  { key: "edition", label: "Version or edition", max: 60 },
  { key: "permitted_use", label: "License or permitted use", max: 240 },
  { key: "verified_on", label: "Verification date", type: "date" },
  { key: "supports", label: "What does this source support?", max: 450 },
] as const;

const input = "mt-1 block w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 py-2 text-sm focus-visible:outline-2 focus-visible:outline-[var(--accent-primary)]";

export function StudioSources() {
  const [sources, setSources] = useState<StudioSource[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    const request = new AbortController();
    void fetchStudioSources(request.signal).then(setSources).catch((failure) => {
      if (!request.signal.aborted) setError(failure instanceof Error ? failure.message : "Could not load sources.");
    }).finally(() => {
      if (!request.signal.aborted) setLoading(false);
    });
    return () => request.abort();
  }, []);

  async function register(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || loading) return;
    const form = event.currentTarget;
    const values = new FormData(form);
    const read = (key: keyof StudioSourceInput) => String(values.get(key) ?? "").trim();
    const source: StudioSourceInput = {
      title: read("title"), publisher: read("publisher"), source_url: read("source_url"), edition: read("edition"),
      permitted_use: read("permitted_use"), verified_on: read("verified_on"), supports: read("supports"),
    };
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const { source_id } = await registerStudioSource(source);
      setSources((current) => [{ ...source, source_id }, ...current]);
      form.reset();
      setNotice("Reference registered. You can link it from a guidance draft.");
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not register this reference.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="space-y-4">
      <div>
        <h2 className="text-lg font-semibold">Approved sources</h2>
        <p className="text-sm text-[var(--text-secondary)]">Register official documentation or a public reference after reviewing its publisher, version, and terms of use. VaultBI stores the reference details for review.</p>
      </div>
      {error && <p role="alert" className="text-sm text-[var(--accent-danger)]">{error}</p>}
      {notice && <p role="status" className="status-success rounded-xl p-3 text-sm">{notice}</p>}
      <form onSubmit={register} className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4">
        <fieldset disabled={busy || loading} className="grid gap-4 sm:grid-cols-2">
          <legend className="pb-3 text-sm font-semibold">Register a reference</legend>
          {fields.map((field) => (
            <label key={field.key} className={`text-xs font-medium ${field.key === "supports" ? "sm:col-span-2" : ""}`}>
              {field.label}
              {field.key === "supports" ? (
                <textarea name={field.key} required rows={2} maxLength={field.max} className={input} />
              ) : (
                <input name={field.key} required type={"type" in field ? field.type : "text"}
                  maxLength={"max" in field ? field.max : undefined} className={input} />
              )}
            </label>
          ))}
          <div className="sm:col-span-2">
            <button className="rounded-lg bg-[var(--accent-primary)] px-3 py-2 text-sm font-semibold text-[var(--accent-primary-fg)] disabled:opacity-60">
              {busy ? "Registering…" : "Register source"}
            </button>
          </div>
        </fieldset>
      </form>
      {loading ? <p role="status" className="text-sm text-[var(--text-muted)]">Loading references…</p> : (
          sources.length === 0 ? !error && <p className="text-sm text-[var(--text-muted)]">No references registered.</p> : (
          <ul className="grid gap-3 sm:grid-cols-2">
            {sources.map((source) => (
              <li key={source.source_id} className="space-y-2 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4 text-sm">
                <h3 className="font-semibold">{source.title}</h3>
                <p className="text-xs text-[var(--text-muted)]">{source.publisher} · {source.edition} · Reviewed {source.verified_on}</p>
                <p>{source.supports}</p>
                <p className="text-xs text-[var(--text-secondary)]">{source.permitted_use}</p>
                <a href={source.source_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-xs font-semibold text-[var(--accent-primary)] hover:underline">
                  Open source <ArrowUpRight size={13} aria-hidden="true" />
                </a>
              </li>
            ))}
          </ul>
        )
      )}
    </section>
  );
}
