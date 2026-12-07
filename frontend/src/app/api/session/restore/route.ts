import { NextRequest, NextResponse } from "next/server";
import { resolvePortalSession } from "@/lib/server-session";

const adminPages = new Set(["/admin", "/admin/copilot", "/admin/governance", "/admin/model-studio", "/admin/users"]);

export async function GET(request: NextRequest) {
  const page = request.nextUrl.searchParams.get("page") ?? "/workspace";
  if (page !== "/workspace" && !adminPages.has(page)) {
    return NextResponse.json({ detail: "Invalid session destination." }, { status: 400 });
  }
  const portal = page === "/workspace" ? "user" : "admin";
  const session = await resolvePortalSession(portal, true);
  const destination = session.status === "authenticated" ? page : portal === "admin" ? "/admin/login" : "/login";
  const response = NextResponse.redirect(new URL(destination, request.url));
  response.headers.set("Cache-Control", "private, no-store");
  if (session.status === "authenticated") {
    for (const cookie of session.rotatedCookies) response.headers.append("Set-Cookie", cookie);
  }
  return response;
}
