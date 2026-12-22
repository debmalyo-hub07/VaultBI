"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import {
  BookOpen,
  CheckCircle2,
  Cpu,
  Database,
  FlaskConical,
  History,
  Library,
  Plus,
  RefreshCw,
  Search,
  Trash2,
} from "lucide-react";
import {
  ApiClientError,
  createGoldenSqlExample,
  deleteGoldenSqlExample,
  fetchAdminModelCapabilities,
  fetchAdminModelMemory,
  fetchGoldenSqlExamples,
  runProviderCheck,
  triggerAdminSync,
} from "@/lib/api-client";
import type {
  ProviderHealth,
} from "@/lib/types";
import { StudioCoaching } from "./StudioCoaching";
import { StudioSources } from "./StudioSources";

type StudioTab = "coaching" | "training" | "sources" | "memory" | "capabilities";

const ALL_ROLES = ["admin", "finance_analyst", "compliance_officer", "executive_viewer"];
const HEALTH_LABELS: Record<ProviderHealth["state"], string> = {
  not_configured: "Not configured",
  configured: "Configured · check pending",
  verified: "Synthetic plan passed",
  degraded: "Degraded",
};

// Independent reads keep one unavailable panel from hiding the other two.
function useStudioData<T>(fetchData: (query: string) => Promise<T>, fallback: string) {
  const [data, setData] = useState<T>();
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const latest = useRef(0);
  const refresh = useCallback(async (query = "") => {
    const id = ++latest.current;
    setLoading(true);
    setError(null);
    try {
      const next = await fetchData(query);
      if (id === latest.current) setData(next);
    } catch (err) {
      if (id !== latest.current) return;
      setData(undefined);
      setError(err instanceof ApiClientError ? err.message : fallback);
    } finally {
      if (id === latest.current) setLoading(false);
    }
  }, [fetchData, fallback]);

  useEffect(() => {
    void refresh();
    return () => { latest.current++; };
  }, [refresh]);
  return { data, setData, loading, error, refresh };
}

