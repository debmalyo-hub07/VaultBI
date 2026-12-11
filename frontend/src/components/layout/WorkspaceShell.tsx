"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { AnimatePresence, motion } from "motion/react";
import { ArrowUpRight, ChartNoAxesCombined, LogOut, Menu, MessageSquare, Moon, Sun, X } from "lucide-react";
import {
  ApiClientError,
  fetchChatModels,
  fetchOverview,
  fetchThreadDetail,
  fetchThreads,
  logoutAccount,
  resetContext,
  streamBiChat,
} from "@/lib/api-client";
import type { ParsedSseEvent } from "@/lib/sse-parser";
import type {
  AnalysisContext,
  ChatTurn,
  OverviewResponse,
  ProvenanceData,
  SessionCapabilities,
  ThreadSummary,
  VisualizationData,
} from "@/lib/types";
import { useTheme } from "@/components/theme-provider";
import { VaultBrand } from "@/components/VaultBrand";
import { SessionActivity } from "@/components/auth/SessionActivity";
import { AssistantTurnCard } from "@/components/copilot/AssistantTurnCard";
import { ExecutiveDashboard } from "@/components/copilot/ExecutiveDashboard";
import { FinanceDashboard } from "@/components/copilot/FinanceDashboard";
import { OverviewDashboard } from "@/components/copilot/OverviewDashboard";
import { PromptComposer } from "@/components/copilot/PromptComposer";
import { ProvenanceDrawer } from "@/components/copilot/ProvenanceDrawer";
import { ThreadSidebar } from "@/components/copilot/ThreadSidebar";
import { ReviewQueuePanel } from "@/components/governance/ReviewQueuePanel";
import { CommandPalette } from "./CommandPalette";

interface WorkspaceShellProps {
  username: string;
  role?: string;
  capabilities: SessionCapabilities;
  apiBase?: "/api/proxy" | "/api/admin";
  embedded?: boolean;
}

type WorkspaceTab = "copilot" | "approvals";

