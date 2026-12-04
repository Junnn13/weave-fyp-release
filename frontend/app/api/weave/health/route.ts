import { forwardToBackend, unavailableResponse } from "@/lib/backend-proxy";

import { invalidOrigin } from "@/lib/request-boundary";

export async function GET(request: Request): Promise<Response> {
  if (invalidOrigin(request)) return Response.json({ detail: "Untrusted request origin" }, { status: 403 });
  try {
    return await forwardToBackend("/health");
  } catch {
    return unavailableResponse();
  }
}
