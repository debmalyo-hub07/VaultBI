import { act, fireEvent, render, screen } from "@testing-library/react";
import { ModelStudioPanel } from "@/components/admin/ModelStudioPanel";
import { StudioSources } from "@/components/admin/StudioSources";
import { StudioCoaching } from "@/components/admin/StudioCoaching";
import { button, fill, reply, queue, response, request, bodies } from "./auth-fixtures";

const root = "/api/admin/admin/model";
const examples = root + "/golden-sql";
const sources = root + "/sources";
const guide = root + "/guidance";
const memory = root + "/memory";
const check = root + "/provider-check";
const view = "bi_views.v_bi_txn_summary";
const fixture = {
  id: "f", name: "Week", view, question: "How much?", matching_terms: "week",
  instruction: "Use USD", template: "SELECT currency", expected_minor: 10000,
  date_range: "Nov 2–8", currency: "USD", allowed_roles: ["admin", "finance_analyst"],
};
const example = {
  example_id: "e", slug: "weekly", title: "Weekly volume", allowed_roles: ["admin"],
  is_builtin: false, sql_template: fixture.template, target_view: view, question_pattern: "volume",
};
const health = { provider: "groq", state: "verified", configured: true, model: "synthetic" };
const iso = "2025-11-10T00:00:00Z";
const thread = {
  thread_id: "t", user_role: "finance_analyst", turn_count: 4, context_generation: 2,
  latest_status: "hitl_pending", created_at: iso, updated_at: iso,
};

function coaching(records: unknown[] = []) {
  reply(guide, { fixtures: [fixture], guidance: records });
  reply(sources, { sources: [] });
}

async function open(tab: RegExp, configured = true) {
  coaching();
  reply(memory, { threads: [thread] });
  reply(examples, { examples: [example] });
  reply(root + "/capabilities", {
    llm_runtime: { health: configured ? health : { ...health, configured, state: "not_configured" },
      timeout_seconds: 12, max_explain_cost: 50000, max_plan_rows: 25000,
      statement_timeout_ms: 8000, max_query_rows: 500 },
    roles: [{ role: "finance_analyst", db_role: "finance", description: "Finance", allowed_views: [view] }],
    semantic_catalog: [{ view_name: view, date_column: "posted_at", description: "Transactions", columns: ["currency"] }],
  });
  render(<ModelStudioPanel />);
  await screen.findByText("Save draft");
  fireEvent.click(button(tab));
}

test("context failure is isolated and retry loads only context", async () => {
  reply(memory, { detail: "Context unavailable" }, 503);
  await open(/Planning Examples/);
  await screen.findByText(example.title);
  expect(screen.queryByRole("alert")).toBeNull();
  fireEvent.click(button(/Context Metadata/));
  await screen.findByText("Context unavailable");
  fireEvent.click(button("Refresh"));
  await screen.findByText("hitl pending");
  expect(request.mock.calls.filter(([url]) => url === examples)).toHaveLength(1);
});

test("latest search wins when the prior request finishes last", async () => {
  await open(/Planning Examples/);
  const search = await screen.findByLabelText("Search planning examples");
  let finish!: (value: unknown) => void;
  queue(examples + "?q=old", () => new Promise(resolve => { finish = resolve; }));
  reply(examples + "?q=USD%20%26%20EUR", { examples: [{ ...example, title: "Current" }] });
  for (const value of ["old", "USD & EUR"]) {
    fireEvent.change(search, { target: { value } });
    fireEvent.keyDown(search, { key: "Enter" });
  }
  await screen.findByText("Current");
  await act(async () => finish(response({ examples: [example] })));
  expect(screen.queryByText(example.title)).toBeNull();
  expect(screen.getByText("Current")).toBeInTheDocument();
});

test("custom examples can be removed but built-ins stay protected", async () => {
  reply(examples, { examples: [example, { ...example, example_id: "b", slug: "fixed", is_builtin: true, title: "Fixed" }] });
  await open(/Planning Examples/);
  await screen.findByText("Fixed");
  expect(screen.queryByRole("button", { name: "Delete fixed" })).toBeNull();
  reply(examples + "/weekly", {});
  fireEvent.click(button("Delete weekly"));
  await screen.findByText(/Removed planning/);
  expect(request).toHaveBeenCalledWith(examples + "/weekly", expect.objectContaining({ method: "DELETE" }));
  expect(screen.queryByText(example.title)).toBeNull();
  expect(screen.getByText("Fixed")).toBeInTheDocument();
});

test("refresh built-ins reports server count and reloads catalog", async () => {
  await open(/Planning Examples/);
  await screen.findByText(example.title);
  reply(examples + "/refresh", { golden_examples_synced: 2 });
  reply(examples, { examples: [] });
  fireEvent.click(button("Refresh built-in examples"));
  await screen.findByText(/Refreshed 2 built-in/);
  await screen.findByText("No planning examples found.");
});

