import React,{useEffect,useState} from 'react';
import {Sparkles,MapPin,CalendarDays,Users,Wallet,TrainFront,Car,Camera,Gauge,PenLine,ShieldCheck,ShieldAlert,ArrowRight,ChevronDown,Lightbulb} from 'lucide-react';
import './intent-trace.css';

const intentNames={trip_planning:'旅行规划',trip_change:'行程修改',trip_resume:'继续规划',trip_question:'行程问答',simple_query:'信息查询',chat:'普通对话',greeting:'问候',needs_clarification:'需要补充',cancel_planning:'取消规划',conflict_question:'冲突诊断',run_status_query:'任务状态',out_of_scope:'超出范围'};
const paceNames={relaxed:'轻松',balanced:'均衡',rich:'充实'};
const topicIcons={photo:Camera,pace:Gauge,content:Sparkles,budget:Wallet,time:CalendarDays,other:Lightbulb};

function text(value,fallback=''){
  return value===undefined||value===null||value===''?fallback:String(value);
}
function shortDate(value){
  const match=/^(\d{4})-(\d{2})-(\d{2})/.exec(text(value));
  return match?`${match[2]}/${match[3]}`:text(value);
}
function money(cents){
  return '¥'+Math.round(Number(cents)/100).toLocaleString('zh-CN');
}
function destinationText(destination){
  if(!destination?.normalized) return '';
  return destination.input&&destination.input!==destination.normalized?`${destination.input} → ${destination.normalized}`:destination.normalized;
}
function confirmedChips(trace,requirements){
  const r=requirements||{},chips=[],destination=trace?.destination||{};
  const dest=destinationText(destination)||text(r.destination);
  if(dest) chips.push({key:'destination',icon:MapPin,label:dest,title:destination.note||''});
  if(r.departure&&r.returning) chips.push({key:'dates',icon:CalendarDays,label:`${shortDate(r.departure)} – ${shortDate(r.returning)}`});
  if(r.people) chips.push({key:'people',icon:Users,label:`${r.people} 人${r.rooms?` · ${r.rooms} 间`:''}`});
  if(r.budget_cents) chips.push({key:'budget',icon:Wallet,label:`${r.budget_policy==='strict'?'预算 ≤ ':'预算 '}${money(r.budget_cents)}`});
  if(r.transport_mode) chips.push({key:'transport',icon:r.transport_mode==='driving'?Car:TrainFront,label:r.transport_mode==='driving'?'自驾':'铁路'});
  if(r.rental_car) chips.push({key:'rental',icon:Car,label:'当地租车'});
  return chips;
}
function requirementNotes(trace){
  const seen=new Set();
  const explained=(trace?.understanding||[]).flatMap(item=>[item.basis,item.reading].filter(Boolean));
  return (trace?.requirements||[]).filter(item=>{
    if(!['hard','preference'].includes(item.kind)||!item.text) return false;
    const key=item.text.trim();
    if(seen.has(key)) return false;
    if(item.kind==='preference'&&explained.some(value=>value.includes(key)||key.includes(value))) return false;
    seen.add(key);
    return true;
  });
}

