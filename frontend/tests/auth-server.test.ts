/** @jest-environment node */
import { cookies, headers } from "next/headers";
import { redirect } from "next/navigation";
import { hasEntry } from "@/lib/admin-entry";
import { resolvePortalSession, redirectActivePortal } from "@/lib/server-session";

jest.mock("next/headers", () => ({ cookies: jest.fn(), headers: jest.fn() }));
jest.mock("next/navigation", () => ({ redirect: jest.fn() }));
jest.mock("@/lib/admin-entry", () => ({ entryCookie: "vaultbi_entry", hasEntry: jest.fn(async () => true) }));

const upstream = jest.fn();
const oldFetch = globalThis.fetch;
function jar(...names: string[]) {
  (cookies as jest.Mock).mockResolvedValue({
    has: (name: string) => names.includes(name),
    get: (name: string) => names.includes(name) ? { value: "test" } : undefined,
    getAll: () => names.map(name => ({ name, value: "test" })),
  });
}
beforeEach(() => {
  jest.clearAllMocks();
  upstream.mockReset().mockRejectedValue(new Error("unexpected request"));
  globalThis.fetch = upstream;
  (headers as jest.Mock).mockResolvedValue(new Headers({ "x-vaultbi-page": "/login" }));
});
afterEach(() => { globalThis.fetch = oldFetch; });

it("does not resolve the user portal from an admin cookie alone", async () => {
  jar("admin_access_token", "admin_refresh_token");
  expect(await resolvePortalSession("user")).toEqual({ status: "unauthenticated" });
  await redirectActivePortal("user");
  expect(upstream).not.toHaveBeenCalled();
  expect(redirect).not.toHaveBeenCalled();
});

it("returns setup status without using the user session for admin sign-in", async () => {
  jar("access_token");
  upstream.mockResolvedValueOnce(Response.json({ admin_exists: false }));
  expect(await resolvePortalSession("admin")).toEqual({ status: "unauthenticated", admin_exists: false });
  expect(upstream).toHaveBeenCalledTimes(1);
  expect(upstream.mock.calls[0][0]).toMatch(/auth\/admin\/status$/);
});

it.each([
  ["admin", true, true],
  ["finance_analyst", true, false],
  ["compliance_officer", true, true],
  ["executive_viewer", false, false],
] as const)("maps session capabilities for %s and excludes unrelated cookies", async (role, canExportCsv, canReviewApprovals) => {
  const portal = role === "admin" ? "admin" : "user";
  const key = portal === "admin" ? "admin_access_token" : "access_token";
  jar("analytics", key);
  if (portal === "admin") upstream.mockResolvedValueOnce(Response.json({ admin_exists: true }));
  upstream.mockResolvedValueOnce(Response.json({ role }));
  expect(await resolvePortalSession(portal)).toMatchObject({
    status: "authenticated", capabilities: { canExportCsv, canReviewApprovals }, rotatedCookies: [],
  });
  expect(upstream.mock.lastCall[1].headers.cookie).toBe(key + "=test");
});

it("sends expired sessions to the refresh route without rotating cookies during page render", async () => {
  jar("refresh_token");
  upstream.mockResolvedValueOnce(new Response(null, { status: 401 }));
  await redirectActivePortal("user");
  expect(upstream).toHaveBeenCalledTimes(1);
  expect(redirect).toHaveBeenCalledWith("/api/session/restore?page=/workspace&from=%2Flogin");
});

it("uses the admin refresh endpoint and forwards rotated cookies", async () => {
  jar("admin_refresh_token");
  const cookie = "admin_access_token=replacement; HttpOnly";
  upstream.mockResolvedValueOnce(Response.json({ admin_exists: true }))
    .mockResolvedValueOnce(new Response(null, { status: 401 }))
    .mockResolvedValueOnce(Response.json({ user: { role: "admin" } }, { headers: { "set-cookie": cookie } }));
  expect(await resolvePortalSession("admin", true)).toMatchObject({
    status: "authenticated", user: { role: "admin" }, rotatedCookies: [cookie],
  });
  expect(upstream.mock.lastCall[0]).toMatch(/auth\/admin\/refresh$/);
});

it.each([[401, "unauthenticated"], [503, "backend_unavailable"]])("distinguishes refresh errors (%i)", async (status, expected) => {
  jar("refresh_token");
  upstream.mockResolvedValueOnce(new Response(null, { status: 401 }))
    .mockResolvedValueOnce(new Response(null, { status }));
  expect(await resolvePortalSession("user", true)).toMatchObject({ status: expected });
  expect(upstream.mock.lastCall[0]).toMatch(/auth\/refresh$/);
});

it("keeps public pages usable after private access expires", async () => {
  jar("admin_access_token");
  jest.mocked(hasEntry).mockResolvedValueOnce(false);
  await redirectActivePortal("admin");
  expect(redirect).not.toHaveBeenCalled();
  expect(upstream).not.toHaveBeenCalled();
});

it("redirects an active administrator to the console", async () => {
  jar("admin_access_token");
  upstream.mockResolvedValueOnce(Response.json({ admin_exists: true }))
    .mockResolvedValueOnce(Response.json({ role: "admin" }));
  await redirectActivePortal("admin");
  expect(redirect).toHaveBeenCalledWith("/admin");
});

it("offers reconnect when admin status cannot be loaded", async () => {
  jar("admin_access_token");
  upstream.mockResolvedValueOnce(new Response(null, { status: 503 }));
  await redirectActivePortal("admin");
  expect(redirect).toHaveBeenCalledWith(expect.stringMatching(/^\/session\/reconnect\?/));
});
