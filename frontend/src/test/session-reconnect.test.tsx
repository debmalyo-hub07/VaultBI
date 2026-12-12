import { act, fireEvent, render, screen } from "@testing-library/react";
import { useRouter } from "next/navigation";
import { BackendReconnectCard } from "@/components/auth/BackendReconnectCard";

jest.mock("next/navigation", () => ({ useRouter: jest.fn() }));

const refresh = jest.fn();
const originalFetch = globalThis.fetch;
const checkSession = jest.fn();

beforeEach(() => {
  jest.useFakeTimers();
  jest.clearAllMocks();
  jest.mocked(useRouter).mockReturnValue({
    refresh, back: jest.fn(), forward: jest.fn(), push: jest.fn(), replace: jest.fn(), prefetch: jest.fn(),
  });
  globalThis.fetch = checkSession;
});

afterEach(() => {
  globalThis.fetch = originalFetch;
  jest.useRealTimers();
});

it("checks the admin session again after a restart and refreshes automatically", async () => {
  checkSession.mockResolvedValueOnce({ ok: false, status: 502 })
    .mockResolvedValueOnce({ ok: true, json: async () => ({ authenticated: true }) });
  const card = render(<BackendReconnectCard portal="admin" portalLabel="Admin Console" />);
  expect(screen.getByRole("status")).toHaveTextContent("retry automatically");
  expect(screen.queryByRole("link", { name: "Home" })).not.toBeInTheDocument();

  await act(async () => { await jest.advanceTimersByTimeAsync(1500); });
  expect(checkSession).toHaveBeenCalledWith("/api/admin/session", expect.objectContaining({ cache: "no-store" }));
  expect(refresh).not.toHaveBeenCalled();
  await act(async () => { await jest.advanceTimersByTimeAsync(2500); });
  expect(refresh).toHaveBeenCalledTimes(1);
  card.unmount();
  await act(async () => { await jest.advanceTimersByTimeAsync(10_000); });
  expect(checkSession).toHaveBeenCalledTimes(2);
});

it("stops after repeated outages and lets the administrator retry immediately", async () => {
  checkSession.mockResolvedValue({ ok: false, status: 502 });
  render(<BackendReconnectCard portal="admin" portalLabel="Admin Console" />);

  await act(async () => { await jest.advanceTimersByTimeAsync(31_000); });
  expect(checkSession).toHaveBeenCalledTimes(6);
  expect(screen.getByRole("status")).toHaveTextContent("still unavailable");
  checkSession.mockResolvedValueOnce({ ok: true, json: async () => ({ authenticated: true }) });
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Retry connection" })); });
  expect(checkSession).toHaveBeenCalledTimes(7);
  expect(refresh).toHaveBeenCalledTimes(1);
});
