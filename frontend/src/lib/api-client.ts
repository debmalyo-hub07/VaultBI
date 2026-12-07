import { parseSseStream, type ParsedSseEvent } from "./sse-parser";
import type {
  AnalysisContext,
  AdminSessionState,
  AdminTelemetryPayload,
  AdminUserRecord,
  ApprovalRecord,
  GoldenSqlRecord,
  ModelCapabilitiesPayload,
  ModelMemoryThread,
  OverviewResponse,
  ProviderHealth,
  SessionState,
  ThreadSummary,
  UserDashboardPayload,
} from "./types";

export class ApiClientError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function jsonFetch<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    credentials: "same-origin",
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });

  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const data = (await res.json()) as { detail?: string };
      if (data?.detail) detail = data.detail;
    } catch {
      // keep default status text
    }
    throw new ApiClientError(res.status, detail);
  }
  return (await res.json()) as T;
}

export async function fetchSession(): Promise<SessionState> {
  try {
    const res = await fetch("/api/session", { credentials: "same-origin", cache: "no-store" });
    if (res.status >= 500) {
      return { authenticated: false, backend_unavailable: true };
    }
    if (!res.ok) {
      return { authenticated: false };
    }
    return (await res.json()) as SessionState;
  } catch {
    return { authenticated: false, backend_unavailable: true };
  }
}

export async function signupAccount(payload: { username: string; email: string; password: string }) {
  return jsonFetch<{ status: string; message: string; otp_delivery?: string }>(
    "/api/proxy/auth/signup",
    { method: "POST", body: JSON.stringify(payload) },
  );
}

