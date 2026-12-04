"use client";
import { activeWeaveSession, responseFailure, APPLICATION_RESPONSE, GATEWAY_REJECTED } from '@/lib/errors';
import { FormEvent, useState } from 'react';

export default function Login() {
  const [password,setPassword]=useState('');
  const [pending,setPending]=useState(false);
  const [error,setError]=useState('');
  async function submit(event:FormEvent) {
    event.preventDefault(); if(pending)return;
    setPending(true);setError('');
    try {
      const response=await fetch('/api/weave/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password}),signal:AbortSignal.timeout(15000),redirect:'manual'});
      if(!response.ok) {
        const failure=await responseFailure(response,'sign-in');
        const controlled=response.headers.get('X-Weave-Response')===APPLICATION_RESPONSE;
        setError(response.status===401 && controlled && failure.code==='invalid_credentials'?'The password is incorrect. Check it and try again.':response.status===429 && controlled?'Too many sign-in attempts. Wait 15 minutes before trying again.':failure.kind==='gateway'||failure.kind==='boundary'?failure.message:'Sign-in is temporarily unavailable. Try again shortly or contact the researcher.');
        return;
      }
      if(!await activeWeaveSession(response)){setError(GATEWAY_REJECTED);return;}
      setPassword(''); window.location.replace(new URL('/', window.location.origin).href);
    } catch {setError('Sign-in could not connect. Check your connection and try again.');}
    finally {setPending(false);}
  }
  return <main className="login-page"><form className="login-card" onSubmit={submit}><span className="brand-symbol" aria-hidden="true">W</span><h1>Sign in to Weave</h1><p>Use your researcher password to access tasks and documents.</p><label htmlFor="password">Password</label><input id="password" name="password" type="password" autoComplete="current-password" required maxLength={1024} value={password} onChange={e=>setPassword(e.target.value)} disabled={pending}/>{error&&<p role="alert" className="form-error">{error}</p>}<button className="primary-button" disabled={pending}>{pending?'Signing in…':'Sign in'}</button></form></main>;
}
