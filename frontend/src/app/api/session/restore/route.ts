import { NextRequest, NextResponse } from "next/server";
import { resolvePortalSession } from "@/lib/server-session";
import { sessionNavigationParams, sessionPortal } from "@/lib/session-navigation";

export async function GET(request: NextRequest) {
  const page = request.nextUrl.searchParams.get("page") ?? "/workspace";
  const portal = sessionPortal(page);
  if (!portal) {
    return NextResponse.json({ detail: "Invalid session destination." }, { status: 400 });
  }
  const session = await resolvePortalSession(portal, true);
  const params = sessionNavigationParams(page, request.nextUrl.searchParams.get("from"));
  const signIn = portal === "admin" ? "/admin/login" : "/login";
  const destination = session.status === "authenticated" ? page : session.status === "backend_unavailable"
    ? `/session/reconnect?${params}` : params.get("from") ?? signIn;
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
