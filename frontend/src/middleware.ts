import { NextResponse, type NextRequest } from "next/server";

export function middleware(request: NextRequest) {
  const headers = new Headers(request.headers);
  headers.set("x-vaultbi-page", request.nextUrl.pathname);
  const response = NextResponse.next({ request: { headers } });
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
    "/verify-otp", "/workspace", "/profile", "/admin/:path*"],
};
