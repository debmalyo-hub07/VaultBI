"use client";

import { useEffect, useState, type FormEvent } from "react";
import { CheckCircle2, ClipboardCheck, FlaskConical, LockKeyhole } from "lucide-react";
import { fetchStudioGuidance, fetchStudioSources, saveStudioGuidance, transitionStudioGuidance } from "@/lib/api-client";
import type { StudioDraft, StudioEvaluation, StudioFixture, StudioGuidance, StudioRole, StudioSource } from "@/lib/types";

const input = "mt-1 w-full rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 py-2 text-sm focus-visible:outline-2 focus-visible:outline-[var(--accent-primary)]";
const secondary = "rounded-lg border border-[var(--border-strong)] px-3 py-2 text-xs font-medium hover:border-[var(--accent-primary)] disabled:opacity-50";
const primary = "rounded-lg bg-[var(--accent-primary)] px-3 py-2 text-xs font-semibold text-[var(--accent-primary-fg)] disabled:opacity-50";
const roleName: Record<StudioRole, string> = {
  admin: "Administrator", finance_analyst: "Finance Analyst", compliance_officer: "Compliance Officer",
  executive_viewer: "Executive Viewer",
};
const money = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const resultNames: Record<string, string> = {
  passed: "Passed",
  mismatch: "Amount differs",
  fixture_sql_unavailable: "Use the starter SQL dialect",
  unexpected_result_shape: "Expected one USD row with currency and gpv_minor",
  outside_draft_scope: "Outside this draft",
  view_forbidden: "View unavailable",
};

function fixtureDraft(fixture: StudioFixture): StudioDraft {
  return {
    title: fixture.name,
    question_pattern: fixture.matching_terms,
    instruction: fixture.instruction,
    feedback: "",
    fixture_id: fixture.id,
    sql_template: fixture.template,
    allowed_roles: [fixture.allowed_roles.find((role) => role !== "admin") ?? fixture.allowed_roles[0]],
    source_id: null,
  };
}

function asDraft(row: StudioGuidance): StudioDraft {
  const { title, question_pattern, instruction, feedback, fixture_id, sql_template, allowed_roles, source_id } = row;
  return { title, question_pattern, instruction, feedback, fixture_id, sql_template, allowed_roles, source_id };
}

function readableResult(result: string) {
  return resultNames[result] ?? result.toLowerCase().replaceAll("_", " ");
}

