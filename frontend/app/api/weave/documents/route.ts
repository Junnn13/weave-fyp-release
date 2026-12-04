import { proxyDocument } from "@/lib/upload-proxy";
export const GET = (request: Request) => proxyDocument(request);
export const POST = (request: Request) => proxyDocument(request);
