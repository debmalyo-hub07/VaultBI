import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { GovernanceAuditPanel } from "@/components/admin/GovernanceAuditPanel";
import { UserDashboardInspector } from "@/components/admin/UserDashboardInspector";
import { ReviewQueuePanel } from "@/components/governance/ReviewQueuePanel";
import { TeamAccessPanel } from "@/components/governance/TeamAccessPanel";
import { address, button, bodies, fill, pass, queue, reply, response } from "./auth-fixtures";

jest.mock("@/components/copilot/VegaChartCard", () => ({ VegaChartCard: () => null }));

const iso = "2025-01-01T00:00:00Z";
const approvals = "/api/proxy/chat/approvals";
const item = {
  approval_id: "a", question_redacted: "Check USD", sql_hash_sha256: "fingerprint",
  explain_total_cost: 99, explain_plan_rows: 400, trigger_reason: "High cost",
  created_at: iso, status: "pending",
};

async function review() {
  const counts = jest.fn();
  reply(approvals, { approvals: [item] });
  render(<ReviewQueuePanel complianceWorkspace onPendingCountChange={counts} />);
  await screen.findByText(item.question_redacted);
  expect(counts).toHaveBeenCalledWith(1);
  return counts;
}

test.each([
  ["approve", "executed", /result is available/],
  ["reject", "rejected", /rejection was recorded/],
  ["approve", "expired", /request expired/],
] as const)("%s outcome %s refreshes counts and history", async (decision, status, notice) => {
  const counts = await review();
  expect(screen.getByLabelText(/Audit note/)).toHaveAttribute("maxlength", "500");
  fill(/Audit note/, "Reviewed");
  reply(approvals + "/a", { status });
  reply(approvals, { approvals: [{ ...item, status, decision_reason: "Reviewed" }] });
  fireEvent.click(button(decision === "reject" ? "Reject" : "Approve & Run"));
  await screen.findByText(notice);
  await waitFor(() => expect(counts).toHaveBeenLastCalledWith(0));
  expect(bodies(approvals + "/a")).toEqual([{ decision, reason: "Reviewed" }]);
  expect(screen.queryByText(item.question_redacted)).toBeNull();
  fireEvent.click(button(/Recent decisions/));
  await screen.findByText(item.question_redacted);
  expect(screen.getByText("Reviewed")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Reject" })).toBeNull();
});

test("pending submission locks both decisions and the note", async () => {
  await review();
  let finish!: (value: unknown) => void;
  queue(approvals + "/a", () => new Promise(resolve => { finish = resolve; }));
  fireEvent.click(button("Reject"));
  expect(button("Approve & Run")).toBeDisabled();
  expect(screen.getByLabelText(/Audit note/)).toBeDisabled();
  fireEvent.click(button("Approve & Run"));
  await act(async () => finish(response({ detail: "Try again" }, 503)));
  await screen.findByText("Try again");
  expect(bodies(approvals + "/a")).toHaveLength(1);
  expect(button("Reject")).toBeEnabled();
});

test.each([401, 403, 409, 410])("decision error %i reloads the queue", async status => {
  const counts = await review();
  reply(approvals + "/a", { detail: "Decision unavailable" }, status);
  reply(approvals, { approvals: [] });
  fireEvent.click(button("Reject"));
  await screen.findByText(/No analyses are waiting/);
  expect(counts).toHaveBeenLastCalledWith(0);
  expect(screen.queryByText(item.question_redacted)).toBeNull();
});

test("failed refresh locks cached rows, revoked access removes them", async () => {
  const counts = await review();
  reply(approvals, { detail: "Retry" }, 503);
  fireEvent.click(button("Refresh"));
  await screen.findByText(/Refresh before deciding/);
  expect(button("Reject")).toBeDisabled();
  expect(button("Approve & Run")).toBeDisabled();
  expect(screen.getByLabelText(/Audit note/)).toBeDisabled();
  reply(approvals, { detail: "Denied" }, 403);
  fireEvent.click(button("Refresh"));
  await waitFor(() => expect(counts).toHaveBeenLastCalledWith(0));
  expect(screen.queryByText(item.question_redacted)).toBeNull();
});

const admin = "/api/admin/admin";
const telemetry = admin + "/telemetry";
const testOtp = admin + "/otp/test";
function audit(configured = true) {
  reply("/api/admin/chat/approvals", { approvals: [] });
  reply(telemetry, {
    email_otp_status: { provider: "brevo", configured, sender_email: address },
    recent_audit_runs: [{ audit_id: "a", username: "Analyst", user_role: "finance_analyst",
      question_redacted: "Redacted query", gate_decision: "blocked", row_count: 0, execution_ms: null }],
  });
  render(<GovernanceAuditPanel defaultEmail={address} />);
  return screen.findByText("Redacted query");
}

test("provider acceptance clears on recipient edit and stale audit disappears on denial", async () => {
  await audit();
  reply(testOtp, { provider: "brevo", recipient: address });
  fireEvent.click(button("Send test code"));
  await screen.findByText(/provider accepted/);
  expect(bodies(testOtp)).toEqual([{ to_email: address }]);
  fill(/Test recipient/, "other@example.test");
  expect(screen.queryByText(/provider accepted/)).toBeNull();
  reply(telemetry, { detail: "Denied" }, 403);
  fireEvent.click(button("Refresh email status"));
  await screen.findByText(/Could not load email status/);
  expect(screen.queryByText("Redacted query")).toBeNull();
  expect(button("Send test code")).toBeDisabled();
});

test("empty audit history explains why the table has no entries", async () => {
  reply("/api/admin/chat/approvals", { approvals: [] });
  reply(telemetry, { recent_audit_runs: [], email_otp_status: { configured: false, provider: "console" } });
  render(<GovernanceAuditPanel defaultEmail={address} />);
  expect(await screen.findByRole("cell", { name: /No recent queries/ })).toHaveAttribute("colspan", "4");
});

test("unconfigured mail cannot dispatch a code", async () => {
  await audit(false);
  expect(button("Send test code")).toBeDisabled();
});

test("delivery errors reset when recipient changes", async () => {
  await audit();
  reply(testOtp, { detail: "Unavailable" }, 503);
  fireEvent.click(button("Send test code"));
  await screen.findByText("Unavailable");
  fill(/Test recipient/, "");
  expect(screen.queryByText("Unavailable")).toBeNull();
  expect(button("Send test code")).toBeDisabled();
});

const directory = admin + "/users";
const user = {
  user_id: "u", username: "Analyst", email: address, role: "finance_analyst" as const,
  is_verified: true, is_active: true, created_at: iso, verified_at: iso,
};
const other = { ...user, user_id: "b", username: "Second", email: "second@example.test" };
const users = [user, other];
const rolePath = directory + "/u/role";

test("workspace approval requires confirmation and refreshes access from the server", async () => {
  const pending = { ...user, role: "executive_viewer", membership: "pending", membership_revision: 4 };
  reply(directory, { users: [pending] });
  render(<TeamAccessPanel onInspectUser={jest.fn()} />);
  await screen.findByText("Awaiting approval");
  expect(button("Change role for Analyst")).toBeDisabled();
  expect(button("View Dashboard")).toBeDisabled();
  fireEvent.click(button("approve membership for Analyst"));
  fill("Reason for the audit log", "Verified member");
  fill("Your current password", pass);
  const path = directory + "/u/membership";
  reply(path, { membership: "approved" });
  reply(directory, { users: [{ ...pending, membership: "approved", membership_revision: 5 }] });
  fireEvent.click(button("Confirm change"));
  await screen.findByText("Active");
  expect(bodies(path)).toEqual([{ action: "approve", revision: 4, reason: "Verified member", password: pass }]);
  expect(button("Change role for Analyst")).toBeEnabled();
  expect(button("suspend membership for Analyst")).toBeEnabled();
  expect(screen.getByRole("status")).toHaveFocus();
});

test("a stale membership decision clears the password and keeps the directory unchanged", async () => {
  reply(directory, { users: [{ ...user, membership: "suspended", membership_revision: 1 }] });
  render(<TeamAccessPanel />);
  fireEvent.click(await screen.findByRole("button", { name: "restore membership for Analyst" }));
  fill("Reason for the audit log", "Reviewed");
  fill("Your current password", pass);
  reply(directory + "/u/membership", { detail: "Refresh the directory" }, 409);
  fireEvent.click(button("Confirm change"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Refresh the directory");
  expect(screen.getByLabelText("Your current password")).toHaveValue("");
  fireEvent.click(button("Cancel"));
  expect(button("restore membership for Analyst")).toHaveFocus();
  expect(button("Change role for Analyst")).toBeDisabled();
});

async function team() {
  const loaded = jest.fn();
  reply(directory, { users });
  render(<TeamAccessPanel currentAdminUserId="b" onUsersLoaded={loaded} />);
  await screen.findByText("Analyst");
  return loaded;
}

test("directory clears its local and parent lists on failed refresh", async () => {
  const loaded = await team();
  expect(button("Change role for Second")).toBeDisabled();
  reply(directory, { detail: "Denied" }, 403);
  fireEvent.click(button("Refresh"));
  await screen.findByRole("alert");
  expect(screen.queryByText("Analyst")).toBeNull();
  expect(loaded).toHaveBeenLastCalledWith([]);
});

async function challenge() {
  const loaded = await team();
  fireEvent.click(button("Change role for Analyst"));
  expect(screen.queryByRole("radio", { name: /Administrator/ })).toBeNull();
  fireEvent.click(screen.getByRole("radio", { name: /Compliance Officer/i }));
  fill("Current admin password", pass);
  reply(rolePath + "/approval", { challenge_id: "c", delivery: "email", expires_at: iso });
  fireEvent.click(button("Send verification code"));
  await screen.findByLabelText("Verification code");
  expect(bodies(rolePath + "/approval")).toEqual([{ expected_role: user.role, role: "compliance_officer", password: pass }]);
  fill("Verification code", "123456");
  expect(button("Verify and apply")).toBeDisabled();
  fill(/Retype/, "APPROVE");
  return loaded;
}

test("expired role challenge returns to password step with no saved password", async () => {
  await challenge();
  reply(rolePath, { detail: "Expired" }, 410);
  fireEvent.click(button("Verify and apply"));
  expect(await screen.findByLabelText("Current admin password")).toHaveValue("");
  expect(button("Send verification code")).toBeDisabled();
});

test("only a confirmed role update changes the directory", async () => {
  const loaded = await challenge();
  reply(rolePath, { status: "ok" });
  fireEvent.click(button("Verify and apply"));
  await screen.findByText("Role changed. The user’s new workspace will load when they sign in again.");
  expect(bodies(rolePath)).toEqual([{ challenge_id: "c", code: "123456", confirmation: "APPROVE" }]);
  expect(loaded).toHaveBeenLastCalledWith([{ ...user, role: "compliance_officer" }, other]);
});

function dashboard(account: typeof user) {
  return {
    user: { ...account, active_session_count: 1 },
    capability: { role: account.role, db_role: "finance", allowed_views: [], can_export_csv: true },
    overview: { db_execution_ms: 4, kpi_cards: [], rows: [] }, recent_threads: [], recent_audit_runs: [],
  };
}
const select = jest.fn();
const inspector = (id: string) => <UserDashboardInspector users={users} selectedUserId={id} onSelectUser={select} />;

test("failed switch never displays previous account information", async () => {
  reply(directory + "/u/dashboard", dashboard(user));
  const { rerender } = render(inspector("u"));
  await screen.findByText(address);
  reply(directory + "/b/dashboard", { detail: "Denied" }, 403);
  rerender(inspector("b"));
  await screen.findByRole("alert");
  expect(screen.queryByText(address)).toBeNull();
});

test("late first request cannot overwrite the selected account", async () => {
  let finish!: (value: unknown) => void;
  queue(directory + "/u/dashboard", () => new Promise(resolve => { finish = resolve; }));
  const { rerender } = render(inspector("u"));
  reply(directory + "/b/dashboard", dashboard(other));
  rerender(inspector("b"));
  await screen.findByText(other.email);
  await act(async () => finish(response(dashboard(user))));
  expect(screen.getByText(other.email)).toBeInTheDocument();
  expect(screen.queryByText(address)).toBeNull();
});

test("mismatched dashboard response is rejected", async () => {
  reply(directory + "/u/dashboard", dashboard(other));
  render(inspector("u"));
  await screen.findByRole("alert");
  expect(screen.queryByText(other.email)).toBeNull();
});
