import { act, fireEvent, render } from "@testing-library/react";
import { RestorePageSession, SessionActivity } from "@/components/auth/SessionActivity";
import { reloadSession } from "@/lib/auth-navigation";
import { queue, reply, request, response } from "./auth-fixtures";

jest.mock("@/lib/auth-navigation");
beforeEach(() => { jest.useFakeTimers(); });

it.each([
  { status: 401, data: {}, reload: true },
  { status: 403, data: {}, reload: true },
  { status: 200, data: { authenticated: false }, reload: true },
  { status: 200, data: { user: { role: "executive_viewer" } }, reload: true },
  { status: 200, data: { user: { role: "finance_analyst" } }, reload: false },
  { status: 502, data: {}, reload: false },
])("checks the active role and session on focus for $status $data", async ({status, data, reload}) => {
  reply("/api/session", data, status);
  render(<SessionActivity expectedRole="finance_analyst" />);
  await act(async () => { fireEvent.focus(window); });
  expect(request).toHaveBeenCalledWith("/api/session", expect.objectContaining({ cache: "no-store" }));
  expect(reloadSession).toHaveBeenCalledTimes(reload ? 1 : 0);
});

it("coalesces repeated checks, retries on the timer and stops after unmount", async () => {
  queue("/api/session", async () => { throw new Error("offline"); });
  reply("/api/session", {}, 401);
  const view = render(<SessionActivity />);
  await act(async () => { fireEvent.focus(window); });
  fireEvent(document, new Event("visibilitychange"));
  expect(request).toHaveBeenCalledTimes(1);
  expect(reloadSession).not.toHaveBeenCalled();
  await act(async () => { await jest.advanceTimersByTimeAsync(30000); });
  expect(reloadSession).toHaveBeenCalledTimes(1);
  view.unmount();
  await act(async () => { await jest.advanceTimersByTimeAsync(30000); });
  expect(request).toHaveBeenCalledTimes(2);
});

it("ignores a late session response after leaving the workspace", async () => {
  let finish!: (value: unknown) => void;
  queue("/api/session", () => new Promise(resolve => { finish = resolve; }));
  const view = render(<SessionActivity />);
  fireEvent.focus(window);
  view.unmount();
  expect(request.mock.calls[0][1].signal.aborted).toBe(true);
  await act(async () => finish(response({}, 401)));
  expect(reloadSession).not.toHaveBeenCalled();
});

it("does not poll a user session from the admin portal or extend it on synthetic input", async () => {
  render(<SessionActivity admin />);
  fireEvent.focus(window);
  fireEvent.keyDown(window, { key: "Enter" });
  await act(async () => { await jest.advanceTimersByTimeAsync(30000); });
  expect(request).not.toHaveBeenCalled();
});

it("reloads a restored browser cache entry only while the listener is mounted", () => {
  const view = render(<RestorePageSession />);
  const restore = () => fireEvent(window, new PageTransitionEvent("pageshow", { persisted: true }));
  fireEvent(window, new PageTransitionEvent("pageshow", { persisted: false }));
  expect(reloadSession).not.toHaveBeenCalled();
  restore();
  view.unmount();
  restore();
  expect(reloadSession).toHaveBeenCalledTimes(1);
});
