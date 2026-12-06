import React,{useId,useRef,useState} from 'react';
import {CalendarDays,CarFront,Check,Compass,Users,Wallet,ArrowRight,SlidersHorizontal,X,Pencil} from 'lucide-react';

export function chinaToday(){return new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date())}
export function addDays(value,days){if(!value)return '';const d=new Date(value+'T00:00:00Z');d.setUTCDate(d.getUTCDate()+days);return d.toISOString().slice(0,10)}
function lengthOf(c){if(!c.departure||!c.returning)return null;const days=Math.round((Date.parse(c.returning)-Date.parse(c.departure))/86400000)+1;return (days>=2&&days<=14)?days:null}
function dateLabel(value){if(!value)return '';return new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',month:'long',day:'numeric',weekday:'short'}).format(new Date(value+'T00:00:00Z'))}
function Options({label,icon:Icon,options,value,onChange,disabled,custom}){
 const [customOpen,setCustomOpen]=useState(()=>Boolean(custom&&value!=null&&!options.some(o=>o.value===value)));
 const customId=useId(),input=useRef(null);
 const invalid=custom&&value!=null&&(!Number.isInteger(value)||value<custom.min||value>custom.max);
 return <fieldset className="trip-choice-group"><legend><Icon size={15}/>{label}</legend><div className="trip-choice-options">{options.map(o=>{const selected=!customOpen&&value===o.value;return <button key={String(o.value)} type="button" aria-pressed={selected} disabled={disabled} onClick={()=>{setCustomOpen(false);onChange(o.value)}} className={selected?'selected':''}><span>{o.label}{o.detail&&<small>{o.detail}</small>}</span>{selected&&<Check size={14}/>}</button>})}{custom&&<button type="button" className={customOpen?'selected':''} aria-pressed={customOpen} aria-expanded={customOpen} aria-controls={customId} disabled={disabled} onClick={()=>{setCustomOpen(true);requestAnimationFrame(()=>input.current?.focus())}}><Pencil size={13}/>自定义</button>}</div>
 {custom&&customOpen&&<div id={customId} className="trip-choice-number"><label>{custom.label}<span className="trip-choice-number-field"><input ref={input} aria-label={custom.label} type="number" inputMode="numeric" min={custom.min} max={custom.max} step={1} disabled={disabled} value={value??''} aria-invalid={invalid||undefined} onChange={e=>onChange(e.target.value===''?undefined:Number(e.target.value))}/><span>{custom.unit}</span></span></label><small className={invalid?'invalid':''}>{invalid?`请输入 ${custom.min}—${custom.max} 之间的整数`:`${custom.min}—${custom.max} ${custom.unit}`}</small></div>}
 </fieldset>
}
export default function TripChoiceCard({initial={},resolvedDestination=null,pending=false,onSave,onStart,onDismiss}){
 const [choice,setChoice]=useState(()=>({origin:'',destination:'',transport_mode:'rail',budget_policy:'reference',preferences:[],hard_constraints:[],...initial}));
 const [hardConstraintsText,setHardConstraintsText]=useState(()=>(initial.hard_constraints||[]).join('；'));
 const matchingDestination=resolvedDestination?.input_name===choice.destination?.trim()?resolvedDestination:null;
 const resolvedCity=matchingDestination?.city?.replace(/市$/,'')||'';
 const resolvedName=matchingDestination?.name||choice.destination;
 const destinationLabel=resolvedCity&&!resolvedName.startsWith(resolvedCity)?`${resolvedCity} · ${resolvedName}`:resolvedName;
 const [duration,setDuration]=useState(()=>lengthOf(initial));
 const today=chinaToday(),days=duration??lengthOf(choice);
 const dates=[{value:addDays(today,1),label:'明天出发'},{value:addDays(today,2),label:'后天出发'},{value:addDays(today,7),label:'下周出发'}].map(o=>({...o,detail:dateLabel(o.value)}));
 const set=(key,value)=>setChoice(c=>({...c,[key]:value}));
 function departure(value){setChoice(c=>({...c,departure:value,...((duration||lengthOf(c))?{returning:addDays(value,(duration||lengthOf(c))-1)}:{})}))}
 function chooseDays(value){setDuration(value??null);setChoice(c=>({...c,...(Number.isInteger(value)&&value>=2&&value<=14?(c.departure?{returning:addDays(c.departure,value-1)}:c.returning?{departure:addDays(c.returning,1-value)}:{}):{returning:undefined})}))}
 const required=['origin','destination','departure','returning','people','rooms','budget_cents'];
 const missing=required.filter(k=>!choice[k]);
 const valid=!missing.length&&Number.isInteger(choice.people)&&Number.isInteger(choice.rooms)&&Number.isInteger(days)&&Boolean(lengthOf(choice))&&choice.departure>=today&&choice.people>=1&&choice.people<=10&&choice.rooms>=1&&choice.rooms<=10&&choice.budget_cents>0&&choice.budget_cents<=100000000&&Boolean(choice.origin?.trim()&&choice.destination?.trim());
 const complete=Boolean(initial.departure&&initial.returning&&initial.people&&initial.rooms&&initial.budget_cents);
 const payload=()=>{const {origin,destination,transport_mode,rental_car,departure,returning,people,rooms,budget_cents,budget_policy,preferences}=choice;return {origin,destination,transport_mode,rental_car,departure,returning,people,rooms,budget_cents,budget_policy,preferences,hard_constraints:hardConstraintsText.split(/[；\n]/).map(v=>v.trim()).filter(Boolean)}};
 const budgetOptions=[200000,300000,500000,800000];
 const knownBudget=choice.budget_cents&&!budgetOptions.includes(choice.budget_cents)?[{value:choice.budget_cents,label:`¥${choice.budget_cents/100}`,detail:'已提供的预算'}]:[];
 return <section className="live-confirm trip-choice-card" aria-label="行程选择卡"><div className="trip-choice-heading"><span className="trip-choice-emblem"><Compass size={23}/></span><div><span className="overline">MAKE IT YOUR TRIP</span><h3>{complete?'出行需求确认':'选择出行安排'}</h3></div>{(choice.origin||destinationLabel)&&<span className="trip-choice-route">{choice.origin||"出发地待选"} → {destinationLabel||"目的地待选"}</span>}{onDismiss&&<button type="button" className="trip-choice-close" disabled={pending} aria-label="关闭行程选择卡" title="收起卡片，保留已记录条件" onClick={onDismiss}><X size={17}/></button>}</div><p>已说过的条件会预先选好，其他点一点就能补齐，也可以自定义。</p>
 <div className="live-form"><label>出发地<input placeholder="例如：北京" value={choice.origin} disabled={pending} onChange={e=>set('origin',e.target.value)}/></label><label>目的地<input placeholder="例如：成都" value={choice.destination} disabled={pending} onChange={e=>set('destination',e.target.value)}/></label></div>
 <div className="trip-choice-travel">
  <Options label="交通方式" icon={Compass} options={[{value:'rail',label:'公共交通',detail:'火车 / 高铁'},{value:'driving',label:'自驾',detail:'驾车往返与当地出行'}]} value={choice.transport_mode} onChange={value=>set('transport_mode',value)} disabled={pending}/>
  <div className="trip-choice-date">
   <Options label="出发日期" icon={CalendarDays} options={dates} value={choice.departure} onChange={departure} disabled={pending}/>
   {choice.departure&&!dates.some(d=>d.value===choice.departure)&&<div className="trip-choice-known"><Check size={12}/>已选 {dateLabel(choice.departure)}</div>}
   <details className="trip-choice-custom"><summary>选择其他日期</summary><div className="live-form"><label>自定义出发日期<input type="date" min={today} value={choice.departure||''} disabled={pending} onChange={e=>departure(e.target.value)}/></label><label>自定义返程日期<input type="date" min={choice.departure?addDays(choice.departure,1):today} value={choice.returning||''} disabled={pending} onChange={e=>{setDuration(null);set('returning',e.target.value)}}/></label></div></details>
  </div>
 </div>
 <Options label="租车需求" icon={CarFront} options={[{value:false,label:'无需租车'},{value:true,label:'需要租车',detail:choice.transport_mode==='rail'?'抵达后查取车门店':'出发地查取车门店'}]} value={Boolean(choice.rental_car)} onChange={value=>set('rental_car',value)} disabled={pending}/>
 <Options label="行程天数" icon={CalendarDays} options={[{value:2,label:'2 天 1 晚',detail:'周末轻出游'},{value:3,label:'3 天 2 晚',detail:'多留一点慢时光'},{value:5,label:'5 天 4 晚'},{value:7,label:'7 天 6 晚'},{value:14,label:'14 天 13 晚'}]} value={days} onChange={chooseDays} disabled={pending} custom={{label:'自定义行程天数',min:2,max:14,unit:'天'}}/>
 <div className="trip-choice-two"><Options label="出行人数" icon={Users} options={[1,2,3,4].map(n=>({value:n,label:n+' 人'}))} value={choice.people} onChange={n=>set('people',n)} disabled={pending} custom={{label:'自定义人数',min:1,max:10,unit:'人'}}/><Options label="住宿房间" icon={Users} options={[1,2,3,4].map(n=>({value:n,label:n+' 间'}))} value={choice.rooms} onChange={n=>set('rooms',n)} disabled={pending} custom={{label:'自定义房间数',min:1,max:10,unit:'间'}}/></div>
 <Options label="全程总预算" icon={Wallet} options={[...budgetOptions.map(n=>({value:n,label:'¥'+(n/100).toLocaleString()})),...knownBudget]} value={choice.budget_cents} onChange={n=>set('budget_cents',n)} disabled={pending}/>
 <p className="trip-choice-budget-note">所有人合计，包含{choice.transport_mode==='driving'?'往返自驾、住宿、餐饮、门票、市内交通与必要预留':'往返铁路、住宿、餐饮、门票、市内交通与必要预留'}。{choice.transport_mode==='driving'?'无需购买车票，酒店和景点预约仍需另行确认。':''}</p>
 <label className="trip-budget-policy">预算要求<select aria-label="预算要求" value={choice.budget_policy} disabled={pending} onChange={e=>set('budget_policy',e.target.value)}><option value="reference">参考预算，超出时显示差额草案</option><option value="strict">预算硬上限，超出后继续调整或请我确认</option></select></label>
 <label className="trip-hard-constraints">必须遵守的要求<textarea aria-label="必须遵守的要求" rows={2} placeholder="例如：必去天坛；步行不超过20分钟" value={hardConstraintsText} disabled={pending} onChange={e=>setHardConstraintsText(e.target.value)}/></label>
 <details className="trip-choice-custom"><summary><SlidersHorizontal size={13}/>自定义预算与偏好</summary><div className="live-form"><label>自定义预算（元）<input type="number" min="1" max={1000000} disabled={pending} value={choice.budget_cents?choice.budget_cents/100:''} onChange={e=>set('budget_cents',e.target.value===''?undefined:Math.round(Number(e.target.value)*100))}/></label><label>旅行偏好<input value={(choice.preferences||[]).join('；')} disabled={pending} onChange={e=>set('preferences',e.target.value.split('；').filter(Boolean))}/></label></div></details>
 <div className="trip-choice-summary" aria-live="polite"><b>{choice.departure?dateLabel(choice.departure):'选个出发日期'}{choice.returning&&` → ${dateLabel(choice.returning)}`}</b><span>{choice.people?`${choice.people} 人`:'人数待选'} · {choice.rooms?`${choice.rooms} 间房`:'房间待选'}{lengthOf(choice)&&choice.rooms?` · 共 ${choice.rooms*(lengthOf(choice)-1)} 间夜`:''} · {choice.budget_cents?`总预算 ¥${(choice.budget_cents/100).toLocaleString()}`:'预算待选'}</span></div>
 {!valid&&<p className="trip-choice-hint">{missing.length?'选好日期、天数、人数、房间与预算，就可以开始。':'请检查日期和人数、房间、预算范围，支持未来 2—14 天行程。'}</p>}
 <div className="trip-choice-actions"><button type="button" className="primary" disabled={pending||!valid} onClick={()=>onStart(payload())}>确认选择，开始规划<ArrowRight size={15}/></button><button type="button" className="secondary" disabled={pending||!valid} onClick={()=>onSave(payload())}>保存选择，稍后规划</button></div>
 </section>
}
