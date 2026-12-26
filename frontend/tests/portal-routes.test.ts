/** @jest-environment node */
import { NextRequest } from "next/server";
import { GET as session } from "@/app/api/session/route";
import { GET as adminSession } from "@/app/api/admin/session/route";
import * as userProxy from "@/app/api/proxy/[...path]/route";
import * as adminProxy from "@/app/api/admin/[...path]/route";
import { forwardBackendRequest } from "@/lib/bff-proxy";
import { resolvePortalSession } from "@/lib/server-session";

jest.mock("@/lib/server-session", () => ({ resolvePortalSession: jest.fn() }));
jest.mock("@/lib/bff-proxy", () => ({ forwardBackendRequest: jest.fn() }));

const resolve = resolvePortalSession as jest.Mock;
describe.each([
  ["user", session, userProxy],
  ["admin", adminSession, adminProxy],
] as const)("%s session", (portal, get, proxy) => {
  test("returns only portal fields and passes on rotated cookies", async () => {
    const user = { user_id: "u", username: "Test", role: "finance_analyst", email: "member@example.test", extra: "omit" };
    resolve.mockResolvedValueOnce({ status: "authenticated", user, capabilities: { canExportCsv: true },
      rotatedCookies: ["synthetic=updated; HttpOnly", "previous=; Max-Age=0"] });
    const result = await get();
    expect(result.headers.get("cache-control")).toBe("private, no-store");
    expect(resolve).toHaveBeenLastCalledWith(portal, true);
    expect(result.headers.get("set-cookie")).toContain("synthetic=updated");
    expect(result.headers.get("set-cookie")).toContain("previous=");
    const data = await result.json();
    expect(data.authenticated).toBe(true);
    expect(data.user).toEqual({ username: user.username, email: user.email,
      ...(portal === "admin" ? { user_id: "u" } : { role: user.role }) });
    expect(data.capabilities).toEqual(portal === "admin" ? undefined : { canExportCsv: true });
  });

  test("distinguishes backend outage from expired session", async () => {
    resolve.mockResolvedValueOnce({ status: "backend_unavailable", detail: "Offline" })
      .mockResolvedValueOnce({ status: "unauthenticated", admin_exists: true });
    const unavailable = await get();
    expect(unavailable.status).toBe(502);
    expect(await unavailable.json()).toMatchObject({ authenticated: false, backend_unavailable: true });
    const expired = await get();
    for (const response of [expired, unavailable]) {
      expect(response.headers.get("cache-control")).toBe("private, no-store");
    }
    expect(expired.status).toBe(portal === "admin" ? 200 : 401);
    expect(await expired.json()).toEqual(portal === "admin" ? { authenticated: false, admin_exists: true } : { authenticated: false });
    expect(expired.headers.has("set-cookie")).toBe(false);
  });

  test.each(["GET", "POST", "PATCH", "PUT", "DELETE"] as const)("routes %s to the correct portal", async method => {
    const req = new NextRequest("http://localhost/api/test", { method });
    const path = ["chat", "threads"];
    const result = new Response("synthetic");
    (forwardBackendRequest as jest.Mock).mockResolvedValueOnce(result);
    expect(await proxy[method](req, { params: Promise.resolve({ path }) })).toBe(result);
    expect(forwardBackendRequest).toHaveBeenLastCalledWith(req, path, portal);
  });
});
