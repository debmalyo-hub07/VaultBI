import { NextRequest, NextResponse } from "next/server";
import { resolvePortalSession } from "@/lib/server-session";

const adminPages = new Set([
  "/admin", "/admin/copilot", "/admin/governance", "/admin/model-studio", "/admin/users", "/admin/invitations", "/admin/profile",
]);
const userPages = new Set(["/workspace", "/profile"]);
const fallbackPages = new Set([
  "/", "/features", "/workflow", "/security", "/legal/terms", "/legal/privacy", "/legal/copyright",
  "/login", "/signup", "/verify-otp", "/workspace", "/profile", "/admin/login", "/admin/setup", "/admin/accept-invitation",
]);

export async function GET(request: NextRequest) {
  const page = request.nextUrl.searchParams.get("page") ?? "/workspace";
  if (!userPages.has(page) && !adminPages.has(page)) {
    return NextResponse.json({ detail: "Invalid session destination." }, { status: 400 });
  }
  const portal = userPages.has(page) ? "user" : "admin";
  const session = await resolvePortalSession(portal, true);
  const from = request.nextUrl.searchParams.get("from");
  const destination = session.status === "authenticated" ? page : from && fallbackPages.has(from) ? from
    : portal === "admin" ? "/admin/login" : "/login";
  const response = NextResponse.redirect(new URL(destination, request.url));
  response.headers.set("Cache-Control", "private, no-store");
  if (session.status === "authenticated") {
    for (const cookie of session.rotatedCookies) response.headers.append("Set-Cookie", cookie);
  } else if (session.status === "unauthenticated") {
    const prefix = portal === "admin" ? "admin_" : "";
    for (const key of ["access_token", "refresh_token"]) {
      response.cookies.set(`${prefix}${key}`, "", { path: "/", maxAge: 0 });
    }
  }
  return response;
}
