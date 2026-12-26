import { NextResponse } from "next/server";
import { resolvePortalSession } from "@/lib/server-session";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
const headers = { "Cache-Control": "private, no-store" };

export async function GET() {
  const result = await resolvePortalSession("user", true);

  if (result.status === "backend_unavailable") {
    return NextResponse.json(
      { authenticated: false, backend_unavailable: true, detail: result.detail },
      { status: 502, headers },
    );
  }

  if (result.status === "unauthenticated") {
    return NextResponse.json({ authenticated: false }, { status: 401, headers });
  }

  const res = NextResponse.json({
    authenticated: true,
    user: {
      username: result.user.username,
      email: result.user.email,
      role: result.user.role,
    },
    capabilities: result.capabilities,
  }, { headers });

  for (const sc of result.rotatedCookies) {
    res.headers.append("set-cookie", sc);
  }
  return res;
}
