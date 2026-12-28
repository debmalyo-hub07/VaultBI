import { act, fireEvent, render, screen } from "@testing-library/react";
import { Diagnostics } from "@/components/admin/Diagnostics";
import { advisories, isSnapshot } from "@/lib/operational-metrics";
import { sessionPortal } from "@/lib/session-navigation";

const empty = {
  total: 0, samples: 0, rates: { failure: null },
  counts: { success: 0, rejected: 0, rate_limited: 0, cancelled: 0, timeout: 0, failure: 0 },
  latency_ms: { p50: null, p95: null, p99: null }, last_outcome: null, last_observation_age_s: null,
};
const api = {
  total: 20, samples: 20, rates: { failure: 0.05 }, counts: { ...empty.counts, success: 19, timeout: 1 },
  latency_ms: { p50: 0, p95: 2100, p99: 3200 }, last_outcome: "timeout", last_observation_age_s: 30,
};
const snapshot = {
  scope: "worker", window: 1024, uptime_s: 600, api, database_checkout: empty,
  groq: empty, gmail: empty, brevo: empty,
  pool: { size: 10, available: 1, capacity: 10, unavailable: 9, utilization: 0.9, waiting: 2 },
};
const response = (body: unknown = snapshot, status = 200) =>
  ({ ok: status === 200, status, json: async () => body }) as Response;
const original = global.fetch;
const request = jest.fn();
beforeEach(() => {
  global.fetch = request.mockReset().mockResolvedValue(response());
});
afterEach(() => {
  global.fetch = original;
  jest.restoreAllMocks();
  jest.useRealTimers();
});

it("renders measured zero, unknown providers, timeouts and pressure on the private admin route", async () => {
  expect(sessionPortal("/admin/diagnostics")).toBe("admin");
  render(<Diagnostics/>);
  expect(await screen.findByText("5%")).toBeVisible();
  expect(request).toHaveBeenCalledWith("/api/admin/admin/operations/metrics",
    expect.objectContaining({ cache: "no-store", credentials: "same-origin" }));
  expect(screen.getByRole("meter")).toHaveAttribute("aria-valuenow", "90");
  expect(screen.getByText("0 ms")).toBeVisible();
  expect(screen.getAllByText("No observations")).toHaveLength(3);
  expect(screen.getByText(/API P95 reached/)).toBeVisible();
  expect(screen.getByText(/API last outcome was timeout/)).toBeVisible();
  expect(screen.getByText(/pool usage reached/)).toBeVisible();
  expect(screen.getByText(/waiting for a database/)).toBeVisible();
});

it("avoids recent alerts for old outcomes and handles missing pool data", async () => {
  request.mockResolvedValue(response({ ...snapshot, pool: null, api: { ...api, last_observation_age_s: 301 } }));
  render(<Diagnostics/>);
  expect(await screen.findByText("Pool unavailable")).toBeVisible();
  expect(screen.queryByText(/API P95 reached/)).toBeNull();
  expect(screen.queryByText(/API last outcome/)).toBeNull();
});

it("recognizes recent rate limiting and rejects unexpected labels", () => {
  const item = { ...api, last_outcome: "rate_limited", counts: { ...empty.counts, success: 19, rate_limited: 1 }, rates: { failure: 0 } };
  const data = { ...snapshot, groq: item };
  if (!isSnapshot(data)) throw new Error("Invalid test fixture");
  expect(advisories(data)).toContain("Groq last outcome was rate limited.");
  expect(isSnapshot({ ...data, groq: { ...item, last_outcome: "private detail" } })).toBe(false);
});

it.each([401, 403, 429, 503, 200])("clears data on denied or invalid refresh (%i)", async status => {
  request.mockResolvedValueOnce(response()).mockResolvedValueOnce(response({ detail: "private detail" }, status));
  render(<Diagnostics/>);
  await screen.findByText("5%");
  fireEvent.change(screen.getByRole("combobox"), { target: { value: "15" } });
  fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
  expect(await screen.findByRole("alert")).not.toHaveTextContent("private detail");
  expect(screen.queryByText("5%")).toBeNull();
  if ([401, 403, 429].includes(status)) expect(screen.getByRole("combobox")).toHaveValue("0");
});

it("pauses while hidden, avoids overlap and aborts on unmount", async () => {
  jest.useFakeTimers();
  const hidden = jest.spyOn(document, "hidden", "get").mockReturnValue(false);
  const { unmount } = render(<Diagnostics/>);
  await act(async () => { await jest.advanceTimersByTimeAsync(60000); });
  expect(request).toHaveBeenCalledTimes(1);
  fireEvent.change(screen.getByRole("combobox"), { target: { value: "15" } });
  hidden.mockReturnValue(true);
  await act(async () => { await jest.advanceTimersByTimeAsync(15000); });
  expect(request).toHaveBeenCalledTimes(1);
  hidden.mockReturnValue(false);
  request.mockReturnValue(new Promise(() => {}));
  fireEvent(document, new Event("visibilitychange"));
  fireEvent(document, new Event("visibilitychange"));
  expect(request).toHaveBeenCalledTimes(2);
  expect(screen.getByRole("button")).toBeDisabled();
  unmount();
  expect(request.mock.calls[1][1].signal.aborted).toBe(true);
});

it("loads once when a background tab first appears and polls only when enabled", async () => {
  jest.useFakeTimers();
  const hidden = jest.spyOn(document, "hidden", "get").mockReturnValue(true);
  render(<Diagnostics/>);
  expect(request).not.toHaveBeenCalled();
  hidden.mockReturnValue(false);
  fireEvent(document, new Event("visibilitychange"));
  await act(async () => { await jest.advanceTimersByTimeAsync(0); });
  fireEvent(document, new Event("visibilitychange"));
  expect(request).toHaveBeenCalledTimes(1);
  fireEvent.change(screen.getByRole("combobox"), { target: { value: "30" } });
  await act(async () => { await jest.advanceTimersByTimeAsync(30000); });
  expect(request).toHaveBeenCalledTimes(2);
});

it("rejects inconsistent pool, latency and outcome data while tolerating server rounding", () => {
  expect(isSnapshot({ ...snapshot, pool: { ...snapshot.pool, available: 2 } })).toBe(false);
  expect(isSnapshot({ ...snapshot, pool: { ...snapshot.pool, utilization: 0.1 } })).toBe(false);
  expect(isSnapshot({ ...snapshot, api: { ...api, latency_ms: { p50: 30, p95: 5, p99: 40 } } })).toBe(false);
  expect(isSnapshot({ ...snapshot, api: { ...api, last_outcome: "cancelled" } })).toBe(false);
  expect(isSnapshot({ ...snapshot, api: { ...api, rates: { failure: 0 } } })).toBe(false);
  expect(isSnapshot({ ...snapshot, pool: { ...snapshot.pool, capacity: 27, utilization: 0.3333 } })).toBe(true);
});
