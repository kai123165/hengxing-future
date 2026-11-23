import React,{useState} from 'react';
import {AlertCircle,Clock,CloudLightning,TrainFront,Wallet,Calculator,RotateCcw} from 'lucide-react';
const icons={weather:CloudLightning,schedule:Clock,traffic:TrainFront,budget:Wallet,calculation:Calculator,system:AlertCircle};
export default function ConflictCard({question,requirements,pending,onAdjust,onAction}){
 const [budget,setBudget]=useState('');
 const legacyWeather=question.kind==='weather';
 const groups=question.groups||[{category:legacyWeather?'weather':'system',title:legacyWeather?'天气风险':'需要核对的安排',suggestion:'请调整行程或按原条件重试。',items:(question.diagnostic?.issues||[]).filter(i=>i.status==='fail').map(i=>({reason:i.detail.replace(/^[^（]*（([^）]*)）：/,'$1：')}))}];
 const actions=question.actions||[{id:'edit_requirements',label:'调整日期或行程'},{id:'decline',label:'暂不生成路书'}];
 const amount=Math.round(Number(budget)*100),current=question.budget_cents??requirements.budget_cents,total=question.planned_total_cents??question.minimum_cents??0;
 const allowBudget=Boolean(question.can_adjust_budget);
 const validBudget=budget.trim()!==''&&Number.isFinite(amount)&&amount>current&&amount>=total&&amount<=100000000;
 return <section className={'live-confirm conflict-card '+(legacyWeather?'weather-conflict':'')} aria-label={legacyWeather?'天气风险处理':'冲突处理'}><h3><AlertCircle size={20}/>{legacyWeather?'天气不适合原定安排':'先处理这些问题，再生成路书'}</h3><div className="conflict-groups">{groups.map(group=>{const Icon=icons[group.category]||AlertCircle;const shown=group.items.slice(0,3),rest=group.items.slice(3);return <article key={group.category}><h4><Icon size={16}/>{group.title}</h4><ul>{shown.map((item,i)=><li key={i}>{item.reason}</li>)}</ul>{rest.length>0&&<details><summary>展开其余 {rest.length} 项</summary><ul>{rest.map((item,i)=><li key={i}>{item.reason}</li>)}</ul></details>}<p className="conflict-suggestion">可以这样处理：{group.suggestion}</p></article>})}</div>
 {allowBudget&&<div className="conflict-budget"><p>当前总预算 <b>¥{current/100}</b> · 当前方案已列费用 <b>¥{total/100}</b></p><label>新的总预算（元）<input className="live-input" aria-label="新的总预算（元）" type="number" min={Math.max(current+1,total)/100} max={1000000} step="0.01" placeholder="明确填写新的总预算" value={budget} disabled={pending} onChange={e=>setBudget(e.target.value)}/></label><button className="secondary" disabled={pending||!validBudget} onClick={()=>onAction('adjust_budget',amount)}>确认预算并重新核验</button></div>}
 <div className="live-welcome-actions">{actions.filter(a=>a.id!=='adjust_budget').map(action=><button key={action.id} className={action.id==='decline'?'secondary':'primary'} disabled={pending} onClick={()=>action.id==='edit_requirements'?onAdjust():onAction(action.id)}>{action.id==='retry'&&<RotateCcw size={14}/>} {action.label}</button>)}</div></section>
}
