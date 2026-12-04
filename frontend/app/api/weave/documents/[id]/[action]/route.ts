import { proxyDocument } from '@/lib/upload-proxy';
export async function GET(request:Request,context:{params:Promise<{id:string;action:string}>}){
 const {id,action}=await context.params;
 if(action!=='preview' && action!=='download')return Response.json({detail:'Document is unavailable'},{status:404});
 return proxyDocument(request,id,action);
}
