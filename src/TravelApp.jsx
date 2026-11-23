import React,{lazy,Suspense,useEffect,useState} from 'react';
import LandingPage from './LandingPage';
const Workspace=lazy(()=>import('./LiveApp'));
const UnifiedTravelPreview=lazy(()=>import('./UnifiedTravelPreview'));
const pages=new Set(['chat','reports','agents','dashboard','members','tools','knowledge','settings']);
function route(){const [,page]=location.hash.match(/^#workspace(?:\/([a-z]+))?$/)||[];return {workspace:location.hash.startsWith('#workspace'),page:pages.has(page)?page:'chat'}}
export default function TravelApp(){
 const [preview,setPreview]=useState(()=>location.hash==='#preview');
 useEffect(()=>{const change=()=>setPreview(location.hash==='#preview');window.addEventListener('hashchange',change);window.addEventListener('popstate',change);return()=>{window.removeEventListener('hashchange',change);window.removeEventListener('popstate',change)}},[]);
 return preview?<Suspense fallback={<div className="landing-loading" role="status">正在打开同页规划预览…</div>}><UnifiedTravelPreview/></Suspense>:<ExistingTravelApp/>;
}
function ExistingTravelApp(){
 const [desktop]=useState(()=>window.matchMedia('(min-width:1024px)').matches);
 const [home,setHome]=useState(()=>desktop&&!route().workspace);
 const [opened,setOpened]=useState(()=>!desktop||route().workspace);
 const [entry,setEntry]=useState(()=>({id:crypto.randomUUID(),action:'navigate',page:route().page}));
 useEffect(()=>{function change(){const r=route();setHome(desktop&&!r.workspace);if(r.workspace){setOpened(true);setEntry({id:crypto.randomUUID(),action:'navigate',page:r.page})}}window.addEventListener('hashchange',change);window.addEventListener('popstate',change);return()=>{window.removeEventListener('hashchange',change);window.removeEventListener('popstate',change)}},[desktop]);
 function enter(next){setEntry({id:crypto.randomUUID(),...next});setOpened(true);setHome(false);history.pushState(null,'',`#workspace${next.page&&next.page!=='chat'?'/'+next.page:''}`);window.scrollTo(0,0)}
 function goHome(){setHome(true);history.pushState(null,'','#home');window.scrollTo(0,0)}
 return <>{desktop&&home&&<LandingPage onPlan={values=>enter({action:'plan',page:'chat',values})} onNavigate={page=>enter({action:'navigate',page})}/>}<div hidden={home} className="workspace-root">{opened&&<Suspense fallback={<div className="landing-loading" role="status">正在打开旅行工作台…</div>}><Workspace entry={desktop?entry:null} onHome={desktop?goHome:undefined}/></Suspense>}</div></>;
}
