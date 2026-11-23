import React,{memo,useEffect,useId,useMemo,useRef} from 'react';
import {Activity,Check,Layers3,ScanLine,ShieldCheck,Workflow} from 'lucide-react';
import {nodes} from './nodes';
import './orchestration.css';
import './robot-stage.css';
const crew=[{id:'traffic',x:120,color:'#8abff2',tool:'12306 / 高德',job:'铁路与市内交通'},{id:'hotel',x:360,color:'#e2c590',tool:'高德地点搜索',job:'住宿候选与位置'},{id:'weather',x:600,color:'#92dcd5',tool:'高德天气',job:'天气与出行影响'},{id:'spots',x:840,color:'#b7c98a',tool:'高德地点搜索',job:'景点候选与位置'},{id:'food',x:1080,color:'#d5a7b7',tool:'高德周边搜索',job:'餐饮候选与位置'}];
const labels={waiting:'等待分派',running:'正在工作',success:'已完成',failed:'执行失败',unused:'本次未调用'};
const crewSpeech={traffic:['正在查车次','正在整理路线'],hotel:['正在挑住宿','正在对比位置'],weather:['正在看天气','正在整理预报'],spots:['正在找景点','正在整理玩法'],food:['正在搜好吃的','正在整理餐饮']};
const speechY={traffic:358,hotel:358,weather:326,spots:358,food:339};
const modules=[
 {id:'router',x:36,y:78,title:'意图识别',label:'查看 Intent Router',hint:'理解你想查什么',icon:ScanLine,color:'#9ed8ea',route:'M254 110 C344 110 403 142 486 142'},
 {id:'scheduler',x:36,y:168,title:'任务调度',label:'查看 Adaptive Scheduler',hint:'匹配能力，安排分工',icon:Workflow,color:'#a9bcf1',route:'M254 200 C343 200 405 180 486 180'},
 {id:'engine',x:946,y:78,title:'LangGraph',label:'查看 LangGraph',hint:'执行任务，收集结果',icon:Layers3,color:'#91e4ce',route:'M946 110 C856 110 797 142 714 142'},
 {id:'validator',x:946,y:168,title:'明鉴 · 校验',label:'查看明鉴独立验证器',hint:'核对预算、时间和证据',icon:ShieldCheck,color:'#e6c999',route:'M946 200 C857 200 795 180 714 180'},
];
const moduleState={waiting:'待命',running:'执行中',success:'完成',failed:'未完成'};

function StageModule({module,state,paused,onSelect}){
 const {id,x,y,title,label,hint,icon:Icon,color,route}=module;
 const status=paused&&state==='running'?'已暂停':moduleState[state]||moduleState.waiting;
 const isLeft=x<600;
 return <g className={'mission-module '+state} style={{'--module-color':color}}>
  <path className="mission-module-wire" d={route}/>
  <g className="mission-module-button" role="button" tabIndex={0} aria-label={label} aria-description={status} transform={`translate(${x} ${y})`} onClick={()=>onSelect?.(id)} onKeyDown={e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();onSelect?.(id)}}}>
   <path className="mission-module-shell" d="M12 0H201L218 17V47L201 64H12Q0 64 0 52V12Q0 0 12 0Z" transform={isLeft?undefined:'translate(218 0) scale(-1 1)'}/>
   <circle className="mission-module-port" cx={isLeft?217:1} cy="32" r="3"/>
   <rect className="mission-module-icon-well" x="14" y="15" width="34" height="34" rx="9"/>
   <Icon x="22" y="23" width="18" height="18" className="mission-module-icon" aria-hidden="true"/>
   <text className="mission-module-title" x="59" y="29">{title}</text>
   <text className="mission-module-hint" x="59" y="47">{hint}</text>
   {state==='success'?<Check x="165" y="19" width="10" height="10" className="mission-module-indicator" aria-hidden="true"/>:<circle className="mission-module-indicator" cx="169" cy="24" r="2.6"/>}
   <text className="mission-module-status" x="178" y="28">{status}</text>
  </g>
 </g>;
}

