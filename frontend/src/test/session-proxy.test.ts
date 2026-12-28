/** @jest-environment node */

import { middleware } from "@/middleware";
import { backendOrigin } from "@/lib/portal-refresh";
import { NextRequest } from "next/server";
import { forwardBackendRequest, streamPortalChat } from "@/lib/bff-proxy";
import { GET as restoreSession } from "@/app/api/session/restore/route";
import { resolvePortalSession } from "@/lib/server-session";

jest.mock("@/lib/server-session", () => ({ resolvePortalSession: jest.fn() }));

afterEach(() => jest.restoreAllMocks());

it.each<HeadersInit>([
  {}, { origin: "null" }, { origin: "https://other.example.test" },
  { "sec-fetch-site": "cross-site" }, { "sec-fetch-site": "same-site" },
  { "sec-fetch-site": "same-origin", origin: "https://other.example.test" },
])("rejects untrusted writes before forwarding cookies or request bodies (%j)", async (headers) => {
  const upstream = jest.spyOn(globalThis, "fetch").mockRejectedValue(new Error("unexpected dispatch"));
  const request = new NextRequest("https://app.example.test/api/proxy/auth/login", { method: "POST", headers });
  expect((await forwardBackendRequest(request, ["auth", "login"], "user")).status).toBe(403);
  expect((await streamPortalChat(request, "admin")).status).toBe(403);
  expect(upstream).not.toHaveBeenCalled();
});

it("allows a same-origin write without fetch metadata and refuses upstream redirects", async () => {
  const upstream = jest.spyOn(globalThis, "fetch").mockResolvedValueOnce(Response.json({ ok: true }));
  const request = new NextRequest("https://app.example.test/api/proxy/auth/logout", {
    method: "POST", headers: { origin: "https://app.example.test" },
  });
  const response = await forwardBackendRequest(request, ["auth", "logout"], "user");
  expect(response.status).toBe(200);
  expect(upstream.mock.calls[0][1]?.redirect).toBe("error");
});

it("preserves the password retry interval while preventing cached sign-in responses", async () => {
  jest.spyOn(globalThis, "fetch").mockResolvedValueOnce(Response.json(
    { detail: "Too many sign-in attempts." }, { status: 429, headers: { "Retry-After": "30" } },
  ));
  const request = new NextRequest("https://app.example.test/api/admin/auth/admin/login", {
    method: "POST", headers: { origin: "https://app.example.test" },
  });
  const response = await forwardBackendRequest(request, ["auth", "admin", "login"], "admin");
  expect(response.status).toBe(429);
  expect(response.headers.get("retry-after")).toBe("30");
  expect(response.headers.get("cache-control")).toBe("private, no-store");
});

it("keeps a same-origin chat stream private behind an HTTPS proxy", async () => {
  const upstream = jest.spyOn(globalThis, "fetch").mockResolvedValueOnce(new Response("data: done\n\n"));
  const request = new NextRequest("http://localhost:3000/api/proxy/chat/stream", {
    method: "POST",
    headers: { host: "pilot.example.test", origin: "https://pilot.example.test", "sec-fetch-site": "same-origin" },
  });
  const result = await streamPortalChat(request, "user");
  expect(result.status).toBe(200);
  expect(result.headers.get("cache-control")).toContain("private, no-store");
  expect(upstream.mock.calls[0][1]?.redirect).toBe("error");
});

it("forwards the Google callback without putting the code in the backend URL", async () => {
  const upstream = jest.spyOn(globalThis, "fetch").mockResolvedValueOnce(new Response(null, {
    status: 303, headers: { location: "/workspace", "set-cookie": "access_token=synthetic; Path=/; HttpOnly" },
  }));
  const request = new NextRequest("https://app.example.test/api/proxy/auth/google/callback?code=synthetic&state=test", {
    headers: { "sec-fetch-site": "cross-site", cookie: "vaultbi_google_oauth=signed.state; third_party=ignore" },
  });
  const result = await forwardBackendRequest(request, ["auth", "google", "callback"], "user");
  expect(upstream.mock.calls[0][0]).toMatch(/\/auth\/google\/callback$/);
  const init = upstream.mock.calls[0][1];
  expect(init).toMatchObject({ method: "POST", redirect: "manual" });
  expect(JSON.parse(String(init?.body))).toEqual({ code: "synthetic", state: "test", error: "" });
  expect(new Headers(init?.headers).get("cookie")).toBe("vaultbi_google_oauth=signed.state");
  expect(result.status).toBe(303);
  expect(result.headers.get("location")).toBe("/workspace");
  expect(result.headers.get("referrer-policy")).toBe("no-referrer");
  expect(result.headers.getSetCookie()).toEqual(["access_token=synthetic; Path=/; HttpOnly"]);
});

