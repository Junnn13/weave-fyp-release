import { proxyDocument } from "@/lib/upload-proxy";
export async function DELETE(request: Request, context: { params: Promise<{ id: string }> }) {
  return proxyDocument(request, (await context.params).id);
}
