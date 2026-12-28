import { NextRequest } from "next/server";
import { entryHeader } from "./admin-entry";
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

function sessionCookies(raw: string | null): string | null {
  const browser = raw?.split(/;\s*/).find((entry) => /^vaultbi_browser=[a-f0-9-]{36}$/.test(entry));
  return [filterCookiesForPortal(raw, "user"), filterCookiesForPortal(raw, "admin"), browser]
    .filter(Boolean).join("; ") || null;
}

function permittedOrigin(req: NextRequest): boolean {
  if (req.method === "GET" || req.method === "HEAD") return true;
  const site = req.headers.get("sec-fetch-site");
  if (site !== null && site !== "same-origin") return false;
  const origin = req.headers.get("origin");
  if (origin === null) return site === "same-origin";
  const host = req.headers.get("host");
  // Next normalizes 127.0.0.1 to localhost. Keep the two browser origins distinct.
  if (req.nextUrl.hostname === "localhost" && host?.split(":")[0] === "127.0.0.1") {
    return site === "same-origin" && origin === req.nextUrl.protocol + "//" + host;
  }
  if (origin === req.nextUrl.origin) return true;
  // Next can normalize the internal URL behind a TLS-terminating proxy.
  return site === "same-origin" && !!host && origin === `https://${host}`;
}

function copyRequestId(upstream: Response, headers: Headers) {
  const id = upstream.headers.get("x-request-id");
  if (id && /^[0-9a-f]{32}$/.test(id)) headers.set("X-Request-ID", id);
}

function requestDenied(): Response {
  return Response.json({ detail: "Request is outside this portal." }, {
    status: 403, headers: { "Cache-Control": "private, no-store" },
  });
}

async function requestWithSession(
  target: string, init: RequestInit, headers: Headers, portal: Portal, renew: boolean,
) {
  const upstream = await fetch(target, { ...init, headers, cache: "no-store" });
  if (upstream.status !== 401 || !renew) return { upstream, rotatedCookies: [] };

  const renewed = await refreshBackendSession(headers.get("cookie"), portal);
  if (renewed.status >= 500) {
    await upstream.body?.cancel();
    return { upstream: Response.json({ detail: "Backend service unavailable" }, { status: 502 }), rotatedCookies: [] };
  }
  const name = portal === "admin" ? "admin_access_token" : "access_token";
  const access = renewed.cookies.find((cookie) => cookie.startsWith(`${name}=`));
  if (!access) return { upstream, rotatedCookies: [] };

  await upstream.body?.cancel();
  const retryHeaders = new Headers(headers);
  const refreshName = portal === "admin" ? "admin_refresh_token" : "refresh_token";
  const cookies = headers.get("cookie")?.split(/;\s*/) ?? [];
  const otherCookies = cookies.filter((value) => !value.startsWith(`${name}=`) && !value.startsWith(`${refreshName}=`));
  const newRefresh = renewed.cookies.find((cookie) => cookie.startsWith(`${refreshName}=`));
  if (newRefresh) otherCookies.push(newRefresh.split(";", 1)[0]);
  retryHeaders.set("cookie", [access.split(";", 1)[0], ...otherCookies].join("; "));
  const retry = await fetch(target, { ...init, headers: retryHeaders, cache: "no-store" });
  return { upstream: retry, rotatedCookies: renewed.cookies };
}