it("rejects callback redirects outside the VaultBI workspace", async () => {
  jest.spyOn(globalThis, "fetch").mockResolvedValueOnce(new Response(null, {
    status: 303, headers: { location: "https://example.test/workspace" },
  }));
  const result = await forwardBackendRequest(new NextRequest("https://app.example.test/api/proxy/auth/google/callback"),
    ["auth", "google", "callback"], "user");
  expect(result.status).toBe(403);
});

it("renews the admin portal and passes legacy cookies for the server to retire", async () => {
  const renewed = new Headers({ "Content-Type": "application/json" });
  renewed.append("Set-Cookie", "admin_access_token=new-admin; Path=/; HttpOnly");
  renewed.append("Set-Cookie", "admin_refresh_token=new-refresh; Path=/; HttpOnly");
  const upstream = jest.spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(new Response(null, { status: 401 }))
    .mockResolvedValueOnce(new Response(JSON.stringify({ user: { role: "admin" } }), { headers: renewed }))
    .mockResolvedValueOnce(new Response(JSON.stringify({ threads: [] }), { status: 200 }));

  const request = new NextRequest("http://localhost/api/admin/chat/threads", {
    headers: { cookie: "access_token=user; refresh_token=user-refresh; admin_access_token=expired; admin_refresh_token=old" },
  });
  const response = await forwardBackendRequest(request, ["chat", "threads"], "admin");
  expect(response.status).toBe(200);
  expect(response.headers.getSetCookie()).toEqual(renewed.getSetCookie());
  const initial = new Headers(upstream.mock.calls[0][1]?.headers);
  const retry = new Headers(upstream.mock.calls[2][1]?.headers);
  expect(initial.get("x-vaultbi-portal")).toBe("admin");
  expect(initial.get("cookie")).toBe("access_token=user; refresh_token=user-refresh; admin_access_token=expired; admin_refresh_token=old");
  expect(upstream.mock.calls[1][0]).toMatch(/\/auth\/admin\/refresh$/);
  expect(retry.get("x-vaultbi-portal")).toBe("admin");
  expect(retry.get("cookie")).toContain("admin_access_token=new-admin");
  expect(retry.get("cookie")).toContain("admin_refresh_token=new-refresh");
  expect(retry.get("cookie")).not.toContain("admin_refresh_token=old");
});

it("refuses admin management through the user proxy before dispatching", async () => {
  const upstream = jest.spyOn(globalThis, "fetch");
  const request = new NextRequest("https://app.example.test/api/proxy/admin/invitations");
  expect((await forwardBackendRequest(request, ["admin", "invitations"], "user")).status).toBe(403);
  expect(upstream).not.toHaveBeenCalled();
});

it("does not renew the session after a role-based denial", async () => {
  const upstream = jest.spyOn(globalThis, "fetch").mockResolvedValueOnce(
    new Response(JSON.stringify({ detail: "Forbidden" }), { status: 403 }),
  );
  const request = new NextRequest("http://localhost/api/proxy/chat/stream", {
    method: "POST", headers: { "sec-fetch-site": "same-origin", cookie: "access_token=active; refresh_token=held" },
    body: JSON.stringify({ question: "Show settlements" }),
  });
  expect((await streamPortalChat(request, "user")).status).toBe(403);
  expect(upstream).toHaveBeenCalledTimes(1);
});

it("reports a transient refresh failure to the admin activity handler as an outage", async () => {
  const upstream = jest.spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(new Response(null, { status: 401 }))
    .mockResolvedValueOnce(new Response(null, { status: 503 }));
  const request = new NextRequest("https://app.example.test/api/admin/auth/admin/activity", {
    method: "POST", headers: { "sec-fetch-site": "same-origin", cookie: "admin_access_token=expired; admin_refresh_token=held" },
  });
  const response = await forwardBackendRequest(request, ["auth", "admin", "activity"], "admin");
  expect(response.status).toBe(502);
  expect(response.headers.getSetCookie()).toEqual([]);
  expect(upstream).toHaveBeenCalledTimes(2);
});

