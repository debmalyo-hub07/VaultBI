import { createHash } from "node:crypto";

export function backendOrigin(value: string): string {
  try {
    const url = new URL(value);
    const loopback = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
    if ((url.protocol === "https:" || (loopback && url.protocol === "http:")) &&
        (value === url.origin || value === url.origin + "/")) return url.origin;
  } catch {
    // URL parser errors may contain credentials.
  }
  throw new Error("FASTAPI_INTERNAL_URL must be an HTTPS origin or a loopback HTTP origin.");
}

export const FASTAPI_INTERNAL_URL = backendOrigin(process.env.FASTAPI_INTERNAL_URL || "http://127.0.0.1:8000");
export type Portal = "user" | "admin";

interface RefreshResult {
  status: number;
  cookies: string[];
  user?: unknown;
}

const inFlight = new Map<string, Promise<RefreshResult>>();

export function refreshBackendSession(cookieHeader: string | null, portal: Portal): Promise<RefreshResult> {
  const refreshName = portal === "admin" ? "admin_refresh_token" : "refresh_token";
  const refresh = cookieHeader?.split(/;\s*/).find((cookie) => cookie.startsWith(`${refreshName}=`));
  if (!refresh) return Promise.resolve({ status: 401, cookies: [] });

  const key = createHash("sha256").update(refresh).digest("hex");
  const pending = inFlight.get(key);
  if (pending) return pending;

  const path = portal === "admin" ? "/api/v1/auth/admin/refresh" : "/api/v1/auth/refresh";
  const request = fetch(`${FASTAPI_INTERNAL_URL}${path}`, {
    method: "POST",
    redirect: "error",
    headers: { cookie: cookieHeader ?? refresh },
    cache: "no-store",
  }).then(async (response) => ({
    status: response.status,
    cookies: response.ok ? response.headers.getSetCookie() : [],
    user: response.ok ? (await response.json()).user : undefined,
  })).finally(() => inFlight.delete(key));
  inFlight.set(key, request);
  return request;
}
