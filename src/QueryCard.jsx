import React,{useId,useRef,useState} from 'react';
import {ArrowRight,ArrowRightLeft,CalendarDays,Check,CloudSun,MapPin,TrainFront,Users,X} from 'lucide-react';
import './query-card.css';

const localDate=(offset=0)=>{const day=new Date();day.setUTCDate(day.getUTCDate()+offset);return new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(day)};
export default function QueryCard({card,pending,errorMessage,onStart,onDismiss}){
 const id=useId(),request=useRef(crypto.randomUUID());
 const [values,setValues]=useState(()=>({origin:card.values?.origin||'',destination:card.values?.destination||'',date:card.values?.date||localDate(1),people:card.values?.people||1,include_weather:Boolean(card.values?.include_weather)}));
 const [error,setError]=useState('');
 const update=(key,value)=>{setValues(v=>({...v,[key]:value}));setError('');request.current=crypto.randomUUID()};
 const swap=()=>{setValues(v=>({...v,origin:v.destination,destination:v.origin}));setError('');request.current=crypto.randomUUID()};
 async function submit(e){e.preventDefault();const origin=values.origin.trim(),destination=values.destination.trim();if(!origin||!destination){setError('请填写出发地和目的地。');return}if(origin===destination){setError('出发地和目的地不能相同。');return}if(values.date<localDate()){setError('请选择今天或未来的乘车日期。');return}await onStart({...values,origin,destination,request_id:request.current,expected_message_id:card.message_id})}
 return <section className="query-card" aria-label="车次查询卡"><header><span className="query-card-icon"><TrainFront size={20}/></span><div><span className="query-eyebrow">RAIL JOURNEY</span><h3>这一程，从哪里出发？</h3></div><button type="button" className="query-dismiss" aria-label="关闭查询卡" disabled={pending} onClick={onDismiss}><X size={18}/></button></header><form onSubmit={submit}>
  <div className="query-stations"><label htmlFor={`${id}-origin`}><span><MapPin size={13}/>出发地</span><input id={`${id}-origin`} name="origin" autoComplete="off" placeholder="城市或车站" maxLength={80} required disabled={pending} value={values.origin} onChange={e=>update('origin',e.target.value)}/></label><button type="button" className="query-swap" onClick={swap} disabled={pending} aria-label="交换出发地和目的地"><ArrowRightLeft size={17}/></button><label htmlFor={`${id}-destination`}><span><MapPin size={13}/>目的地</span><input id={`${id}-destination`} name="destination" autoComplete="off" placeholder="想去的城市或车站" maxLength={80} required disabled={pending} value={values.destination} onChange={e=>update('destination',e.target.value)}/></label></div>
  <div className="query-options"><label htmlFor={`${id}-date`}><span><CalendarDays size={13}/>乘车日期</span><input id={`${id}-date`} type="date" required min={localDate()} disabled={pending} value={values.date} onChange={e=>update('date',e.target.value)}/></label><label htmlFor={`${id}-people`}><span><Users size={13}/>出行人数</span><select id={`${id}-people`} aria-label="出行人数" disabled={pending} value={values.people} onChange={e=>update('people',Number(e.target.value))}>{Array.from({length:10},(_,i)=><option key={i+1} value={i+1}>{i+1} 人</option>)}</select></label></div>
  <div className="query-date-shortcuts">{[['今天',0],['明天',1],['后天',2]].map(([label,offset])=><button type="button" key={label} disabled={pending} aria-pressed={values.date===localDate(offset)} onClick={()=>update('date',localDate(offset))}>{label}</button>)}</div>
  <label className="query-weather"><CloudSun size={19}/><span><b>顺便看看目的地天气</b><small>按你选择的乘车日期查询</small></span><input type="checkbox" checked={values.include_weather} disabled={pending} onChange={e=>update('include_weather',e.target.checked)}/><i aria-hidden="true"><Check size={11}/></i></label>
  {card.other_requests?.length>0&&<p className="query-extra">同时保留：{card.other_requests.map(q=>q.question).join('；')}</p>}
  {(error||errorMessage)&&<p className="query-card-error" role="alert">{error||errorMessage}</p>}
  <footer><span>单程查询 · 不生成路书</span><button type="submit" className="primary" disabled={pending}>{pending?'正在提交…':'开始查询'}<ArrowRight size={16}/></button></footer>
 </form></section>
}