it("preserves the intended admin page and session cookies while the backend restarts", async () => {
  const resolve = jest.mocked(resolvePortalSession);
  const request = new NextRequest("https://app.example.test/api/session/restore?page=/admin/model-studio&from=https://other.example/");
  resolve.mockResolvedValueOnce({ status: "backend_unavailable", detail: "Backend service unavailable." });
  resolve.mockResolvedValueOnce({
    status: "authenticated", user: { user_id: "synthetic", username: "Synthetic", email: "admin@example.test", role: "admin" },
    capabilities: { canExportCsv: true, canReviewApprovals: true },
    rotatedCookies: ["admin_access_token=restored; Path=/; HttpOnly"],
  });

  const outage = await restoreSession(request);
  const reconnect = new URL(outage.headers.get("location")!, request.url);
  expect(outage.headers.get("location")).toMatch(/^\/session\/reconnect\?/);
  expect(reconnect.pathname).toBe("/session/reconnect");
  expect(reconnect.searchParams.get("page")).toBe("/admin/model-studio");
  expect(reconnect.searchParams.has("from")).toBe(false);
  expect(outage.headers.getSetCookie()).toEqual([]);

  const restored = await restoreSession(request);
  expect(restored.headers.get("location")).toBe("/admin/model-studio");
  expect(restored.headers.getSetCookie()).toEqual(["admin_access_token=restored; Path=/; HttpOnly"]);
});

it("sends a genuinely expired admin session to sign-in and expires its cookies", async () => {
  jest.mocked(resolvePortalSession).mockResolvedValueOnce({ status: "unauthenticated", admin_exists: true });
  const request = new NextRequest("https://app.example.test/api/session/restore?page=/admin");
  const response = await restoreSession(request);
  expect(response.headers.get("location")).toBe("/admin/login");
  expect(response.headers.getSetCookie()).toEqual([
    expect.stringMatching(/^admin_access_token=;.*Max-Age=0/),
    expect.stringMatching(/^admin_refresh_token=;.*Max-Age=0/),
  ]);
});

it.each(["http://api.example.test", "https://me@api.example.test", "https://api.example.test/path",
  "https://api.example.test?secret", "invalid"])("rejects unsafe backend origins %s", value => {
  expect(() => backendOrigin(value)).toThrow(/^FASTAPI_INTERNAL_URL must be an HTTPS origin or a loopback HTTP origin\.$/);
});

it("accepts local backend and HTTPS deployment origins", () => {
  expect(backendOrigin("http://127.0.0.1:8000/")).toBe("http://127.0.0.1:8000");
  expect(backendOrigin("https://api.example.test")).toBe("https://api.example.test");
});

it("pins a hosted portal to its configured HTTPS host and secures the browser cookie", async () => {
  const origin = "https://app.example.test";
  jest.replaceProperty(process, "env", { ...process.env, APP_ENV: "production", APP_PUBLIC_ORIGIN: origin });
  const request = (host: string, scheme: string, source = origin) => new NextRequest("http://localhost/login", {
    method: "POST", headers: { host, "x-forwarded-proto": scheme, origin: source },
  });
  expect((await middleware(request("other.example.test", "https"))).status).toBe(403);
  expect((await middleware(request("app.example.test", "http"))).status).toBe(403);
  expect((await middleware(request("app.example.test", "https", "https://other.example.test"))).status).toBe(403);
  const accepted = await middleware(request("app.example.test", "https"));
  expect(accepted.status).toBe(200);
  expect(accepted.headers.get("set-cookie")).toMatch(/; Secure/i);
});

it.each([false, true])("relays only a backend-generated request ID (stream=%s)", async stream => {
  const id = "b".repeat(32);
  const upstream = jest.spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(new Response("failure", { status: 503, headers: { "x-request-id": id } }))
    .mockResolvedValueOnce(new Response("ok", { headers: { "x-request-id": "private-value" } }));
  const send = () => {
    const request = new NextRequest("https://app.example.test/api/proxy/chat/stream", {
      method: "POST", headers: { origin: "https://app.example.test", "x-request-id": "a".repeat(32) },
    });
    return stream ? streamPortalChat(request, "user") : forwardBackendRequest(request, ["chat", "stream"], "user");
  };
  expect((await send()).headers.get("x-request-id")).toBe(id);
  expect(new Headers(upstream.mock.calls[0][1]?.headers).has("x-request-id")).toBe(false);
  expect((await send()).headers.has("x-request-id")).toBe(false);
});

it("routes diagnostics privately and blocks the user proxy", async () => {
  const upstream = jest.spyOn(globalThis, "fetch").mockResolvedValue(Response.json({ scope: "worker" }));
  const path = ["admin", "operations", "metrics"];
  const request = new NextRequest("https://app.example.test/api/admin/admin/operations/metrics");
  expect((await forwardBackendRequest(request, path, "user")).status).toBe(403);
  expect(upstream).not.toHaveBeenCalled();
  const result = await forwardBackendRequest(request, path, "admin");
  expect(result.status).toBe(200);
  expect(result.headers.get("cache-control")).toBe("private, no-store");
  expect(String(upstream.mock.calls[0][0])).toMatch(/\/api\/v1\/admin\/operations\/metrics$/);
});
