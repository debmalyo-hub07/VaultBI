import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { settlementChart, settlementDays } from "@/components/copilot/finance-settlements";
import { ExecutiveDashboard } from "@/components/copilot/ExecutiveDashboard";
import { FinanceDashboard } from "@/components/copilot/FinanceDashboard";
import { VegaChartCard } from "@/components/copilot/VegaChartCard";
import { DataResultsTable } from "@/components/copilot/DataResultsTable";
import { button, fill } from "./auth-fixtures";

const mockEmbed = jest.fn();
jest.mock("vega-embed", () => ({ __esModule: true, default: (...args: unknown[]) => mockEmbed(...args) }));
beforeEach(() => { mockEmbed.mockReset().mockResolvedValue({ finalize: jest.fn() }); });

const row = { kpi_date: "2024-02-29", gpv_minor: "120050", currency: "USD", minor_unit_exponent: 2,
  settled_txns: "31", merchant_tier: "smb" };
const report = {
  columns: Object.keys(row),
  rows: [row, { ...row, currency: "JPY", minor_unit_exponent: 0, gpv_minor: "900" }],
  currency_totals: { USD: { gpv_major: "1200.50" }, JPY: { gpv_major: "900" } },
  starter_prompts: [], db_execution_ms: 5, vega_lite_spec: null,
  kpi_cards: [{ label: "Gross Amount Usd", value: "$1,206.50" }, { label: "Settled Txns", value: "62" }],
};
const props = { overview: report, loading: false, lastLoaded: null, refreshFailed: false,
  onRefresh: jest.fn(), onOpenCopilot: jest.fn() };

test.each([
  ["900719925474099312", 2, "9,007,199,254,740,993.12"],
  ["-1", 3, "-0.001"], ["7", 6, "0.000007"], ["0", 2, "0.00"], [12345, 0, "12,345"],
] as const)("exact settlement amount %s at exponent %i", (gpv_minor, minor_unit_exponent, display) => {
  const days = settlementDays([{ ...row, gpv_minor, minor_unit_exponent }], "USD");
  expect(days[0].amount).toBe(display);
  expect(settlementChart(days, "USD").data.values[0].amount).toBe(display);
});

test.each([
  { kpi_date: "2025-02-29" }, { kpi_date: "2025-13-01" }, { kpi_date: "2025-04-31" },
  { currency: "EUR" }, { minor_unit_exponent: -1 }, { minor_unit_exponent: 7 },
  { gpv_minor: ["123"] }, { gpv_minor: Number.MAX_SAFE_INTEGER + 1 }, { gpv_minor: "12.00" },
])("excludes invalid or unrelated settlement %j", invalid => {
  expect(settlementDays([{ ...row, ...invalid }], "USD")).toEqual([]);
});

test("chart tick dates are sorted UTC midnights with a point for one day", () => {
  const days = settlementDays([row, { ...row, kpi_date: "2024-02-28" }], "USD");
  const chart = settlementChart(days, "USD");
  expect(chart.mark.type).toBe("area");
  expect(chart.encoding.x.axis.values).toEqual([Date.UTC(2024, 1, 28), Date.UTC(2024, 1, 29)]);
  expect(settlementChart(days.slice(0, 1), "USD").mark.type).toBe("point");
});

test("finance count uses the reporting total when only one result is previewed", async () => {
  const one = { ...report, rows: [row] };
  const { rerender } = render(<FinanceDashboard {...props} overview={one} />);
  expect(screen.getByText(/1 date-and-currency row$/)).toBeInTheDocument();
  rerender(<FinanceDashboard {...props} overview={{ ...one, kpi_cards: [{ label: "Rows Returned", value: "10" }] }} />);
  expect(screen.getByText(/1 of 10 date-and-currency rows$/)).toBeInTheDocument();
  await waitFor(() => expect(mockEmbed).toHaveBeenCalled());
});

test("finance keeps full-period KPI while changing preview currency and filtering", async () => {
  render(<FinanceDashboard {...props} />);
  await waitFor(() => expect(mockEmbed).toHaveBeenCalled());
  expect(mockEmbed.mock.calls[0][1].data.values).toMatchObject([{ amount: "1,200.50" }]);
  fireEvent.click(button("Table"));
  expect(screen.getByRole("cell", { name: "1,200.50" })).toBeInTheDocument();
  fill("Filter result rows", "absent");
  expect(screen.getByText(/No matching rows/)).toBeInTheDocument();
  fill("Trend currency", "JPY");
  expect(screen.getByLabelText("Filter result rows")).toHaveValue("");
  expect(screen.getByRole("cell", { name: "900" })).toBeInTheDocument();
  expect(screen.getByText("$1,206.50")).toBeInTheDocument();
  fireEvent.click(button("Ask Copilot"));
  expect(props.onOpenCopilot).toHaveBeenCalledTimes(1);
});

