import { NextRequest } from "next/server";
import { FASTAPI_INTERNAL_URL, refreshBackendSession, type Portal } from "./portal-refresh";

export function filterCookiesForPortal(
  rawCookieHeader: string | null,
  portal: "user" | "admin",
): string | null {
  if (!rawCookieHeader) return null;
  const allowedNames =
    portal === "admin"
      ? new Set(["admin_access_token", "admin_refresh_token"])
      : new Set(["access_token", "refresh_token"]);

  const filtered = rawCookieHeader
    .split(";")
    .map((part) => part.trim())
    .filter((part) => {
      const eq = part.indexOf("=");
      if (eq <= 0) return false;
      const name = part.slice(0, eq).trim();
      return allowedNames.has(name);
    });

  return filtered.length > 0 ? filtered.join("; ") : null;
}

async function requestWithSession(
  target: string, init: RequestInit, headers: Headers, portal: Portal, renew: boolean,
) {
  const upstream = await fetch(target, { ...init, headers, cache: "no-store" });
  if (upstream.status !== 401 || !renew) return { upstream, rotatedCookies: [] };

  const renewed = await refreshBackendSession(headers.get("cookie"), portal);
  const name = portal === "admin" ? "admin_access_token" : "access_token";
  const access = renewed.cookies.find((cookie) => cookie.startsWith(`${name}=`));
  if (!access) return { upstream, rotatedCookies: [] };

  await upstream.body?.cancel();
  const retryHeaders = new Headers(headers);
  retryHeaders.set("cookie", access.split(";", 1)[0]);
  const retry = await fetch(target, { ...init, headers: retryHeaders, cache: "no-store" });
  return { upstream: retry, rotatedCookies: renewed.cookies };
}

export async function forwardBackendRequest(
  req: NextRequest,
  pathSegments: string[],
  portal: "user" | "admin",
): Promise<Response> {
  const targetUrl = `${FASTAPI_INTERNAL_URL}/api/v1/${pathSegments.join("/")}${req.nextUrl.search}`;

  const forwardHeaders = new Headers();
  const cookieHeader = filterCookiesForPortal(req.headers.get("cookie"), portal);
  const contentType = req.headers.get("content-type");
  const accept = req.headers.get("accept");

  if (cookieHeader) forwardHeaders.set("cookie", cookieHeader);
  if (contentType) forwardHeaders.set("content-type", contentType);
  if (accept) forwardHeaders.set("accept", accept);

  const method = req.method.toUpperCase();
  const body = method === "GET" || method === "HEAD" ? undefined : await req.arrayBuffer();

  try {
    const { upstream, rotatedCookies } = await requestWithSession(
      targetUrl, { method, body, signal: req.signal }, forwardHeaders, portal,
      ["chat", "bi", "admin"].includes(pathSegments[0]),
    );

    const outHeaders = new Headers();
    const passthroughKeys = [
      "content-type",
      "content-disposition",
      "x-export-sha256",
      "cache-control",
    ];
    for (const key of passthroughKeys) {
      const val = upstream.headers.get(key);
      if (val) outHeaders.set(key, val);
    }

    const setCookies =
      typeof upstream.headers.getSetCookie === "function"
        ? upstream.headers.getSetCookie()
        : [];
    for (const sc of [...rotatedCookies, ...setCookies]) {
      outHeaders.append("set-cookie", sc);
    }

    const payload = await upstream.arrayBuffer();
    return new Response(payload, {
      status: upstream.status,
      headers: outHeaders,
    });
  } catch {
    return new Response(JSON.stringify({ detail: "Backend service unavailable" }), {
      status: 502,
      headers: { "Content-Type": "application/json" },
    });
  }
}

export async function streamPortalChat(
  req: NextRequest,
  portal: "user" | "admin",
): Promise<Response> {
  const body = await req.text();
  const cookieHeader = filterCookiesForPortal(req.headers.get("cookie"), portal);

  try {
    const requestHeaders = new Headers({ "Content-Type": "application/json" });
    if (cookieHeader) requestHeaders.set("cookie", cookieHeader);
    const { upstream, rotatedCookies } = await requestWithSession(
      `${FASTAPI_INTERNAL_URL}/api/v1/chat/stream`, { method: "POST", body, signal: req.signal },
      requestHeaders, portal, true,
    );

    const headers = new Headers();
    for (const cookie of rotatedCookies) headers.append("Set-Cookie", cookie);
    if (!upstream.ok || !upstream.body) {
      const errText = await upstream.text();
      headers.set("Content-Type", "application/json");
      return new Response(errText || JSON.stringify({ detail: "Stream failed" }), {
        status: upstream.status,
        headers,
      });
    }

    headers.set("Content-Type", "text/event-stream; charset=utf-8");
    headers.set("Cache-Control", "no-cache, no-transform");
    headers.set("X-Accel-Buffering", "no");
    headers.set("x-vercel-ai-ui-message-stream", upstream.headers.get("x-vercel-ai-ui-message-stream") ?? "v1");
    return new Response(upstream.body, {
      status: upstream.status,
      headers,
    });
  } catch {
    return new Response(JSON.stringify({ detail: "Streaming backend unreachable" }), {
      status: 502,
      headers: { "Content-Type": "application/json" },
    });
  }
}
