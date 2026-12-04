import { proxyDocumentLibrary } from "@/lib/upload-proxy";
export const GET = (request: Request) => proxyDocumentLibrary(request);