export async function forwardBackendRequest(
  req: NextRequest,
  pathSegments: string[],
  portal: "user" | "admin",
): Promise<Response> {
  if (!permittedOrigin(req) || pathSegments.some((segment) => !/^[\w.-]+$/.test(segment) || segment === "." || segment === "..")) {
    return requestDenied();
  }
  const [namespace, authPortal, authAction] = pathSegments;
  if ((portal === "user" && (namespace === "admin" || (namespace === "auth" && authPortal === "admin"))) ||
      (portal === "admin" && namespace === "auth" && authPortal !== "admin")) {
    return requestDenied();
  }
  const googleAuth = portal === "user" && namespace === "auth" && authPortal === "google";
  const googleCallback = googleAuth && authAction === "callback" && pathSegments.length === 3 && req.method === "GET";
  if (googleAuth && authAction === "callback" && !googleCallback) return requestDenied();
  const search = googleCallback ? "" : req.nextUrl.search;
  const targetUrl = `${FASTAPI_INTERNAL_URL}/api/v1/${pathSegments.join("/")}${search}`;
  const forwardHeaders = new Headers({ "X-VaultBI-Portal": portal });
  const rawCookies = req.headers.get("cookie");
  const googleCookies = googleAuth ? (rawCookies ?? "").split(/;\s*/)
    .filter((value) => /^vaultbi_google_(oauth|password)=[A-Za-z0-9_.-]+$/.test(value)) : [];
  const cookieHeader = [sessionCookies(rawCookies), ...googleCookies].filter(Boolean).join("; ");
  const contentType = googleCallback ? "application/json" : req.headers.get("content-type");
  const accept = req.headers.get("accept");

  if (cookieHeader) forwardHeaders.set("cookie", cookieHeader);
  if (contentType) forwardHeaders.set("content-type", contentType);
  if (accept) forwardHeaders.set("accept", accept);

  const method = googleCallback ? "POST" : req.method.toUpperCase();
  const body = googleCallback
    ? JSON.stringify(Object.fromEntries(["code", "state", "error"].map((key) => [key, req.nextUrl.searchParams.get(key) ?? ""])))
    : method === "GET" || method === "HEAD" ? undefined : await req.arrayBuffer();

  try {
    const { upstream, rotatedCookies } = await requestWithSession(
      targetUrl, { method, body, signal: req.signal, redirect: googleCallback ? "manual" : "error" }, forwardHeaders, portal,
      ["chat", "bi", "admin"].includes(namespace) || (namespace === "auth" &&
        (["activity", "profile", "security"].includes(authPortal === "admin" ? authAction : authPortal) ||
          (googleAuth && ["account", "start", "password"].includes(authAction)))),
    );

    const outHeaders = new Headers();
    copyRequestId(upstream, outHeaders);
    const passthroughKeys = [
      "content-type",
      "content-disposition",
      "x-export-sha256",
      "retry-after",
      "cache-control",
    ];
    for (const key of passthroughKeys) {
      const val = upstream.headers.get(key);
      if (val) outHeaders.set(key, val);
    }
    outHeaders.set("Cache-Control", "private, no-store");
    if (googleCallback) {
      outHeaders.set("Referrer-Policy", "no-referrer");
      if (upstream.status === 303) {
        const location = upstream.headers.get("location") ?? "";
        if (!/^\/(workspace|profile|signup\?google=invitation|login\?google=pending|(?:login|signup|profile)\?google=(?:account|failed|linked))$/.test(location)) {
          return requestDenied();
        }
        outHeaders.set("Location", location);
      }
    }

    const setCookies =
      typeof upstream.headers.getSetCookie === "function"
        ? upstream.headers.getSetCookie()
        : [];
    for (const sc of [...rotatedCookies, ...setCookies]) {
      outHeaders.append("set-cookie", sc);
    }

    const payload = await upstream.arrayBuffer();
    if (method === "POST" && upstream.ok) {
      const path = pathSegments.join("/");
      const logout = portal === "admin" && ["auth/admin/logout", "auth/admin/profile/password"].includes(path);
      const accepted = portal === "user" && path === "auth/admin-invitation/accept";
      if (accepted || logout) {
        const cookie = await entryHeader(req, logout);
        if (cookie) outHeaders.append("set-cookie", cookie);
      }
    }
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
  if (!permittedOrigin(req)) return requestDenied();
  const body = await req.text();
  const cookieHeader = sessionCookies(req.headers.get("cookie"));

  try {
    const requestHeaders = new Headers({ "Content-Type": "application/json", "X-VaultBI-Portal": portal });
    if (cookieHeader) requestHeaders.set("cookie", cookieHeader);
    const { upstream, rotatedCookies } = await requestWithSession(
      `${FASTAPI_INTERNAL_URL}/api/v1/chat/stream`, { method: "POST", body, signal: req.signal, redirect: "error" },
      requestHeaders, portal, true,
    );

    const headers = new Headers({ "Cache-Control": "private, no-store, no-transform" });
    copyRequestId(upstream, headers);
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
