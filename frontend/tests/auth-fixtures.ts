import { fireEvent, screen } from "@testing-library/react";

export const router = { replace: jest.fn(), push: jest.fn(), refresh: jest.fn() };
export const request = jest.fn();
const originalFetch = globalThis.fetch;
const replies = new Map<string, Array<() => Promise<unknown>>>();
export const address = "member@example.test";
export const pass = "local-" + "sample".repeat(2);
export const google = "/api/proxy/auth/google/";
export const auth = "/api/proxy/auth/";

export function response(data: unknown, status = 200) {
  return { ok: status >= 200 && status < 300, status, json: async () => data };
}

export function queue(path: string, resolve: () => Promise<unknown>) {
  replies.set(path, [...(replies.get(path) ?? []), resolve]);
}

export function reply(path: string, data: unknown, status = 200) {
  queue(path, async () => response(data, status));
}

export function bodies(path: string) {
  return request.mock.calls.filter(([url]) => url === path).map(([, init]) => JSON.parse(init.body));
}

export function fill(label: string | RegExp, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

export function button(name: string | RegExp) {
  return screen.getByRole("button", { name });
}

const unexpectedPaths: string[] = [];
beforeEach(() => {
  jest.clearAllMocks();
  unexpectedPaths.length = 0;
  request.mockImplementation(async (path: string) => {
    const handle = replies.get(path)?.shift();
    if (handle) return handle();
    unexpectedPaths.push(path);
    throw new Error("Unexpected request");
  });
  globalThis.fetch = request;
});

afterEach(() => {
  globalThis.fetch = originalFetch;
  replies.clear();
  jest.useRealTimers();
  history.replaceState(null, "", "/");
  expect(unexpectedPaths).toEqual([]);
});