export async function verifyOtpCode(payload: { email: string; otp_code: string }) {
  return jsonFetch<{ status: string }>("/api/proxy/auth/verify-otp", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function resendOtpCode(payload: { email: string }) {
  return jsonFetch<{ status: string; otp_delivery?: string }>("/api/proxy/auth/resend-otp", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function loginAccount(payload: { identifier: string; password: string }) {
  return jsonFetch<{ status: string }>("/api/proxy/auth/login", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function logoutAccount() {
  return jsonFetch<{ status: string }>("/api/proxy/auth/logout", {
    method: "POST",
  });
}

export async function fetchOverview(
  apiBase: "/api/proxy" | "/api/admin" = "/api/proxy",
): Promise<OverviewResponse> {
  return jsonFetch<OverviewResponse>(`${apiBase}/chat/overview`, { method: "GET" });
}

export async function fetchThreads(
  apiBase: "/api/proxy" | "/api/admin" = "/api/proxy",
): Promise<ThreadSummary[]> {
  const res = await jsonFetch<{ threads: ThreadSummary[] }>(`${apiBase}/chat/threads`, {
    method: "GET",
  });
  return res.threads;
}

export async function fetchThreadDetail(
  threadId: string,
  apiBase: "/api/proxy" | "/api/admin" = "/api/proxy",
) {
  return jsonFetch<{
    thread_id: string;
    title: string;
    active_artifact: AnalysisContext;
    context_generation: number;
    messages: Array<{
      message_id: string;
      role: "user" | "assistant";
      content: string;
      status: string;
      artifact: Record<string, unknown>;
      audit_id: string | null;
      created_at: string;
    }>;
  }>(`${apiBase}/chat/threads/${threadId}`, { method: "GET" });
}

export function resetContext(threadId: string, apiBase: "/api/proxy" | "/api/admin" = "/api/proxy") {
  return jsonFetch<{ thread_id: string; context_generation: number }>(`${apiBase}/chat/threads/${threadId}/reset-context`, {
    method: "POST",
  });
}

export function runProviderCheck() {
  return jsonFetch<ProviderHealth>("/api/admin/admin/model/provider-check", { method: "POST" });
}

export async function fetchChatModels(
  apiBase: "/api/proxy" | "/api/admin" = "/api/proxy",
  signal?: AbortSignal,
): Promise<string[]> {
  const response = await jsonFetch<{ models: string[] }>(`${apiBase}/chat/models`, { cache: "no-store", signal });
  return response.models;
}

export async function streamBiChat(
  payload: { question: string; thread_id?: string; model_id?: string },
  onEvent: (event: ParsedSseEvent) => void,
  signal?: AbortSignal,
  apiBase: "/api/proxy" | "/api/admin" = "/api/proxy",
): Promise<void> {
  const res = await fetch(`${apiBase}/chat/stream`, {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal,
  });

  if (!res.ok || !res.body) {
    let detail = `Stream failed (${res.status})`;
    try {
      const err = (await res.json()) as { detail?: string };
      if (typeof err?.detail === "string") detail = err.detail;
    } catch {
      // ignore
    }
    throw new ApiClientError(res.status, detail);
  }
  await parseSseStream(res.body, onEvent);
}

export async function fetchApprovals(apiBase: "/api/proxy" | "/api/admin" = "/api/proxy"): Promise<ApprovalRecord[]> {
  const res = await jsonFetch<{ approvals: ApprovalRecord[] }>(`${apiBase}/chat/approvals`, {
    method: "GET",
  });
  return res.approvals;
}

export async function decideApproval(
  approvalId: string,
  payload: { decision: "approve" | "reject"; reason?: string },
  apiBase: "/api/proxy" | "/api/admin" = "/api/proxy",
) {
  return jsonFetch<{
    approval_id: string;
    status: string;
    audit_id?: string;
    sql_hash_sha256?: string;
  }>(`${apiBase}/chat/approvals/${approvalId}`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function fetchAdminSession(): Promise<AdminSessionState> {
  try {
    const res = await fetch("/api/admin/session", { credentials: "same-origin", cache: "no-store" });
    if (res.status >= 500) {
      return { authenticated: false, backend_unavailable: true };
    }
    if (!res.ok) {
      return { authenticated: false };
    }
    return (await res.json()) as AdminSessionState;
  } catch {
    return { authenticated: false, backend_unavailable: true };
  }
}

export async function loginAdminAccount(payload: { identifier: string; password: string }) {
  return jsonFetch<{ status: string; user: AdminUserRecord }>("/api/admin/auth/admin/login", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function logoutAdminAccount() {
  return jsonFetch<{ status: string }>("/api/admin/auth/admin/logout", {
    method: "POST",
  });
}

export async function fetchAdminUsers(): Promise<AdminUserRecord[]> {
  const res = await jsonFetch<{ users: AdminUserRecord[] }>("/api/admin/admin/users", {
    method: "GET",
  });
  return res.users;
}

export async function fetchAdminUserDashboard(userId: string): Promise<UserDashboardPayload> {
  return jsonFetch<UserDashboardPayload>(`/api/admin/admin/users/${userId}/dashboard`, {
    method: "GET",
  });
}

export async function updateAdminUserRole(
  userId: string,
  role: "admin" | "finance_analyst" | "compliance_officer" | "executive_viewer",
) {
  return jsonFetch<{ status: string }>(`/api/admin/admin/users/${userId}/role`, {
    method: "PATCH",
    body: JSON.stringify({ role }),
  });
}

export async function fetchAdminTelemetry(): Promise<AdminTelemetryPayload> {
  return jsonFetch<AdminTelemetryPayload>("/api/admin/admin/telemetry", { method: "GET" });
}

export async function fetchAdminModelCapabilities(): Promise<ModelCapabilitiesPayload> {
  return jsonFetch<ModelCapabilitiesPayload>("/api/admin/admin/model/capabilities", {
    method: "GET",
  });
}

export async function fetchGoldenSqlExamples(query = ""): Promise<GoldenSqlRecord[]> {
  const qs = query.trim() ? `?q=${encodeURIComponent(query.trim())}` : "";
  const res = await jsonFetch<{ examples: GoldenSqlRecord[] }>(
    `/api/admin/admin/model/golden-sql${qs}`,
    { method: "GET" },
  );
  return res.examples;
}

export async function createGoldenSqlExample(payload: {
  slug: string;
  title: string;
  question_pattern: string;
  target_view: string;
  allowed_roles: string[];
  sql_template: string;
  tags_text?: string;
}): Promise<GoldenSqlRecord> {
  const res = await jsonFetch<{ example: GoldenSqlRecord }>("/api/admin/admin/model/golden-sql", {
    method: "POST",
    body: JSON.stringify(payload),
  });
  return res.example;
}

export async function updateGoldenSqlExample(
  slug: string,
  payload: Partial<{
    title: string;
    question_pattern: string;
    target_view: string;
    allowed_roles: string[];
    sql_template: string;
    tags_text: string;
  }>,
): Promise<GoldenSqlRecord> {
  const res = await jsonFetch<{ example: GoldenSqlRecord }>(
    `/api/admin/admin/model/golden-sql/${encodeURIComponent(slug)}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
    },
  );
  return res.example;
}

export async function deleteGoldenSqlExample(slug: string) {
  return jsonFetch<{ status: string; slug: string }>(
    `/api/admin/admin/model/golden-sql/${encodeURIComponent(slug)}`,
    { method: "DELETE" },
  );
}

export async function fetchAdminModelMemory(): Promise<ModelMemoryThread[]> {
  const res = await jsonFetch<{ threads: ModelMemoryThread[] }>("/api/admin/admin/model/memory", {
    method: "GET",
  });
  return res.threads;
}

export async function triggerAdminSync() {
  return jsonFetch<{ status: string; golden_examples_synced: number }>("/api/admin/admin/model/golden-sql/refresh", {
    method: "POST",
  });
}

export async function sendAdminTestOtp(toEmail?: string) {
  return jsonFetch<{ status: string; provider: string; recipient: string; receipt: string }>(
    "/api/admin/admin/otp/test",
    {
      method: "POST",
      body: JSON.stringify(toEmail ? { to_email: toEmail } : {}),
    },
  );
}