test("editor requires a role and preserves input on conflict before retry", async () => {
  await open(/Planning Examples/);
  await screen.findByText(example.title);
  fireEvent.click(button("Add planning example"));
  for (const [placeholder, value] of [["slug-identifier", "weekly"], ["Human-readable", "Weekly"], ["Natural language", "total volume"]]) {
    fireEvent.change(screen.getByPlaceholderText(new RegExp(placeholder)), { target: { value } });
  }
  fireEvent.click(button("admin"));
  fireEvent.click(button("finance_analyst"));
  expect(button("Save Golden SQL")).toBeDisabled();
  fireEvent.click(button("finance_analyst"));
  reply(examples, { detail: "Slug taken" }, 409);
  fireEvent.click(button("Save Golden SQL"));
  await screen.findByText("Slug taken");
  expect(screen.getByDisplayValue("Weekly")).toBeInTheDocument();
  fireEvent.change(screen.getByPlaceholderText(/slug-identifier/), { target: { value: "weekly-new" } });
  reply(examples, { example });
  reply(examples, { examples: [example] });
  fireEvent.click(button("Save Golden SQL"));
  await screen.findByText(/Saved validated/);
  const sent = request.mock.calls.filter(([url, init]) => url === examples && init.method === "POST");
  expect(JSON.parse(sent[1][1].body)).toMatchObject({ allowed_roles: ["finance_analyst"], slug: "weekly-new" });
});

test("an unavailable provider check replaces a previous pass and permits retry", async () => {
  await open(/Provider Health/);
  await screen.findByText("Synthetic plan passed");
  reply(check, { detail: "Provider unavailable" }, 503);
  fireEvent.click(button("Run synthetic check"));
  await screen.findByText("Check unavailable");
  expect(screen.queryByText("Synthetic plan passed")).toBeNull();
  reply(check, { ...health, state: "degraded", checked_at: iso, latency_ms: 12, failure_code: "rate_limit" });
  fireEvent.click(button("Run synthetic check"));
  await screen.findByText("Degraded");
  expect(screen.queryByRole("alert")).toBeNull();
});

test("unconfigured provider cannot run checks", async () => {
  await open(/Provider Health/, false);
  await screen.findByText("Not configured");
  expect(button("Run synthetic check")).toBeDisabled();
});

const row = {
  guidance_id: "g", revision: 3, state: "evaluated", title: "Record", question_pattern: "week",
  instruction: "Use USD", feedback: "", fixture_id: "f", sql_template: fixture.template,
  allowed_roles: ["finance_analyst"], source_id: null,
  evaluation: { passed: false, roles: [{ role: "finance_analyst", result: "mismatch" }],
    cases: [{ name: "Week", expected_minor: 10000, actual_minor: 9999, result: "mismatch" }] },
};

test("missing fixtures offer retry rather than a blank editor", async () => {
  reply(guide, { fixtures: [], guidance: [] });
  reply(sources, { sources: [] });
  render(<StudioCoaching />);
  await screen.findByText(/No synthetic references/);
  coaching();
  fireEvent.click(button("Retry"));
  await screen.findByText("Save draft");
});

test("failed evaluation blocks publishing and stale revision retains edits", async () => {
  coaching([row]);
  render(<StudioCoaching />);
  fireEvent.click(await screen.findByRole("button", { name: /Record/ }));
  expect(button("Publish guidance")).toBeDisabled();
  expect(screen.getByText(/99.99/)).toBeInTheDocument();
  fill("Title", "Updated");
  expect(button("Run synthetic evaluation")).toBeDisabled();
  reply(guide + "/g", { detail: "Revision changed" }, 409);
  fireEvent.click(button("Save draft"));
  await screen.findByText("Revision changed");
  expect(bodies(guide + "/g")[0]).toMatchObject({ title: "Updated", revision: 3 });
  expect(screen.getByDisplayValue("Updated")).toBeInTheDocument();
});

test("published guidance is read-only and retiring sends its revision", async () => {
  coaching([{ ...row, state: "published", evaluation: null }]);
  render(<StudioCoaching />);
  fireEvent.click(await screen.findByRole("button", { name: /Record/ }));
  expect(screen.getByLabelText("Title")).toBeDisabled();
  reply(guide + "/g/retire", { guidance: { ...row, state: "retired" } });
  fireEvent.click(button("Retire published guidance"));
  await screen.findByText(/Guidance retired/i);
  expect(bodies(guide + "/g/retire")).toEqual([{ revision: 3 }]);
  fireEvent.click(button("Copy into a new draft"));
  expect(screen.getByLabelText("Title")).toBeEnabled();
});

test("source registration waits for initial read and retains fields after failure", async () => {
  reply(sources, { sources: [] });
  render(<StudioSources />);
  expect(button("Register source")).toBeDisabled();
  await screen.findByText("No references registered.");
  fill("Source title", "Test policy");
  fill("Publisher", "Sample");
  fill("Public HTTPS URL", "https://example.test/policy");
  fill("Version or edition", "2025");
  fill("License or permitted use", "Reference");
  fill("Verification date", "2025-01-01");
  fill(/What does this source/, "Volume metrics");
  reply(sources, { detail: "Try later" }, 503);
  fireEvent.click(button("Register source"));
  await screen.findByText("Try later");
  expect(screen.getByDisplayValue("Test policy")).toBeInTheDocument();
  reply(sources, { source_id: "s" });
  fireEvent.click(button("Register source"));
  await screen.findByText("Test policy");
  expect(screen.getByLabelText("Source title")).toHaveValue("");
});