test("table orders mixed scales and adjacent large amounts by exact value", () => {
  const rows = [
    { ...row, gpv_minor: "900719925474099301" }, { ...row, gpv_minor: "900719925474099300" },
    { ...row, gpv_minor: "99", minor_unit_exponent: 0 }, { ...row, gpv_minor: "125" },
  ];
  render(<FinanceDashboard {...props} overview={{ ...report, rows }} />);
  fireEvent.click(button("Table"));
  fireEvent.click(button("settled gross volume"));
  const amounts = () => screen.getAllByRole("row").slice(1).map(tr => within(tr).getAllByRole("cell")[2].textContent);
  const expected = ["1.25", "99", "9,007,199,254,740,993.00", "9,007,199,254,740,993.01"];
  expect(amounts()).toEqual(expected);
  fireEvent.click(button("settled gross volume"));
  expect(amounts()).toEqual(expected.reverse());
});

test("finance distinguishes loading, missing data, empty results and stale snapshots", async () => {
  const { rerender } = render(<FinanceDashboard {...props} overview={null} loading />);
  expect(button("Refreshing")).toBeDisabled();
  rerender(<FinanceDashboard {...props} overview={null} refreshFailed />);
  fireEvent.click(button("Refresh"));
  expect(props.onRefresh).toHaveBeenCalledTimes(1);
  rerender(<FinanceDashboard {...props} overview={{ ...report, rows: [] }} />);
  expect(screen.getByText("No settlement rows")).toBeInTheDocument();
  rerender(<FinanceDashboard {...props} refreshFailed />);
  expect(screen.getByText(/last loaded snapshot/)).toBeInTheDocument();
  await waitFor(() => expect(mockEmbed).toHaveBeenCalled());
});

test("executive preview keeps missing tiers separate from named cohorts", () => {
  const rows = [...report.rows, { ...row, merchant_tier: "", gpv_minor: "50" }];
  render(<ExecutiveDashboard {...props} overview={{ ...report, rows }} />);
  fireEvent.click(button("Table"));
  expect(screen.queryByLabelText("Filter result rows")).toBeNull();
  fill("Merchant tier", "Unspecified");
  expect(screen.getByRole("cell", { name: "0.50" })).toBeInTheDocument();
  expect(screen.queryByText("1,200.50")).toBeNull();
  fill("Merchant tier", "smb");
  expect(screen.getByRole("cell", { name: "1,200.50" })).toBeInTheDocument();
  fill("Preview currency", "JPY");
  expect(screen.getByRole("cell", { name: "900" })).toBeInTheDocument();
});

test("executive empty and unavailable reports expose no result table", () => {
  const { rerender } = render(<ExecutiveDashboard {...props} overview={null} refreshFailed />);
  expect(screen.getByText("Executive report unavailable.")).toBeInTheDocument();
  rerender(<ExecutiveDashboard {...props} overview={{ ...report, rows: [] }} />);
  expect(screen.getByText(/no eligible settlement cohorts/i)).toBeInTheDocument();
  expect(screen.queryByRole("table")).toBeNull();
});

test("results paginate, show nulls and return to first page on filter", async () => {
  const rows = Array.from({ length: 10 }, (_, i) => ({ label: "Item " + i, count: i || null }));
  render(<DataResultsTable columns={["label", "count"]} rows={rows} />);
  expect(screen.getByText("—")).toBeInTheDocument();
  expect(button("Prev")).toBeDisabled();
  fireEvent.click(button("Next"));
  expect(screen.getByText("Item 9")).toBeInTheDocument();
  fill("Filter result rows", "Item 2");
  await screen.findByText("Item 2");
  expect(screen.queryByText("Item 9")).toBeNull();
});

test("chart rendering failure offers table fallback and recovers after spec change", async () => {
  mockEmbed.mockRejectedValueOnce(new Error("Test renderer unavailable"));
  const { rerender } = render(<VegaChartCard spec={{ mark: "point" }} />);
  await screen.findByText(/Chart unavailable/);
  rerender(<VegaChartCard spec={{ mark: "bar" }} />);
  await waitFor(() => expect(mockEmbed).toHaveBeenCalledTimes(2));
  expect(screen.queryByText(/Chart unavailable/)).toBeNull();
});

test("late chart renderer finalizes after unmount", async () => {
  let resolve!: (value: unknown) => void;
  const finalize = jest.fn();
  mockEmbed.mockImplementationOnce(() => new Promise(done => { resolve = done; }));
  const { unmount } = render(<VegaChartCard spec={{ mark: "point" }} />);
  await waitFor(() => expect(mockEmbed).toHaveBeenCalled());
  unmount();
  await act(async () => resolve({ finalize }));
  expect(finalize).toHaveBeenCalledTimes(1);
});
