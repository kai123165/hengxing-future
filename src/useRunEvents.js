import {startTransition,useEffect,useRef} from 'react';
import {api,API_BASE} from './services/api';
const terminal=new Set(['completed','waiting_user','failed','cancelled']);
export default function useRunEvents({run,sessionId,busy,setRun,onFinish}){
 const current=useRef();current.current={run,setRun,onFinish};
 useEffect(()=>{
  if(!run?.id||!busy)return;
  const runId=run.id,cursor=run.events?.at(-1)?.sequence||0;
  const stream=new EventSource(API_BASE+'/runs/'+runId+'/events?compact=true&after='+cursor);
  let queue=[],batchTimer,lastActivity=Date.now(),closed=false,finished=false,polling=false;
  function flush(){clearTimeout(batchTimer);batchTimer=null;if(closed||!queue.length)return;const batch=queue;queue=[];startTransition(()=>current.current.setRun(previous=>{
   if(!previous||previous.id!==runId)return previous;
   const last=previous.events?.at(-1)?.sequence||0,added=batch.filter(e=>e.sequence>last);
   if(!added.length)return previous;
   const latest=added.at(-1),fallback=({'run.completed':'completed','run.failed':'failed','run.cancelled':'cancelled','run.paused':'paused','user_input.required':'waiting_user'})[latest.event_type];
   return {...previous,status:latest.run_status||fallback||previous.status,events:[...(previous.events||[]),...added]};
  }))}
  function finish(){if(finished||closed)return;finished=true;stream.close();flush();current.current.onFinish(sessionId).catch(()=>{})}
  stream.onmessage=event=>{if(closed)return;let data;try{data=JSON.parse(event.data)}catch{return}if(data.run_id!==runId)return;lastActivity=Date.now();const {payload,decision,...light}=data;queue.push(light);if(!batchTimer)batchTimer=setTimeout(flush,80);if(terminal.has(data.run_status)||['run.completed','run.failed','run.cancelled','user_input.required'].includes(data.event_type))finish()};
  async function recover(){if(closed||finished||polling||document.visibilityState==='hidden')return;polling=true;try{const next=await api('/runs/'+runId+'?compact=true');if(closed||current.current.run?.id!==runId)return;current.current.setRun(previous=>!previous||previous.id!==runId?previous:next);if(terminal.has(next.status))finish()}catch{}finally{polling=false}}
  stream.onerror=()=>{recover()};
  const poll=setInterval(()=>{if(Date.now()-lastActivity>10000)recover()},12000);
  return()=>{flush();closed=true;stream.close();clearTimeout(batchTimer);clearInterval(poll)};
 },[run?.id,sessionId,Boolean(busy)]);
}