export function ModelStudioPanel() {
  const [tab, setTab] = useState<StudioTab>("coaching");
  const catalog = useStudioData(fetchAdminModelCapabilities, "Unable to load provider settings.");
  const planning = useStudioData(fetchGoldenSqlExamples, "Unable to load planning examples.");
  const memory = useStudioData(fetchAdminModelMemory, "Unable to load context activity.");
  const capabilities = catalog.data;
  const examples = planning.data ?? [];
  const memoryThreads = memory.data ?? [];
  const [searchQ, setSearchQ] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [checkError, setCheckError] = useState<string | null>(null);
  const [syncing, setSyncing] = useState(false);
  const [checkingProvider, setCheckingProvider] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Golden SQL editor form state
  const [showEditor, setShowEditor] = useState(false);
  const [slug, setSlug] = useState("");
  const [title, setTitle] = useState("");
  const [questionPattern, setQuestionPattern] = useState("");
  const [targetView, setTargetView] = useState("bi_views.v_bi_txn_summary");
  const [allowedRoles, setAllowedRoles] = useState<string[]>(["admin", "finance_analyst"]);
  const [sqlTemplate, setSqlTemplate] = useState(
    "SELECT currency, COUNT(*) AS settled_txns, SUM(gross_amount_minor) AS gpv_minor, MAX(minor_unit_exponent) AS minor_unit_exponent\nFROM bi_views.v_bi_txn_summary\nWHERE effective_date BETWEEN CURRENT_DATE - 29 AND CURRENT_DATE\n  AND status = 'settled' AND txn_type IN ('capture', 'sale')\nGROUP BY currency\nORDER BY currency LIMIT 50",
  );
  const [tagsText, setTagsText] = useState("");
  const [savingSql, setSavingSql] = useState(false);

  const editing = savingSql || syncing || deleting;
  const loading = tab === "training" ? planning.loading : tab === "memory" ? memory.loading : catalog.loading;
  const panelError = tab === "training" ? error || planning.error || catalog.error
    : tab === "memory" ? memory.error : tab === "capabilities" ? checkError || catalog.error : null;

  function refreshPanel() {
    if (tab === "training") {
      setError(null);
      setFeedback(null);
      void planning.refresh(searchQ);
      if (!capabilities) void catalog.refresh();
    } else if (tab === "memory") {
      void memory.refresh();
    } else {
      setCheckError(null);
      void catalog.refresh();
    }
  }

  const handleProviderCheck = async () => {
    setCheckingProvider(true);
    setCheckError(null);
    try {
      const health = await runProviderCheck();
      catalog.setData((current) => current && { ...current, llm_runtime: { ...current.llm_runtime, health } });
    } catch (err) {
      setCheckError(err instanceof ApiClientError ? err.message : "Unable to check the model provider.");
    } finally {
      setCheckingProvider(false);
    }
  };

  const handleSaveGoldenSql = async (e: React.FormEvent) => {
    e.preventDefault();
    if (editing || planning.loading || !allowedRoles.length || !capabilities) return;
    setSavingSql(true);
    setError(null);
    setFeedback(null);
    try {
      await createGoldenSqlExample({
        slug: slug.trim().toLowerCase(),
        title: title.trim(),
        question_pattern: questionPattern.trim(),
        target_view: targetView,
        allowed_roles: allowedRoles,
        sql_template: sqlTemplate.trim(),
        tags_text: tagsText.trim(),
      });
      setFeedback(`Saved validated planning example "${slug.trim().toLowerCase()}".`);
      setShowEditor(false);
      await planning.refresh(searchQ);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Failed to save planning example.");
    } finally {
      setSavingSql(false);
    }
  };

  const handleDeleteGolden = async (targetSlug: string) => {
    setError(null);
    setFeedback(null);
    try {
      setDeleting(true);
      await deleteGoldenSqlExample(targetSlug);
      planning.setData((prev) => prev?.filter((item) => item.slug !== targetSlug));
      setFeedback(`Removed planning example "${targetSlug}".`);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Failed to delete example.");
    } finally {
      setDeleting(false);
    }
  };

  const handleSync = async () => {
    setSyncing(true);
    setError(null);
    setFeedback(null);
    try {
      const res = await triggerAdminSync();
      setFeedback(`Refreshed ${res.golden_examples_synced} built-in SQL examples.`);
      await planning.refresh(searchQ);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Sync failed.");
    } finally {
      setSyncing(false);
    }
  };

  const toggleRole = (r: string) => {
    setAllowedRoles((prev) => (prev.includes(r) ? prev.filter((x) => x !== r) : [...prev, r]));
  };

  return (
    <div className="mx-auto max-w-6xl space-y-5 p-4 sm:p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold tracking-tight">Model Studio</h1>
          <p className="text-xs text-[var(--text-muted)]">
            Evaluate planning guidance, review context activity, and check the pilot provider.
          </p>
        </div>

        {(tab === "training" || tab === "memory" || tab === "capabilities") && <div className="flex items-center gap-2">
          {tab === "training" && (
          <button
            type="button"
            onClick={() => void handleSync()}
            disabled={editing || loading}
            className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-card)] px-3 py-2 text-xs font-medium text-[var(--text-secondary)] hover:border-[var(--border-strong)] disabled:opacity-60 cursor-pointer"
          >
            <Database className={`h-3.5 w-3.5 ${syncing ? "motion-safe:animate-pulse" : ""}`} />
            <span>{syncing ? "Refreshing…" : "Refresh built-in examples"}</span>
          </button>
          )}
          <button
            type="button"
            onClick={refreshPanel}
            disabled={loading || editing || checkingProvider}
            className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-card)] px-3 py-2 text-xs font-medium text-[var(--text-secondary)] hover:border-[var(--border-strong)] cursor-pointer"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "motion-safe:animate-spin" : ""}`} />
            <span>Refresh</span>
          </button>
        </div>}
      </div>

      {/* Subtabs */}
      <div className="inline-flex flex-wrap rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-1">
        {[
          { key: "coaching" as const, label: "Coaching & Evaluation", icon: FlaskConical },
          { key: "training" as const, label: `Planning Examples (${examples.length})`, icon: BookOpen },
          { key: "sources" as const, label: "Approved Sources", icon: Library },
          { key: "memory" as const, label: "Context Metadata", icon: History },
          { key: "capabilities" as const, label: "Provider Health", icon: Cpu },
        ].map((item) => {
          const active = tab === item.key;
          const Icon = item.icon;
          return (
            <button
              key={item.key}
              type="button"
              aria-pressed={active}
              onClick={() => setTab(item.key)}
              className={`relative inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-medium transition cursor-pointer ${
                active ? "text-[var(--text-primary)]" : "text-[var(--text-muted)]"
              }`}
            >
              {active && (
                <motion.span
                  layoutId="model-studio-subtab"
                  className="absolute inset-0 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-card)]"
                />
              )}
              <Icon className="relative z-10 h-3.5 w-3.5" />
              <span className="relative z-10">{item.label}</span>
            </button>
          );
        })}
      </div>

      {panelError && (
        <div role="alert" className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-[var(--accent-danger)]">
          {panelError}
        </div>
      )}
      {tab === "training" && feedback && (
        <div role="status" className="status-success flex items-center gap-2 rounded-xl p-3 text-xs">
          <CheckCircle2 className="h-4 w-4 shrink-0" />
          <span>{feedback}</span>
        </div>
      )}

      <AnimatePresence mode="wait">
        {tab === "coaching" && <StudioCoaching key="coaching" />}
        {tab === "sources" && <StudioSources key="sources" />}
        {tab === "training" && (
          <motion.div
            key="training"
            initial={{ opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -6 }}
            className="space-y-4"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-1 items-center gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-card)] px-3 py-2 max-w-md">
                <Search className="h-3.5 w-3.5 text-[var(--text-muted)]" />
                <input
                  type="text"
                  aria-label="Search planning examples"
                  disabled={editing}
                  value={searchQ}
                  onChange={(e) => setSearchQ(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") refreshPanel();
                  }}
                  placeholder="Search planning examples…"
                  className="w-full bg-transparent text-xs outline-none"
                />
              </div>

              <button
                type="button"
                disabled={editing || !capabilities}
                onClick={() => setShowEditor((v) => !v)}
                className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--accent-primary)] px-3.5 py-2 text-xs font-semibold text-[var(--accent-primary-fg)] hover:bg-[var(--accent-primary-hover)] cursor-pointer"
              >
                <Plus className="h-3.5 w-3.5" />
                <span>{showEditor ? "Close editor" : "Add planning example"}</span>
              </button>
            </div>

            {showEditor && (
              <form
                onSubmit={handleSaveGoldenSql}
                className="space-y-3 rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-card)] p-4"
              >
                <div className="text-xs font-semibold text-[var(--text-primary)]">
                  Add a role-validated planning example
                </div>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <input
                    type="text"
                    required
                    value={slug}
                    onChange={(e) => setSlug(e.target.value)}
                    placeholder="slug-identifier (e.g. gpv-top-merchants-30d)"
                    className="rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 py-2 font-mono text-xs outline-none focus:border-[var(--accent-primary)]"
                  />
                  <input
                    type="text"
                    required
                    value={title}
                    onChange={(e) => setTitle(e.target.value)}
                    placeholder="Human-readable title"
                    className="rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 py-2 text-xs outline-none focus:border-[var(--accent-primary)]"
                  />
                </div>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <input
                    type="text"
                    required
                    value={questionPattern}
                    onChange={(e) => setQuestionPattern(e.target.value)}
                    placeholder="Natural language question / retrieval keywords"
                    className="rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 py-2 text-xs outline-none focus:border-[var(--accent-primary)]"
                  />
                  <select
                    aria-label="Target view"
                    value={targetView}
                    onChange={(e) => setTargetView(e.target.value)}
                    className="rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 py-2 font-mono text-xs outline-none"
                  >
                    {(capabilities?.semantic_catalog ?? []).map((v) => (
                      <option key={v.view_name} value={v.view_name}>
                        {v.view_name}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <span className="text-[var(--text-muted)]">Authorized Roles:</span>
                  {ALL_ROLES.map((r) => (
                    <button
                      key={r}
                      type="button"
                      aria-pressed={allowedRoles.includes(r)}
                      onClick={() => toggleRole(r)}
                      className={`rounded-lg border px-2.5 py-1 font-mono text-[11px] cursor-pointer ${
                        allowedRoles.includes(r)
                          ? "border-emerald-500/40 bg-emerald-500/15 text-[var(--accent-primary)]"
                          : "border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-muted)]"
                      }`}
                    >
                      {r}
                    </button>
                  ))}
                </div>

                <textarea
                  required
                  rows={4}
                  aria-label="SQL template"
                  value={sqlTemplate}
                  onChange={(e) => setSqlTemplate(e.target.value)}
                  className="w-full rounded-xl border border-[var(--border-strong)] bg-[var(--bg-code)] p-3 font-mono text-xs outline-none focus:border-[var(--accent-primary)]"
                />

                <div className="flex items-center justify-between gap-2">
                  <input
                    type="text"
                    value={tagsText}
                    onChange={(e) => setTagsText(e.target.value)}
                    placeholder="tsvector search tags (optional)"
                    className="flex-1 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 py-2 text-xs outline-none"
                  />
                  <button
                    type="submit"
                    disabled={editing || planning.loading || !allowedRoles.length || !capabilities}
                    className="rounded-xl bg-[var(--accent-primary)] px-4 py-2 text-xs font-semibold text-[var(--accent-primary-fg)] hover:bg-[var(--accent-primary-hover)] disabled:opacity-60 cursor-pointer"
                  >
                    {savingSql ? "Validating & Saving..." : "Save Golden SQL"}
                  </button>
                </div>
              </form>
            )}

            <div className="grid grid-cols-1 gap-3">
              {planning.loading && <p role="status">Loading planning examples…</p>}
              {!planning.loading && !planning.error && examples.length === 0 && <p>No planning examples found.</p>}
              {examples.map((ex) => (
                <div
                  key={ex.example_id}
                  className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4 space-y-2"
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <div className="text-sm font-semibold text-[var(--text-primary)]">{ex.title}</div>
                      <div className="mt-0.5 font-mono text-[11px] text-[var(--accent-primary)]">
                        {ex.slug} · {ex.target_view}
                      </div>
                    </div>
                    <div className="flex items-center gap-1.5">
                      {ex.allowed_roles.map((r) => (
                        <span
                          key={r}
                          className="rounded-full bg-[var(--bg-surface)] px-2 py-0.5 font-mono text-[10px] text-[var(--text-secondary)]"
                        >
                          {r}
                        </span>
                      ))}
                      {ex.is_builtin ? (
                        <span className="text-[11px] text-[var(--text-muted)]">Built-in example</span>
                      ) : (
                        <button
                          type="button"
                          disabled={editing || planning.loading}
                          onClick={() => void handleDeleteGolden(ex.slug)}
                          aria-label={`Delete ${ex.slug}`}
                          className="ml-1 rounded-lg p-1.5 text-[var(--text-muted)] hover:bg-rose-500/10 hover:text-[var(--accent-danger)] cursor-pointer"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      )}
                    </div>
                  </div>
                  <p className="text-xs text-[var(--text-muted)]">Pattern: {ex.question_pattern}</p>
                  <pre className="overflow-x-auto rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-code)] p-3 font-mono text-[11px] text-[var(--text-secondary)]">
                    {ex.sql_template}
                  </pre>
                </div>
              ))}
            </div>
          </motion.div>
        )}

        {tab === "memory" && (
          <motion.div
            key="memory"
            initial={{ opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -6 }}
            className="space-y-3"
          >
            <p className="text-sm text-[var(--text-secondary)]">Recent conversation activity for this workspace. Counts and status reflect each thread’s current context generation.</p>
            {memory.error ? null : memory.loading && !memoryThreads.length ? (
              <p role="status" className="text-xs text-[var(--text-muted)]">Loading context activity…</p>
            ) : memoryThreads.length === 0 ? (
              <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-6 text-center text-xs text-[var(--text-muted)]">
                No context activity recorded.
              </div>
            ) : (
              memoryThreads.map((t) => (
                <div
                  key={t.thread_id}
                  className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4 space-y-3"
                >
                  <div className="text-sm font-semibold capitalize">{t.user_role.replaceAll("_", " ")}</div>
                  <dl className="grid gap-2 text-xs sm:grid-cols-3">
                    <div><dt className="text-[var(--text-muted)]">User turns</dt><dd>{t.turn_count}</dd></div>
                    <div><dt className="text-[var(--text-muted)]">Context generation</dt><dd>{t.context_generation}</dd></div>
                    <div><dt className="text-[var(--text-muted)]">Latest status</dt><dd>{t.latest_status?.replaceAll("_", " ") ?? "No messages"}</dd></div>
                    <div><dt className="text-[var(--text-muted)]">Created</dt><dd><time dateTime={t.created_at}>{new Date(t.created_at).toLocaleString()}</time></dd></div>
                    <div><dt className="text-[var(--text-muted)]">Last activity</dt><dd><time dateTime={t.updated_at}>{new Date(t.updated_at).toLocaleString()}</time></dd></div>
                  </dl>
                </div>
              ))
            )}
          </motion.div>
        )}

        {tab === "capabilities" && capabilities && (
          <motion.div
            key="capabilities"
            initial={{ opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -6 }}
            className="space-y-5"
          >
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4">
                <div className="text-[11px] uppercase text-[var(--text-muted)]">Default planning model</div>
                <div className="mt-1 font-mono text-sm font-bold">{capabilities.llm_runtime.health.model}</div>
                <div className="mt-1 font-mono text-[11px] text-[var(--text-muted)]">
                  {capabilities.llm_runtime.health.configured ? "Synthetic pilot" : "Pilot unavailable"} · {capabilities.llm_runtime.timeout_seconds}s timeout
                </div>
              </div>
              <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4">
                <div className="text-[11px] uppercase text-[var(--text-muted)]">Default model check</div>
                <p className="mt-1 text-xs text-[var(--text-muted)]">Checks the structured plan and target view for a fixed synthetic finance question.</p>
                <div aria-live="polite" className="mt-1 space-y-1 text-xs">
                  <div className="font-semibold">{checkingProvider ? "Checking provider…" : checkError ? "Check unavailable" : HEALTH_LABELS[capabilities.llm_runtime.health.state]}</div>
                  {!checkingProvider && !checkError && capabilities.llm_runtime.health.checked_at && (
                    <div className="text-[var(--text-muted)]">
                      {new Date(capabilities.llm_runtime.health.checked_at).toLocaleString()} · {capabilities.llm_runtime.health.latency_ms} ms
                    </div>
                  )}
                  {!checkingProvider && !checkError && capabilities.llm_runtime.health.failure_code && (
                    <div className="text-[var(--accent-warn)]">{capabilities.llm_runtime.health.failure_code.replaceAll("_", " ")}</div>
                  )}
                </div>
                <button type="button" onClick={() => void handleProviderCheck()}
                  disabled={catalog.loading || checkingProvider || !capabilities.llm_runtime.health.configured}
                  className="mt-2 rounded-lg border border-[var(--border-strong)] px-2 py-1 text-xs disabled:opacity-50">
                  {checkingProvider ? "Checking…" : "Run synthetic check"}
                </button>
              </div>
              <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4">
                <div className="text-[11px] uppercase text-[var(--text-muted)]">EXPLAIN Cost Guard</div>
                <div className="mt-1 font-mono text-sm font-bold">
                  Max Cost {capabilities.llm_runtime.max_explain_cost}
                </div>
                <div className="mt-1 font-mono text-[11px] text-[var(--text-muted)]">
                  Max Plan Rows: {capabilities.llm_runtime.max_plan_rows}
                </div>
              </div>
              <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4">
                <div className="text-[11px] uppercase text-[var(--text-muted)]">DB Safety Bounds</div>
                <div className="mt-1 font-mono text-sm font-bold">
                  {capabilities.llm_runtime.statement_timeout_ms} ms timeout
                </div>
                <div className="mt-1 font-mono text-[11px] text-[var(--text-muted)]">
                  Max Rows: {capabilities.llm_runtime.max_query_rows}
                </div>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              {capabilities.roles.map((r) => (
                <div
                  key={r.role}
                  className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4 space-y-2"
                >
                  <div className="flex items-center justify-between">
                    <span className="font-mono text-sm font-bold text-[var(--accent-primary)]">{r.role}</span>
                    <span className="font-mono text-[11px] text-[var(--text-muted)]">{r.db_role}</span>
                  </div>
                  <p className="text-xs text-[var(--text-secondary)]">{r.description}</p>
                  <div className="flex flex-wrap gap-1 pt-1">
                    {r.allowed_views.map((v) => (
                      <span
                        key={v}
                        className="rounded-md bg-[var(--bg-surface)] px-2 py-0.5 font-mono text-[10px] text-[var(--text-secondary)]"
                      >
                        {v}
                      </span>
                    ))}
                  </div>
                </div>
              ))}
            </div>

            <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4 space-y-3">
              <h2 className="text-sm font-semibold">Semantic BI View Catalog</h2>
              <div className="grid grid-cols-1 gap-3">
                {capabilities.semantic_catalog.map((doc) => (
                  <div
                    key={doc.view_name}
                    className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-3 space-y-1"
                  >
                    <div className="font-mono text-xs font-semibold text-[var(--accent-primary)]">
                      {doc.view_name} (filter col: {doc.date_column})
                    </div>
                    <div className="text-xs text-[var(--text-secondary)]">{doc.description}</div>
                    <div className="font-mono text-[10px] text-[var(--text-muted)]">
                      {doc.columns.join(", ")}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
