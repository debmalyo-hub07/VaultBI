import { useState } from "react";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { CommandPalette } from "@/components/layout/CommandPalette";
import { WorkspaceShell } from "@/components/layout/WorkspaceShell";
import { AdminFrame } from "@/components/admin/AdminFrame";
import { ThemeProvider } from "@/components/theme-provider";
import { OverviewDashboard } from "@/components/copilot/OverviewDashboard";
import { ProvenanceDrawer } from "@/components/copilot/ProvenanceDrawer";
import { button, fill, reply, address } from "./auth-fixtures";

jest.mock("next/navigation", () => ({ usePathname: () => "/admin/model-studio", useRouter: () => ({}) }));
jest.mock("@/components/auth/SessionActivity", () => ({ SessionActivity: () => null }));
jest.mock("@/components/copilot/VegaChartCard", () => ({
  VegaChartCard: ({ spec }: { spec: { data: { values: { amount: string }[] } } }) =>
    <output>{spec.data.values.map(row => row.amount).join(",")}</output>,
}));

function cancel(dialog: HTMLElement) {
  fireEvent(dialog, new Event("cancel", { bubbles: false, cancelable: true }));
}

function admin() {
  render(<ThemeProvider><AdminFrame adminUser={{ user_id: "u", username: "Sample", email: address }}>
    <h1>Dashboard</h1>
  </AdminFrame></ThemeProvider>);
}

afterEach(() => {
  jest.restoreAllMocks();
  localStorage.clear();
  document.documentElement.removeAttribute("data-theme");
});