function EvaluationSummary({ evaluation }: { evaluation: StudioEvaluation }) {
  return (
    <section className="space-y-3 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] p-4">
      <h3 className="flex items-center gap-2 text-sm font-semibold">
        <ClipboardCheck size={16} aria-hidden="true" />
        {evaluation.passed ? "Evaluation passed" : "Evaluation needs attention"}
      </h3>
      <dl className="grid gap-2 sm:grid-cols-2">
        {evaluation.roles.map(({ role, result }) => (
          <div key={role} className="flex justify-between gap-2 rounded-lg bg-[var(--bg-card)] px-3 py-2 text-xs">
            <dt>{roleName[role]}</dt>
            <dd className={result === "passed" ? "text-[var(--accent-success)]" : "text-[var(--text-secondary)]"}>
              {readableResult(result)}
            </dd>
          </div>
        ))}
      </dl>
      {evaluation.cases.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[390px] text-left text-xs">
            <caption className="sr-only">Synthetic amount comparisons</caption>
            <thead className="text-[var(--text-muted)]">
              <tr><th scope="col" className="p-2">Synthetic case</th><th scope="col" className="p-2 text-right">Expected</th>
                <th scope="col" className="p-2 text-right">Actual</th><th scope="col" className="p-2">Result</th></tr>
            </thead>
            <tbody>
              {evaluation.cases.map((sample) => (
                <tr key={sample.name} className="border-t border-[var(--border-subtle)]">
                  <th scope="row" className="p-2 font-medium">{sample.name}</th>
                  <td className="p-2 text-right font-mono">{money.format(sample.expected_minor / 100)}</td>
                  <td className="p-2 text-right font-mono">{sample.actual_minor === null ? "—" : money.format(sample.actual_minor / 100)}</td>
                  <td className="p-2">{readableResult(sample.result)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

export function StudioCoaching() {
  const [fixtures, setFixtures] = useState<StudioFixture[]>([]);
  const [records, setRecords] = useState<StudioGuidance[]>([]);
  const [sources, setSources] = useState<StudioSource[]>([]);
  const [selected, setSelected] = useState<StudioGuidance>();
  const [draft, setDraft] = useState<StudioDraft>();
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState<"save" | "evaluate" | "publish" | "retire" | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadNonce, setLoadNonce] = useState(0);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    const request = new AbortController();
    void Promise.all([
      fetchStudioGuidance(request.signal),
      fetchStudioSources(request.signal),
    ]).then(([data, registered]) => {
      if (request.signal.aborted) return;
      setFixtures(data.fixtures);
      setRecords(data.guidance);
      setSources(registered);
      if (data.fixtures[0]) setDraft(fixtureDraft(data.fixtures[0]));
      else setError("No synthetic references are available. Retry when a reference is configured.");
    }).catch((failure) => {
      if (!request.signal.aborted) setError(failure instanceof Error ? failure.message : "Could not load Model Studio.");
    }).finally(() => {
      if (!request.signal.aborted) setLoading(false);
    });
    return () => request.abort();
  }, [loadNonce]);

  function openRecord(row?: StudioGuidance, copy = false) {
    if (row) setDraft(asDraft(row));
    else if (fixtures[0]) setDraft(fixtureDraft(fixtures[0]));
    setSelected(copy ? undefined : row);
    setDirty(false);
    setNotice("");
    setError("");
  }

  function edit(changes: Partial<StudioDraft>) {
    setDraft((current) => current && { ...current, ...changes });
    setDirty(true);
    setNotice("");
  }

  function store(row: StudioGuidance) {
    setSelected(row);
    setDraft(asDraft(row));
    setRecords((current) => [row, ...current.filter(({ guidance_id }) => guidance_id !== row.guidance_id)]);
    setDirty(false);
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!draft || busy) return;
    setBusy("save");
    setError("");
    setNotice("");
    try {
      store(await saveStudioGuidance(draft, selected));
      setNotice("Draft saved. Run its synthetic evaluation.");
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not save this guidance.");
    } finally {
      setBusy(null);
    }
  }

  async function transition(action: "evaluate" | "publish" | "retire") {
    if (!selected || busy || dirty) return;
    setBusy(action);
    setError("");
    setNotice("");
    try {
      const row = await transitionStudioGuidance(selected, action);
      store(row);
      setNotice(action === "publish" ? "Guidance published for its selected roles."
        : action === "retire" ? "Guidance retired."
          : row.evaluation?.passed ? "Synthetic checks passed. Review the results before publishing."
            : "Evaluation finished. Review the role and result checks below.");
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not update this guidance.");
    } finally {
      setBusy(null);
    }
  }

  const fixture = fixtures.find(({ id }) => id === draft?.fixture_id);
  const readOnly = selected?.state === "published" || selected?.state === "retired";
  return (
    <section className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold">Coaching and evaluation</h2>
          <p className="text-sm text-[var(--text-secondary)]">Draft guidance, compare your SQL against a synthetic reference, then publish guidance for the intended roles.</p>
        </div>
        <button type="button" className={secondary} disabled={!draft || Boolean(busy)} onClick={() => openRecord()}>New draft</button>
      </div>
      {error && <div role="alert" className="flex flex-col items-start gap-2 text-sm text-[var(--accent-danger)]">
        <span>{error}</span>
        {!draft && <button type="button" className={secondary} onClick={() => {
          setError(""); setLoading(true); setLoadNonce((current) => current + 1);
        }}>Retry</button>}
      </div>}
      {notice && <p role="status" className="text-sm text-[var(--text-secondary)]">{notice}</p>}
      {loading && <p role="status" className="text-sm text-[var(--text-muted)]">Loading coaching workspace…</p>}
      {draft && fixture && (
        <div className="grid items-start gap-4 lg:grid-cols-[minmax(220px,1fr)_minmax(420px,2.3fr)]">
          <aside className="space-y-3 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4">
            <h3 className="text-sm font-semibold">Saved guidance</h3>
            {records.length === 0 && <p className="text-xs text-[var(--text-muted)]">Save your first draft to start an evaluation.</p>}
            {records.map((row) => (
              <button key={row.guidance_id} type="button" aria-pressed={selected?.guidance_id === row.guidance_id}
                disabled={Boolean(busy)} onClick={() => openRecord(row)}
                className="flex w-full items-start justify-between gap-3 rounded-lg border border-[var(--border-subtle)] px-3 py-2 text-left text-xs aria-pressed:border-[var(--accent-primary)]">
                <span className="break-words">{row.title}</span>
                <span className="shrink-0 capitalize text-[var(--text-muted)]">{row.state}</span>
              </button>
            ))}
          </aside>
          <div className="space-y-4 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4 sm:p-5">
            <header className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="flex items-center gap-2 text-sm font-semibold"><FlaskConical size={16} aria-hidden="true" /> Synthetic reference</h3>
              <span className="text-xs text-[var(--text-secondary)]">{fixture.date_range} · {fixture.currency} · {money.format(fixture.expected_minor / 100)}</span>
            </header>
            <p className="text-xs text-[var(--text-secondary)]">{fixture.question}</p>
            <form className="space-y-3" onSubmit={save}>
              <fieldset className="space-y-3" disabled={readOnly || Boolean(busy)}>
                <label className="block text-xs font-medium">Reference fixture
                  <select value={fixture.id} className={input} onChange={(event) => {
                    const next = fixtures.find(({ id }) => id === event.target.value);
                    if (!next) return;
                    const defaults = fixtureDraft(next);
                    edit({
                      fixture_id: next.id, sql_template: defaults.sql_template, allowed_roles: defaults.allowed_roles,
                      title: draft.title === fixture.name ? defaults.title : draft.title,
                      question_pattern: draft.question_pattern === fixture.matching_terms ? defaults.question_pattern : draft.question_pattern,
                      instruction: draft.instruction === fixture.instruction ? defaults.instruction : draft.instruction,
                    });
                  }}>
                    {fixtures.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
                  </select>
                </label>
                <label className="block text-xs font-medium">Title
                  <input required maxLength={120} className={input} value={draft.title} onChange={(event) => edit({ title: event.target.value })} />
                </label>
                <label className="block text-xs font-medium">Question matching terms
                  <input required minLength={3} maxLength={160} className={input} value={draft.question_pattern}
                    onChange={(event) => edit({ question_pattern: event.target.value })} />
                </label>
                <label className="block text-xs font-medium">Planner guidance
                  <textarea required minLength={3} maxLength={600} rows={3} className={input} value={draft.instruction}
                    onChange={(event) => edit({ instruction: event.target.value })} aria-describedby="coaching-guidance-help" />
                </label>
                <p id="coaching-guidance-help" className="text-xs text-[var(--text-muted)]">Define the metric, currency, and date range. Use matching terms that describe when Copilot should retrieve this guidance.</p>
                <label className="block text-xs font-medium">Review notes (optional)
                  <textarea maxLength={500} rows={2} className={input} value={draft.feedback} onChange={(event) => edit({ feedback: event.target.value })} />
                </label>
                <label className="block text-xs font-medium">Approved source (optional)
                  <select className={input} value={draft.source_id ?? ""} onChange={(event) => edit({ source_id: event.target.value || null })}>
                    <option value="">Select a source</option>
                    {sources.map((source) => <option key={source.source_id} value={source.source_id}>{source.title} · {source.edition}</option>)}
                  </select>
                </label>
                <fieldset className="space-y-2">
                  <legend className="text-xs font-medium">Intended roles</legend>
                  <div className="flex flex-wrap gap-2">
                    {(Object.entries(roleName) as [StudioRole, string][]).map(([role, label]) => (
                      <label key={role} className="flex items-center gap-2 rounded-lg border border-[var(--border-subtle)] px-2.5 py-1.5 text-xs">
                        <input type="checkbox" checked={draft.allowed_roles.includes(role)} disabled={!fixture.allowed_roles.includes(role)}
                          onChange={(event) => edit({ allowed_roles: event.target.checked
                            ? [...draft.allowed_roles, role] : draft.allowed_roles.filter((value) => value !== role) })} />
                        {label}
                      </label>
                    ))}
                  </div>
                </fieldset>
                <label className="block text-xs font-medium">Evaluation SQL
                  <textarea required maxLength={3000} rows={7} spellCheck={false} className={`${input} resize-y font-mono`}
                    value={draft.sql_template} onChange={(event) => edit({ sql_template: event.target.value })} />
                </label>
                <p className="text-xs text-[var(--text-muted)]">Use the starter query’s quoted dates and return one row with currency and gpv_minor. The evaluation checks SQL and role permissions. Review the instruction itself before publishing.</p>
              </fieldset>
              <div className="flex flex-wrap items-center gap-2">
                {!readOnly && <>
                  <button className={primary} disabled={Boolean(busy) || draft.allowed_roles.length === 0 || Boolean(selected && !dirty)}>
                    {busy === "save" ? "Saving…" : "Save draft"}
                  </button>
                  <button type="button" className={secondary} disabled={Boolean(busy) || !selected || dirty}
                    onClick={() => void transition("evaluate")}>{busy === "evaluate" ? "Evaluating…" : "Run synthetic evaluation"}</button>
                  <button type="button" className={secondary}
                    disabled={Boolean(busy) || dirty || selected?.state !== "evaluated" || !selected.evaluation?.passed}
                    onClick={() => void transition("publish")}>{busy === "publish" ? "Publishing…" : "Publish guidance"}</button>
                </>}
                {readOnly && <>
                  <button type="button" className={secondary} disabled={Boolean(busy)} onClick={() => openRecord(selected, true)}>Copy into a new draft</button>
                  {selected?.state === "published" && <button type="button" className={secondary} disabled={Boolean(busy)}
                    onClick={() => void transition("retire")}>{busy === "retire" ? "Retiring…" : "Retire published guidance"}</button>}
                </>}
              </div>
              {dirty && selected && <p className="flex items-center gap-1.5 text-xs text-[var(--text-muted)]">
                <LockKeyhole size={13} aria-hidden="true" /> Save edits to evaluate this revision.
              </p>}
            </form>
            {selected?.published_at && <p className="flex items-center gap-1.5 text-xs text-[var(--text-secondary)]">
              <CheckCircle2 size={14} aria-hidden="true" /> Published {new Date(selected.published_at).toLocaleString()}
            </p>}
            {selected?.evaluation && !dirty && <EvaluationSummary evaluation={selected.evaluation} />}
          </div>
        </div>
      )}
    </section>
  );
}
