import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { ReadableStream } from "node:stream/web";
import { AdminOverviewConsole } from "@/components/admin/AdminOverviewConsole";
import { AdminUsersConsole } from "@/components/admin/AdminUsersConsole";
import { GovernanceAuditPanel } from "@/components/admin/GovernanceAuditPanel";
import { PasswordField } from "@/components/auth/PasswordField";
import { ProvenanceDrawer } from "@/components/copilot/ProvenanceDrawer";
import { WorkspaceShell } from "@/components/layout/WorkspaceShell";
import { decideApproval, fetchAdminTelemetry, fetchApprovals, fetchChatModels, fetchOverview, fetchThreadDetail, fetchThreads, requestAdminRoleApproval, resetContext, sendAdminTestOtp, streamBiChat, updateAdminUserRole } from "@/lib/api-client";
import { filterCookiesForPortal } from "@/lib/bff-proxy";
import { parseSseStream, type ParsedSseEvent } from "@/lib/sse-parser";

// The portal tests assert UI state and permissions. Chart rendering runs in the browser.
jest.mock("@/components/copilot/VegaChartCard", () => ({
  VegaChartCard: ({ spec }: { spec: { data?: { values?: unknown[] } } }) => (
    <div data-testid="chart-values">{JSON.stringify(spec.data?.values ?? [])}</div>
  ),
}));

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), refresh: jest.fn() }),
  usePathname: () => "/admin",
}));

jest.mock("@/lib/api-client", () => {
  const actual = jest.requireActual("@/lib/api-client");
  return {
    ...actual,
    fetchOverview: jest.fn().mockResolvedValue({
      kpi_cards: [{ label: "Settled USD", value: "$12,500.00" }],
      currency_totals: {},
      columns: ["currency", "gpv_minor"],
      rows: [{ currency: "USD", gpv_minor: 1250000 }],
      vega_lite_spec: null,
      starter_prompts: ["Compare settled USD volume over 30 days."],
      db_execution_ms: 11.2,
    }),
    fetchThreads: jest.fn().mockResolvedValue([]),
    fetchApprovals: jest.fn().mockResolvedValue([]),
    decideApproval: jest.fn(),
    sendAdminTestOtp: jest.fn(),
    fetchChatModels: jest.fn().mockResolvedValue([]),
    streamBiChat: jest.fn(),
    fetchThreadDetail: jest.fn(),
    resetContext: jest.fn(),
    updateAdminUserRole: jest.fn().mockResolvedValue({ status: "updated" }),
    requestAdminRoleApproval: jest.fn().mockResolvedValue({
      challenge_id: "challenge-1", delivery: "email", expires_at: "2026-12-10T12:00:00Z",
    }),
    fetchAdminUsers: jest.fn().mockResolvedValue([
      {
        user_id: "admin-1",
        username: "root_admin",
        email: "admin@example.com",
        role: "admin",
        is_verified: true,
        is_active: true,
        created_at: null,
        verified_at: null,
      },
      {
        user_id: "user-2",
        username: "fin_user",
        email: "fin@example.com",
        role: "finance_analyst",
        is_verified: true,
        is_active: true,
        created_at: null,
        verified_at: null,
      },
    ]),
    fetchAdminTelemetry: jest.fn().mockResolvedValue({
      generated_at: "2026-12-05T10:00:00Z",
      user_summary: {
        total_users: 4,
        verified_users: 4,
        active_users: 4,
        active_sessions: 2,
        role_counts: { admin: 1, finance_analyst: 2, executive_viewer: 1 },
      },
      governance_summary: {
        pending_approvals: 1,
        total_approvals: 3,
        golden_examples_count: 10,
        chat_threads_count: 5,
        csv_exports_count: 2,
      },
      query_telemetry: {
        total_runs: 12,
        avg_execution_ms: 14.5,
        decision_breakdown: [{ decision: "allowed", count: 11, avg_ms: 14.1 }],
      },
      query_volume_bar_spec: {
        $schema: "https://vega.github.io/schema/vega-lite/v5.json",
        data: { values: [{ day: "2026-12-05", decision: "allowed", queries: 4 }] },
        mark: "bar",
      },
      overview: {
        kpi_cards: [{ label: "Settled USD", value: "$12,500.00" }],
        currency_totals: {},
        columns: ["currency", "gpv_minor"],
        rows: [],
        vega_lite_spec: null,
        starter_prompts: [],
        db_execution_ms: 9.8,
      },
      recent_audit_runs: [],
      recent_ingestion_runs: [],
      email_otp_status: {
        provider: "brevo",
        configured: true,
        sender_email: "security@example.com",
        app_env: "development",
      },
    }),
  };
});

