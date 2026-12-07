import { NextRequest } from "next/server";
import { forwardBackendRequest } from "@/lib/bff-proxy";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

async function adminProxyRequest(
  req: NextRequest,
  context: { params: Promise<{ path: string[] }> },
): Promise<Response> {
  const { path } = await context.params;
  return forwardBackendRequest(req, path, "admin");
}

export const GET = adminProxyRequest;
export const POST = adminProxyRequest;
export const PATCH = adminProxyRequest;
export const PUT = adminProxyRequest;
export const DELETE = adminProxyRequest;
