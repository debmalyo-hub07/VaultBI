import { NextResponse, type NextRequest } from "next/server";

import { entryCookie, entryDestination, hasEntry, privateHeaders } from "@/lib/admin-entry";

export async function middleware(request: NextRequest) {
  const { pathname, searchParams } = request.nextUrl;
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
  matcher: ["/", "/about", "/features", "/workflow", "/security", "/demo", "/legal/:path*", "/login", "/signup",
    "/pending", "/recover", "/verify-otp", "/workspace", "/profile", "/admin/:path*", "/api/admin/:path*",
    "/api/session/restore", "/session/reconnect", "/join"],
};
