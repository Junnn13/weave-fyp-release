import { NextRequest, NextResponse } from 'next/server';
import { backendBaseUrl } from '@/lib/backend-proxy';
import { invalidOrigin } from '@/lib/request-boundary';
import { APPLICATION_RESPONSE } from '@/lib/errors';
import { scopeHeaders } from '@/lib/upload-proxy';

export async function proxy(request: NextRequest) {
  if (invalidOrigin(request)) return NextResponse.json({detail:{code:'invalid_origin'}},{status:403,headers:{'X-Weave-Response':APPLICATION_RESPONSE}});
  if (['/api/weave/auth/login','/api/weave/health'].includes(request.nextUrl.pathname)) return NextResponse.next();
  let status = 503;
  try {
    const response=await fetch(`${backendBaseUrl()}/api/auth/session`, {headers:scopeHeaders(request),cache:'no-store',signal:AbortSignal.timeout(5000)});
    status=response.status;
  } catch { /* Fail closed when the backend cannot verify a session. */ }
  if (status===200) {
    const response=NextResponse.next(); response.headers.set('Cache-Control','no-store'); return response;
  }
  if (request.nextUrl.pathname.startsWith('/api/')) return NextResponse.json({detail:{code:status===401?'authentication_required':'authentication_unavailable'}},{status:status===401?401:503,headers:{'Cache-Control':'no-store','X-Weave-Response':APPLICATION_RESPONSE}});
  const url=request.nextUrl.clone(); url.pathname='/login'; url.search='';
  return NextResponse.redirect(url);
}
export const config = {matcher:['/','/api/weave/:path*']};
