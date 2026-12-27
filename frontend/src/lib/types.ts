export interface SessionCapabilities {
  canExportCsv: boolean;
  canReviewApprovals: boolean;
}

export interface SessionState {
  authenticated: boolean;
  backend_unavailable?: boolean;
  user?: {
    username: string;
    email: string;
  };
  capabilities?: SessionCapabilities;
}

export interface AdminSessionState {
  authenticated: boolean;
  admin_exists?: boolean;
  backend_unavailable?: boolean;
  user?: {
    user_id: string;
    username: string;
    email: string;
  };
}

export interface KpiCard {
  label: string;
  value: string;
}

export interface ProvenanceData {
  thread_id: string;
  audit_id: string;
  sql_hash_sha256: string;
  result_sha256?: string | null;
  executed_at?: string;
  source_views?: string[];
  date_window_label?: string | null;
  plain_english_sql: string;
  provider?: string;
  model?: string;
  provider_latency_ms?: number;
  cached_tokens?: number;
  db_execution_ms: number;
  row_count: number;
  can_export_csv: boolean;
}

export interface VisualizationData {
  kpi_cards: KpiCard[];
  currency_totals?: Record<string, Record<string, string>>;
  columns: string[];
  rows: Array<Record<string, unknown>>;
  vega_lite_spec: Record<string, unknown> | null;
}

export interface ClarificationData {
  question: string;
  clarification_chips: string[];
  thread_id: string;
}

export interface HitlPauseData {
  approval_id: string;
  thread_id: string;
  audit_id: string;
  status: string;
  explain_total_cost: number;
  explain_plan_rows: number;
  trigger_reason: string;
  sql_hash_sha256: string;
}

export interface SafetyGateData {
  passed: boolean;
  requires_hitl?: boolean;
  level: string;
  reason?: string;
  code?: string;
  explain_total_cost?: number;
  explain_plan_rows?: number;
  thread_id?: string;
}

export interface StageStep {
  stage: string;
  label: string;
}

export interface ChatTurn {
  id: string;
  role: "user" | "assistant";
  content: string;
  status: "streaming" | "completed" | "clarification_required" | "hitl_pending" | "blocked" | "error" | "interrupted";
  stages: StageStep[];
  safetyGate?: SafetyGateData;
  clarification?: ClarificationData;
  hitl?: HitlPauseData;
  provenance?: ProvenanceData;
  visualization?: VisualizationData;
  createdAt: string;
}

export interface ThreadSummary {
  thread_id: string;
  title: string;
  active_artifact: AnalysisContext;
  created_at: string;
  updated_at: string;
}

export interface AnalysisContext {
  version?: number;
  metric?: string;
  date_range?: string;
  currency?: string;
  filters?: Record<string, string>;
  sources?: string[];
}

export interface OverviewResponse {
  kpi_cards: KpiCard[];
  currency_totals: Record<string, Record<string, string>>;
  columns: string[];
  rows: Array<Record<string, unknown>>;
  vega_lite_spec: Record<string, unknown> | null;
  starter_prompts: string[];
  db_execution_ms: number;
}

export interface ApprovalRecord {
  approval_id: string;
  thread_id: string;
  question_redacted: string;
  sql_hash_sha256: string;
  explain_total_cost: number;
  explain_plan_rows: number;
  trigger_reason: string;
  status: "pending" | "approved" | "rejected" | "executed" | "expired";
  created_at: string;
  decided_at: string | null;
  decision_reason: string | null;
  result_audit_id: string | null;
}

export type Membership = "pending" | "approved" | "suspended" | "removed";
export type MembershipAction = "approve" | "suspend" | "restore" | "remove" | "reopen";

export interface AdminUserRecord {
  membership?: Membership;
  membership_revision?: number;
  user_id: string;
  username: string;
  email: string;
  role: "admin" | "finance_analyst" | "compliance_officer" | "executive_viewer";
  is_verified: boolean;
  is_active: boolean;
  created_at: string | null;
  verified_at: string | null;
}

