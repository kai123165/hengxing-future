import React,{lazy,Suspense,useRef,useState} from 'react';
import {Compass,ArrowUpRight,ArrowRight,ArrowDown,MapPin,CalendarDays,TrainFront,CloudSun,BedDouble,Mountain,UtensilsCrossed,X} from 'lucide-react';
import {chinaToday} from './TripChoiceCard';
import {readPreferences} from './preferences';
import LandingAtmosphere from './LandingAtmosphere';
import LandingJourney from './LandingJourney';
import useLandingDepth from './useLandingDepth';
import './landing.css';
import './landing-journey.css';
const ExampleRoadbook=lazy(()=>import('./ExampleRoadbook'));
const partners=[[TrainFront,'交通'],[CloudSun,'天气'],[BedDouble,'住宿'],[Mountain,'景点'],[UtensilsCrossed,'餐饮']];
export default function LandingPage({onPlan,onNavigate}){
 const [values,setValues]=useState({origin:'',destination:'',departure:'',returning:''});
 const [explore,setExplore]=useState(false),[example,setExample]=useState(false),[error,setError]=useState('');
 const destinationInput=useRef();
 const root=useRef(),intro=useRef(),stage=useRef();
 const still=readPreferences().reducedMotion;
 useLandingDepth(root,intro,stage,still);
 function update(key,value){setError('');setValues(v=>({...v,[key]:value}))}
 function start(e){e?.preventDefault();const v=Object.fromEntries(Object.entries(values).map(([k,x])=>[k,x.trim()]).filter(([,x])=>x));if(v.returning&&!v.departure){setError('请先选择出发日期。');return}if(v.departure&&v.departure<chinaToday()){setError('出发日期请选择今天或之后。');return}if(v.departure&&v.returning){const nights=(Date.parse(v.returning)-Date.parse(v.departure))/86400000;if(nights<1||nights>13){setError('请选择2—14天的行程，返程日期需晚于出发日期。');return}}onPlan(v)}
 function selectDestination(city){update('destination',city);window.scrollTo({top:0,behavior:still?'instant':'smooth'});destinationInput.current?.focus({preventScroll:true})}
 return <main ref={root} className={'landing-page'+(still?' landing-still':'')} aria-label="衡行未来首页">
 <section className="landing-intro" ref={intro} aria-label="春日旅行场景"><div className="landing-stage" ref={stage}>
  <div className="landing-landscape" aria-hidden="true"/><div className="landing-shade" aria-hidden="true"/><div className="landing-lake-light" aria-hidden="true"/>
  <div className="landing-nearshore" aria-hidden="true"/><div className="landing-scene-progress" aria-hidden="true"/>
  <LandingAtmosphere still={readPreferences().reducedMotion}/>
  <header className="landing-header"><a className="landing-brand" href="#home" aria-label="衡行未来首页"><Compass strokeWidth={1.5}/><span>衡行未来<small>HENGXING FUTURE</small></span></a><nav className="landing-nav" aria-label="首页导航"><a href="#home" aria-current="page">首页</a><div className="landing-explore"><button aria-expanded={explore} aria-controls="landing-destinations" onClick={()=>setExplore(!explore)}>探索目的地</button>{explore&&<section id="landing-destinations" className="landing-destinations" onKeyDown={e=>{if(e.key==='Escape')setExplore(false)}}><div><b>下一程，想去哪里？</b><button aria-label="收起目的地" onClick={()=>setExplore(false)}><X size={16}/></button></div><p>选个目的地，在工作台继续安排。</p><div>{['北京','天津','西安','苏州','九寨沟','青岛'].map(city=><button key={city} onClick={()=>{update('destination',city);setExplore(false);destinationInput.current?.focus()}}>{city}<ArrowUpRight size={14}/></button>)}</div></section>}</div><button onClick={()=>onNavigate('reports')}>我的路书</button><button onClick={()=>onNavigate('agents')}>智能体协作</button><button className="landing-nav-start" onClick={start}>开始规划<ArrowUpRight size={17}/></button></nav></header>
  <section className="landing-hero"><div className="landing-eyebrow"><i/>多智能体协同，让旅行自然发生</div><h1>把向往的远方<br/>变成出发的方向</h1><p>从一句想去，到一份能出发的路书。<br/><span>车次、天气、路线与预算，一起安排妥当。</span></p><div className="landing-actions"><button className="landing-primary" onClick={start}>开始我的旅程<ArrowUpRight size={20}/></button><button className="landing-secondary" onClick={()=>setExample(true)}>看看示例路书<ArrowRight size={20}/></button></div></section>
  <form className="landing-trip" aria-label="首页旅行条件" onSubmit={start}><div className="landing-field"><MapPin size={27}/><label htmlFor="landing-origin"><span>出发地</span><input id="landing-origin" aria-label="首页出发地" autoComplete="off" maxLength={80} placeholder="你从哪里出发" value={values.origin} onChange={e=>update('origin',e.target.value)}/></label></div><div className="landing-field"><label htmlFor="landing-destination"><span>目的地</span><input id="landing-destination" ref={destinationInput} aria-label="首页目的地" autoComplete="off" maxLength={80} placeholder="今天想去哪里" value={values.destination} onChange={e=>update('destination',e.target.value)}/></label></div><div className="landing-field landing-dates"><CalendarDays size={26}/><div><span>出行时间</span><div><input type="date" aria-label="首页出发日期" min={chinaToday()} value={values.departure} onChange={e=>update('departure',e.target.value)}/><span>至</span><input type="date" aria-label="首页返程日期" min={values.departure||chinaToday()} value={values.returning} onChange={e=>update('returning',e.target.value)}/></div></div></div><button type="submit" className="landing-submit">让小序来规划<ArrowUpRight size={21}/></button>{error&&<p className="landing-form-error" role="alert">{error}</p>}</form>
  <footer className="landing-footer"><p><span/>一份路书，五位旅行伙伴<span/></p><div>{partners.map(([Icon,label])=><span key={label}><Icon size={25} strokeWidth={1.5}/>{label}</span>)}</div></footer>
  <button className="landing-scroll-cue" onClick={()=>document.getElementById('journey-discover-title')?.scrollIntoView({behavior:still?'instant':'smooth',block:'start'})}><span>向下滑动，靠近远方</span><ArrowDown size={18}/></button>
 </div></section>
 <LandingJourney onSelect={selectDestination} onPlan={start} onExample={()=>setExample(true)} onAgents={()=>onNavigate('agents')} still={still}/>
  {example&&<Suspense fallback={<div className="landing-example-loading" role="status">正在打开示例路书…</div>}><ExampleRoadbook onClose={()=>setExample(false)} onPlan={()=>{setExample(false);start()}}/></Suspense>}
 </main>;
}
