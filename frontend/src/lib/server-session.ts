import { cookies } from "next/headers";
import { FASTAPI_INTERNAL_URL, refreshBackendSession } from "./portal-refresh";
import type { SessionCapabilities } from "./types";

export interface ResolvedPortalUser {
  user_id: string;
  username: string;
  email: string;
  role: string;
}

export type ServerPortalSession =
  | {
      status: "authenticated";
      user: ResolvedPortalUser;
      capabilities: SessionCapabilities;
      admin_exists?: boolean;
      rotatedCookies: string[];
    }
  | {
      status: "unauthenticated";
      admin_exists?: boolean;
      refresh_available?: boolean;
    }
  | {
      status: "backend_unavailable";
      detail: string;
    };

function buildCookieString(
  allCookies: Array<{ name: string; value: string }>,
  portal: "user" | "admin",
): { header: string; hasRefresh: boolean } {
  const accessName = portal === "admin" ? "admin_access_token" : "access_token";
  const refreshName = portal === "admin" ? "admin_refresh_token" : "refresh_token";
  const relevant = allCookies.filter((c) => c.name === accessName || c.name === refreshName);
  const hasRefresh = relevant.some((c) => c.name === refreshName && Boolean(c.value));
  return {
    header: relevant.map((c) => `${c.name}=${c.value}`).join("; "),
    hasRefresh,
  };
}

export function mapCapabilities(role: string): SessionCapabilities {
  return {
    canExportCsv: ["admin", "finance_analyst", "compliance_officer"].includes(role),
    canReviewApprovals: role === "compliance_officer" || role === "admin",
  };
}

export async function resolvePortalSession(
  portal: "user" | "admin", allowRefresh = false,
): Promise<ServerPortalSession> {
  const cookieStore = await cookies();
  const { header: cookieHeader, hasRefresh } = buildCookieString(cookieStore.getAll(), portal);

  try {
    let adminExists: boolean | undefined;
    if (portal === "admin") {
      const statusRes = await fetch(`${FASTAPI_INTERNAL_URL}/api/v1/auth/admin/status`, {
        method: "GET",
        cache: "no-store",
      });
      if (!statusRes.ok) {
        return { status: "backend_unavailable", detail: "Backend status check failed." };
      }
      const statusJson = (await statusRes.json()) as { admin_exists: boolean };
      adminExists = statusJson.admin_exists;
    }

    if (!cookieHeader) {
      return { status: "unauthenticated", admin_exists: adminExists };
    }

    const mePath = portal === "admin" ? "/api/v1/auth/admin/me" : "/api/v1/auth/me";

    const meRes = await fetch(`${FASTAPI_INTERNAL_URL}${mePath}`, {
      method: "GET",
      headers: { cookie: cookieHeader },
      cache: "no-store",
    });

    if (meRes.ok) {
      const user = (await meRes.json()) as ResolvedPortalUser;
      return {
        status: "authenticated",
        user,
        capabilities: mapCapabilities(user.role),
        admin_exists: adminExists,
        rotatedCookies: [],
      };
    }

    if (meRes.status >= 500) {
      return { status: "backend_unavailable", detail: `Backend returned ${meRes.status}` };
    }

    // Only a route handler can forward rotated cookies to the browser.
    if (meRes.status === 401 && hasRefresh) {
      if (!allowRefresh) {
        return { status: "unauthenticated", admin_exists: adminExists, refresh_available: true };
      }
      const refresh = await refreshBackendSession(cookieHeader, portal);
      if (refresh.user && refresh.cookies.length) {
        const user = refresh.user as ResolvedPortalUser;
        return {
          status: "authenticated",
          user,
          capabilities: mapCapabilities(user.role),
          admin_exists: adminExists,
          rotatedCookies: refresh.cookies,
        };
      }
      if (refresh.status >= 500) {
        return { status: "backend_unavailable", detail: `Backend refresh returned ${refresh.status}` };
      }
    }

    return { status: "unauthenticated", admin_exists: adminExists };
  } catch {
    return { status: "backend_unavailable", detail: "Backend service unavailable." };
  }
}
