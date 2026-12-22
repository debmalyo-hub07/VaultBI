/** @jest-environment node */

import { NextRequest } from "next/server";
import { forwardBackendRequest, streamPortalChat } from "@/lib/bff-proxy";
import { GET as restoreSession } from "@/app/api/session/restore/route";
import { resolvePortalSession } from "@/lib/server-session";

jest.mock("@/lib/server-session", () => ({ resolvePortalSession: jest.fn() }));

afterEach(() => jest.restoreAllMocks());

it("forwards the Google callback without putting the code in the backend URL", async () => {
  const upstream = jest.spyOn(globalThis, "fetch").mockResolvedValueOnce(new Response(null, {
    status: 303, headers: { location: "/workspace", "set-cookie": "access_token=synthetic; Path=/; HttpOnly" },
  }));
  const request = new NextRequest("https://app.example.test/api/proxy/auth/google/callback?code=synthetic&state=test", {
    headers: { cookie: "vaultbi_google_oauth=signed.state; third_party=ignore" },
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
    method: "POST", headers: { cookie: "access_token=active; refresh_token=held" },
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
    method: "POST", headers: { cookie: "admin_access_token=expired; admin_refresh_token=held" },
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
