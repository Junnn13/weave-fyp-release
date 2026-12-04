import { readFileSync } from "node:fs";

const LOOPBACK = new Set(["localhost", "127.0.0.1", "[::1]"]);

/** Operator configuration only: never infer a public origin from forwarded headers. */
export function publicOrigin(): URL | null {
  try {
    let configured = process.env.WEAVE_PUBLIC_ORIGIN;
    if (!configured && process.env.WEAVE_PUBLIC_ORIGIN_FILE) {
      const raw = readFileSync(process.env.WEAVE_PUBLIC_ORIGIN_FILE, "utf8");
      if (raw.length > 1024) return null;
      configured = (JSON.parse(raw) as { origin?: string }).origin;
    }
    if (!configured || typeof configured !== "string") return null;
    const url = new URL(configured);
    const pinned=process.env.WEAVE_TAILSCALE_HOSTNAME;
    const exactTailscale = !!pinned && /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.ts\.net$/.test(pinned) && url.hostname===pinned;
    if (url.protocol !== "https:" || url.origin !== configured || url.username || url.password || url.port ||
      (!/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.trycloudflare\.com$/.test(url.hostname) && !exactTailscale)) return null;
    return url;
  } catch { return null; }
}

export function trustedOrigin(request: Request): string | null {
  try {
    const host = (request.headers.get("host") ?? new URL(request.url).host).toLowerCase();
    const local = new URL(`http://${host}`);
    if (host !== local.host || local.username || local.password || local.pathname !== "/" || local.search || local.hash) return null;
    if (LOOPBACK.has(local.hostname)) return local.origin;
    const remote = publicOrigin();
    return remote?.host === host ? remote.origin : null;
  } catch { return null; }
}

export function invalidOrigin(request: Request): boolean {
  const target = trustedOrigin(request);
  if (!target) return true;
  if (request.headers.get("sec-fetch-site") === "cross-site") {
    // External links and Access redirects are document navigation, not API authority.
    // Only the exact operator-configured HTTPS root gets this read-only exception.
    const publicDocumentNavigation = target.startsWith("https:") && request.method === "GET" &&
      new URL(request.url).pathname === "/" &&
      request.headers.get("sec-fetch-mode") === "navigate" &&
      request.headers.get("sec-fetch-dest") === "document";
    if (!publicDocumentNavigation) return true;
  }
  const origin = request.headers.get("origin");
  // Remote mutations require an explicit matching Origin. Local CLI compatibility remains.
  if (target.startsWith("https:") && !["GET", "HEAD", "OPTIONS"].includes(request.method) && !origin) return true;
  return !!origin && origin !== target;
}

export function secureRequestCookies(request: Request): boolean {
  return !invalidOrigin(request) && trustedOrigin(request)?.startsWith("https:") === true;
}
