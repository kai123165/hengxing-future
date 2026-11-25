import { mockApi } from './mockApi.js';

let useMock = null; // null = undetected, true = mock, false = real

export async function api(path, body, method) {
  if (useMock === true) return mockApi(path, body, method);
  try {
    const response = await fetch('/api' + path, { method: method || (body ? 'POST' : 'GET'), headers: body ? { 'Content-Type': 'application/json' } : {}, body: body ? JSON.stringify(body) : undefined });
    if (!response.ok) throw new Error('HTTP ' + response.status);
    const ct = response.headers.get('content-type') || '';
    if (!ct.includes('application/json')) throw new Error('non-JSON response');
    const data = await response.json();
    if (useMock === null) useMock = false;
    return data;
  } catch (e) {
    useMock = true;
    console.log('[api] 后端不可用，切换到 Mock 模式');
    return mockApi(path, body, method);
  }
}
export function project(run){
 const events=run?.events||[], states={};
 for(const event of events)states[event.node]=event.status;
 const ended=['completed','waiting_user','cancelled','failed'].includes(run?.status);
 if(ended)for(const id in states)if(states[id]==='running')states[id]=run.status==='completed'?'success':'failed';
 return {backend:true,trace:run?.id,repairSummary:run?.quality_metrics?.repair_summary||events.findLast(e=>e.repair_summary)?.repair_summary,simple:Boolean(run?.simple),phase:run?.status,startedAt:run?.created_at,status:run?.status==='completed'?'done':run?.status==='waiting_user'?'negotiation':run?.status==='paused'?'paused':ended?'stopped':run?'running':'idle',events,states,frames:events,index:events.length,round:Math.max(0,...events.map(e=>e.repair_round||0))};
}
