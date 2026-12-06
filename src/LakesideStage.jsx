import React,{memo,useEffect,useMemo,useRef} from 'react';
import {BookOpen,Check,ChevronRight,Clock3,FileCheck2,Layers3,Leaf,LoaderCircle,Pause,ShieldCheck,Users,X} from 'lucide-react';
import {nodes} from './nodes';
import './orchestration.css';
import './lakeside-stage.css';

const crew=[
 {id:'traffic',x:100,y:248,top:39,color:'#80b8db',sprite:1,job:'铁路与市内交通'},
 {id:'hotel',x:300,y:271,top:43,color:'#d9bb79',sprite:2,job:'住宿候选与位置'},
 {id:'weather',x:500,y:288,top:46,color:'#7dbdb1',sprite:3,job:'天气与出行影响'},
 {id:'spots',x:700,y:271,top:43,color:'#9bb67a',sprite:4,job:'景点候选与位置'},
 {id:'food',x:900,y:248,top:39,color:'#d6a2ad',sprite:5,job:'餐饮候选与位置'},
];
const labels={waiting:'等待分派',running:'正在工作',success:'查询完成',failed:'暂未完成',unused:'本轮未调用'};
const speech={traffic:['正在查车次','正在整理路线'],hotel:['正在挑住宿','正在对比位置'],weather:['正在看天气','正在整理预报'],spots:['正在找景点','正在整理玩法'],food:['正在搜好吃的','正在整理餐饮']};
const moduleLabels={waiting:'待命',running:'执行中',success:'完成',failed:'未完成',unused:'本轮未调用'};
const reviewers=[
 {id:'validator',title:'明鉴 · 独立校验',hint:'核对预算、时间与证据',waiting:'等待查询完成',sprite:6,label:'查看明鉴独立验证器'},
 {id:'semantic_reviewer',title:'知微 · 语义复核',hint:'核对意图与表达一致性',waiting:'等待整合完成',sprite:7,label:'查看知微语义复核 Agent'},
];
const alias=id=>nodes.find(node=>node.id===id)?.alias||nodes.find(node=>node.id===id)?.name||id;

function Status({state,paused,children}){
 const Icon=paused&&state==='running'?Pause:state==='running'?LoaderCircle:state==='success'?Check:state==='failed'?X:Clock3;
 return <span className={'lake-state '+state}><Icon size={12}/>{children||moduleLabels[state]}</span>;
}
const Robot=memo(function Robot({id,sprite,working=false}){
 return <div className={'stage-robot '+(working?'working':'')} data-role={id} data-working={working} aria-hidden="true"><div className="robot-body"><div className="robot-head"><div className="lake-character" style={{backgroundPosition:`${sprite%4/3*100}% ${Math.floor(sprite/4)*100}%`}}/></div></div></div>;
});
function RobotSpeech({text}){
 return <svg className="robot-speech" viewBox="0 0 210 45" aria-hidden="true"><g className="robot-speech-pop"><path d="M12 1h186q11 0 11 11v14q0 10-11 10H38l-10 8 1-8H12Q1 36 1 25V12Q1 1 12 1Z"/><circle cx="17" cy="19" r="2.5"/><text x="112" y="20" dominantBaseline="central" textAnchor="middle">{text}</text></g></svg>;
}

const rentalTaskEvents = new Set(['task.planned','task.ready','task.queued','task.assigned','task.started',
 'task.retry_scheduled','task.succeeded','task.failed','task.skipped']);
const rentalHandoffPath = 'M128 268 C151 264 136 119 192 106';

function rentalStatus(events, runStatus, hasTraffic) {
 const task=events.findLast(event=>event.node==='rental'&&rentalTaskEvents.has(event.event_type));
 if(task?.event_type==='task.succeeded') {
  const result=events.findLast(event=>event.node==='rental'&&event.event_type==='rental.candidates_checked');
  return result?.status==='success'?{state:'success',label:'候选已查询'}:{state:'waiting',label:'门店待确认'};
 }
 if(runStatus==='stopped'||task?.status==='failed'||task?.status==='skipped')return {state:'failed',label:'门店待确认'};
 if(task?.status==='running'&&['running','paused'].includes(runStatus))return {state:'running',label:runStatus==='paused'?'已暂停':'正在比较取还车接驳'};
 const ready=task&&task.event_type!=='task.planned';
 return {state:'waiting',label:ready||!hasTraffic?'等待查询分派':'等待交通结果'};
}