function RobotSpeech({x,y,color,text,paused}){
 return <g className="robot-speech" transform={`translate(${x} ${y})`} pointerEvents="none" aria-hidden="true" style={{'--speech-color':color}}>
  <g className="robot-speech-pop">
   <path d="M-54 0H54Q64 0 64 10V18Q64 28 54 28H8L0 35L-8 28H-54Q-64 28-64 18V10Q-64 0-54 0Z"/>
   <circle cx="-48" cy="14" r="2.6" opacity={paused ? 0.5 : 1}/>
   <text x="7" y="14" dominantBaseline="central" textAnchor="middle">{text}</text>
  </g>
 </g>;
}

export function stageProgress(id,engine){return engine.states[id]==='success'?100:0}
const Robot=memo(function Robot({id,x,y,color,prefix,large=false,working=false}){return <g transform={'translate('+x+' '+y+') scale('+(large?1.7:1.48)+')'} className={'stage-robot '+(working?'working':'')} data-role={id} data-working={working}><ellipse cy="41" rx="39" ry="9" fill={color} opacity=".08"/><ellipse cy="39" rx="31" ry="7" fill="none" stroke={color} opacity=".4"/><g className="robot-body"><g className="robot-arm left"><path d="M-22 8Q-36 12-33 27l8 1 5-14" fill={'url(#'+prefix+'-metal)'} stroke="#b3c4ca" strokeWidth=".9"/><circle cx="-29" cy="28" r="5" fill={color}/></g><g className="robot-arm right"><path d="M22 8Q36 12 33 27l-8 1-5-14" fill={'url(#'+prefix+'-metal)'} stroke="#b3c4ca" strokeWidth=".9"/><circle cx="29" cy="28" r="5" fill={color}/></g><rect x="-18" y="2" width="36" height="30" rx="12" fill={'url(#'+prefix+'-body)'} stroke={color}/><path d="M-14 31v7h10v-6M4 32v6h10v-7" fill="#7b959a"/><path d="M-6-8v12H6V-8" fill="#9cb0b5"/><circle cy="15" r="5" fill={color} opacity=".7"/><path d="M-7 25h14" stroke={color} strokeWidth="1.5" opacity=".5"/>
<g className="robot-head"><rect x="-27" y="-44" width="54" height="40" rx="14" fill={'url(#'+prefix+'-metal)'} stroke="#c5d8de"/><rect x="-22" y="-36" width="44" height="24" rx="8" fill="#152832" stroke="#708e94" strokeWidth=".8"/><g fill={color} className="robot-eyes"><rect x="-14" y="-28" width="8" height="6" rx="3"/><rect x="6" y="-28" width="8" height="6" rx="3"/></g><path d="M-5-18q5 3 10 0" fill="none" stroke={color} strokeWidth="1.1"/>{id==='planner'?<><path d="M-31-20v-10q0-22 31-22t31 22v10" fill="none" stroke={color} strokeWidth="3"/><rect x="-34" y="-26" width="7" height="17" rx="3" fill={color}/><rect x="27" y="-26" width="7" height="17" rx="3" fill={color}/><path d="M30-10q-2 10-19 10" fill="none" stroke={color} strokeWidth="2"/><circle cx="10" r="3" fill={color}/><path d="M0-52v-11" stroke="#cadbdf" strokeWidth="2"/><circle cy="-66" r="4" fill={color}/></>:id==='hotel'?<path d="m-29-41 29-18 29 18z" fill={color} stroke="#e7ddba"/>:id==='traffic'?<><path d="M-23-42v-7q23-13 46 0v7" fill={color}/><rect x="-29" y="-45" width="58" height="5" rx="2" fill="#a6c0d4"/><path d="m-4-50 4-4 4 4-4 4z" fill="#e4eff5"/></>:id==='weather'?<><path d="M0-44v-13" stroke={color} strokeWidth="2"/><circle cy="-63" r="8" fill={color} opacity=".7"/><path d="M-13-63h-4M13-63h4M0-76v-4M-10-73l-3-3M10-73l3-3" stroke={color}/></>:id==='food'?<><path d="M-18-43v-10q-10-9-1-16 8-5 14 1 6-12 15-3 12-6 16 4 3 8-8 12v12" fill="#dbe7e7" stroke={color}/><path d="M-18-44h36" stroke={color} strokeWidth="3"/></>:<><path d="M-22-43q2-16 22-16t22 16" fill={color}/><path d="M-29-42h58" stroke={color} strokeWidth="4"/><path d="M-7-57v11M7-57v11" stroke="#d4e2b4" strokeWidth="2"/></>}
</g>
{working&&<g className="robot-work-console"><path d="M-26 40-15 23h40l-9 17z" fill={color} fillOpacity=".1" stroke={color} strokeWidth=".8"/><path d="M-14 29H18M-17 34H14" stroke={color} strokeWidth=".7" opacity=".7"/><rect className="robot-console-cursor" x="-10" y="27" width="8" height="2" rx="1" fill={color}/><circle className="robot-console-signal" cx="19" cy="28" r="1.4" fill={color}/></g>}</g></g>});
export default memo(function OrchestrationStage({engine,onSelect}){
 const prefix='stage'+useId().replaceAll(':',''),events=engine.events||[],simple=engine.simple||events.some(e=>e.query_only),paused=engine.status==='paused';
 const {planned,latest}=useMemo(()=>{const planned=new Set(),latest={};for(const e of events){if(e.event_type==='task.planned')planned.add(e.node);latest[e.node]=e}return {planned,latest}},[events]);
 const state=id=>crew.some(c=>c.id===id)&&planned.size&&!planned.has(id)?'unused':engine.states[id]||'waiting';
 const active=crew.filter(c=>state(c.id)==='running'),complete=crew.filter(c=>state(c.id)==='success').length;
 const canvas=useRef();
 useEffect(()=>{const el=canvas.current;if(el&&el.scrollWidth>el.clientWidth)el.scrollLeft=(el.scrollWidth-el.clientWidth)/2},[]);
 const leadWorking=active.length>0||state('planner')==='running';
 const leadSpeech=paused?'已暂停':({planning:'正在拆解需求',routing:'正在核对路线',synthesizing:simple?'正在汇总结果':'玩命制作中',validating:'正在配合复核',repairing:'正在修整方案',rendering:'正在整理路书'})[engine.phase]||(active.length?'正在协调分工':'正在工作');
 const crewStatus=id=>{
  if(paused)return '已暂停';
  const event=latest[id]?.event_type;
  if(event==='task.reasoning')return '正在想办法';
  return crewSpeech[id][event==='tool.finished'?1:0];
 };
 const edge=id=>state(id)==='running'?'active':state(id)==='success'?'finished':state(id)==='failed'?'broken':'';
 const name=id=>nodes.find(n=>n.id===id)?.alias||nodes.find(n=>n.id===id)?.name;
 const select=(e,id)=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();onSelect?.(id)}};
 const phase=id=>paused&&state(id)==='running'?'已暂停':latest[id]?.event_type==='task.reasoning'?'分析任务':latest[id]?.event_type==='tool.started'?'调用工具':labels[state(id)];
 return <section className={'mission-stage '+(paused?'is-paused':'')} aria-label="实时任务协同"><header className="mission-heading"><div><span>HENGXING FUTURE / MISSION CONTROL</span><h2>小序 · 旅行指挥中心</h2></div><div className="mission-live"><i/>{paused?'PAUSED':engine.status==='running'?'LIVE':engine.status==='done'?'COMPLETE':'STANDBY'}</div></header><div className="mission-metrics"><span><Activity size={12}/>工作中 <b>{active.length}</b> / 3</span><span>查询完成 <b>{complete}</b> / {planned.size||5}</span><span><ShieldCheck size={12}/>{simple?'专项查询':'独立验证'}</span><em>后端事件 · 实时状态</em></div>
 <div className={'dispatch-hud '+(active.length?'dispatching':'')}><span><Workflow size={15}/>{paused?'执行已暂停':active.length?'正在派发 / 执行':'调度中枢'}</span><div>{active.length?active.map(c=><span className="dispatch-target" style={{'--crew-color':c.color}} key={c.id}>→ {name(c.id)}<small>{phase(c.id)}</small></span>):<span className="dispatch-empty">{engine.status==='done'?(simple?'查询完成 · 即将返回答复':'任务完成 · 即将呈现路书'):'等待任务就绪'}</span>}</div><small>小序规划 · Scheduler 分派</small></div>
 <p className="mission-pan-hint">左右滑动舞台，查看全部机器人与分派连线</p>
 <div className="mission-canvas-scroll" ref={canvas} tabIndex="0" aria-label="机器人协作舞台，可横向滑动查看全部成员"><svg className="mission-canvas" viewBox="0 -32 1200 698" role="group" aria-label="主智能体、查询官和任务节点"><defs><linearGradient id={prefix+'-metal'} x2=".8" y2="1"><stop stopColor="#e0ecee"/><stop offset=".45" stopColor="#a2b9c1"/><stop offset="1" stopColor="#647f8b"/></linearGradient><linearGradient id={prefix+'-body'} x2="1" y2="1"><stop stopColor="#b4cbd0"/><stop offset="1" stopColor="#3f606c"/></linearGradient><radialGradient id={prefix+'-halo'}><stop stopColor="#75e4bd" stopOpacity=".15"/><stop offset="1" stopColor="#75e4bd" stopOpacity="0"/></radialGradient>{crew.map(c=><radialGradient key={c.id} id={prefix+'-aura-'+c.id}><stop stopColor={c.color} stopOpacity=".36"/><stop offset="1" stopColor={c.color} stopOpacity="0"/></radialGradient>)}<radialGradient id={prefix+'-leader-aura'}><stop stopColor="#91ebcb" stopOpacity=".35"/><stop offset="1" stopColor="#91ebcb" stopOpacity="0"/></radialGradient><pattern id={prefix+'-grid'} width="32" height="32" patternUnits="userSpaceOnUse"><path d="M32 0H0v32" fill="none" stroke="#23333c" strokeWidth=".5"/></pattern><filter id={prefix+'-glow'} x="-100%" y="-100%" width="300%" height="300%"><feGaussianBlur stdDeviation="4"/></filter></defs>
 <rect y="-32" width="1200" height="698" fill={'url(#'+prefix+'-grid)'} opacity=".5"/><ellipse cx="600" cy="240" rx="420" ry="250" fill={'url(#'+prefix+'-halo)'}/>
 <g className="mission-coordinates"><text x="30" y="29">LIVE / AGENT ORCHESTRATION</text><text x="1020" y="29">CAPACITY / 03</text></g>
 <g className="mission-side-nodes">{modules.filter(module=>!simple||module.id!=='validator').map(module=><StageModule key={module.id} module={module} state={state(module.id)} paused={paused} onSelect={onSelect}/>)}</g>
 <g role="button" tabIndex="0" aria-label="查看小序主智能体" aria-description={leadWorking?leadSpeech:undefined} onClick={()=>onSelect?.('planner')} onKeyDown={e=>select(e,'planner')} className={'mission-person mission-leader '+(leadWorking?'dispatching':'')}>
 {leadWorking&&<ellipse className="leader-active-halo" cx="600" cy="145" rx="120" ry="125" fill={'url(#'+prefix+'-leader-aura)'}/>}
 <ellipse cx="600" cy="229" rx="104" ry="21" fill="none" stroke="#79d6b6" opacity=".3"/><ellipse cx="600" cy="229" rx="84" ry="14" fill="none" stroke="#79d6b6" opacity=".65"/>
 <Robot id="planner" x={600} y={145} color="#91ebcb" prefix={prefix} large working={leadWorking}/>{leadWorking&&<RobotSpeech x={600} y={-21} color="#91ebcb" text={leadSpeech} paused={paused}/>}<text x="600" y="269" className="leader-name">小序 · 主 Agent</text><text x="600" y="288" className="leader-caption">{paused?'后续分派已暂停':active.length?'正在指挥：'+active.map(c=>name(c.id)).join(' · '):engine.status==='done'?'结果已汇总':'按需求选择合适的搭档'}</text>
 </g>
 {crew.map(c=>{const current=state(c.id),lit=current==='running',path=c.x===600?'M600 303C590 312 609 317 600 323':`M600 303C${600+(c.x-600)*.32} 349 ${c.x-(c.x-600)*.18} 300 ${c.x} ${speechY[c.id]-4}`;return <g key={c.id} data-agent-id={c.id} data-selected={lit} style={{'--crew-color':c.color}} className={'mission-member '+current}>
 <path className={'mission-route selection-route '+edge(c.id)} d={path} stroke={c.color}/>
 {lit&&<g className="main-dispatch-link" aria-hidden="true"><path className="selection-bloom" d={path} stroke={c.color} strokeWidth="8" fill="none"/><path className="selection-core" d={path} stroke={c.color}/>{!paused&&[0,1.13,2.26].map(delay=><circle key={delay} className="dispatch-particle" r="3.2" fill="#edfff7" stroke={c.color} strokeWidth="1.2"><animateMotion dur="3.4s" begin={'-'+delay+'s'} repeatCount="indefinite" path={path}/></circle>)}</g>}

 <g className="mission-person" role="button" tabIndex="0" aria-label={'查看'+name(c.id)+'，'+(paused&&lit?'已暂停':labels[current])} aria-description={lit?crewStatus(c.id):undefined} onClick={()=>onSelect?.(c.id)} onKeyDown={e=>select(e,c.id)}>
 <ellipse cx={c.x} cy="572" rx="89" ry="20" fill="none" stroke={c.color} opacity={lit?'.8':'.18'}/>
 {lit&&<><ellipse className="robot-active-halo" cx={c.x} cy="491" rx="78" ry="97" fill={'url(#'+prefix+'-aura-'+c.id+')'}/><ellipse className="robot-outline-ring" cx={c.x} cy="491" rx="83" ry="103" fill="none" stroke={c.color}/><ellipse className="mission-pulse-ring" cx={c.x} cy="572" rx="77" ry="17" fill="none" stroke={c.color}/></>}
 <Robot id={c.id} x={c.x} y={496} color={c.color} prefix={prefix} working={lit}/>{lit&&<RobotSpeech x={c.x} y={speechY[c.id]} color={c.color} text={crewStatus(c.id)} paused={paused}/>}<text x={c.x} y="616" className="crew-name">{name(c.id)}</text><text x={c.x} y="639" className="crew-role">{nodes.find(n=>n.id===c.id).name} · {paused&&lit?'已暂停':labels[current]}</text>
 </g></g>})}</svg></div>
 <div className="mission-activity-line"><i/><b>{paused?'后续分派已暂停':active.length?active.map(c=>name(c.id)).join('、')+'正在工作':engine.status==='done'?'本轮任务已完成':'等待任务分派'}</b><span>{events.at(-1)?.summary||'角色与调用链路会随真实事件点亮。'}</span></div>
 <div className="mission-job-cards">{crew.map(c=>{const current=state(c.id);return <button className={'mission-job '+current} style={{'--crew-color':c.color}} key={c.id} onClick={()=>onSelect?.(c.id)} aria-label={name(c.id)+'任务状态：'+labels[current]}><div><span>{name(c.id)}</span><small>{paused&&current==='running'?'已暂停':labels[current]}</small></div><h3>{c.job}</h3><p>{c.tool}</p><div className="mission-job-track"><i style={{width:stageProgress(c.id,engine)+'%'}}/></div><div className="mission-job-bottom"><span>{phase(c.id)}</span><b>{labels[current]}</b></div></button>})}</div><div className="mission-final-pipeline">{(simple?[['planner','小序整理信息'],['router','返回查询答复']]:[['planner','小序合成方案'],['validator','明鉴独立验证'],['output','小序渲染路书']]).map(([id,label],i)=><React.Fragment key={id}>{i>0&&<span>→</span>}<button className={state(id)} onClick={()=>onSelect?.(id)}>{state(id)==='success'?<Check size={12}/>:<Workflow size={12}/>} {label}</button></React.Fragment>)}<small>状态来自实际执行事件</small></div></section>
});