test("admin mobile menu takes focus, supports cancel and returns focus to its trigger", () => {
  admin();
  const trigger = button("Open admin menu");
  fireEvent.click(trigger);
  const dialog = screen.getByRole("dialog", { name: "Admin navigation" });
  expect(trigger).toHaveAttribute("aria-expanded", "true");
  expect(within(dialog).getByRole("button", { name: "Close navigation" })).toHaveFocus();
  expect(within(dialog).getByRole("link", { name: "Model Studio" })).toHaveAttribute("aria-current", "page");
  cancel(dialog);
  expect(trigger).toHaveFocus();
  expect(trigger).toHaveAttribute("aria-expanded", "false");
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("collapsed navigation retains accessible names and selected page", () => {
  admin();
  fireEvent.click(button("Collapse navigation rail"));
  expect(button("Expand navigation rail")).toHaveAttribute("aria-expanded", "false");
  expect(screen.getByRole("link", { name: "Model Studio" })).toHaveAttribute("aria-current", "page");
  expect(screen.getByRole("link", { name: "Users & Access" })).toHaveAttribute("href", "/admin/users");
});

test("failed sign out announces recovery", async () => {
  admin();
  reply("/api/admin/auth/admin/logout", {}, 503);
  fireEvent.click(button("Sign out"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Sign-out failed");
});

test("theme restores and persists across toggles", () => {
  localStorage.setItem("vaultbi-theme", "light");
  admin();
  expect(document.documentElement.dataset.theme).toBe("light");
  fireEvent.click(button("Toggle theme"));
  expect(document.documentElement.dataset.theme).toBe("dark");
  expect(localStorage.getItem("vaultbi-theme")).toBe("dark");
});

test("storage restrictions do not block theme changes", () => {
  const deny = () => { throw new Error("Storage disabled"); };
  jest.spyOn(Storage.prototype, "getItem").mockImplementation(deny);
  jest.spyOn(Storage.prototype, "setItem").mockImplementation(deny);
  admin();
  fireEvent.click(button("Toggle theme"));
  expect(document.documentElement.dataset.theme).toBe("light");
});

function Prompts({ items, select }: { items: string[]; select: (prompt: string) => void }) {
  const [open, setOpen] = useState(false);
  return <><button onClick={() => setOpen(true)}>Open</button>
    <CommandPalette open={open} prompts={items} onSelectPrompt={select} onClose={() => setOpen(false)} /></>;
}

test("prompt search has focus, resets on cancel and returns one selection", () => {
  const select = jest.fn();
  render(<Prompts items={["Daily USD", "Daily EUR"]} select={select} />);
  const open = button("Open");
  open.focus();
  fireEvent.click(open);
  expect(screen.getByRole("searchbox")).toHaveFocus();
  fill("Find a starter prompt", "missing");
  expect(screen.getByRole("status")).toHaveTextContent("No prompts match");
  cancel(screen.getByRole("dialog"));
  expect(open).toHaveFocus();
  fireEvent.click(open);
  expect(screen.getByRole("searchbox")).toHaveValue("");
  fill("Find a starter prompt", "  usd ");
  expect(screen.queryByText("Daily EUR")).toBeNull();
  fireEvent.click(button("Daily USD"));
  expect(select).toHaveBeenCalledWith("Daily USD");
  expect(open).toHaveFocus();
});

test("empty prompt list focuses close control", () => {
  render(<Prompts items={[]} select={jest.fn()} />);
  fireEvent.click(button("Open"));
  expect(button("Close financial prompts")).toHaveFocus();
  expect(screen.getByRole("status")).toHaveTextContent("No starter prompts");
});

const receipt = { audit_id: "run", thread_id: "t", db_execution_ms: 5, row_count: 1, sql_hash_sha256: "sample",
  plain_english_sql: "By currency", can_export_csv: true, date_window_label: "April", source_views: ["summary"] };

test.each([[false, true], [true, false], [true, true]])("receipt export requires role %s and receipt %s", (role, allowed) => {
  render(<ProvenanceDrawer provenance={{ ...receipt, can_export_csv: allowed }} canExportCsv={role} onClose={jest.fn()} />);
  const link = screen.queryByRole("link", { name: /Download audited/ });
  if (role && allowed) expect(link).toHaveAttribute("href", "/api/proxy/chat/runs/run/export.csv");
  else expect(link).toBeNull();
});

test("receipt announces clipboard outcomes and restores keyboard focus on cancel", async () => {
  const original = Object.getOwnPropertyDescriptor(navigator, "clipboard");
  const writeText = jest.fn().mockRejectedValueOnce(new Error("Unavailable")).mockResolvedValueOnce(undefined);
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
  try {
    const close = jest.fn();
    const ui = (open: boolean) => <><button>Inspect</button><ProvenanceDrawer provenance={open ? receipt : null}
      canExportCsv={false} onClose={close} /></>;
    const { rerender } = render(ui(false));
    button("Inspect").focus();
    rerender(ui(true));
    expect(button("Close execution receipt")).toHaveFocus();
    fireEvent.click(screen.getByText("Audit fingerprints"));
    fireEvent.click(button("Copy SQL fingerprint"));
    await screen.findByText(/copy the fingerprint manually/);
    fireEvent.click(button("Copy SQL fingerprint"));
    await screen.findByText(/fingerprint copied/);
    expect(writeText).toHaveBeenCalledWith("sample");
    cancel(screen.getByRole("dialog"));
    expect(close).toHaveBeenCalledTimes(1);
    rerender(ui(false));
    expect(button("Inspect")).toHaveFocus();
  } finally {
    if (original) Object.defineProperty(navigator, "clipboard", original);
    else Reflect.deleteProperty(navigator, "clipboard");
  }
});

const row = { currency: "USD", gpv_minor: "250", kpi_date: "2024-01-01", minor_unit_exponent: 2, merchant_tier: "" };
const overview = { kpi_cards: [], starter_prompts: ["Compare totals"], currency_totals: {}, vega_lite_spec: null,
  columns: Object.keys(row), db_execution_ms: 1, rows: [row, { ...row, merchant_tier: "smb", gpv_minor: "50" },
    { ...row, currency: "EUR", gpv_minor: "900" }] };

test("overview announces loading, retries outage, isolates tiers and supports an exact table", () => {
  const props = { onRetry: jest.fn(), onSelectPrompt: jest.fn() };
  const { rerender } = render(<OverviewDashboard {...props} overview={null} loading />);
  expect(screen.getByRole("status", { name: "Loading financial overview" })).toBeInTheDocument();
  rerender(<OverviewDashboard {...props} overview={null} loading={false} />);
  fireEvent.click(button("Retry overview"));
  expect(props.onRetry).toHaveBeenCalledTimes(1);
  rerender(<OverviewDashboard {...props} overview={overview} loading={false} />);
  expect(screen.getByRole("status").textContent).toBe("2.50");
  fill("Merchant tier", "smb");
  expect(screen.getByRole("status").textContent).toBe("0.50");
  fill("Preview currency", "EUR");
  expect(screen.getByRole("status").textContent).toBe("9.00");
  fireEvent.click(button("Table view"));
  expect(screen.getAllByRole("row")).toHaveLength(4);
  fireEvent.click(button("Chart view"));
  fireEvent.click(button("Compare totals"));
  expect(props.onSelectPrompt).toHaveBeenCalledWith("Compare totals");
});

test.each(["admin", "compliance_officer", "finance_analyst", "executive_viewer"])("%s can open and dismiss conversations", async role => {
  const embedded = role === "admin";
  const base = embedded ? "/api/admin" : "/api/proxy";
  reply(base + "/chat/overview", overview);
  reply(base + "/chat/threads", { threads: [] });
  reply(base + "/chat/models", { models: ["Synthetic"] });
  const review = role === "compliance_officer";
  if (review) reply(base + "/chat/approvals", { approvals: [] });
  render(<WorkspaceShell username="Sample" role={role} embedded={embedded} apiBase={base}
    capabilities={{ canReviewApprovals: review, canExportCsv: role !== "executive_viewer" }} />);
  if (review) {
    await screen.findByText(/No analyses are waiting/);
    fireEvent.click(button("BI Copilot"));
  }
  const trigger = await screen.findByRole("button", { name: "Open conversations" });
  expect(screen.queryByRole("dialog", { name: "Conversations" })).toBeNull();
  fireEvent.click(trigger);
  const dialog = screen.getByRole("dialog", { name: "Conversations" });
  expect(within(dialog).getByRole("button", { name: "Close conversations" })).toHaveFocus();
  fireEvent.keyDown(window, { key: "k", ctrlKey: true });
  expect(screen.getAllByRole("dialog")).toHaveLength(1);
  cancel(dialog);
  expect(trigger).toHaveFocus();
  expect(trigger).toHaveAttribute("aria-expanded", "false");
  fireEvent.keyDown(window, { key: "k", ctrlKey: true });
  expect(screen.getByRole("dialog", { name: "Financial prompts" })).toBeInTheDocument();
  fireEvent.keyDown(window, { key: "k", ctrlKey: true, repeat: true });
  expect(screen.getByRole("dialog", { name: "Financial prompts" })).toBeInTheDocument();
  fireEvent.keyDown(window, { key: "k", ctrlKey: true });
  expect(trigger).toHaveFocus();
});
