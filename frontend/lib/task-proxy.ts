import { forwardToBackend, unavailableResponse } from "@/lib/backend-proxy";
import { secureRequestCookies } from "@/lib/request-boundary";
import { boundedBody, invalidOrigin, scopeHeaders } from "@/lib/upload-proxy";

export async function proxyTask(request: Request, segments: string[] = []): Promise<Response> {
  if (invalidOrigin(request)) return Response.json({detail:"Cross-origin task requests are not permitted"},{status:403});
  const path = segments.join("/");
  if (path && path !== "summary" && path !== "analytics" && path !== "intelligence" && !/^[a-f0-9]{32}(\/review|\/artifacts(?:\/[a-f0-9]{32}\/download)?)?$/.test(path)) return Response.json({detail:"Task is unavailable"},{status:404});
  const headers = scopeHeaders(request);
  let body: Uint8Array | undefined;
  if (["POST","PATCH"].includes(request.method)) {
    headers.set("Content-Type","application/json");
    try { body = await boundedBody(request); }
    catch { return Response.json({detail:"Request is too large"},{status:413}); }
  }
  try { return await forwardToBackend(`/api/tasks${path ? `/${path}` : ""}${new URL(request.url).search}`,{method:request.method,headers,body:body as BodyInit | undefined}, secureRequestCookies(request)); }
  catch { return unavailableResponse(); }
}
