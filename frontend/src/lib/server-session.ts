import { cache } from "react";
import { entryCookie, hasEntry } from "./admin-entry";
import { cookies, headers } from "next/headers";
import { redirect } from "next/navigation";
import { FASTAPI_INTERNAL_URL, refreshBackendSession } from "./portal-refresh";
import { sessionNavigationParams } from "./session-navigation";
import type { SessionCapabilities } from "./types";

export interface ResolvedPortalUser {
  user_id: string;
  username: string;
  display_name?: string | null;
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
  const hasRefresh = allCookies.some((c) => c.name === refreshName && Boolean(c.value));
  const hasAccess = allCookies.some((c) => c.name === accessName && Boolean(c.value));
  const sessionNames = new Set(["access_token", "refresh_token", "admin_access_token", "admin_refresh_token"]);
  return {
    header: hasAccess || hasRefresh
      ? allCookies.filter((c) => sessionNames.has(c.name)).map((c) => `${c.name}=${c.value}`).join("; ")
      : "",
    hasRefresh,
  };
}

export function mapCapabilities(role: string): SessionCapabilities {
  return {
    canExportCsv: ["admin", "finance_analyst", "compliance_officer"].includes(role),
    canReviewApprovals: role === "compliance_officer" || role === "admin",
  };
}

export const resolvePortalSession = cache(async function resolvePortalSession(
  portal: "user" | "admin", allowRefresh = false,
): Promise<ServerPortalSession> {
  const cookieStore = await cookies();
  const { header: cookieHeader, hasRefresh } = buildCookieString(cookieStore.getAll(), portal);

  try {
    let adminExists: boolean | undefined;
    if (portal === "admin") {
      const statusRes = await fetch(`${FASTAPI_INTERNAL_URL}/api/v1/auth/admin/status`, {
        method: "GET",
        redirect: "error",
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
      redirect: "error",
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
});

export async function redirectActivePortal(portal: "admin" | "user") {
  const jar = await cookies();
  const prefix = portal === "admin" ? "admin_" : "";
  if (!jar.has(`${prefix}access_token`) && !jar.has(`${prefix}refresh_token`)) return;
  if (portal === "admin" && !(await hasEntry(jar.get(entryCookie)?.value))) return;
  const destination = portal === "admin" ? "/admin" : "/workspace";
  const session = await resolvePortalSession(portal);
  if (session.status === "authenticated") redirect(destination);
  if (portal === "admin" && session.status === "backend_unavailable") {
    const current = (await headers()).get("x-vaultbi-page");
    redirect(`/session/reconnect?${sessionNavigationParams(destination, current)}`);
  }
  if (session.status === "unauthenticated" && session.refresh_available) {
    const current = (await headers()).get("x-vaultbi-page") ?? "/";
    redirect(`/api/session/restore?page=${destination}&from=${encodeURIComponent(current)}`);
  }
}
