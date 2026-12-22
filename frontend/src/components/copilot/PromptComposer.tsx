"use client";

import Link from "next/link";
import { useEffect, useId, useRef, type Dispatch, type FormEvent, type SetStateAction } from "react";
import { ArrowUpRight, ChevronDown, Command, Cpu, Info, Sparkles, Square } from "lucide-react";

interface PromptComposerProps {
  draft: string;
  setDraft: Dispatch<SetStateAction<string>>;
  focusRequest: number;
  suggestedPrompt: string | null;
  onKeepDraft: () => void;
  onUseSuggestion: () => void;
  modelSettingsHref?: string;
  isStreaming: boolean;
  disabled?: boolean;
  activeContextLabel: string | null;
  onResetContext?: () => void;
  contextNotice?: string | null;
  models: string[] | null;
  selectedModel: string;
  onSelectModel: (model: string) => void;
  modelLoadFailed: boolean;
  onRetryModels: () => void;
  onSubmit: (question: string) => Promise<boolean>;
  onStop: () => void;
  onOpenCommandPalette: () => void;
}

const MODEL_LABELS = new Map([
  ["openai/gpt-oss-120b", "GPT-OSS 120B"],
  ["openai/gpt-oss-20b", "GPT-OSS 20B"],
]);

export function PromptComposer({
  draft, setDraft, focusRequest, suggestedPrompt, onKeepDraft, onUseSuggestion, modelSettingsHref,
  isStreaming,
  disabled,
  activeContextLabel,
  onResetContext,
  contextNotice,
  models,
  selectedModel,
  onSelectModel,
  modelLoadFailed,
  onRetryModels,
  onSubmit,
  onStop,
  onOpenCommandPalette,
}: PromptComposerProps) {
  const questionRef = useRef<HTMLTextAreaElement>(null);
  const questionId = useId();
  const modelId = useId();
  const modelStatusId = useId();
  const canSubmit = Boolean(selectedModel && draft.trim().length >= 2 && !disabled && !isStreaming);
  const modelPlaceholder = modelLoadFailed ? "Unable to load models"
    : models === null ? "Loading models…"
    : "No model enabled";
  const modelStatus = modelLoadFailed ? "The model list couldn’t be loaded. You can keep editing your draft."
    : models?.length === 0 ? "You can draft a question now. A workspace administrator can enable a planning model for analysis."
    : null;

  useEffect(() => {
    if (!focusRequest) return;
    const frame = requestAnimationFrame(() => questionRef.current?.focus({ preventScroll: true }));
    return () => cancelAnimationFrame(frame);
  }, [focusRequest]);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!canSubmit) return;
    const question = draft.trim();
    const accepted = await onSubmit(question);
    if (accepted) setDraft((current) => current === draft ? "" : current);
  };

  return (
    <div className="composer-dock px-3 py-3 sm:px-6">
      <div className="mx-auto max-w-4xl space-y-2">
        {(activeContextLabel || onResetContext) && (
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-[var(--text-muted)]">
            {activeContextLabel && (
              <p className="inline-flex min-w-0 items-start gap-1.5 break-words text-[var(--text-secondary)]">
                <Sparkles className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--accent-primary)]" aria-hidden />
                <span><strong>Active context</strong> · {activeContextLabel}</span>
              </p>
            )}
            {onResetContext && (
              <button type="button" onClick={onResetContext} disabled={disabled || isStreaming}
                className="rounded-md px-1 py-1 underline-offset-4 hover:underline disabled:opacity-50">
                Reset context
              </button>
            )}
          </div>
        )}
        {contextNotice && <p role="status" className="text-xs text-[var(--text-secondary)]">{contextNotice}</p>}

        <form onSubmit={handleSubmit} className="aurora-composer rounded-2xl border bg-[var(--bg-card)] px-3 py-2.5">
          {modelStatus && (
            <div id={modelStatusId} role="status" className="composer-model-status">
              <Info size={15} aria-hidden />
              <span>{modelStatus}</span>
              {modelLoadFailed ? (
                <button type="button" onClick={onRetryModels}>Retry models</button>
              ) : modelSettingsHref && <Link href={modelSettingsHref}>Model Studio <ArrowUpRight size={13} aria-hidden /></Link>}
            </div>
          )}
          {suggestedPrompt && (
            <div className="composer-draft-choice">
              <p role="status">Replace your current draft with this prompt?</p>
              <blockquote>{suggestedPrompt}</blockquote>
              <div className="flex flex-wrap gap-2">
                <button type="button" disabled={disabled || isStreaming} onClick={onUseSuggestion}>Use this prompt</button>
                <button type="button" onClick={onKeepDraft}>Keep my draft</button>
              </div>
            </div>
          )}
          <label htmlFor={questionId} className="block px-1 text-xs font-semibold text-[var(--text-secondary)]">Ask a question</label>
          <textarea
            id={questionId}
            ref={questionRef}
            value={draft}
            rows={1}
            maxLength={2000}
            disabled={isStreaming || disabled}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
              if (window.matchMedia("(pointer: coarse)").matches && !event.ctrlKey && !event.metaKey) return;
              event.preventDefault();
              event.currentTarget.form?.requestSubmit();
            }}
            placeholder={activeContextLabel ? "Ask a follow-up about this analysis…" : "Ask about settled volume or approval rates…"}
            className="composer-question min-h-10 w-full resize-none rounded-lg bg-transparent px-1 py-2 text-base text-[var(--text-primary)] placeholder:text-[var(--text-muted)] [field-sizing:content] sm:text-sm"
            style={{ maxHeight: "8rem" }}
          />
          <div className="composer-tools flex flex-wrap items-center justify-between gap-2 pt-2">
            <div className="flex min-w-0 flex-wrap items-center gap-2">
              <div className="relative min-w-0 max-w-full">
                <label htmlFor={modelId} className="sr-only">Planning model</label>
                <Cpu aria-hidden className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-[var(--accent-primary)]" />
                <select
                  id={modelId}
                  aria-describedby={modelStatus ? modelStatusId : undefined}
                  value={selectedModel}
                  disabled={isStreaming || disabled || !models?.length}
                  onChange={(event) => onSelectModel(event.target.value)}
                  className="h-10 max-w-full appearance-none rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] pr-8 pl-8 text-base font-medium text-[var(--text-primary)] enabled:cursor-pointer disabled:text-[var(--text-muted)] sm:text-xs"
                >
                  {!models?.length && <option value="">{modelPlaceholder}</option>}
                  {models?.map((id) => <option key={id} value={id}>{MODEL_LABELS.get(id) ?? id}</option>)}
                </select>
                <ChevronDown aria-hidden className="pointer-events-none absolute top-1/2 right-2.5 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
              </div>
              <button
                type="button"
                onClick={onOpenCommandPalette}
                className="press-feedback inline-flex min-h-10 items-center gap-1.5 rounded-lg px-2 text-xs text-[var(--text-muted)] hover:bg-[var(--bg-elevated)] hover:text-[var(--text-primary)]"
              >
                <Command className="h-3.5 w-3.5" aria-hidden />
                Prompts
              </button>
            </div>

            {isStreaming ? (
              <button type="button" onClick={onStop}
                className="press-feedback inline-flex min-h-10 items-center gap-2 rounded-lg border border-[var(--accent-danger)] px-3 text-xs font-semibold text-[var(--accent-danger)]">
                <Square className="h-3 w-3 fill-current" aria-hidden /> Stop
              </button>
            ) : (
              <button type="submit" disabled={!canSubmit}
                aria-describedby={modelStatus ? modelStatusId : undefined}
                className="press-feedback group inline-flex min-h-10 items-center gap-2 rounded-lg bg-[var(--accent-primary)] px-3.5 text-xs font-semibold text-[var(--accent-primary-fg)] hover:bg-[var(--accent-primary-hover)] disabled:opacity-50">
                Run analysis
                <ArrowUpRight className="h-4 w-4 motion-safe:transition-transform motion-safe:group-hover:translate-x-0.5 motion-safe:group-hover:-translate-y-0.5" aria-hidden />
              </button>
            )}
          </div>
        </form>
      </div>
    </div>
  );
}
