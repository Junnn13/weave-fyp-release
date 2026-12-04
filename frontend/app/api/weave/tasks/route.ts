import { proxyTask } from "@/lib/task-proxy";
export const GET = (request: Request) => proxyTask(request);
export const POST = (request: Request) => proxyTask(request);
