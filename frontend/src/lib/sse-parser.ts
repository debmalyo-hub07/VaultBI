import type { AnalysisContext } from "./types";

export type ParsedSseEvent =
  | { type: "start"; messageId: string }
  | { type: "data-stage-status"; data: { stage: string; label: string } }
  | { type: "data-context"; data: { thread_id: string; generation: number; context: AnalysisContext } }
  | { type: "data-clarification"; data: { question: string; clarification_chips: string[]; thread_id: string } }
  | {
      type: "data-safety-gate";
      data: {
        passed: boolean;
        requires_hitl?: boolean;
        level: string;
        reason?: string;
        code?: string;
        explain_total_cost?: number;
        explain_plan_rows?: number;
        thread_id?: string;
      };
    }
  | {
      type: "data-hitl-approval";
      data: {
        approval_id: string;
        thread_id: string;
        audit_id: string;
        status: string;
        explain_total_cost: number;
        explain_plan_rows: number;
        trigger_reason: string;
        sql_hash_sha256: string;
      };
    }
  | { type: "data-provenance"; data: Record<string, unknown> }
  | { type: "data-visualization"; data: Record<string, unknown> }
  | { type: "text-start"; id: string }
  | { type: "text-delta"; id: string; delta: string }
  | { type: "text-end"; id: string }
  | { type: "finish"; finishReason?: string; thread_id?: string; audit_id?: string; provider_latency_ms?: number }
  | { type: "error"; errorText: string };

/**
 * Incrementally parse a Web ReadableStream of SSE v1 frames, ignoring `: ping` heartbeats
 * and stopping cleanly on `data: [DONE]`.
 */
export async function parseSseStream(
  stream: ReadableStream<Uint8Array>,
  onEvent: (event: ParsedSseEvent) => void,
): Promise<void> {
  const reader = stream.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  const processLines = (chunkText: string, flushAll: boolean): boolean => {
    buffer += chunkText;
    const lines = buffer.split(/\r?\n/);
    buffer = flushAll ? "" : (lines.pop() ?? "");

    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line || line.startsWith(":")) {
        continue;
      }
      if (!line.startsWith("data:")) {
        continue;
      }
      const payload = line.slice(5).trim();
      if (payload === "[DONE]") {
        return true;
      }
      try {
        const parsed = JSON.parse(payload) as ParsedSseEvent;
        if (parsed && typeof parsed.type === "string") {
          onEvent(parsed);
        }
      } catch {
        // Ignore malformed partial JSON frames defensively
      }
    }
    return false;
  };

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) {
        processLines(decoder.decode(), true);
        break;
      }
      const finished = processLines(decoder.decode(value, { stream: true }), false);
      if (finished) {
        break;
      }
    }
  } finally {
    reader.releaseLock();
  }
}