describe("SSE Parser, Portal Isolation & Least-Disclosure UI", () => {
  beforeEach(() => jest.clearAllMocks());

  it("uses the same Executive currency and cohort days for chart and table", async () => {
    jest.mocked(fetchOverview).mockResolvedValueOnce({
      kpi_cards: [{ label: "Rows Returned", value: "4" }, { label: "Settled Txns", value: "12" }],
      currency_totals: { USD: { gpv_major: "1,753.00" }, JPY: { gpv_major: "123" } },
      columns: ["kpi_date", "currency", "merchant_tier", "minor_unit_exponent", "gpv_minor", "settled_txns"],
      rows: [
        { kpi_date: "2026-12-10", currency: "USD", merchant_tier: "smb", minor_unit_exponent: 2, gpv_minor: "75000", settled_txns: 4 },
        { kpi_date: "2026-12-09", currency: "USD", merchant_tier: "enterprise", minor_unit_exponent: 2, gpv_minor: "100000", settled_txns: 5 },
        { kpi_date: "2026-12-08", currency: "USD", merchant_tier: "smb", minor_unit_exponent: 2, gpv_minor: "300", settled_txns: 2 },
        { kpi_date: "2026-12-07", currency: "JPY", merchant_tier: "growth", minor_unit_exponent: 0, gpv_minor: "123", settled_txns: 1 },
      ],
      vega_lite_spec: null,
      starter_prompts: ["Compare eligible merchant cohorts."],
      db_execution_ms: 8,
    });
    render(<WorkspaceShell username="executive" role="executive_viewer" capabilities={{ canExportCsv: false, canReviewApprovals: false }} />);
    expect(await screen.findByRole("heading", { name: "Executive overview" })).toBeVisible();
    expect(screen.queryByRole("textbox", { name: "Ask a question" })).not.toBeInTheDocument();
    expect(screen.queryByText("Rows Returned")).not.toBeInTheDocument();

    const tier = await screen.findByRole("combobox", { name: "Merchant tier" });
    fireEvent.change(tier, { target: { value: "smb" } });
    const chartData = JSON.parse(screen.getByTestId("chart-values").textContent ?? "[]");
    const report = screen.getByRole("region", { name: "Daily settled volume" });
    fireEvent.click(within(report).getByRole("button", { name: "Table" }));
    const exactRows = [...within(report).getByRole("table").querySelectorAll("tbody tr")]
      .map((row) => [...row.querySelectorAll("td")].map((cell) => cell.textContent));
    expect(exactRows).toEqual([["2026-12-10", "4", "750.00", "USD"], ["2026-12-08", "2", "3.00", "USD"]]);
    expect(chartData.map(({ reportingDate, amount }: { reportingDate: string; amount: string }) => [reportingDate, amount]))
      .toEqual(exactRows.map(([date, , amount]) => [date, amount]));
    expect(within(report).queryByRole("textbox", { name: "Filter result rows" })).not.toBeInTheDocument();

    fireEvent.change(screen.getByRole("combobox", { name: "Preview currency" }), { target: { value: "JPY" } });
    expect(tier).toHaveValue("growth");
    expect(within(report).getByRole("cell", { name: "123" })).toBeInTheDocument();
    fireEvent.click(within(report).getByRole("button", { name: "Chart" }));
    expect(JSON.parse(screen.getByTestId("chart-values").textContent ?? "[]"))
      .toMatchObject([{ date: "2026-12-07", chartValue: 123 }]);

    fireEvent.click(screen.getByRole("button", { name: "Ask Copilot" }));
    expect(screen.getByRole("heading", { name: "Executive Copilot" })).toBeVisible();
    expect(screen.getByRole("textbox", { name: "Ask a question" })).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Overview" }));
    expect(screen.getByRole("combobox", { name: "Preview currency" })).toHaveValue("JPY");
  });

  it.each([
    ["not_configured", "The model is not configured for this synthetic workspace."],
    ["rate_limited", "The model reached its request limit. Try again later."],
    ["timeout", "The model timed out. Try again."],
    ["invalid_plan", "The model returned an invalid analysis plan. Try rephrasing your question."],
  ])("displays the model failure for %s and keeps the draft", async (code, reason) => {
    jest.mocked(fetchChatModels).mockResolvedValueOnce(["openai/gpt-oss-120b"]);
    jest.mocked(streamBiChat).mockImplementationOnce(async (_payload, emit) => {
      emit({ type: "data-safety-gate", data: { passed: false, level: "LLM_ROUTER", code, reason } });
      emit({ type: "finish", finishReason: "error" });
    });
    render(<WorkspaceShell username="finance" capabilities={{ canExportCsv: true, canReviewApprovals: false }} />);
    await screen.findByRole("option", { name: "GPT-OSS 120B" });
    const question = screen.getByRole("textbox", { name: "Ask a question" });
    fireEvent.change(question, { target: { value: "Show weekly settlements" } });
    fireEvent.click(screen.getByRole("button", { name: "Run analysis" }));
    expect(await screen.findByText(reason)).toBeInTheDocument();
    expect(screen.getByText("Analysis failed")).toBeInTheDocument();
    expect(screen.queryByText("Execution Guardrail Triggered")).not.toBeInTheDocument();
    expect(question).toHaveValue("Show weekly settlements");
  });

  it("opens Compliance on pending review and shows the receipt after the decision", async () => {
    const pending = {
      approval_id: "approval-1", thread_id: "thread-1", question_redacted: "Review disputed payments",
      sql_hash_sha256: "synthetic-fingerprint", explain_total_cost: 51000, explain_plan_rows: 4500,
      trigger_reason: "Estimated cost requires review", status: "pending" as const,
      created_at: "2026-12-05T10:00:00Z", decided_at: null, decision_reason: null, result_audit_id: null,
    };
    jest.mocked(fetchApprovals).mockResolvedValueOnce([pending]).mockResolvedValueOnce([{
      ...pending, status: "executed", decided_at: "2026-12-05T10:02:00Z", decision_reason: "Fixture verified",
      result_audit_id: "synthetic-receipt-1",
    }]);
    jest.mocked(decideApproval).mockResolvedValueOnce({ approval_id: "approval-1", status: "executed" });
    render(<WorkspaceShell username="reviewer" role="compliance_officer" capabilities={{ canExportCsv: true, canReviewApprovals: true }} />);
    expect(await screen.findByRole("heading", { name: "Compliance review" })).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "Review disputed payments" })).toBeInTheDocument();
    fireEvent.change(screen.getByRole("textbox", { name: "Audit note (optional)" }), { target: { value: "Fixture verified" } });
    fireEvent.click(screen.getByRole("button", { name: "Approve & Run" }));
    expect(decideApproval).toHaveBeenCalledWith("approval-1", { decision: "approve", reason: "Fixture verified" }, "/api/proxy");
    const history = await screen.findByRole("button", { name: "Recent decisions (1)" });
    fireEvent.click(history);
    fireEvent.click(screen.getByText("Review evidence"));
    await waitFor(() => expect(screen.getByText("synthetic-receipt-1")).toBeVisible());
  });

  it("keeps drafted questions available when the workspace has no model", async () => {
    render(<WorkspaceShell username="finance" capabilities={{ canExportCsv: true, canReviewApprovals: false }} />);
    expect(await screen.findByRole("option", { name: "No model enabled" })).toBeInTheDocument();
    const question = screen.getByRole("textbox", { name: "Ask a question" });
    fireEvent.change(question, { target: { value: "Show weekly settlements" } });
    expect(question).toHaveValue("Show weekly settlements");
    expect(screen.getByRole("button", { name: "Run analysis" })).toBeDisabled();
  });

  it("uses the selected workspace model for each query and restores a failed draft", async () => {
    jest.mocked(fetchChatModels).mockResolvedValueOnce(["openai/gpt-oss-120b", "openai/gpt-oss-20b"]);
    jest.mocked(streamBiChat).mockImplementationOnce(async (_payload, emit) => {
      emit({ type: "finish", finishReason: "stop" });
    }).mockRejectedValueOnce(new Error("test connection failure"));
    render(<WorkspaceShell username="finance" capabilities={{ canExportCsv: true, canReviewApprovals: false }} />);

    const model = await screen.findByRole("combobox", { name: "Planning model" });
    const question = screen.getByRole("textbox", { name: "Ask a question" });
    const run = screen.getByRole("button", { name: "Run analysis" });
    await waitFor(() => expect(model).toHaveValue("openai/gpt-oss-120b"));
    fireEvent.change(model, { target: { value: "openai/gpt-oss-20b" } });
    fireEvent.change(question, { target: { value: "Show weekly settlements" } });
    fireEvent.click(run);
    await waitFor(() => expect(model).toBeEnabled());
    fireEvent.change(model, { target: { value: "openai/gpt-oss-120b" } });
    fireEvent.change(question, { target: { value: "Show the latest week" } });
    fireEvent.click(run);
    await waitFor(() => expect(question).toHaveValue("Show the latest week"));
    expect(jest.mocked(streamBiChat).mock.calls.map(([payload]) => payload)).toEqual([
      { question: "Show weekly settlements", model_id: "openai/gpt-oss-20b" },
      { question: "Show the latest week", model_id: "openai/gpt-oss-120b" },
    ]);
  });

  it("clears the model context while retaining the conversation", async () => {
    const thread = {
      thread_id: "thread-1", title: "Synthetic settlements",
      active_artifact: { metric: "Settled GPV", date_range: "Last 30 days", currency: "USD" },
      created_at: "2026-12-05T10:00:00Z", updated_at: "2026-12-05T10:00:00Z",
    };
    jest.mocked(fetchThreads).mockResolvedValueOnce([thread]);
    jest.mocked(fetchThreadDetail).mockResolvedValueOnce({
      ...thread, context_generation: 0,
      messages: [{
        message_id: "m1", role: "user", content: "Show historical settlements",
        status: "completed", artifact: {}, audit_id: null, created_at: thread.created_at,
      }],
    });
    jest.mocked(resetContext).mockResolvedValueOnce({ thread_id: thread.thread_id, context_generation: 1 });

    render(<WorkspaceShell username="finance" capabilities={{ canExportCsv: true, canReviewApprovals: false }} />);
    fireEvent.click(await screen.findByRole("button", { name: thread.title }));
    expect(await screen.findByText("Active context")).toBeInTheDocument();
    expect(screen.getByText(/settled gpv.*usd/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Reset context" }));
    expect(await screen.findByText(/analysis context cleared/i)).toBeInTheDocument();
    expect(screen.queryByText("Active context")).not.toBeInTheDocument();
    expect(screen.getByText("Show historical settlements")).toBeInTheDocument();
    expect(resetContext).toHaveBeenCalledWith("thread-1", "/api/proxy");
  });

  it("isolates admin vs user portal cookies strictly at the BFF proxy", () => {
    const combined =
      "access_token=u1; refresh_token=r1; admin_access_token=a1; admin_refresh_token=ar1";
    expect(filterCookiesForPortal(combined, "user")).toBe("access_token=u1; refresh_token=r1");
    expect(filterCookiesForPortal(combined, "admin")).toBe(
      "admin_access_token=a1; admin_refresh_token=ar1",
    );
  });

  it("parses SSE v1 frames while skipping : ping keepalives and stopping at [DONE]", async () => {
    const encoder = new TextEncoder();
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(encoder.encode(": ping\n\n"));
        controller.enqueue(
          encoder.encode(
            'data: {"type":"data-stage-status","data":{"stage":"screening","label":"Screening"}}\n\n',
          ),
        );
        controller.enqueue(
          encoder.encode('data: {"type":"text-delta","id":"t1","delta":"Hello "}\n\n'),
        );
        controller.enqueue(encoder.encode("data: [DONE]\n\n"));
        controller.close();
      },
    });

    const events: ParsedSseEvent[] = [];
    await parseSseStream(stream as unknown as globalThis.ReadableStream<Uint8Array>, (e) =>
      events.push(e),
    );
    expect(events).toHaveLength(2);
    expect(events[0].type).toBe("data-stage-status");
    expect(events[1].type).toBe("text-delta");
  });

  it("never renders unauthorized tabs, role badges, or CSV lock hints for restricted sessions", async () => {
    render(
      <WorkspaceShell
        username="exec_user"
        capabilities={{ canExportCsv: false, canReviewApprovals: false }}
      />,
    );

    expect(await screen.findByRole("heading", { name: "Financial overview" })).toBeInTheDocument();
    expect(screen.queryByText("Review Queue")).not.toBeInTheDocument();
    expect(screen.queryByText("Team Access")).not.toBeInTheDocument();
    expect(screen.queryByText(/executive_viewer/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/compliance_officer/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/bi_exec_role/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/CSV/i)).not.toBeInTheDocument();
  });

  it("renders Executive Command Overview telemetry cards and live Bento links", async () => {
    render(<AdminOverviewConsole />);

    expect(await screen.findByText("Executive Command Center")).toBeInTheDocument();
    expect(await screen.findByText(/2 live sessions/i)).toBeInTheDocument();
    expect(screen.getByText(/Ask Admin Copilot/i)).toBeInTheDocument();
  });

  it("keeps successful metrics on screen while refreshing and after a failure", async () => {
    render(<AdminOverviewConsole />);
    expect(await screen.findByText(/2 live sessions/i)).toBeInTheDocument();
    let rejectRefresh!: (failure: Error) => void;
    jest.mocked(fetchAdminTelemetry).mockImplementationOnce(() => new Promise((_resolve, reject) => { rejectRefresh = reject; }));
    const refresh = screen.getByRole("button", { name: "Refresh" });
    fireEvent.click(refresh);
    expect(refresh).toBeDisabled();
    expect(screen.getByText(/2 live sessions/i)).toBeInTheDocument();
    rejectRefresh(new Error("Telemetry unavailable"));
    expect(await screen.findByText(/Showing last successful data/i)).toBeInTheDocument();
    expect(refresh).not.toBeDisabled();
  });

  it.each([
    ["console", "", /shown in the interactive development terminal/i],
    ["gmail_api", "sender@example.test", /provider accepted.*check the inbox/i],
  ])("reports what the %s verification email test actually did", async (provider, sender, result) => {
    const telemetry = await fetchAdminTelemetry();
    jest.mocked(fetchAdminTelemetry).mockResolvedValueOnce({
      ...telemetry,
      email_otp_status: { ...telemetry.email_otp_status, provider, sender_email: sender },
    });
    jest.mocked(sendAdminTestOtp).mockResolvedValueOnce({
      status: "sent", provider, recipient: "admin@example.test", receipt: "test-receipt",
    });
    render(<GovernanceAuditPanel defaultEmail="admin@example.test" />);
    expect(screen.getByRole("textbox", { name: "Test recipient" })).toHaveValue("admin@example.test");
    const send = screen.getByRole("button", { name: "Send test code" });
    await waitFor(() => expect(send).toBeEnabled());
    fireEvent.click(send);
    // The panel can render its text before its entrance animation becomes visible.
    await waitFor(() => expect(screen.getByText(result).closest('[role="status"]')).toBeVisible());
    expect(sendAdminTestOtp).toHaveBeenCalledWith("admin@example.test");
  });

  it("shows what is missing for Gmail and disables the test send", async () => {
    const telemetry = await fetchAdminTelemetry();
    jest.mocked(fetchAdminTelemetry).mockResolvedValueOnce({
      ...telemetry,
      email_otp_status: { ...telemetry.email_otp_status, provider: "gmail_api", configured: false, sender_email: "" },
    });
    render(<GovernanceAuditPanel defaultEmail="admin@example.test" />);
    await waitFor(() => expect(screen.getByText(/set the Gmail sender address/i)).toBeVisible());
    expect(screen.getByRole("button", { name: "Send test code" })).toBeDisabled();
    expect(sendAdminTestOtp).not.toHaveBeenCalled();
  });

  it("requires explicit confirmation before changing a peer role", async () => {
    render(<AdminUsersConsole adminUserId="admin-1" />);

    expect(await screen.findByText("Team Access Directory")).toBeInTheDocument();
    expect(screen.getByText("User-Wise BI Dashboards")).toBeInTheDocument();
    const peerControl = await screen.findByRole("button", { name: "Change role for fin_user" });
    expect(screen.queryByRole("button", { name: "Change role for root_admin" })).not.toBeInTheDocument();
    fireEvent.click(peerControl);
    expect(screen.getByRole("dialog", { name: "Change workspace role" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("radio", { name: /Compliance Officer/i }));
    const send = screen.getByRole("button", { name: "Send verification code" });
    expect(send).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Current admin password"), { target: { value: "example test password" } });
    fireEvent.click(send);
    expect(requestAdminRoleApproval).toHaveBeenCalledWith("user-2", "compliance_officer", "finance_analyst", "example test password");
    const apply = await screen.findByRole("button", { name: "Verify and apply" });
    expect(apply).toBeDisabled();
    expect(updateAdminUserRole).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("Verification code"), { target: { value: "123456" } });
    expect(apply).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Retype APPROVE to confirm"), { target: { value: "approve" } });
    expect(apply).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Retype APPROVE to confirm"), { target: { value: "APPROVE" } });
    fireEvent.click(apply);
    await waitFor(() => expect(updateAdminUserRole).toHaveBeenCalledWith("user-2", "challenge-1", "123456", "APPROVE"));
    expect(await screen.findByRole("button", { name: "Change role for fin_user" })).toHaveTextContent("Compliance Officer");
  });

  it("toggles password visibility without submitting the form or losing the value", () => {
    const submit = jest.fn();
    render(<form onSubmit={submit}><label htmlFor="password-test">Password</label>
      <PasswordField id="password-test" defaultValue="test password" autoComplete="current-password" /></form>);
    const password = screen.getByLabelText("Password", { selector: "input" });
    expect(password).toHaveAttribute("type", "password");
    fireEvent.click(screen.getByRole("button", { name: "Show password" }));
    expect(password).toHaveAttribute("type", "text");
    expect(password).toHaveValue("test password");
    fireEvent.click(screen.getByRole("button", { name: "Hide password" }));
    expect(password).toHaveAttribute("type", "password");
    expect(submit).not.toHaveBeenCalled();
  });

  it("omits CSV export completely from ProvenanceDrawer when canExportCsv is false", () => {
    render(
      <ProvenanceDrawer
        canExportCsv={false}
        onClose={jest.fn()}
        provenance={{
          thread_id: "t1",
          audit_id: "a1",
          sql_hash_sha256: "abc123",
          plain_english_sql: "Read-only analysis completed across [Executive KPI Cohorts].",
          db_execution_ms: 9.5,
          row_count: 5,
          can_export_csv: false,
        }}
      />,
    );

    expect(screen.getByRole("dialog", { name: "Execution receipt" })).toBeInTheDocument();
    expect(screen.queryByText(/CSV/i)).not.toBeInTheDocument();
  });
});
