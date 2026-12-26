import type { NextRequest } from "next/server";

// Server-only discovery gate. Authentication and authorization remain with FastAPI.
export const entryCookie = "vaultbi_entry";
const duration = 8 * 60 * 60;
const encoder = new TextEncoder();

function configuredKey() {
  const value = process.env.VAULTBI_ADMIN_ENTRY;
  return value && /^[a-f0-9]{64}$/.test(value) ? value : null;
}

export function entryDestination(path: string): string | null {
  const key = configuredKey();
  if (!key) return null;
  if (path === "/admin/login/" + key) return "/admin/login";
  if (path === "/admin/create/" + key) return "/admin/invitations";
  return null;
}

async function signingKey(key: string) {
  return crypto.subtle.importKey("raw", encoder.encode(key), { name: "HMAC", hash: "SHA-256" },
    false, ["sign", "verify"]);
}

export async function entryHeader(req: NextRequest, clear = false) {
  const key = configuredKey();
  if (!key && !clear) return null;
  let value = "";
  if (key && !clear) {
    const expiry = Math.floor(Date.now() / 1000) + duration;
    const signature = await crypto.subtle.sign("HMAC", await signingKey(key), encoder.encode("entry:" + expiry));
    value = expiry + "." + Array.from(new Uint8Array(signature), b => b.toString(16).padStart(2, "0")).join("");
  }
  const secure = req.nextUrl.protocol === "https:" || req.headers.get("x-forwarded-proto") === "https";
  return entryCookie + "=" + value + "; Path=/; HttpOnly; SameSite=Lax; Max-Age=" +
    (clear ? 0 : duration) + (secure ? "; Secure" : "");
}

export async function hasEntry(cookie: string | undefined) {
  const key = configuredKey();
  const match = /^(\d{10})\.([a-f0-9]{64})$/.exec(cookie ?? "");
  if (!key || !match || Number(match[1]) <= Date.now() / 1000) return false;
  const signature = Uint8Array.from(match[2].match(/../g)!, pair => parseInt(pair, 16));
  return crypto.subtle.verify("HMAC", await signingKey(key), signature, encoder.encode("entry:" + match[1]));
}

export const privateHeaders = {
  "Cache-Control": "private, no-store",
  "Referrer-Policy": "no-referrer",
  "X-Robots-Tag": "noindex, nofollow",
};

// A route handler can return a relative Location without middleware normalizing
// the host. This keeps the cookie on the browser's origin, including behind a proxy.
export async function openEntry(request: NextRequest) {
  const destination = entryDestination(request.nextUrl.pathname);
  if (!destination || request.method !== "GET") {
    return new Response("Not Found", { status: 404, headers: privateHeaders });
  }
  const needsLogin = destination === "/admin/invitations" && !request.cookies.has("admin_access_token")
    && !request.cookies.has("admin_refresh_token");
  return new Response(null, { status: 303, headers: {
    ...privateHeaders,
    Location: needsLogin ? "/admin/login?next=invitations" : destination,
    "Set-Cookie": (await entryHeader(request))!,
  } });
}
