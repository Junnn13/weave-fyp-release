import { forwardToBackend, unavailableResponse } from '@/lib/backend-proxy';
import { invalidOrigin } from '@/lib/request-boundary';
import { boundedBody, scopeHeaders } from '@/lib/upload-proxy';

async function handle(request: Request, context: {params:Promise<{action:string}>}) {
  if (invalidOrigin(request)) return Response.json({detail:{code:'invalid_origin'}},{status:403});
  const {action} = await context.params;
  if (!(request.method === 'GET' && action === 'session') && !(request.method === 'POST' && ['login','logout'].includes(action))) return new Response(null,{status:404});
  const headers = scopeHeaders(request);
  let body: Uint8Array | undefined;
  if (action === 'login') {
    if (!request.headers.get('content-type')?.startsWith('application/json')) return new Response(null,{status:415});
    headers.set('Content-Type','application/json');
    try { body = await boundedBody(request,4096); }
    catch { return new Response(null,{status:413}); }
  }
  try {return await forwardToBackend(`/api/auth/${action}`,{method:request.method,headers,body:body as BodyInit | undefined},true);}
  catch {return unavailableResponse();}
}
export const GET=handle;
export const POST=handle;
