import { act, fireEvent, render, screen } from "@testing-library/react";
import { Diagnostics } from "@/components/admin/Diagnostics";
import { advisories, isSnapshot } from "@/lib/operational-metrics";
import { sessionPortal } from "@/lib/session-navigation";

const empty = {
  incidents: [], last_failure: null, recovery_age_s: null,
  total: 0, samples: 0, rates: { failure: null },
  counts: { interrupted: 0, success: 0, rejected: 0, rate_limited: 0, cancelled: 0, timeout: 0, failure: 0 },
  latency_ms: { p50: null, p95: null, p99: null }, last_outcome: null, last_observation_age_s: null,
};
const event = { at: "2026-12-21T10:00:00.000+00:00", age_s: 30, outcome: "timeout" };
const api = {
  incidents: [event], last_failure: event, recovery_age_s: null,
  total: 20, samples: 20, rates: { failure: 0.05 }, counts: { ...empty.counts, success: 19, timeout: 1 },
  latency_ms: { p50: 0, p95: 2100, p99: 3200 }, last_outcome: "timeout", last_observation_age_s: 30,
};
const snapshot = {
  scope: "worker", window: 1024, uptime_s: 600, api, database_checkout: empty,
  stream: empty, groq: empty, gmail: empty, brevo: empty,
  http_total: api.total, diagnostics: empty, health: empty, diagnostics_checkout: empty,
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
  request.mockResolvedValue(response({ ...snapshot, pool: null, api: { ...api, incidents: [], last_failure: { ...event, age_s: 301 }, last_observation_age_s: 301 } }));
  render(<Diagnostics/>);
  expect(await screen.findByText("Pool unavailable")).toBeVisible();
  expect(screen.getByText(/API has no observations/)).toBeVisible();
  fireEvent.click(screen.getByText("Latest observation by service"));
  expect(screen.getByText("5m before snapshot")).toBeVisible();
  expect(screen.getAllByText("No samples")).toHaveLength(8);
  expect(screen.getByText("Awaiting success")).toBeVisible();
  expect(screen.queryByText(/API P95 reached/)).toBeNull();
  expect(screen.queryByText(/API last outcome/)).toBeNull();
});

