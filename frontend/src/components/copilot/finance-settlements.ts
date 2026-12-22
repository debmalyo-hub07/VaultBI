import type { SortingFn } from "@tanstack/react-table";

interface SettlementDay {
  date: string;
  amount: string;
  sortAmount: string;
  chartValue: number;
  settledCount: string;
}

const compareSettlements: SortingFn<Record<string, unknown>> = (left, right, column) => {
  const key = column === "settled_gross_volume" ? "sortAmount" : column;
  const integer = (value: unknown) => /^-?\d+$/.test(String(value)) ? BigInt(String(value)) : null;
  const a = integer(left.original[key]);
  const b = integer(right.original[key]);
  if (a === null) return b === null ? 0 : 1;
  if (b === null) return -1;
  return a < b ? -1 : a > b ? 1 : 0;
};

export const settlementColumns = ["settlement_date", "settled_transactions", "settled_gross_volume", "currency"];
export const settlementSorting = {
  settled_gross_volume: compareSettlements,
  settled_transactions: compareSettlements,
};

export function settlementTableRows(days: SettlementDay[], currency: string) {
  return days.map((row) => ({
    settlement_date: row.date,
    settled_transactions: row.settledCount,
    settled_gross_volume: row.amount,
    sortAmount: row.sortAmount,
    currency,
  }));
}

export function settlementDays(rows: Array<Record<string, unknown>>, currency: string): SettlementDay[] {
  return rows.flatMap((row) => {
    if (
      row.currency !== currency || typeof row.kpi_date !== "string"
      || !/^\d{4}-\d{2}-\d{2}$/.test(row.kpi_date)
      || typeof row.minor_unit_exponent !== "number"
      || !Number.isInteger(row.minor_unit_exponent)
      || row.minor_unit_exponent < 0 || row.minor_unit_exponent > 6
      || (typeof row.gpv_minor !== "string" && !Number.isSafeInteger(row.gpv_minor))
    ) return [];

    // Date.parse normalizes impossible dates such as February 30 into March.
    const date = new Date(row.kpi_date);
    if (!Number.isFinite(date.getTime()) || date.toISOString().slice(0, 10) !== row.kpi_date) return [];
    const match = /^(-?)(\d+)$/.exec(String(row.gpv_minor));
    if (!match) return [];
    const [, sign, digits] = match;
    const exponent = row.minor_unit_exponent;
    const padded = digits.padStart(exponent + 1, "0");
    const whole = exponent ? padded.slice(0, -exponent) : padded;
    const fraction = exponent ? "." + padded.slice(-exponent) : "";
    const chartValue = Number(sign + whole + fraction);
    if (!Number.isFinite(chartValue)) return [];

    return [{
      date: row.kpi_date,
      amount: sign + BigInt(whole).toLocaleString("en-US") + fraction,
      // Compare exact amounts at the maximum supported scale, even across different exponents.
      sortAmount: sign + digits + "0".repeat(6 - exponent),
      chartValue,
      settledCount: String(row.settled_txns ?? "—"),
    }];
  });
}

export function settlementChart(days: SettlementDay[], currency: string) {
  const dates = [...new Set(days.map(({ date }) => date))].sort();
  const labelStep = Math.max(1, Math.ceil(dates.length / 5));
  const tickDates = dates.filter((_, index) => index % labelStep === 0).map((date) => Date.parse(date));
  return {
    autosize: { type: "fit", contains: "padding" },
    width: "container",
    height: 252,
    data: { values: days.map((day) => ({ ...day, reportingDate: day.date })) },
    mark: days.length > 1
      ? { type: "area", line: { opacity: 1 }, point: { filled: true, size: 22, opacity: 1 }, opacity: .18 }
      : { type: "point", filled: true, size: 65 },
    encoding: {
      x: {
        field: "date", type: "temporal", scale: { type: "utc" }, title: null,
        axis: { format: "%b %d", values: tickDates, labelOverlap: true, grid: false },
      },
      y: { field: "chartValue", type: "quantitative", title: null, axis: { format: "~s", tickCount: 5 } },
      tooltip: [
        { field: "reportingDate", type: "nominal", title: "Settlement date" },
        { field: "amount", type: "nominal", title: `Settled gross volume (${currency})` },
        { field: "settledCount", type: "nominal", title: "Settled transactions" },
      ],
    },
  };
}
