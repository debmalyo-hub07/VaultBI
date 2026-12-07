"use client";

import React, { useCallback, useEffect, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import {
  BookOpen,
  CheckCircle2,
  Cpu,
  Database,
  History,
  Plus,
  RefreshCw,
  Search,
  Sparkles,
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
  GoldenSqlRecord,
  ModelCapabilitiesPayload,
  ModelMemoryThread,
  ProviderHealth,
} from "@/lib/types";

type StudioTab = "training" | "memory" | "capabilities";

const ALL_ROLES = ["admin", "finance_analyst", "compliance_officer", "executive_viewer"];
const HEALTH_LABELS: Record<ProviderHealth["state"], string> = {
  not_configured: "Not configured",
  configured: "Configured",
  verified: "Verified",
  degraded: "Degraded",
};

export function ModelStudioPanel() {
  const [tab, setTab] = useState<StudioTab>("training");
  const [capabilities, setCapabilities] = useState<ModelCapabilitiesPayload | null>(null);
  const [examples, setExamples] = useState<GoldenSqlRecord[]>([]);
  const [memoryThreads, setMemoryThreads] = useState<ModelMemoryThread[]>([]);
  const [searchQ, setSearchQ] = useState("");
  const [loading, setLoading] = useState(true);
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
    "SELECT currency, COUNT(*) AS txns, SUM(gross_amount_minor) AS gpv_minor\nFROM bi_views.v_bi_txn_summary\nWHERE posted_at >= CURRENT_DATE - INTERVAL '30 days'\nGROUP BY currency\nORDER BY gpv_minor DESC LIMIT 50",
  );
  const [tagsText, setTagsText] = useState("");
  const [savingSql, setSavingSql] = useState(false);

  const loadAll = useCallback(async (q = "") => {
    setLoading(true);
    setError(null);
    try {
      const [caps, exList, mem] = await Promise.all([
        fetchAdminModelCapabilities(),
        fetchGoldenSqlExamples(q),
        fetchAdminModelMemory(),
      ]);
      setCapabilities(caps);
      setExamples(exList);
      setMemoryThreads(mem);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Failed to load Model Studio.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAll("");
  }, [loadAll]);

  const handleProviderCheck = async () => {
    setCheckingProvider(true);
    setError(null);
    try {
      const health = await runProviderCheck();
      setCapabilities((current) => current && { ...current, llm_runtime: { ...current.llm_runtime, health } });
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Unable to check the model provider.");
    } finally {
      setCheckingProvider(false);
    }
  };

  const handleSaveGoldenSql = async (e: React.FormEvent) => {
    e.preventDefault();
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
      setFeedback(`Saved & AST-verified training example "${slug.trim().toLowerCase()}".`);
      setShowEditor(false);
      await loadAll(searchQ);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Failed to save training example.");
    } finally {
      setSavingSql(false);
    }
  };

  const handleDeleteGolden = async (targetSlug: string) => {
    setError(null);
    setFeedback(null);
    try {
      await deleteGoldenSqlExample(targetSlug);
      setExamples((prev) => prev.filter((item) => item.slug !== targetSlug));
      setFeedback(`Removed training example "${targetSlug}".`);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Failed to delete example.");
    }
  };

  const handlePromoteMemory = (thread: ModelMemoryThread) => {
    const cleanSlug =
      thread.title
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, "-")
        .replace(/^-|-$/g, "")
        .slice(0, 48) || `promoted-${thread.thread_id.slice(0, 8)}`;
    setSlug(cleanSlug);
    setTitle(thread.title);
    setQuestionPattern(thread.title);
    const viewFromArtifact = thread.active_artifact.sources?.[0] ?? "bi_views.v_bi_txn_summary";
    if (viewFromArtifact.startsWith("bi_views.")) {
      setTargetView(viewFromArtifact);
    }
    setAllowedRoles([thread.user_role]);
    setSqlTemplate("");
    setTagsText("");
    setTab("training");
    setShowEditor(true);
  };

  const handleSync = async () => {
    setSyncing(true);
    setError(null);
    setFeedback(null);
    try {
      const res = await triggerAdminSync();
      setFeedback(`Refreshed ${res.golden_examples_synced} built-in SQL examples.`);
      await loadAll(searchQ);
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
            Manage planning examples, inspect saved context, and check the pilot provider and role capabilities.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => void handleSync()}
            disabled={syncing}
            className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-card)] px-3 py-2 text-xs font-medium text-[var(--text-secondary)] hover:border-[var(--border-strong)] disabled:opacity-60 cursor-pointer"
          >
            <Database className={`h-3.5 w-3.5 ${syncing ? "motion-safe:animate-pulse" : ""}`} />
            <span>{syncing ? "Refreshing…" : "Refresh built-in examples"}</span>
          </button>
          <button
            type="button"
            onClick={() => void loadAll(searchQ)}
            className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-card)] px-3 py-2 text-xs font-medium text-[var(--text-secondary)] hover:border-[var(--border-strong)] cursor-pointer"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "motion-safe:animate-spin" : ""}`} />
            <span>Refresh</span>
          </button>
        </div>
      </div>

      {/* Subtabs */}
      <div className="inline-flex flex-wrap rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-1">
        {[
          { key: "training" as const, label: `Planning examples (${examples.length})`, icon: BookOpen },
          { key: "memory" as const, label: `Context Memory & Threads (${memoryThreads.length})`, icon: History },
          { key: "capabilities" as const, label: "Model Capabilities & Catalog", icon: Cpu },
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

      {error && (
        <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-[var(--accent-danger)]">
          {error}
        </div>
      )}
      {feedback && (
        <div role="status" className="status-success flex items-center gap-2 rounded-xl p-3 text-xs">
          <CheckCircle2 className="h-4 w-4 shrink-0" />
          <span>{feedback}</span>
        </div>
      )}

      <AnimatePresence mode="wait">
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
                  value={searchQ}
                  onChange={(e) => setSearchQ(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") void loadAll(searchQ);
                  }}
                placeholder="Search planning examples…"
                  className="w-full bg-transparent text-xs outline-none"
                />
              </div>

              <button
                type="button"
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
                  Curate Verified Golden SQL Example (Validated by pglast AST + DLP Gates)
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
                    disabled={savingSql}
                    className="rounded-xl bg-[var(--accent-primary)] px-4 py-2 text-xs font-semibold text-[var(--accent-primary-fg)] hover:bg-[var(--accent-primary-hover)] disabled:opacity-60 cursor-pointer"
                  >
                    {savingSql ? "Validating & Saving..." : "Save Golden SQL"}
                  </button>
                </div>
              </form>
            )}

            <div className="grid grid-cols-1 gap-3">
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
            {memoryThreads.length === 0 ? (
              <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-6 text-center text-xs text-[var(--text-muted)]">
                No conversation memory threads recorded yet. Run queries in Workspace or Admin Copilot to populate working memory.
              </div>
            ) : (
              memoryThreads.map((t) => (
                <div
                  key={t.thread_id}
                  className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4 space-y-3"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <div className="text-sm font-semibold text-[var(--text-primary)]">{t.title}</div>
                      <div className="font-mono text-[11px] text-[var(--text-muted)]">
                        {t.username} ({t.user_role}) · Updated {new Date(t.updated_at).toLocaleString()}
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => handlePromoteMemory(t)}
                      className="inline-flex items-center gap-1.5 rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-3 py-1.5 text-xs font-medium text-[var(--accent-primary)] hover:bg-emerald-500/20 cursor-pointer"
                    >
                      <Sparkles className="h-3.5 w-3.5" />
                      <span>Draft a SQL example</span>
                    </button>
                  </div>

                  {Object.keys(t.active_artifact).length > 0 && (
                    <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-code)] p-2.5 text-xs text-[var(--text-secondary)]">
                      {[t.active_artifact.metric, t.active_artifact.date_range, t.active_artifact.currency]
                        .filter(Boolean).join(" · ")}
                    </div>
                  )}

                  {t.recent_messages.length > 0 && (
                    <div className="space-y-1.5">
                      {t.recent_messages.map((m) => (
                        <div
                          key={m.message_id}
                          className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3 py-2 text-xs"
                        >
                          <span className="font-mono text-[10px] uppercase text-[var(--accent-primary)]">
                            {m.role} ({m.status}):{" "}
                          </span>
                          <span className="text-[var(--text-secondary)]">{m.content}</span>
                        </div>
                      ))}
                    </div>
                  )}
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
                  Synthetic pilot · {capabilities.llm_runtime.timeout_seconds}s timeout
                </div>
              </div>
              <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4">
                <div className="text-[11px] uppercase text-[var(--text-muted)]">Default model check</div>
                <div aria-live="polite" className="mt-1 space-y-1 text-xs">
                  <div className="font-semibold">{HEALTH_LABELS[capabilities.llm_runtime.health.state]}</div>
                  {capabilities.llm_runtime.health.checked_at && (
                    <div className="text-[var(--text-muted)]">
                      {new Date(capabilities.llm_runtime.health.checked_at).toLocaleString()} · {capabilities.llm_runtime.health.latency_ms} ms
                    </div>
                  )}
                  {capabilities.llm_runtime.health.failure_code && (
                    <div className="text-[var(--accent-warn)]">{capabilities.llm_runtime.health.failure_code.replaceAll("_", " ")}</div>
                  )}
                </div>
                <button type="button" onClick={() => void handleProviderCheck()}
                  disabled={checkingProvider || !capabilities.llm_runtime.health.configured}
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
