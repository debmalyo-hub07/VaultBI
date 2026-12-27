/** @jest-environment node */
import { NextRequest } from "next/server";
import { openEntry } from "@/lib/admin-entry";
import { middleware } from "@/middleware";
import { forwardBackendRequest } from "@/lib/bff-proxy";

const previous = process.env.VAULTBI_ADMIN_ENTRY;
const key = "a".repeat(64);
const origin = "https://vault.example.test";
async function visit(path: string, cookie = "", method = "GET") {
  const request = new NextRequest(origin + path, { method, headers: { cookie } });
  const result = await middleware(request);
  if (result.status === 200 && /^\/admin\/(login|create)\//.test(path)) return openEntry(request);
  return result;
}

beforeEach(() => { process.env.VAULTBI_ADMIN_ENTRY = key; });
afterEach(() => {
  jest.restoreAllMocks();
  if (previous === undefined) delete process.env.VAULTBI_ADMIN_ENTRY;
  else process.env.VAULTBI_ADMIN_ENTRY = previous;
});

test.each(["/admin/login", "/admin/setup", "/admin/invitations", "/admin/login/invalid",
  "/api/admin/auth/admin/verify-login", "/api/admin/auth/admin/security",
  "/api/admin/auth/admin/security/revoke", "/admin/profile", "/admin/create/invalid",
  "/api/admin/session", "/api/admin/auth/admin/login", "/session/reconnect?page=%2Fadmin",
  "/api/session/restore?from=%2Fadmin%2Finvitations"])("keeps %s private", async path => {
  const response = await visit(path);
  expect(response.status).toBe(404);
  expect(response.headers.get("cache-control")).toContain("no-store");
  expect(response.headers.has("set-cookie")).toBe(false);
});

test("missing or invalid configuration fails closed without affecting public pages", async () => {
  for (const value of ["", "short"]) {
    process.env.VAULTBI_ADMIN_ENTRY = value;
    expect((await visit("/admin/login/" + key)).status).toBe(404);
    expect((await visit("/")).status).toBe(200);
  }
  process.env.VAULTBI_ADMIN_ENTRY = key;
  expect((await visit("/admin/login/" + key, "", "POST")).status).toBe(404);
});

test("entry redirects to a clean address and the proof expires or becomes invalid on rotation", async () => {
  const now = Date.now();
  const response = await visit("/admin/login/" + key);
  expect(response.status).toBe(303);
  expect(response.headers.get("location")).toBe("/admin/login");
  expect(response.headers.get("referrer-policy")).toBe("no-referrer");
  const header = response.headers.get("set-cookie")!;
  for (const flag of ["HttpOnly", "SameSite=Lax", "Secure", "Max-Age=28800"]) expect(header).toContain(flag);
  expect(header).not.toContain(key);
  const cookie = header.split(";")[0];
  expect((await visit("/admin/login", cookie)).status).toBe(200);
  expect((await visit("/admin/login", cookie.replace(/\.[a-f0-9]/, ".z"))).status).toBe(404);
  process.env.VAULTBI_ADMIN_ENTRY = "b".repeat(64);
  expect((await visit("/admin/login", cookie)).status).toBe(404);
  process.env.VAULTBI_ADMIN_ENTRY = key;
  jest.spyOn(Date, "now").mockReturnValue(now + 28801000);
  expect((await visit("/admin/login", cookie)).status).toBe(404);
});

test("creation goes through login or the protected invitations screen", async () => {
  const path = "/admin/create/" + key;
  expect((await visit(path)).headers.get("location")).toBe("/admin/login?next=invitations");
  expect((await visit(path, "admin_access_token=test")).headers.get("location")).toBe("/admin/invitations");
});

test("private entry accepts only the two fixed destinations and never forwards query values", async () => {
  for (const name of ["login", "create"]) {
    const result = await visit("/admin/" + name + "/" + key + "?next=https://example.invalid&from=/profile");
    expect(result.headers.get("location")).toBe(name === "login" ? "/admin/login" : "/admin/login?next=invitations");
    expect(result.headers.get("cache-control")).toContain("no-store");
    expect(result.headers.get("x-robots-tag")).toContain("noindex");
  }
});

test.each(["auth/admin/verify-login", "auth/admin/security/revoke"])("blocks cross-site and user portal requests to %s", async path => {
  const mock = jest.spyOn(global, "fetch").mockRejectedValue(new Error("unexpected network call"));
  const parts = path.split("/");
  const crossSite = new NextRequest(origin + "/api/admin/" + path, {
    method: "POST", headers: { origin: "https://example.invalid", "sec-fetch-site": "cross-site" },
  });
  const user = new NextRequest(origin + "/api/proxy/" + path, { method: "POST", headers: { origin } });
  expect((await forwardBackendRequest(crossSite, parts, "admin")).status).toBe(403);
  expect((await forwardBackendRequest(user, parts, "user")).status).toBe(403);
  expect(mock).not.toHaveBeenCalled();
});

test("entry preserves a loopback cookie host and strips query parameters", async () => {
  const request = new NextRequest("http://localhost:3000/admin/login/" + key + "?next=external",
    { headers: { host: "127.0.0.1:3000" } });
  expect((await openEntry(request)).headers.get("location")).toBe("/admin/login");
});

test("loopback logout requires the same browser origin even when Next normalizes the host", async () => {
  const fetchMock = jest.spyOn(global, "fetch").mockResolvedValueOnce(Response.json({}));
  const logout = (origin: string) => forwardBackendRequest(new NextRequest("http://localhost:3000/api/admin/auth/admin/logout", {
    method: "POST", headers: { host: "127.0.0.1:3000", origin, "sec-fetch-site": "same-origin" },
  }), ["auth", "admin", "logout"], "admin");
  expect((await logout("http://localhost:3000")).status).toBe(403);
  expect((await logout("http://127.0.0.1:3001")).status).toBe(403);
  expect((await logout("http://127.0.0.1:3000")).status).toBe(200);
  expect(fetchMock).toHaveBeenCalledTimes(1);
});

test("only successful acceptance grants entry and logout clears it", async () => {
  const fetchMock = jest.spyOn(global, "fetch");
  async function call(path: string, status: number, portal: "admin" | "user") {
    fetchMock.mockResolvedValueOnce(Response.json({}, { status }));
    const req = new NextRequest(origin + "/api/" + portal + "/" + path, { method: "POST", headers: { origin } });
    return (await forwardBackendRequest(req, path.split("/"), portal)).headers.get("set-cookie");
  }
  expect(await call("auth/admin-invitation/accept", 400, "user")).toBeNull();
  expect(await call("auth/admin-invitation/accept", 200, "user")).toContain("vaultbi_entry=");
  expect(await call("auth/admin/logout", 200, "admin")).toContain("Max-Age=0");
  expect(await call("auth/admin/profile/password", 200, "admin")).toContain("Max-Age=0");
});