function RentalPartner({status, paused, waitingForStation, hasTraffic, received, onSelect}) {
 const working=status.state==='running';
 const label=waitingForStation&&status.label==='等待交通结果'?'等待车站信息':status.label;
 return <>
  {hasTraffic&&<svg className={'lake-connections lake-rental-handoff '+(received?'received':'')} viewBox="0 0 1000 570" preserveAspectRatio="none" aria-hidden="true">
   <path className="lake-rental-path" d={rentalHandoffPath}/>
   {received&&working&&!paused&&<circle className="dispatch-particle" r="4" opacity="0"><animateMotion dur="1.4s" path={rentalHandoffPath}/><animate attributeName="opacity" values="0;1;1;0" keyTimes="0;.12;.85;1" dur="1.4s"/></circle>}
  </svg>}
  <div className="lake-rental-partner" data-agent-id="rental">
   <button className="mission-person" aria-label="查看租车查询官" aria-description={label} onClick={()=>onSelect?.('rental')}>
    <div className={'stage-robot '+(working?'working':'')} data-role="rental" data-working={working} aria-hidden="true">
     <div className="robot-body"><div className="robot-head"><img className="lake-rental-image" src="/images/agents/lake-rental-v1.png" alt="" width="166" height="166" decoding="async" draggable={false}/></div></div>
    </div>
    <h3 className="crew-name">小驰 · 租车查询官</h3>
    <span className="lake-rental-status"><Status state={status.state} paused={paused}>{label}</Status></span>
   </button>
   {working&&!paused&&<RobotSpeech text="正在比较取还车接驳"/>}
  </div>
 </>;
}
export function stageProgress(id,engine){return engine.states[id]==='success'?100:0}

