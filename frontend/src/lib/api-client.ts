import { parseSseStream, type ParsedSseEvent } from "./sse-parser";
import { openConsent } from "./auth-navigation";
import type {
  AnalysisContext,
  AdminSessionState,
  AdminTelemetryPayload,
  AdminUserRecord,
  Membership,
  MembershipAction,
  ApprovalRecord,
  GoldenSqlRecord,
  ModelCapabilitiesPayload,
  ModelMemoryThread,
  OverviewResponse,
  ProviderHealth,
  SessionState,
  StudioDraft,
  StudioFixture,
  StudioGuidance,
  StudioSource,
  StudioSourceInput,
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
      if (typeof data?.detail === "string") detail = data.detail;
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
  return jsonFetch<{ verification_ref: string; otp_delivery?: string }>(
    "/api/proxy/auth/signup",
    { method: "POST", body: JSON.stringify(payload) },
  );
}

type VerificationIdentity = { email: string } | { verification_ref: string };

export async function verifyOtpCode(payload: VerificationIdentity & { otp_code: string }) {
  return jsonFetch<{ status: string }>("/api/proxy/auth/verify-otp", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function resendOtpCode(payload: VerificationIdentity) {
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
  return jsonFetch<{ status: "verification_required"; challenge_id: string; minutes: number }>("/api/admin/auth/admin/login", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function logoutAdminAccount() {
  return jsonFetch<{ status: string }>("/api/admin/auth/admin/logout", {
    method: "POST",
  });
}

export interface AccountProfile {
  has_password?: boolean;
  username: string;
  email: string;
  role: AdminUserRecord["role"];
  display_name: string | null;
  is_verified: boolean;
}

function profileUrl(admin: boolean) {
  return admin ? "/api/admin/auth/admin/profile" : "/api/proxy/auth/profile";
}

export function requestRecovery(email: string) {
  return jsonFetch("/api/proxy/auth/recovery", { method: "POST", body: JSON.stringify({ email }) });
}

export function resetPassword(email: string, code: string, new_password: string) {
  return jsonFetch("/api/proxy/auth/recovery/confirm", {
    method: "POST", body: JSON.stringify({ email, code, new_password }),
  });
}

export function changePassword(admin: boolean, current_password: string, new_password: string) {
  return jsonFetch(profileUrl(admin) + "/password", {
    method: "POST", body: JSON.stringify({ current_password, new_password }),
  });
}

export function fetchAccountProfile(admin: boolean) {
  return jsonFetch<AccountProfile>(profileUrl(admin), { cache: "no-store" });
}

export function saveAccountProfile(admin: boolean, displayName: string) {
  return jsonFetch<AccountProfile>(profileUrl(admin), {
    method: "PATCH", body: JSON.stringify({ display_name: displayName }),
  });
}

export type GoogleIntent = "login" | "signup" | "link" | "password";

export function fetchGoogleSignInStatus() {
  return jsonFetch<{ enabled: boolean }>("/api/proxy/auth/google/status", { cache: "no-store" });
}

export function fetchGoogleAccount() {
  return jsonFetch<{ enabled: boolean; linked: boolean; has_password: boolean; password_ready: boolean }>(
    "/api/proxy/auth/google/account", { cache: "no-store" },
  );
}

export async function startGoogleSignIn(intent: GoogleIntent, currentPassword?: string) {
  const { url } = await jsonFetch<{ url: string }>("/api/proxy/auth/google/start", {
    method: "POST", body: JSON.stringify({ intent, current_password: currentPassword }),
  });
  const consent = new URL(url);
  if (consent.origin !== "https://accounts.google.com" || consent.pathname !== "/o/oauth2/v2/auth") {
    throw new Error("Invalid Google authorization URL.");
  }
  openConsent(consent);
}

export function setGoogleAccountPassword(password: string) {
  return jsonFetch<{ status: "password_set" }>("/api/proxy/auth/google/password", {
    method: "POST", body: JSON.stringify({ password }),
  });
}

export interface AdminInvitation {
  id: string;
  email: string;
  status: "pending" | "accepted" | "revoked" | "expired";
  expires_at: string;
  reason: string;
}

type InvitationReceipt = { id: string; status: string; development_link?: string };
type InvitationTarget = { target_user_id: string } | { email: string; display_name?: string };
const invitationsEndpoint = "/api/admin/admin/invitations";

const memberEndpoint = "/api/admin/admin/workspace-invitations";
export type MemberInvitations = {
  invite_only: boolean;
  invitations: { id: string; email: string; status: "pending" | "accepted" | "expired" | "revoked"; expires_at: string }[];
};
export function listMemberInvitations() {
  return jsonFetch<MemberInvitations>(memberEndpoint, { cache: "no-store" });
}
export function sendMemberInvite(email: string, password: string) {
  return jsonFetch<{ delivery: "submitted" | "failed" | "development" }>(memberEndpoint, {
    method: "POST", body: JSON.stringify({ email, password }),
  });
}
export function revokeMemberInvite(id: string, password: string) {
  return jsonFetch(memberEndpoint + "/" + encodeURIComponent(id) + "/revoke", {
    method: "POST", body: JSON.stringify({ password }),
  });
}

export async function fetchAdminInvitations() {
  return (await jsonFetch<{ invitations: AdminInvitation[] }>(invitationsEndpoint)).invitations;
}

export function createAdminInvitation(body: InvitationTarget & { password: string; reason: string }) {
  return jsonFetch<InvitationReceipt>(invitationsEndpoint, { method: "POST", body: JSON.stringify(body) });
}

export function manageAdminInvitation(id: string, action: "revoke" | "resend", password: string) {
  return jsonFetch<InvitationReceipt>(`${invitationsEndpoint}/${id}/${action}`, {
    method: "POST", body: JSON.stringify({ password }),
  });
}

export function removeAdminAccess(userId: string, password: string) {
  return jsonFetch<{ status: string }>(`/api/admin/admin/users/${userId}/remove-admin-access`, {
    method: "POST", body: JSON.stringify({ password }),
  });
}

export function fetchInvitationDetails(token: string) {
  return jsonFetch<{ existing_account: boolean }>("/api/proxy/auth/admin-invitation/details", {
    method: "POST", body: JSON.stringify({ token }),
  });
}

export function acceptAdminInvitation(token: string, password: string, username?: string) {
  return jsonFetch<{ status: string }>("/api/proxy/auth/admin-invitation/accept", {
    method: "POST", body: JSON.stringify({ token, password, username }),
  });
}

export function changeMembership(userId: string, action: MembershipAction, revision: number, password: string, reason: string) {
  return jsonFetch<{ membership: Membership }>(`/api/admin/admin/users/${userId}/membership`, {
    method: "PATCH", body: JSON.stringify({ action, revision, password, reason }),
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

export function requestAdminRoleApproval(
  userId: string,
  role: Exclude<AdminUserRecord["role"], "admin">,
  expectedRole: AdminUserRecord["role"],
  password: string,
) {
  return jsonFetch<{ challenge_id: string; expires_at: string; delivery: "email" | "console" }>(
    `/api/admin/admin/users/${userId}/role/approval`,
    { method: "POST", body: JSON.stringify({ role, expected_role: expectedRole, password }) },
  );
}

export function updateAdminUserRole(
  userId: string,
  challengeId: string,
  code: string,
  confirmation: string,
) {
  return jsonFetch<{ status: string }>(`/api/admin/admin/users/${userId}/role`, {
    method: "PATCH",
    body: JSON.stringify({ challenge_id: challengeId, code, confirmation }),
  });
}

export function fetchOperationalMetrics(signal: AbortSignal) {
  return jsonFetch<unknown>("/api/admin/admin/operations/metrics", { cache: "no-store", signal });
}

export async function fetchAdminTelemetry(signal?: AbortSignal): Promise<AdminTelemetryPayload> {
  return jsonFetch<AdminTelemetryPayload>("/api/admin/admin/telemetry", { method: "GET", signal });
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

const studioRoot = "/api/admin/admin/model";

export function fetchStudioGuidance(signal?: AbortSignal) {
  return jsonFetch<{ guidance: StudioGuidance[]; fixtures: StudioFixture[] }>(`${studioRoot}/guidance`, { signal });
}

export async function saveStudioGuidance(draft: StudioDraft, previous?: StudioGuidance): Promise<StudioGuidance> {
  const path = previous ? `/${previous.guidance_id}` : "";
  const body = previous ? { ...draft, revision: previous.revision } : draft;
  const data = await jsonFetch<{ guidance: StudioGuidance }>(`${studioRoot}/guidance${path}`, {
    method: previous ? "PATCH" : "POST",
    body: JSON.stringify(body),
  });
  return data.guidance;
}

export async function transitionStudioGuidance(record: StudioGuidance, action: "evaluate" | "publish" | "retire") {
  const data = await jsonFetch<{ guidance: StudioGuidance }>(
    `${studioRoot}/guidance/${record.guidance_id}/${action}`,
    { method: "POST", body: JSON.stringify({ revision: record.revision }) },
  );
  return data.guidance;
}

export async function fetchStudioSources(signal?: AbortSignal): Promise<StudioSource[]> {
  return (await jsonFetch<{ sources: StudioSource[] }>(`${studioRoot}/sources`, { signal })).sources;
}

export function registerStudioSource(source: StudioSourceInput) {
  return jsonFetch<{ source_id: string }>(`${studioRoot}/sources`, { method: "POST", body: JSON.stringify(source) });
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

export function verifyAdminLogin(challenge_id: string, code: string) {
  return jsonFetch<{ status: string }>("/api/admin/auth/admin/verify-login", {
    method: "POST", body: JSON.stringify({ challenge_id, code }),
  });
}

export interface SecurityOverview {
  sessions: { id: string; device: string; created: string; expires: string; current: boolean }[];
  events: { event: string; device: string; at: string }[];
}
const securityPath = "/api/admin/auth/admin/security";
export function getAdminSecurity() {
  return jsonFetch<SecurityOverview>(securityPath, { cache: "no-store" });
}
export function revokeAdminSessions(password: string, session_id?: string) {
  return jsonFetch<{ revoked: number }>(securityPath + "/revoke", {
    method: "POST", body: JSON.stringify({ password, session_id }),
  });
}


const historyEndpoint = "/api/admin/admin/access-history";
export type AccessCursor = { at: string; key: string };
export type AccessEvent = {
  id: string; at: string; category: string; action: string;
  actor_id: string | null; actor: string | null; member_id: string | null; member: string | null;
  previous: string | null; current: string | null; reason: string | null; revision: number | null;
  recipient: string | null; retry_id: string | null;
};
export function accessPage(filters: {
  category?: string; search?: string; member_id?: string; actor_id?: string;
  failed_only?: boolean; cursor?: AccessCursor;
}) {
  return jsonFetch<{ events: AccessEvent[]; next: AccessCursor | null }>(historyEndpoint, {
    method: "POST", cache: "no-store", body: JSON.stringify(filters),
  });
}
export function retryNotification(id: string, password: string) {
  return jsonFetch<{ delivery: string }>(historyEndpoint + "/" + encodeURIComponent(id) + "/retry", {
    method: "POST", body: JSON.stringify({ password }),
  });
}