export default function IntentTrace({trace,requirements,onAdopt,onEdit}){
  const trip=Boolean(trace?.trip_intent);
  const [open,setOpen]=useState(trip);
  useEffect(()=>{setOpen(trip)},[trace?.raw_text,trip]);
  if(!trace) return null;

  if(!trip){
    return <div className="intent-trace intent-trace-slim">
      <span className="intent-trace-spark"><Sparkles size={14}/></span>
      <b>小序的理解</b>
      <span className="intent-trace-sep">·</span>
      <span>{intentNames[trace.intent]||trace.intent||'普通对话'}</span>
      <span className="intent-trace-sep">·</span>
      <span className="intent-trace-slim-note">{trace.clarification||'这轮没有改动旅行条件'}</span>
    </div>;
  }

  const understanding=trace.understanding||[];
  const applied=understanding.filter(item=>item.applied);
  const lead=applied.find(item=>item.kind==='explicit')||applied[0]||understanding[0];
  const headline=lead?(lead.applied?lead.effect:lead.reading):'已记录本轮条件';
  const chips=confirmedChips(trace,requirements);
  const notes=requirementNotes(trace);
  const destination=trace.destination||{};
  const guard=trace.guard_ok!==false;
  const pending=understanding.filter(item=>item.kind==='inferred'&&!item.applied);

  return <details className="intent-trace is-trip" open={open} onToggle={event=>setOpen(event.currentTarget.open)}>
    <summary>
      <span className="intent-trace-kicker"><Sparkles size={15}/>小序的理解</span>
      <span className="intent-trace-pill">{intentNames[trace.intent]||trace.intent||'旅行规划'}</span>
      <span className="intent-trace-hint">{headline||destinationText(destination)||'正在记录条件'}</span>
      <span className="intent-trace-where">{destinationText(destination)||text(requirements?.destination)} · {paceNames[trace.pace]||trace.pace||'均衡'}</span>
      <ChevronDown className="intent-trace-chevron" size={16} aria-hidden="true"/>
    </summary>
    <div className="intent-trace-body">
      <div className="intent-trace-section">
        <span className="intent-trace-label">你是这么说的</span>
        <p className="intent-trace-quote">“{text(trace.raw_text,'本轮输入')}”</p>
      </div>

      {understanding.length>0&&<div className="intent-trace-section">
        <span className="intent-trace-label">我是这样理解的</span>
        <ul className="intent-trace-list">
          {understanding.map((item,index)=>{
            const Icon=topicIcons[item.topic]||Lightbulb;
            const inferred=item.kind==='inferred';
            return <li key={`${item.topic}-${index}`} className={'intent-trace-under '+(inferred?'is-inferred':'')}>
              <span className={'intent-trace-tag '+(inferred?'inferred':'explicit')}>{inferred?'推断':'明确'}</span>
              <div className="intent-trace-under-main">
                <p className="intent-trace-reading"><Icon size={14}/><span>{item.reading}</span></p>
                {item.effect&&<p className="intent-trace-effect"><ArrowRight size={12}/><span>{item.effect}</span></p>}
                <p className="intent-trace-basis">
                  {item.basis&&<span className="intent-trace-source">「{item.basis}」</span>}
                  {inferred&&item.applied&&<span>已按这个安排</span>}
                  {!inferred&&<span>已纳入本轮安排</span>}
                  {inferred&&!item.applied&&<span className="intent-trace-pending">只是推断，不会自动生效</span>}
                  {inferred&&!item.applied&&onAdopt&&<button type="button" className="intent-trace-adopt" onClick={()=>onAdopt(item)}>按这个来</button>}
                </p>
              </div>
            </li>;
          })}
        </ul>
      </div>}

      {understanding.length===0&&<p className="intent-trace-note">这轮没有新的模糊需求，只更新了条件。</p>}

      {(chips.length>0||notes.length>0)&&<div className="intent-trace-section">
        <span className="intent-trace-label">已确认的条件</span>
        <div className="intent-trace-chips">
          {chips.map(chip=>{const Icon=chip.icon;return <span className="intent-trace-chip" key={chip.key} title={chip.title||undefined}><Icon size={12}/>{chip.label}</span>;})}
          {onEdit&&<button type="button" className="intent-trace-edit" onClick={onEdit}><PenLine size={12}/>修改</button>}
        </div>
        {notes.length>0&&<ul className="intent-trace-requirements">
          {notes.map((item,index)=><li key={index} className={'intent-trace-req '+item.kind} title={item.quote?`原话「${item.quote}」`:undefined}>
            <i>{item.kind==='hard'?'必须':'偏好'}</i>{item.text}
          </li>)}
        </ul>}
      </div>}

      {destination.note&&<p className="intent-trace-note">{destination.note}</p>}
      {trace.clarification&&<p className="intent-trace-note">{trace.clarification}</p>}

      <footer>
        <span className={guard?'intent-trace-ok':'intent-trace-bad'}>{guard?<ShieldCheck size={14}/>:<ShieldAlert size={14}/>}{guard?'原话依据已校验':'原话依据校验未通过'}</span>
        <span className="intent-trace-foot-hint">{pending.length?'标「推断」的可以按这个来，也可以直接改':'理解不对？直接说「改成…」'}</span>
      </footer>
    </div>
  </details>;
}