export default memo(function LakesideStage({engine,onSelect}){
 const events=engine.events||[],simple=engine.simple||events.some(event=>event.query_only),paused=engine.status==='paused';
 const {planned,latest}=useMemo(()=>{const planned=new Set(),latest={};for(const event of events){if(event.event_type==='task.planned')planned.add(event.node);latest[event.node]=event;}return {planned,latest};},[events]);
 const state=id=>crew.some(member=>member.id===id)&&planned.size&&!planned.has(id)?'unused':engine.states[id]||'waiting';
 const active=crew.filter(member=>state(member.id)==='running'),used=crew.filter(member=>state(member.id)!=='unused');
 const rentalPlanned=!simple&&planned.has('rental');
 const rentalHasTraffic=planned.has('traffic');
 const rental=rentalPlanned?rentalStatus(events,engine.status,rentalHasTraffic):null;
 const rentalRunning=rental?.state==='running';
 const trafficDelivered=rentalHasTraffic&&rental?.label!=='等待交通结果'&&events.some(event=>event.node==='traffic'&&event.event_type==='task.succeeded'&&event.status==='success');
 const activeNames=[...active.map(member=>alias(member.id)),...(rentalRunning?[alias('rental')]:[])];
 const rentalFinished=rentalPlanned&&events.some(event=>event.node==='rental'&&event.event_type==='task.succeeded');
 const complete=crew.filter(member=>state(member.id)==='success').length+Number(rentalFinished);
 const total=used.length+Number(rentalPlanned);
 const canvas=useRef(null);
 useEffect(()=>{const el=canvas.current;if(el&&el.scrollWidth>el.clientWidth)el.scrollLeft=(el.scrollWidth-el.clientWidth)/2},[]);
 const leadWorking=['running','paused'].includes(engine.status)&&(activeNames.length>0||['planner','router','scheduler','engine','validator','semantic_reviewer','output'].some(id=>state(id)==='running'));
 const crewStatus=id=>paused?'已暂停':latest[id]?.event_type==='task.reasoning'?'正在想办法':speech[id][latest[id]?.event_type==='tool.finished'?1:0];
 const phaseText={planning:'正在拆解需求',routing:'正在核对路线',synthesizing:simple?'正在汇总查询结果':'正在整合旅行方案',validating:'正在核对行程',repairing:'正在调整方案',rendering:'正在整理路书'};
 const leadSpeech=paused?'协作已暂停':phaseText[engine.phase]||(activeNames.length?'正在协调伙伴分工':'正在处理你的需求');
 const leaderNote=engine.status==='idle'?'说说出行想法，我来安排伙伴':engine.status==='done'?'本轮结果已汇总，回对话看看吧':engine.status==='stopped'?'本轮已结束，可查看执行记录':engine.status==='negotiation'?'下一步的安排，需要你确认':leadSpeech;
 const heading=engine.status==='done'?'小序和伙伴，已完成这次协作':engine.status==='idle'?'小序和伙伴，等你说说下一程':paused?'旅程安排已暂停，随时可以继续':engine.status==='stopped'?'本轮协作已结束':engine.status==='negotiation'?'下一步安排，等你确认':simple?'小序和伙伴，正在查找出行信息':'小序和伙伴，正在安排你的旅程';
 let current=0;
 if(activeNames.length||['executing','routing','repairing'].includes(engine.phase))current=1;
 if(engine.phase==='synthesizing')current=2;
 if(!simple&&(['validator','semantic_reviewer'].some(id=>state(id)==='running')||engine.phase==='validating'))current=3;
 if(!simple&&(state('output')==='running'||engine.phase==='rendering'))current=4;
 const steps=simple?[{id:'router',name:'理解需求',label:'查看 Intent Router'},{id:'scheduler',name:'分工查询',label:'查看 Adaptive Scheduler'},{id:'planner',name:'汇总答复',label:'查看小序汇总答复'}]:[
  {id:'router',name:'理解需求',label:'查看 Intent Router'},{id:'scheduler',name:'分工查询',label:'查看 Adaptive Scheduler'},
  {id:'planner',name:'整合路线',label:'查看小序整合路线'},{id:'validator',name:'独立校验',label:'查看独立校验阶段'},{id:'output',name:'生成路书',label:'查看路书输出节点'},
 ];
 if(engine.status==='done')current=steps.length;
 const badge=paused?'已暂停':engine.status==='done'?'协作完成':engine.status==='running'?'正在协作':engine.status==='stopped'?'本轮已结束':engine.status==='negotiation'?'等待确认':'等待出发';
 const knownState=state('knowledge'),outputState=simple?(engine.status==='done'?'success':state('planner')):state('output');
 return <section className={'mission-stage lake-stage '+(paused?'is-paused':'')} data-status={engine.status} aria-label="实时任务协同">
  <header className="mission-heading"><div><h2>{heading}</h2><p>{simple?'按你的需求，找到合适的搭档':rentalPlanned?'一份路书，按需组队':'一份路书，五位旅行伙伴'}</p></div><div className="lake-heading-status"><div className={'mission-live '+engine.status}><i/>{badge}<Leaf size={18} aria-hidden="true"/></div><span className="lake-team-count" title={activeNames.length+' 位伙伴正在工作'}><Users size={13}/>{complete}/{total}<span>伙伴已完成</span></span></div></header>
  <div className="lake-progress" aria-label="协作阶段">{steps.map((step,index)=>{
   const reached=engine.status==='done'||index<current||(['stopped','negotiation'].includes(engine.status)&&state(step.id)==='success'),running=engine.status==='running'&&index===current;
   return <button key={step.id} className={(reached?'complete ':'')+(running?'current':'')} aria-current={running?'step':undefined} aria-label={step.label} aria-description={moduleLabels[state(step.id)]} onClick={()=>onSelect?.(step.id)}><span className="lake-step-dot">{reached?<Check size={11}/>:null}</span><b>{step.name}</b></button>;
  })}</div>
  <div className="lake-workspace"><div className="lake-team-area"><p className="mission-pan-hint">{rentalPlanned?'左右滑动，查看小驰和其他伙伴的进展':'左右滑动，看看每位伙伴的工作进展'}</p>
   <div className="mission-canvas-scroll" ref={canvas} tabIndex={0} aria-label="机器人协作舞台，可横向滑动查看全部成员"><div className="mission-canvas" role="group" aria-label="主智能体、查询官和任务节点">
    <div className="lake-ground" aria-hidden="true"/>
    <div className={'lake-leader '+(leadWorking?'dispatching':'')}><button className="mission-person mission-leader" aria-label="查看小序主智能体" aria-description={leaderNote} onClick={()=>onSelect?.('planner')}><Robot id="planner" sprite={0} working={leadWorking}/><h3>小序 · 主智能体</h3><p>{paused?'后续分派已暂停':engine.status==='done'?'本轮结果已汇总':activeNames.length?'正在协调：'+activeNames.join('、'):engine.status==='idle'?'把想法，变成出发计划':leadSpeech}</p></button><RobotSpeech text={leaderNote}/></div>
    {crew.map(member=>{
     const currentState=state(member.id),working=currentState==='running';
     const path=`M500 254 C${500+(member.x-500)*.4} 248 ${member.x} 234 ${member.x} ${member.y}`;
     return <div key={member.id} data-agent-id={member.id} data-selected={working} className={'mission-member '+currentState} style={{'--crew-color':member.color,'--crew-x':member.x/10+'%','--crew-top':member.top+'%'}}>
      <svg className="lake-connections" viewBox="0 0 1000 570" preserveAspectRatio="none" aria-hidden="true"><path className={'mission-route selection-route '+(working?'active':currentState==='success'?'finished':currentState==='failed'?'broken':'')} d={path}/><circle className="lake-route-end" cx={member.x} cy={member.y} r="2.6"/>{working&&<g className="main-dispatch-link"><path className="selection-core" d={path}/>{!paused&&[0,1.4].map(delay=><circle className="dispatch-particle" key={delay} r="2.7"><animateMotion dur="4.2s" begin={'-'+delay+'s'} repeatCount="indefinite" path={path}/></circle>)}</g>}</svg>
      <div className="lake-crew-position"><button className="mission-person" aria-label={'查看'+alias(member.id)+'，'+(paused&&working?'已暂停':labels[currentState])} aria-description={working?crewStatus(member.id):undefined} onClick={()=>onSelect?.(member.id)}><Robot id={member.id} sprite={member.sprite} working={working}/><h3 className="crew-name">{alias(member.id)}</h3><p className="crew-role">{nodes.find(node=>node.id===member.id).name}</p></button>
       <button className={'mission-job '+currentState} aria-label={alias(member.id)+'任务状态：'+labels[currentState]} title={member.job} onClick={()=>onSelect?.(member.id)}><Status state={currentState} paused={paused}>{paused&&working?'已暂停':working?crewStatus(member.id):labels[currentState]}</Status></button>
       {working&&<RobotSpeech text={crewStatus(member.id)}/>}
      </div>
     </div>;
    })}
    {rental&&<RentalPartner status={rental} paused={paused} waitingForStation={engine.transportMode!=='driving'} hasTraffic={rentalHasTraffic} received={trafficDelivered} onSelect={onSelect}/>}
   </div></div>
  </div><aside className="lake-review-rail" aria-label={simple?'查询与交付':'核对与交付'}><h3>{simple?'查询与交付':'核对与交付'}<Leaf size={17} aria-hidden="true"/></h3>
   {!simple&&reviewers.map(reviewer=><button key={reviewer.id} data-module-id={reviewer.id} className={'lake-review-card '+state(reviewer.id)} aria-label={reviewer.label} aria-description={paused&&state(reviewer.id)==='running'?'已暂停':moduleLabels[state(reviewer.id)]} onClick={()=>onSelect?.(reviewer.id)}><Robot id={reviewer.id} sprite={reviewer.sprite} working={state(reviewer.id)==='running'}/><div><h4>{reviewer.title}</h4><p>{reviewer.hint}</p><Status state={state(reviewer.id)} paused={paused}>{paused&&state(reviewer.id)==='running'?'已暂停':state(reviewer.id)==='waiting'?reviewer.waiting:moduleLabels[state(reviewer.id)]}</Status></div></button>)}
   {simple&&<div className="lake-query-note"><ShieldCheck size={23}/><h4>只查询你需要的信息</h4><p>本次按查询范围安排伙伴，查询结果会送回对话。</p><small>{active.length} 位伙伴工作中 · {complete}/{used.length} 已完成</small></div>}
   <button className={'lake-knowledge '+knownState} aria-label="查看资料检索" onClick={()=>onSelect?.('knowledge')}><BookOpen size={20}/><b>资料检索</b><Status state={knownState}>{knownState==='success'?'资料已检索':knownState==='waiting'?'尚未调用':moduleLabels[knownState]}</Status></button>
   <button className={'lake-output '+outputState} aria-label={simple?'查看查询答复整理':'查看路书输出'} onClick={()=>onSelect?.(simple?'planner':'output')}><FileCheck2 size={31}/><div><h4>{simple?'查询答复':'旅行路书'}</h4><p>{simple?(engine.status==='done'?'查询结果已返回':'查询完成后汇总答复'):outputState==='success'?'路书已生成':outputState==='running'?'正在整理路书':outputState==='failed'?'路书输出未完成':'整合与校验完成后生成'}</p></div></button>
  </aside></div>
  <div className="mission-activity-line"><i/><b>最新进展</b><span title={events.at(-1)?.summary}>{events.at(-1)?.summary||'说说你的出行想法，小序会按需安排伙伴。'}</span><button className="lake-flow-button" aria-label="查看 LangGraph" aria-description={moduleLabels[state('engine')]} onClick={()=>onSelect?.('engine')}><Layers3 size={15}/>流程<Status state={state('engine')}/></button><button onClick={()=>onSelect?.(events.at(-1)?.node||'planner')}>查看执行记录<ChevronRight size={16}/></button></div>
 </section>;
});
