import { forwardToBackend, unavailableResponse } from "@/lib/backend-proxy";
import { secureRequestCookies } from "@/lib/request-boundary";
import { boundedBody, invalidOrigin, scopeHeaders } from "@/lib/upload-proxy";

export async function POST(request: Request): Promise<Response> {
  if (invalidOrigin(request)) return Response.json({ detail: "Cross-origin execution is not permitted" }, { status: 403 });
  let body: Uint8Array;
  try {
    body = await boundedBody(request);
  } catch {
    return Response.json({ detail: "Request exceeds the 6 MiB limit or could not be read" }, { status: 413 });
  }

  const headers = scopeHeaders(request);
  headers.set("Content-Type", "application/json");
  try {
    return await forwardToBackend("/api/tasks/execute", {
      method: "POST",
      headers,
      body: body as BodyInit,
    }, secureRequestCookies(request));
  } catch {
    return unavailableResponse();
  }
}
