import { mockApi } from './mockApi.js';

const isLocal = ['localhost', '127.0.0.1'].includes(window.location.hostname);
export const API_BASE = isLocal ? '/api' : '/functions/v1/app';
const allowMock = import.meta.env.VITE_ENABLE_MOCK === 'true';
let useMock = null; // null = undetected, true = mock, false = real

export async function api(path, body, method) {
  if (useMock === true) return mockApi(path, body, method);
  try {
    const response = await fetch(API_BASE + path, { method: method || (body ? 'POST' : 'GET'), headers: body ? { 'Content-Type': 'application/json' } : {}, body: body ? JSON.stringify(body) : undefined, signal: AbortSignal.timeout ? AbortSignal.timeout(120000) : undefined });
    if (!response.ok) {
      const text = await response.text();
      let detail = text;
      try { detail = JSON.parse(text).detail || text; } catch {}
      const error = new Error(typeof detail === 'string' ? detail : '请求未通过校验');
      error.httpStatus = response.status;
      throw error;
    }
    const ct = response.headers.get('content-type') || '';
    if (!ct.includes('application/json')) throw new Error('non-JSON response');
    const data = await response.json();
    if (useMock === null) useMock = false;
    return data;
  } catch (e) {
    if (e.name === 'TimeoutError' || e.name === 'AbortError') throw new Error('请求超时，请检查后端服务或网络后重试。');
    if (allowMock && !isLocal && useMock === null && !e.httpStatus) {
      useMock = true;
      console.log('[api] 已启用 Mock 模式');
      return mockApi(path, body, method);
    }
    throw e;
  }
}
export function project(run){
 const events=run?.events||[], states={};
 for(const event of events)states[event.node]=event.status;
 const ended=['completed','waiting_user','cancelled','failed'].includes(run?.status);
 if(ended)for(const id in states)if(states[id]==='running')states[id]=run.status==='completed'?'success':run.status==='waiting_user'?'waiting':'failed';
 return {backend:true,trace:run?.id,repairSummary:run?.quality_metrics?.repair_summary||events.findLast(e=>e.repair_summary)?.repair_summary,simple:Boolean(run?.simple),transportMode:run?.requirements?.transport_mode,phase:run?.status,startedAt:run?.created_at,status:run?.status==='completed'?'done':run?.status==='waiting_user'?'negotiation':run?.status==='paused'?'paused':ended?'stopped':run?'running':'idle',events,states,frames:events,index:events.length,round:Math.max(0,...events.map(e=>e.repair_round||0))};
}