export interface UserDashboardPayload {
  user: AdminUserRecord & {
    tenant_id: string;
    active_session_count: number;
  };
  capability: {
    role: string;
    db_role: string;
    allowed_views: string[];
    can_export_csv: boolean;
    can_manage_roles: boolean;
    can_trigger_ingestion: boolean;
    description: string;
  };
  overview: OverviewResponse;
  recent_threads: ThreadSummary[];
  recent_audit_runs: Array<{
    audit_id: string;
    question_redacted: string;
    gate_decision: string;
    rejection_reason: string | null;
    row_count: number;
    execution_ms: number | null;
    created_at: string;
  }>;
}

export interface AdminTelemetryPayload {
  generated_at: string;
  user_summary: {
    total_users: number;
    verified_users: number;
    active_users: number;
    active_sessions: number;
    role_counts: Record<string, number>;
  };
  governance_summary: {
    pending_approvals: number;
    total_approvals: number;
    golden_examples_count: number;
    chat_threads_count: number;
    csv_exports_count: number;
  };
  query_telemetry: {
    total_runs: number;
    avg_execution_ms: number;
    decision_breakdown: Array<{ decision: string; count: number; avg_ms: number }>;
  };
  query_volume_bar_spec: Record<string, unknown>;
  overview: OverviewResponse;
  recent_audit_runs: Array<{
    audit_id: string;
    question_redacted: string;
    user_role: string;
    gate_decision: string;
    block_reason: string | null;
    row_count: number;
    execution_ms: number | null;
    created_at: string;
    username: string;
  }>;
  recent_ingestion_runs: Array<{
    run_id: string;
    source_name: string;
    record_count: number;
    rejected_count: number;
    status: string;
    started_at: string | null;
    completed_at: string | null;
  }>;
  email_otp_status: {
    provider: string;
    configured: boolean;
    sender_email: string;
    app_env: string;
  };
}

export interface ProviderHealth {
  provider: "groq";
  model: string;
  configured: boolean;
  state: "not_configured" | "configured" | "verified" | "degraded";
  checked_at?: string;
  latency_ms?: number;
  failure_code?: string | null;
}

export interface ModelCapabilitiesPayload {
  llm_runtime: {
    health: ProviderHealth;
    timeout_seconds: number;
    max_query_rows: number;
    statement_timeout_ms: number;
    max_explain_cost: number;
    max_plan_rows: number;
  };
  golden_examples_count: number;
  builtin_golden_count: number;
  roles: Array<{
    role: string;
    db_role: string;
    allowed_views: string[];
    allowed_tools: string[];
    can_export_csv: boolean;
    can_manage_roles: boolean;
    can_trigger_ingestion: boolean;
    description: string;
  }>;
  semantic_catalog: Array<{
    view_name: string;
    description: string;
    date_column: string;
    columns: string[];
  }>;
}

export interface GoldenSqlRecord {
  example_id: string;
  slug: string;
  title: string;
  question_pattern: string;
  target_view: string;
  allowed_roles: string[];
  sql_template: string;
  tags_text: string;
  created_at: string | null;
  is_builtin?: boolean;
}

export interface ModelMemoryThread {
  thread_id: string;
  user_role: string;
  context_generation: number;
  created_at: string;
  updated_at: string;
  turn_count: number;
  latest_status: string | null;
}

export type StudioRole = AdminUserRecord["role"];

export interface StudioFixture {
  id: string;
  name: string;
  view: string;
  question: string;
  matching_terms: string;
  instruction: string;
  template: string;
  allowed_roles: StudioRole[];
  expected_minor: number;
  date_range: string;
  currency: string;
}

export interface StudioSourceInput {
  title: string;
  publisher: string;
  source_url: string;
  edition: string;
  permitted_use: string;
  verified_on: string;
  supports: string;
}

export type StudioSource = StudioSourceInput & { source_id: string };

export interface StudioDraft {
  title: string;
  question_pattern: string;
  instruction: string;
  feedback: string;
  fixture_id: string;
  sql_template: string;
  allowed_roles: StudioRole[];
  source_id: string | null;
}

export interface StudioEvaluation {
  passed: boolean;
  roles: Array<{ role: StudioRole; selected: boolean; view_permitted: boolean; result: string }>;
  cases: Array<{ name: string; expected_minor: number; actual_minor: number | null; result: string }>;
}

export interface StudioGuidance extends StudioDraft {
  guidance_id: string;
  revision: number;
  state: "draft" | "evaluated" | "published" | "retired";
  evaluation: StudioEvaluation | null;
  evaluated_at: string | null;
  published_at: string | null;
  updated_at: string;
}
