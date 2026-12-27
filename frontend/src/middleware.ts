import { NextResponse, type NextRequest } from "next/server";

import { entryCookie, entryDestination, hasEntry, privateHeaders } from "@/lib/admin-entry";

// The trusted ingress must overwrite Host and X-Forwarded-Proto.
function acceptsDeployment(request: NextRequest): boolean {
  const env = process.env.APP_ENV?.trim().toLowerCase();
  const host = request.headers.get("host")?.toLowerCase();
  const local = /^(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$/.test(host ?? "");
  if (env === undefined || env === "development" || env === "test") {
    return process.env.NODE_ENV !== "production" || local;
  }
  if (!["production", "staging", "preview"].includes(env)) return false;
  const origin = process.env.APP_PUBLIC_ORIGIN?.trim().replace(/\/$/, "");
  const scheme = request.headers.get("x-forwarded-proto") ?? request.nextUrl.protocol.slice(0, -1);
  if (!host || local || scheme !== "https" || origin !== "https://" + host) return false;
  const source = request.headers.get("origin");
  return ["GET", "HEAD"].includes(request.method) || !source || source === origin;
}

export async function middleware(request: NextRequest) {
  if (!acceptsDeployment(request)) {
    return new NextResponse("Request rejected", { status: 403, headers: privateHeaders });
  }
  const { pathname, searchParams } = request.nextUrl;
  if (pathname === "/api/session" || pathname.startsWith("/api/proxy/")) return NextResponse.next();
  const privatePath = /^\/(?:api\/)?admin(?:\/|$)/i.test(pathname);
  const recovery = pathname === "/session/reconnect" || pathname === "/api/session/restore";
  const privateRecovery = recovery && ["page", "from"].some(field =>
    searchParams.getAll(field).some(value => /^\/admin(?:\/|$)/i.test(value)));
  if (privatePath || privateRecovery) {
    const destination = entryDestination(pathname);
    if (destination && request.method === "GET") {
      return NextResponse.next();
    }
    if (/^\/admin\/(login|create)\//i.test(pathname) || !(await hasEntry(request.cookies.get(entryCookie)?.value))) {
      return new NextResponse("Not Found", { status: 404, headers: privateHeaders });
    }
  }
  const headers = new Headers(request.headers);
  headers.set("x-vaultbi-page", request.nextUrl.pathname);
  const response = NextResponse.next({ request: { headers } });
  if (privatePath || privateRecovery) {
    for (const [name, value] of Object.entries(privateHeaders)) response.headers.set(name, value);
  }
  if (!request.cookies.get("vaultbi_browser")) {
    response.cookies.set("vaultbi_browser", crypto.randomUUID(), {
      httpOnly: true,
      secure: request.nextUrl.protocol === "https:" || request.headers.get("x-forwarded-proto") === "https",
      sameSite: "lax",
      path: "/",
      maxAge: 60 * 60 * 24 * 365,
    });
  }
  return response;
}

export const config = {
  matcher: ["/api/session", "/api/proxy/:path*", "/", "/about", "/features", "/workflow", "/security", "/demo", "/legal/:path*", "/login", "/signup",
    "/pending", "/recover", "/verify-otp", "/workspace", "/profile", "/admin/:path*", "/api/admin/:path*",
    "/api/session/restore", "/session/reconnect", "/join"],
};
