import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ReadableStream } from "node:stream/web";
import { WorkspaceShell } from "@/components/layout/WorkspaceShell";
import { bodies, button, fill, queue, reply, request, response } from "./auth-fixtures";

jest.mock("next/navigation", () => ({ useRouter: () => ({}), usePathname: () => "/admin" }));
jest.mock("@/components/copilot/VegaChartCard", () => ({ VegaChartCard: () => null }));

const base = "/api/admin/chat/";
const list = base + "threads";
const stream = base + "stream";
const model = "test-planner";
const threads = [{ thread_id: "a", title: "First" }, { thread_id: "b", title: "Second" }];
const overview = { rows: [], columns: [], kpi_cards: [], starter_prompts: [], currency_totals: {}, db_execution_ms: 1 };
const finish = { type: "finish", thread_id: "a", finishReason: "stop" };
const text = (delta: string) => ({ type: "text-delta", id: "m", delta });
const context = (generation: number, metric: string, thread_id = "a") =>
  ({ type: "data-context", data: { generation, thread_id, context: { metric } } });
const receipt = { audit_id: "run/1", plain_english_sql: "Daily totals", sql_hash_sha256: "hash",
  can_export_csv: true, row_count: 1, db_execution_ms: 5, thread_id: "a" };

function detail(thread_id = "a", status = "completed", artifact = {}) {
  return { thread_id, context_generation: 2, active_artifact: { metric: "Volume", currency: "USD" },
    messages: [{ message_id: "m", role: "assistant", content: "History " + thread_id, status, artifact }] };
}

function events(...frames: unknown[]) {
  const bytes = new TextEncoder().encode(frames.map(frame => "data: " + JSON.stringify(frame) + "\r\n").join(""));
  return { ok: true, body: new ReadableStream({
    start(controller) {
      for (let i = 0; i < bytes.length; i += 7) controller.enqueue(bytes.slice(i, i + 7));
      controller.close();
    },
  }) };
}

function send(...frames: unknown[]) {
  queue(stream, async () => events(...frames));
  reply(list, { threads });
  fill("Ask a question", "  Show USD  ");
  fireEvent.click(button("Run analysis"));
}

async function workspace() {
  reply(base + "overview", overview);
  reply(list, { threads });
  reply(base + "models", { models: [model] });
  const result = render(<WorkspaceShell embedded username="Test" role="admin" apiBase="/api/admin"
    capabilities={{ canReviewApprovals: false, canExportCsv: true }} />);
  await screen.findByRole("button", { name: "First" });
  return result;
}

async function restore() {
  await workspace();
  reply(list + "/a", detail());
  fireEvent.click(button("First"));
  await screen.findByText("History a");
}

test("new conversation assembles streamed narration, attaches receipt and binds follow-up", async () => {
  await workspace();
  send(text("Total "), text("€42"), { type: "data-provenance", data: receipt }, finish, text("ignored"));
  await screen.findByText("Total €42");
  expect(screen.getByText("Verified in 5 ms")).toBeInTheDocument();
  expect(bodies(stream)).toEqual([{ question: "Show USD", model_id: model }]);
  fireEvent.click(button("View receipt"));
  expect(screen.getByText("Daily totals")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: /Download audited CSV/ })).toHaveAttribute("href", base + "runs/run%2F1/export.csv");
  fireEvent.click(button("New Analysis"));
  expect(screen.queryByText("Daily totals")).toBeNull();
  expect(screen.queryByText("Total €42")).toBeNull();
  expect(screen.queryByRole("button", { name: "Reset context" })).toBeNull();
});

test("older and unrelated context events cannot change the restored conversation", async () => {
  await restore();
  send(context(3, "New metric"), context(2, "Stale"), context(4, "Unrelated", "b"), text("Done"), finish);
  await screen.findByText("Done");
  expect(screen.getByText(/New metric/)).toBeInTheDocument();
  expect(bodies(stream)[0].thread_id).toBe("a");
});

test("reset preserves history and rejects pre-reset context on follow-up", async () => {
  await restore();
  reply(list + "/a/reset-context", { thread_id: "a", context_generation: 3 });
  fireEvent.click(button("Reset context"));
  await screen.findByText(/Analysis context cleared/);
  send(context(2, "Old"), text("Complete"), finish);
  await screen.findByText("Complete");
  expect(screen.queryByText("Active context")).toBeNull();
  expect(screen.getByText("History a")).toBeInTheDocument();
});

test.each([[409, {}], [200, { thread_id: "b", context_generation: 4 }], [200, { thread_id: "a", context_generation: 1 }]] as const)(
  "failed or inconsistent reset %i %j keeps the active metric", async (status, payload) => {
    await restore();
    reply(list + "/a/reset-context", payload, status);
    fireEvent.click(button("Reset context"));
    await screen.findByText(/Unable to reset/);
    expect(screen.getByText(/Volume.*USD/)).toBeInTheDocument();
  });