it("recognizes recent rate limiting and rejects unexpected labels", () => {
  const item = { ...api, last_failure: null, incidents: [{ ...event, outcome: "rate_limited" }], last_outcome: "rate_limited", counts: { ...empty.counts, success: 19, rate_limited: 1 }, rates: { failure: 0 } };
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

it("keeps application rates and warnings independent of operational traffic", async () => {
  const polls = {
    ...api, incidents: [], last_failure: null, total: 100, samples: 100, counts: { ...empty.counts, success: 100 },
    rates: { failure: 0 }, last_outcome: "success",
  };
  const next = { ...snapshot, diagnostics: polls, diagnostics_checkout: polls, health: polls, http_total: 220 };
  request.mockResolvedValueOnce(response()).mockResolvedValueOnce(response(next));
  render(<Diagnostics/>);
  await screen.findByText("5%");
  fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
  fireEvent.click(await screen.findByText(/All HTTP requests · 220/));
  expect(screen.getByText("5%")).toBeVisible();
  expect(screen.getByText(/API last outcome was timeout/)).toBeVisible();
  expect(screen.getAllByText(/100 total/)).toHaveLength(2);
  expect(screen.getByText(/Diagnostics database checkouts · 100/)).toBeVisible();
  expect(isSnapshot({ ...next, http_total: 320 })).toBe(false);
  expect(isSnapshot({ ...next, diagnostics: undefined })).toBe(false);
});

it("shows an empty application series when only probes have run", async () => {
  request.mockResolvedValue(response({ ...snapshot, api: empty, health: api }));
  render(<Diagnostics/>);
  await screen.findByText(/All HTTP requests · 20/);
  expect(screen.queryByText("5%")).toBeNull();
  expect(screen.queryByText(/API last outcome/)).toBeNull();
  expect(screen.getByText("Application failure rate").nextElementSibling).toHaveTextContent("—");
});

it("keeps interrupted streams and subsequent recovery separate from HTTP failures", async () => {
  const interruption = { ...event, outcome: "interrupted" };
  const stream = { ...api, counts: { ...empty.counts, success: 18, interrupted: 1, rejected: 1 },
    last_failure: interruption, recovery_age_s: 0, last_outcome: "rejected", last_observation_age_s: 0,
    incidents: [{ ...event, outcome: "rejected", age_s: 0 }, interruption] };
  request.mockResolvedValue(response({ ...snapshot, stream }));
  render(<Diagnostics/>);
  expect(await screen.findByText(/Recovery observed .* 0s/)).toBeVisible();
  expect(screen.getByText("Awaiting success")).toBeVisible();
  fireEvent.click(screen.getByText(/2 recent events/));
  expect(screen.getByText(/rejected$/, { selector: "li" })).toBeVisible();
  expect(screen.getByText(/interrupted$/, { selector: "li" })).toBeVisible();
  expect(screen.getByText(/All HTTP requests .* 20/)).toBeVisible();
});

it("flags an aging snapshot without polling and clears the warning after refresh", async () => {
  jest.useFakeTimers();
  render(<Diagnostics/>);
  await screen.findByText("Incident history");
  await act(async () => { await jest.advanceTimersByTimeAsync(300001); });
  expect(screen.getByRole("alert")).toHaveTextContent("five minutes old");
  expect(request).toHaveBeenCalledTimes(1);
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Refresh" })); });
  expect(screen.queryByRole("alert")).toBeNull();
});

it("rejects malformed, expired or oversized incident data and impossible recovery", () => {
  for (const change of [
    { incidents: Array(17).fill(event) }, { incidents: [{ ...event, age_s: 301 }] },
    { incidents: [{ ...event, outcome: "private" }] }, { last_failure: { ...event, at: "private" } },
    { recovery_age_s: 31 }, { last_failure: null },
  ]) expect(isSnapshot({ ...snapshot, api: { ...api, ...change } })).toBe(false);
});

it("shows a delayed first load, times out and recovers on manual retry", async () => {
  jest.useFakeTimers();
  request.mockImplementationOnce((_url, options) => new Promise((_resolve, reject) => {
    options.signal.addEventListener("abort", () => reject(new Error("private timeout")));
  }));
  render(<Diagnostics/>);
  expect(screen.getByRole("status")).toHaveTextContent("Loading worker metrics");
  await act(async () => { await jest.advanceTimersByTimeAsync(2500); });
  expect(screen.getByRole("status")).toHaveTextContent("Still waiting");
  await act(async () => { await jest.advanceTimersByTimeAsync(9500); });
  expect(screen.getByRole("alert")).toHaveTextContent("timed out after 12 seconds");
  expect(screen.queryByText(/private timeout/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
  expect(await screen.findByText("5%")).toBeVisible();
  expect(screen.queryByRole("alert")).toBeNull();
});

it("prioritizes unresolved services and explains a pending refresh until access is denied", async () => {
  const recovered = { ...api, recovery_age_s: 10, last_observation_age_s: 10, last_outcome: "success" };
  let deny!: (response: Response) => void;
  request.mockResolvedValueOnce(response({ ...snapshot, api: recovered, gmail: api }))
    .mockReturnValueOnce(new Promise<Response>(resolve => { deny = resolve; }));
  render(<Diagnostics/>);
  expect(await screen.findByText(/1 service awaits/)).toBeVisible();
  expect(screen.getByText("Awaiting success").compareDocumentPosition(screen.getByText(/Recovery observed/))
    & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
  expect(screen.getByRole("status")).toHaveTextContent("previous snapshot");
  expect(screen.getByText("5%")).toBeVisible();
  await act(async () => { deny(response({}, 403)); });
  expect(screen.queryByText("Incident history")).toBeNull();
  expect(screen.getByRole("alert")).toHaveTextContent("administrator access");
});

it("explains an idle worker without presenting a zero failure rate", async () => {
  request.mockResolvedValue(response({ ...snapshot, api: empty, http_total: 0 }));
  render(<Diagnostics/>);
  expect(await screen.findByText(/Waiting for application traffic/)).toBeVisible();
  expect(screen.getByText(/No streams recorded/)).toBeVisible();
  expect(screen.getByText("Application failure rate").nextElementSibling).toHaveTextContent("\u2014");
});
