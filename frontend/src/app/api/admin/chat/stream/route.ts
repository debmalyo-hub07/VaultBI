import { NextRequest } from "next/server";
import { streamPortalChat } from "@/lib/bff-proxy";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function POST(req: NextRequest) {
  return streamPortalChat(req, "admin");
}