test.each([403, 200])("failed or mismatched history %i detaches the target from the next submission", async status => {
  await restore();
  reply(list + "/b", detail("a"), status);
  fireEvent.click(button("Second"));
  await screen.findByText(/Unable to load this conversation/);
  expect(screen.queryByText("History a")).toBeNull();
  send(context(0, "Fresh"), text("New answer"), finish);
  await screen.findByText("New answer");
  expect(bodies(stream)[0]).not.toHaveProperty("thread_id");
  expect(screen.getByText(/Fresh/)).toBeInTheDocument();
});

test("a late history response cannot replace a newer selection", async () => {
  await workspace();
  let resolve!: (value: unknown) => void;
  queue(list + "/a", () => new Promise(done => { resolve = done; }));
  fireEvent.click(button("First"));
  expect(screen.getByLabelText("Ask a question")).toBeDisabled();
  reply(list + "/b", detail("b"));
  fireEvent.click(button("Second"));
  await screen.findByText("History b");
  await act(async () => resolve(response(detail())));
  expect(screen.queryByText("History a")).toBeNull();
  expect(screen.getByText("History b")).toBeInTheDocument();
});

test("a late list refresh cannot remove a newer conversation", async () => {
  await workspace();
  let resolve!: (value: unknown) => void;
  queue(list, () => new Promise(done => { resolve = done; }));
  queue(stream, async () => events(text("One"), finish));
  fill("Ask a question", "First request");
  fireEvent.click(button("Run analysis"));
  await screen.findByText("One");
  reply(list, { threads: [{ thread_id: "a", title: "Latest" }] });
  send(text("Two"), finish);
  await screen.findByText("Latest");
  await act(async () => resolve(response({ threads })));
  expect(button("Latest")).toBeInTheDocument();
});

test("saved guardrail explanation survives history restoration without a live event", async () => {
  await workspace();
  reply(list + "/a", detail("a", "blocked"));
  fireEvent.click(button("First"));
  await screen.findByText("Execution Guardrail Triggered");
  expect(screen.getByText("History a")).toBeInTheDocument();
});

test("blocked response hides inconsistent result data and never shows verified", async () => {
  await workspace();
  send({ type: "data-safety-gate", data: { passed: false, level: "SQL", reason: "Outside scope" } },
    { type: "data-visualization", data: { columns: ["value"], rows: [{ value: "Hidden" }], kpi_cards: [{ label: "Private", value: "Hidden" }] } }, finish);
  await screen.findByText("Outside scope");
  expect(screen.queryByText("Hidden")).toBeNull();
  expect(screen.queryByText(/Verified/)).toBeNull();
});

test("clarification chip submits once in the same thread", async () => {
  await workspace();
  send({ type: "data-clarification", data: { question: "Which currency?", clarification_chips: ["Use USD"], thread_id: "a" } }, finish);
  const chip = await screen.findByRole("button", { name: "Use USD" });
  queue(stream, async () => events(text("Resolved"), finish));
  reply(list, { threads });
  fireEvent.click(chip);
  await screen.findByText("Resolved");
  expect(chip).toBeDisabled();
  expect(bodies(stream)[1]).toMatchObject({ thread_id: "a", question: "Use USD" });
});

test("review pause displays reason and a shortened fingerprint", async () => {
  await workspace();
  send({ type: "data-hitl-approval", data: { status: "pending", thread_id: "a", approval_id: "review",
    explain_total_cost: 55, trigger_reason: "Needs a reviewer", sql_hash_sha256: "0123456789abcdefEXTRA" } }, finish);
  await screen.findByText("Governance review pending");
  expect(screen.getByText("Needs a reviewer")).toBeInTheDocument();
  expect(screen.getByText(/Reference Hash/)).not.toHaveTextContent("EXTRA");
});

test("error followed by a normal finish still retains the draft", async () => {
  await workspace();
  send({ type: "error", errorText: "No response" }, finish);
  await screen.findByText("Analysis failed");
  expect(screen.getByLabelText("Ask a question")).toHaveValue("  Show USD  ");
});

test("truncated stream keeps partial text and permits retry", async () => {
  await workspace();
  send(text("Partial answer"));
  await screen.findByText("Analysis interrupted");
  expect(screen.getByText("Partial answer")).toBeInTheDocument();
  send(text("Complete answer"), finish);
  await screen.findByText("Complete answer");
  expect(screen.getByLabelText("Ask a question")).toHaveValue("");
});

test("in-flight submit is locked and unmount aborts the request", async () => {
  const { unmount } = await workspace();
  queue(stream, () => new Promise(() => {}));
  fill("Ask a question", "First request");
  fireEvent.click(button("Run analysis"));
  expect(screen.getByLabelText("Ask a question")).toBeDisabled();
  fireEvent.submit(screen.getByLabelText("Ask a question").closest("form")!);
  expect(bodies(stream)).toHaveLength(1);
  const signal = request.mock.calls.find(([url]) => url === stream)![1].signal;
  unmount();
  expect(signal.aborted).toBe(true);
});

test("model list retry preserves the current draft", async () => {
  reply(base + "models", {}, 503);
  await workspace();
  fill("Ask a question", "Unsent");
  expect(button("Run analysis")).toBeDisabled();
  fireEvent.click(button("Retry models"));
  await waitFor(() => expect(button("Run analysis")).toBeEnabled());
  expect(screen.getByLabelText("Ask a question")).toHaveValue("Unsent");
});
