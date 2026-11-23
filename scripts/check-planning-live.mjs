import {mkdirSync} from 'node:fs';
mkdirSync('.qa',{recursive:true});
// Explicit synthetic inputs; no saved user requests are sent to external services.
import {writeFile} from 'node:fs/promises';
import assert from 'node:assert/strict';

const base='http://127.0.0.1:8000';
const day=offset=>new Date(Date.now()+8*3600_000+offset*86400_000).toISOString().slice(0,10);
async function api(path,body){
 const r=await fetch(base+path,body?{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(body)}:{});
 const value=await r.json();assert.ok(r.ok,JSON.stringify(value));return value;
}
const session=await api('/api/sessions',{});
let run=await api(`/api/sessions/${session.id}/runs`,{
 requirements:{origin:'北京',destination:'天津',departure:day(3),returning:day(4),people:1,rooms:1,budget_cents:200000,preferences:['轻松节奏']},
 request_id:'planning-solver-live-'+Date.now(),
});
console.log(JSON.stringify({session_id:session.id,run_id:run.id,status:run.status}));
let phase='';
for(let index=0;index<360;index++){
 run=await api(`/api/runs/${run.id}`);
 if(run.status!==phase){phase=run.status;console.log(JSON.stringify({status:phase,event:run.events?.at(-1)?.summary}));}
 if(['completed','waiting_user','failed','cancelled'].includes(run.status))break;
 await new Promise(resolve=>setTimeout(resolve,2000));
}
const record=run.plans?.find(p=>p.id===run.selected_plan_id)||run.plans?.find(p=>p.markdown);
const result={session_id:session.id,run_id:run.id,status:run.status,failure:run.failure,
 calculation:record?.plan.computation,validation:record?.validation,
 events:run.events?.filter(e=>e.event_type.startsWith('schedule.')||e.event_type==='plan.repair_exhausted').map(e=>({event_type:e.event_type,summary:e.summary})),
 markdown_characters:record?.markdown?.length||0};
await writeFile('.qa/planning-live-smoke.json',JSON.stringify(result,null,2),'utf8');
console.log(JSON.stringify({status:run.status,failure:run.failure,markdown_characters:result.markdown_characters,engine:result.calculation?.engine,solver_status:result.calculation?.status}));
assert.equal(run.status,'completed');
assert.equal(result.calculation.engine,'ortools-cp-sat');
assert.ok(['OPTIMAL','FEASIBLE'].includes(result.calculation.status));
assert.ok(!result.validation.issues.some(i=>i.status==='fail'&&i.code!=='BUDGET_EXCEEDED'));
assert.ok(result.validation.total_cents<=run.requirements.budget_cents+40000);
assert.ok(result.markdown_characters>3000);
