import React,{memo,useMemo,useState} from 'react';
import {X} from 'lucide-react';
import {nodes} from './nodes';
import OrchestrationStage from './OrchestrationStage';
import RepairTimeline from './RepairTimeline';
import WorkflowDecisions from './WorkflowDecisions';
export function StateTag({state='waiting'}){return <span className={'state-tag '+state}>{({waiting:'等待',running:'执行中',success:'完成',failed:'未完成',unused:'未参与'})[state]}</span>}
export default memo(function ExecutionPanel({engine}){
 const [selected,setSelected]=useState(null),[view,setView]=useState('stage');
 const detail=useMemo(()=>selected?engine.events.filter(e=>e.node===selected).slice(-25):[],[engine.events,selected]);
 const node=nodes.find(n=>n.id===selected);
 return <section className="collaboration-view"><div className="execution-visual-tabs" role="group" aria-label="协同视图"><button className={view==='stage'?'active':''} aria-pressed={view==='stage'} onClick={()=>setView('stage')}>协同现场</button><button className={view==='detail'?'active':''} aria-pressed={view==='detail'} onClick={()=>setView('detail')}>执行详情</button></div>{view==='stage'?<OrchestrationStage engine={engine} onSelect={setSelected}/>:<div className="execution-detail-list">{nodes.map(n=>{const event=engine.events.findLast(e=>e.node===n.id);return <button key={n.id} onClick={()=>setSelected(n.id)}><b>{n.alias||n.name}</b><div><p>{event?.summary||'本轮尚未调用'}</p><small>{n.name}</small></div></button>})}</div>}<WorkflowDecisions events={engine.events}/><RepairTimeline events={engine.events} summary={engine.repairSummary}/>{selected&&<section className="execution-inspection" aria-label="节点执行详情"><header><b>{node?.alias||node?.name} · {node?.name}</b><button onClick={()=>setSelected(null)} aria-label="关闭节点详情"><X size={17}/></button></header>{detail.length?detail.map(e=><div key={e.event_id}><time>{e.timestamp?new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false}).format(new Date(e.timestamp)):''}</time><span>{e.summary}{node?.kind==='validator'&&e.agent_version&&<small className="execution-agent-version" title={e.executor_agent_id}>成员版本 v{e.agent_version}</small>}</span></div>):<p className="execution-empty">本轮还没有该节点的执行记录。</p>}</section>}</section>
});