export function WorkspaceShell({
  username,
  role,
  capabilities,
  apiBase = "/api/proxy",
  embedded = false,
}: WorkspaceShellProps) {
  const isExecutive = role === "executive_viewer";
  const hasOverview = role === "finance_analyst" || isExecutive;
  const overviewRole = isExecutive ? "Executive" : "Finance";
  const [logoutError, setLogoutError] = useState(false);
  const { theme, toggleTheme } = useTheme();

  const isCompliance = role === "compliance_officer" && capabilities.canReviewApprovals;
  const [activeTab, setActiveTab] = useState<WorkspaceTab>(isCompliance ? "approvals" : "copilot");
  const [workspaceView, setWorkspaceView] = useState<"overview" | "analysis">("overview");
  const [pendingApprovalsCount, setPendingApprovalsCount] = useState(0);
  const [mobileSidebarOpen, setMobileSidebarOpen] = useState(false);
  const [commandOpen, setCommandOpen] = useState(false);

  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [overviewLoading, setOverviewLoading] = useState(true);
  const [overviewLoadedAt, setOverviewLoadedAt] = useState<Date | null>(null);
  const [overviewRefreshFailed, setOverviewRefreshFailed] = useState(false);
  const [threads, setThreads] = useState<ThreadSummary[]>([]);
  const [activeThreadId, setActiveThreadId] = useState<string | null>(null);
  const [analysisContext, setAnalysisContext] = useState<AnalysisContext>({});
  const [threadLoading, setThreadLoading] = useState(false);
  const [resettingContext, setResettingContext] = useState(false);
  const [contextNotice, setContextNotice] = useState<string | null>(null);
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [isStreaming, setIsStreaming] = useState(false);
  const [drawerProvenance, setDrawerProvenance] = useState<ProvenanceData | null>(null);
  const [models, setModels] = useState<string[] | null>(null);
  const [modelLoadFailed, setModelLoadFailed] = useState(false);
  const [chosenModel, setChosenModel] = useState("");
  const [modelReload, setModelReload] = useState(0);
  const [draft, setDraft] = useState("");
  const [suggestedPrompt, setSuggestedPrompt] = useState<string | null>(null);
  const [composerFocus, setComposerFocus] = useState(0);
  const selectedModel = models?.includes(chosenModel) ? chosenModel : models?.[0] ?? "";

  const abortRef = useRef<AbortController | null>(null);
  const selectionRef = useRef(0);
  const generationRef = useRef(0);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const overviewInFlight = useRef(false);
  const conversationDialogRef = useRef<HTMLDialogElement>(null);
  const conversationMenuTriggerRef = useRef<HTMLButtonElement>(null);

  const tabs = useMemo(() => {
    const items: Array<{ key: WorkspaceTab; label: string; badge?: number }> = [
      { key: "copilot", label: "BI Copilot" },
    ];
    if (capabilities.canReviewApprovals) {
      const queue: (typeof items)[number] = {
        key: "approvals",
        label: "Review Queue",
        badge: pendingApprovalsCount > 0 ? pendingApprovalsCount : undefined,
      };
      if (isCompliance) items.unshift(queue);
      else items.push(queue);
    }
    return items;
  }, [capabilities.canReviewApprovals, isCompliance, pendingApprovalsCount]);

  const loadRoleOverview = useCallback(async () => {
    if (overviewInFlight.current) return;
    overviewInFlight.current = true;
    setOverviewLoading(true);
    try {
      setOverview(await fetchOverview(apiBase));
      setOverviewLoadedAt(new Date());
      setOverviewRefreshFailed(false);
    } catch (error) {
      if (error instanceof ApiClientError && (error.status === 401 || error.status === 403)) {
        setOverview(null);
        setOverviewLoadedAt(null);
      }
      setOverviewRefreshFailed(true);
    } finally {
      overviewInFlight.current = false;
      setOverviewLoading(false);
    }
  }, [apiBase]);

  const loadInitialData = useCallback(async () => {
    if (hasOverview) {
      void loadRoleOverview();
      const selection = selectionRef.current;
      try {
        const list = await fetchThreads(apiBase);
        if (selection === selectionRef.current) setThreads(list);
      } catch {
        // The overview and composer can be used without the conversation list.
      }
      return;
    }
    setOverviewLoading(true);
    try {
      const [overviewResult, threadResult] = await Promise.allSettled([fetchOverview(apiBase), fetchThreads(apiBase)]);
      if (overviewResult.status === "fulfilled") setOverview(overviewResult.value);
      else setOverview(null);
      if (threadResult.status === "fulfilled") setThreads(threadResult.value);
    } finally {
      setOverviewLoading(false);
    }
  }, [apiBase, hasOverview, loadRoleOverview]);

  useEffect(() => {
    void loadInitialData();
  }, [loadInitialData]);

  useEffect(() => {
    const controller = new AbortController();
    setModels(null);
    setModelLoadFailed(false);
    void fetchChatModels(apiBase, controller.signal).then((available) => {
      if (!controller.signal.aborted) setModels(available);
    }).catch(() => {
      if (!controller.signal.aborted) setModelLoadFailed(true);
    });
    return () => controller.abort();
  }, [apiBase, modelReload]);

  useEffect(() => {
    const handleCtrlK = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCommandOpen((prev) => !prev);
      }
    };
    window.addEventListener("keydown", handleCtrlK);
    return () => window.removeEventListener("keydown", handleCtrlK);
  }, []);

  useEffect(() => {
    if (hasOverview && (workspaceView !== "analysis" || turns.length === 0)) return;
    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    bottomRef.current?.scrollIntoView({ behavior: reduceMotion ? "instant" : "smooth" });
  }, [turns, hasOverview, workspaceView]);

  useEffect(() => {
    const dialog = conversationDialogRef.current;
    if (!hasOverview || !mobileSidebarOpen || !dialog) return;
    const trigger = conversationMenuTriggerRef.current;
    const desktop = window.matchMedia("(min-width: 48rem)");
    const closeOnDesktop = () => { if (desktop.matches) setMobileSidebarOpen(false); };
    dialog.showModal();
    desktop.addEventListener("change", closeOnDesktop);
    return () => {
      desktop.removeEventListener("change", closeOnDesktop);
      dialog.close();
      if (!desktop.matches) trigger?.focus();
    };
  }, [hasOverview, mobileSidebarOpen]);

  const openCopilot = () => {
    setWorkspaceView("analysis");
    if (window.matchMedia("(pointer: fine)").matches) setComposerFocus((version) => version + 1);
  };

  const useStarterPrompt = (prompt: string) => {
    setActiveTab("copilot");
    if (hasOverview) setWorkspaceView("analysis");
    if (draft.trim() && draft.trim() !== prompt) {
      setSuggestedPrompt(prompt);
      return;
    }
    setDraft(prompt);
    setSuggestedPrompt(null);
    setComposerFocus((version) => version + 1);
  };

  const handleSelectThread = async (threadId: string) => {
    const selection = ++selectionRef.current;
    abortRef.current?.abort();
    setAnalysisContext({});
    setContextNotice(null);
    setTurns([]);
    setThreadLoading(true);
    setMobileSidebarOpen(false);
    setActiveThreadId(threadId);
    setActiveTab("copilot");
    if (hasOverview) setWorkspaceView("analysis");
    try {
      const detail = await fetchThreadDetail(threadId, apiBase);
      if (selection !== selectionRef.current) return;
      generationRef.current = detail.context_generation;
      setAnalysisContext(detail.active_artifact);
      const mapped: ChatTurn[] = detail.messages.map((m) => {
        const art = (m.artifact || {}) as Record<string, unknown>;
        return {
          id: m.message_id,
          role: m.role,
          content: m.content,
          status: (m.status as ChatTurn["status"]) || "completed",
          stages: [],
          provenance: art.provenance as ProvenanceData | undefined,
          visualization: art.visualization as VisualizationData | undefined,
          clarification: art.clarification_chips
            ? {
                question: String(art.question || m.content),
                clarification_chips: art.clarification_chips as string[],
                thread_id: threadId,
              }
            : undefined,
          hitl: art.approval_id ? (art as unknown as ChatTurn["hitl"]) : undefined,
          createdAt: m.created_at,
        };
      });
      setTurns(mapped);
    } catch {
      if (selection === selectionRef.current) setContextNotice("Unable to load this conversation.");
    } finally {
      if (selection === selectionRef.current) setThreadLoading(false);
    }
  };

  const handleNewThread = () => {
    selectionRef.current++;
    abortRef.current?.abort();
    generationRef.current = 0;
    setAnalysisContext({});
    setThreadLoading(false);
    setContextNotice(null);
    setActiveThreadId(null);
    setTurns([]);
    setMobileSidebarOpen(false);
    setActiveTab("copilot");
    if (hasOverview) openCopilot();
  };

  const handleStopStream = () => {
    abortRef.current?.abort();
  };

  const handleResetContext = async () => {
    if (!activeThreadId || resettingContext) return;
    const selection = selectionRef.current;
    setResettingContext(true);
    setContextNotice(null);
    try {
      const result = await resetContext(activeThreadId, apiBase);
      if (selection !== selectionRef.current) return;
      generationRef.current = result.context_generation;
      setAnalysisContext({});
      setContextNotice("Analysis context cleared. Your conversation is still visible.");
    } catch {
      if (selection === selectionRef.current) setContextNotice("Unable to reset context. Try again.");
    } finally {
      setResettingContext(false);
    }
  };

  const handleSendPrompt = async (question: string): Promise<boolean> => {
    if (isStreaming || threadLoading || resettingContext || abortRef.current) return false;
    if (!selectedModel) {
      setContextNotice(modelLoadFailed ? "Reload the model list to run an analysis."
        : models === null ? "The workspace is still loading its model list."
        : "A workspace administrator can enable a planning model for this pilot.");
      return false;
    }
    setActiveTab("copilot");
    if (hasOverview) setWorkspaceView("analysis");
    setContextNotice(null);
    const selection = selectionRef.current;

    const userTurnId = `user_${Date.now()}`;
    const assistantTurnId = `asst_${Date.now() + 1}`;
    const nowIso = new Date().toISOString();

    setTurns((prev) => [
      ...prev,
      {
        id: userTurnId,
        role: "user",
        content: question,
        status: "completed",
        stages: [],
        createdAt: nowIso,
      },
      {
        id: assistantTurnId,
        role: "assistant",
        content: "",
        status: "streaming",
        stages: [],
        createdAt: nowIso,
      },
    ]);

    const controller = new AbortController();
    abortRef.current = controller;
    setIsStreaming(true);
    let receivedFinish = false;
    let failed = false;

    const updateAssistant = (updater: (t: ChatTurn) => ChatTurn) => {
      setTurns((prev) => prev.map((t) => (t.id === assistantTurnId ? updater(t) : t)));
    };

    try {
      await streamBiChat(
        { question, model_id: selectedModel, ...(activeThreadId ? { thread_id: activeThreadId } : {}) },
        (ev: ParsedSseEvent) => {
          if (controller.signal.aborted) return;
          switch (ev.type) {
            case "data-stage-status":
              updateAssistant((t) => ({ ...t, stages: [...t.stages, ev.data] }));
              break;
            case "data-safety-gate":
              if (ev.data.thread_id) setActiveThreadId(ev.data.thread_id);
              updateAssistant((t) => ({
                ...t,
                safetyGate: ev.data,
                status: ev.data.passed ? t.status : ev.data.level === "LLM_ROUTER" ? "error" : "blocked",
              }));
              break;
            case "data-clarification":
              if (ev.data.thread_id) setActiveThreadId(ev.data.thread_id);
              updateAssistant((t) => ({
                ...t,
                clarification: ev.data,
                status: "clarification_required",
              }));
              break;
            case "data-hitl-approval":
              if (ev.data.thread_id) setActiveThreadId(ev.data.thread_id);
              updateAssistant((t) => ({
                ...t,
                hitl: ev.data,
                status: "hitl_pending",
              }));
              break;
            case "data-provenance": {
              const prov = ev.data as unknown as ProvenanceData;
              if (prov.thread_id) setActiveThreadId(prov.thread_id);
              updateAssistant((t) => ({ ...t, provenance: prov }));
              break;
            }
            case "data-visualization":
              updateAssistant((t) => ({
                ...t,
                visualization: ev.data as unknown as VisualizationData,
              }));
              break;
            case "data-context":
              if (ev.data.generation >= generationRef.current) {
                generationRef.current = ev.data.generation;
                setAnalysisContext(ev.data.context);
              }
              break;
            case "text-delta":
              updateAssistant((t) => ({ ...t, content: t.content + ev.delta }));
              break;
            case "finish":
              receivedFinish = true;
              failed = ev.finishReason === "error";
              if (ev.thread_id) setActiveThreadId(ev.thread_id);
              updateAssistant((t) => ({
                ...t,
                status:
                  ev.finishReason === "error" ? "error" : t.status === "streaming" ? "completed" : t.status,
              }));
              break;
            case "error":
              failed = true;
              updateAssistant((t) => ({
                ...t,
                status: "error",
                content: t.content || ev.errorText,
              }));
              break;
            default:
              break;
          }
        },
        controller.signal,
        apiBase,
      );

      if (!receivedFinish) {
        updateAssistant((turn) => turn.status === "streaming"
          ? { ...turn, status: "interrupted", content: turn.content || "The connection closed before the analysis finished." }
          : turn);
      }
      if (selection === selectionRef.current) {
        void fetchThreads(apiBase).then((refreshed) => {
          if (selection === selectionRef.current) setThreads(refreshed);
        }).catch(() => {});
      }
    } catch (err) {
      if (receivedFinish) return !failed;
      if (!controller.signal.aborted) {
        const msg = err instanceof ApiClientError ? err.message : "Connection interrupted.";
        updateAssistant((t) => ({ ...t, status: "error", content: t.content || msg }));
        if (err instanceof ApiClientError && err.status === 400) setModelReload((version) => version + 1);
      } else {
        updateAssistant((t) => t.status === "streaming" ? { ...t, status: "interrupted", content: t.content || "Analysis interrupted." } : t);
      }
    } finally {
      setIsStreaming(false);
      abortRef.current = null;
    }
    return selection !== selectionRef.current || (receivedFinish && !failed);
  };

  const handleSignOut = async () => {
    setLogoutError(false);
    try {
      await logoutAccount();
      window.location.replace("/login");
    } catch {
      setLogoutError(true);
    }
  };

  const activeContextLabel = [analysisContext.metric, analysisContext.date_range, analysisContext.currency]
    .filter(Boolean).join(" · ") || null;

  return (
    <div
      className={`${hasOverview ? "finance-shell " : ""}flex ${embedded ? "h-full" : "h-dvh"} flex-col bg-[var(--bg-canvas)] text-[var(--text-primary)] overflow-hidden`}
    >
      {!embedded && <SessionActivity expectedRole={role} />}
      {logoutError && <p role="alert" className="px-5 py-2 text-xs text-[var(--accent-danger)]">Sign-out failed. Try again.</p>}
      {/* Unified Header (hidden when embedded inside Admin Command Console) */}
      {!embedded && (
        <header className={`${hasOverview ? "finance-topbar " : ""}flex min-h-14 shrink-0 flex-wrap items-center justify-between gap-x-2 gap-y-1 border-b border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2.5 py-1.5 sm:flex-nowrap sm:px-6`}>
          <div className="flex min-w-0 flex-wrap items-center gap-2 sm:flex-nowrap sm:gap-3">
            {activeTab === "copilot" && (
              <button
                ref={hasOverview ? conversationMenuTriggerRef : undefined}
                type="button"
                onClick={() => setMobileSidebarOpen(true)}
                aria-label="Open conversations"
                aria-haspopup={hasOverview ? "dialog" : undefined}
                aria-expanded={hasOverview ? mobileSidebarOpen : undefined}
                className="rounded-lg p-1.5 text-[var(--text-secondary)] hover:bg-[var(--bg-card)] md:hidden cursor-pointer"
              >
                <Menu className="h-5 w-5" />
              </button>
            )}
            <Link href="/" className="flex items-center rounded-md text-sm">
              <VaultBrand size={30} />
            </Link>

          {hasOverview ? <span className="finance-role-label">{overviewRole}</span> : (
          <nav aria-label="Workspace" className="flex items-center gap-1 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-1 text-xs sm:ml-3">
            {tabs.map((tab) => {
              const active = activeTab === tab.key;
              return (
                <button
                  key={tab.key}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setActiveTab(tab.key)}
                  className={`relative inline-flex items-center gap-1.5 rounded-lg px-2 py-1.5 font-medium transition cursor-pointer sm:px-3 ${
                    active ? "text-[var(--text-primary)]" : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  {active && (
                    <motion.span
                      layoutId="workspace-tab-indicator"
                      transition={{ type: "spring", stiffness: 420, damping: 32 }}
                      className="absolute inset-0 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-card)]"
                    />
                  )}
                  <span className="relative z-10">{tab.label}</span>
                  {tab.badge !== undefined && (
                    <span className="relative z-10 rounded-full bg-amber-500/20 px-1.5 py-0.2 font-mono text-[10px] text-[var(--accent-warn)]">
                      {tab.badge}
                    </span>
                  )}
                </button>
              );
            })}
          </nav>
          )}
        </div>

        {hasOverview && (
          <nav aria-label={`${overviewRole} workspace`} className="finance-workspace-nav">
            <button type="button" aria-pressed={workspaceView === "overview"} onClick={() => setWorkspaceView("overview")}>
              <ChartNoAxesCombined size={16} aria-hidden /> Overview
            </button>
            <button type="button" aria-pressed={workspaceView === "analysis"} onClick={() => setWorkspaceView("analysis")}>
              <MessageSquare size={15} aria-hidden /> Copilot
            </button>
          </nav>
        )}

        <div className="flex items-center gap-2">
          <span className="hidden sm:inline-block text-xs font-medium text-[var(--text-secondary)] px-2">
            {username}
          </span>
          <Link href="/profile" className="rounded-lg border border-[var(--border-subtle)] px-2 py-1.5 text-xs">Profile</Link>
          <button
            type="button"
            onClick={toggleTheme}
            aria-label="Toggle color theme"
            className="flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-card)] text-[var(--text-secondary)] hover:border-[var(--border-strong)] cursor-pointer"
          >
            {theme === "dark" ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
          </button>
          <button
            type="button"
            onClick={() => void handleSignOut()}
            aria-label="Sign out"
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-card)] px-2.5 text-xs text-[var(--text-secondary)] hover:border-[var(--border-strong)] cursor-pointer"
          >
            <LogOut className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">Sign Out</span>
          </button>
        </div>
        </header>
      )}

      {/* Main Content Area */}
      <div className="flex-1 overflow-hidden">
        <AnimatePresence mode="wait">
          {activeTab === "copilot" && (
            <motion.div
              key="copilot"
              initial={hasOverview ? false : { opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -6 }}
              transition={{ duration: 0.2 }}
              className="flex h-full"
            >
              {/* Desktop Thread Rail */}
              <div className={`hidden ${hasOverview ? "finance-thread-rail" : "w-64"} shrink-0 ${isExecutive && workspaceView === "overview" ? "" : "md:block"}`}>
                <ThreadSidebar
                  threads={threads}
                  activeThreadId={activeThreadId}
                  onSelectThread={(id) => void handleSelectThread(id)}
                  onNewThread={handleNewThread}
                />
              </div>

              {/* Mobile Thread Drawer */}
              {hasOverview ? (
                <dialog
                  ref={conversationDialogRef}
                  className="finance-conversation-dialog"
                  aria-labelledby="finance-conversations-title"
                  onCancel={(event) => { event.preventDefault(); setMobileSidebarOpen(false); }}
                >
                  <div className="finance-conversation-heading">
                    <h2 id="finance-conversations-title">Conversations</h2>
                    <button type="button" autoFocus aria-label="Close conversations" className="finance-control"
                      onClick={() => setMobileSidebarOpen(false)}><X size={18} aria-hidden /></button>
                  </div>
                  <div className="min-h-0 flex-1">
                    <ThreadSidebar
                      threads={threads}
                      activeThreadId={activeThreadId}
                      onSelectThread={(id) => void handleSelectThread(id)}
                      onNewThread={handleNewThread}
                    />
                  </div>
                </dialog>
              ) : (
              <AnimatePresence>
                {mobileSidebarOpen && (
                  <>
                    <motion.div
                      initial={{ opacity: 0 }}
                      animate={{ opacity: 1 }}
                      exit={{ opacity: 0 }}
                      onClick={() => setMobileSidebarOpen(false)}
                      className="fixed inset-0 z-40 bg-black/50 md:hidden"
                    />
                    <motion.div
                      initial={{ x: -270 }}
                      animate={{ x: 0 }}
                      exit={{ x: -270 }}
                      className="fixed inset-y-0 left-0 z-50 w-64 md:hidden"
                    >
                      <div className="flex justify-end bg-[var(--bg-surface)] p-2">
                        <button
                          type="button"
                          onClick={() => setMobileSidebarOpen(false)}
                          aria-label="Close conversations"
                          className="p-1 text-[var(--text-muted)]"
                        >
                          <X className="h-4 w-4" />
                        </button>
                      </div>
                      <ThreadSidebar
                        threads={threads}
                        activeThreadId={activeThreadId}
                        onSelectThread={(id) => void handleSelectThread(id)}
                        onNewThread={handleNewThread}
                      />
                    </motion.div>
                  </>
                )}
              </AnimatePresence>
              )}

              {hasOverview && (
                <main hidden={workspaceView !== "overview"} className="finance-workspace finance-dashboard-scroll">
                  {isExecutive ? (
                    <ExecutiveDashboard overview={overview} loading={overviewLoading} refreshFailed={overviewRefreshFailed}
                      onRefresh={() => void loadRoleOverview()} onOpenCopilot={openCopilot} />
                  ) : (
                    <FinanceDashboard overview={overview} loading={overviewLoading} lastLoaded={overviewLoadedAt}
                      refreshFailed={overviewRefreshFailed} onRefresh={() => void loadRoleOverview()} onOpenCopilot={openCopilot} />
                  )}
                </main>
              )}
              <div
                role={hasOverview ? "main" : undefined}
                hidden={hasOverview && workspaceView === "overview"}
                className={`${hasOverview && workspaceView === "overview" ? "hidden" : "flex"} min-w-0 flex-1 flex-col overflow-hidden`}
              >
                <div className={`${hasOverview ? "finance-workspace" : "aurora-surface"} flex-1 overflow-y-auto px-3 py-5 sm:px-6 sm:py-7`}>
                  <div className="mx-auto max-w-4xl space-y-5">
                    {hasOverview && (
                      <header className="finance-analysis-heading">
                        <h1>{overviewRole} Copilot</h1>
                        {turns.length === 0 && !threadLoading && <p>{isExecutive ? "Ask about trends across eligible merchant cohorts." : "Ask about settled payments, authorizations, or a ledger entry."}</p>}
                      </header>
                    )}
                    {turns.length === 0 ? (
                      hasOverview ? (
                        !threadLoading && Boolean(overview?.starter_prompts.length) && (
                          <section className="finance-card finance-analysis-starters" aria-label="Suggested questions">
                            <h2>Suggested questions</h2>
                            {overview?.starter_prompts.map((prompt) => (
                              <button type="button" key={prompt} onClick={() => useStarterPrompt(prompt)}>
                                <span>{prompt}</span><ArrowUpRight size={16} aria-hidden />
                              </button>
                            ))}
                          </section>
                        )
                      ) : (
                        <OverviewDashboard
                          overview={overview}
                          loading={overviewLoading}
                          onRetry={() => void loadInitialData()}
                          onSelectPrompt={useStarterPrompt}
                        />
                      )
                    ) : (
                      turns.map((turn, idx) => (
                        <AssistantTurnCard
                          key={turn.id}
                          turn={turn}
                          isLatest={idx === turns.length - 1}
                          onSelectChip={(chip) => void handleSendPrompt(chip)}
                          onInspectProvenance={(prov) => setDrawerProvenance(prov)}
                        />
                      ))
                    )}
                    <div ref={bottomRef} />
                  </div>
                </div>

                <PromptComposer
                  draft={draft}
                  setDraft={setDraft}
                  focusRequest={composerFocus}
                  suggestedPrompt={suggestedPrompt}
                  onKeepDraft={() => {
                    setSuggestedPrompt(null);
                    setComposerFocus((version) => version + 1);
                  }}
                  onUseSuggestion={() => {
                    if (!suggestedPrompt) return;
                    setDraft(suggestedPrompt);
                    setSuggestedPrompt(null);
                    setComposerFocus((version) => version + 1);
                  }}
                  modelSettingsHref={apiBase === "/api/admin" ? "/admin/model-studio" : undefined}
                  isStreaming={isStreaming}
                  disabled={threadLoading || resettingContext}
                  activeContextLabel={activeContextLabel}
                  onResetContext={activeThreadId ? () => void handleResetContext() : undefined}
                  contextNotice={threadLoading ? "Loading conversation…" : contextNotice}
                  models={models}
                  selectedModel={selectedModel}
                  onSelectModel={setChosenModel}
                  modelLoadFailed={modelLoadFailed}
                  onRetryModels={() => setModelReload((version) => version + 1)}
                  onSubmit={handleSendPrompt}
                  onStop={handleStopStream}
                  onOpenCommandPalette={() => setCommandOpen(true)}
                />
              </div>
            </motion.div>
          )}

          {activeTab === "approvals" && capabilities.canReviewApprovals && (
            <motion.div
              key="approvals"
              initial={{ opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -6 }}
              transition={{ duration: 0.2 }}
              className="aurora-surface h-full overflow-y-auto"
            >
              <ReviewQueuePanel apiBase={apiBase} onPendingCountChange={setPendingApprovalsCount} complianceWorkspace={isCompliance} />
            </motion.div>
          )}
        </AnimatePresence>
      </div>

      <ProvenanceDrawer
        provenance={drawerProvenance}
        canExportCsv={capabilities.canExportCsv}
        apiBase={apiBase}
        onClose={() => setDrawerProvenance(null)}
      />

      {commandOpen && <CommandPalette
        open={commandOpen}
        prompts={overview?.starter_prompts ?? []}
        onClose={() => setCommandOpen(false)}
        onSelectPrompt={useStarterPrompt}
      />}
    </div>
  );
}
