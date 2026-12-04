const DEFAULT_BACKEND_URL = "http://127.0.0.1:8000";

export function backendBaseUrl(): string {
  const configured = process.env.WEAVE_BACKEND_URL ?? DEFAULT_BACKEND_URL;
  const url = new URL(configured);
  const loopbackHosts = new Set(["127.0.0.1", "localhost", "[::1]"]);
  if (url.protocol !== "http:" || !loopbackHosts.has(url.hostname)) {
    throw new Error("WEAVE_BACKEND_URL must be an HTTP loopback URL");
  }
  return url.origin;
}

export async function forwardToBackend(path: string, init?: RequestInit, secureCookies = false): Promise<Response> {
  const response = await fetch(`${backendBaseUrl()}${path}`, {
    ...init,
    cache: "no-store",
  });
  const body = await response.arrayBuffer();
  const headers = new Headers();
  const contentType = response.headers.get("content-type");
  const applicationMarker=response.headers.get("x-weave-response");
  if(applicationMarker==="application-v1")headers.set("X-Weave-Response",applicationMarker);
  for (const name of ["content-disposition","x-content-type-options"]) { const value=response.headers.get(name);if(value)headers.set(name,value); }
  const retryAfter = response.headers.get("retry-after");
  if (contentType) headers.set("content-type", contentType);
  if (retryAfter) headers.set("retry-after", retryAfter);
  for (const cookie of response.headers.getSetCookie()) {
    if (/^weave_(?:(upload|task)_scope|session)=/.test(cookie)) {
      const safeCookie = (secureCookies || cookie.startsWith("weave_session=")) && !/;\s*secure(?:;|$)/i.test(cookie) ? `${cookie}; Secure` : cookie;
      headers.append("set-cookie", safeCookie);
    }
  }
  headers.set("cache-control", "no-store");
  return new Response(response.status === 204 ? null : body, { status: response.status, headers });
}

export function unavailableResponse(): Response {
  return Response.json(
    {
      detail: {
        code: "backend_unreachable",
        message: "The local Weave backend is unreachable",
      },
    },
    { status: 502, headers:{"X-Weave-Response":"application-v1"} },
  );
}
