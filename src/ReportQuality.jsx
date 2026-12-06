import React from 'react';
import RepairTimeline from './RepairTimeline';
import WorkflowDecisions from './WorkflowDecisions';
export default function ReportQuality({quality,validation}){
 if(!quality)return null;
 const repair=quality.repair||{},facts=quality.facts?.facts||[],calculation=quality.computation,benefits=calculation?.benefits;
 const changed=[...new Set((repair.changes||[]).map(c=>c.field.split('.')[0]))];
 const names={summary:'行程摘要',activities:'活动安排',daily_guides:'每日主线',transport:'交通说明',costs:'费用明细',transport_legs:'接驳说明',budget_advice:'预算建议',booking_timeline:'预订提醒',deferred_activities:'可选点位'};
 const checks=quality.acceptance||validation?.acceptance||[];
 const impact=quality.change_impact;
 const stateNames={pass:'通过',fail:'未通过',unknown:'待核实',warn:'有取舍'};
 const time=value=>value?value.slice(0,16).replace('T',' '):'待确认';
 return <details className="report-quality">
  <summary>查看本轮核对记录</summary>
  <p>方案 v{quality.facts?.plan_version} · {facts.length} 项事实记录 · 本轮解决 {repair.resolved||0} 项检查问题{validation?.status==='unknown'?' · 仍有待核实项':''}</p>
  {validation?.semantic_review?.status==='unknown'&&<p>语义复核尚未完成，用户意图与正文一致性仍待核实。</p>}
  {checks.length>0&&<section aria-label="用户要求验收"><h3>用户要求验收</h3><ul className="requirement-checks">{checks.map(check=><li key={check.id}><span data-check-status={check.status}>{stateNames[check.status]}</span>{check.text}{check.level==='reference'?'（参考预算）':''}{check.findings?.map((finding,index)=><p key={index}>{finding.detail}</p>)}</li>)}</ul></section>}
  {benefits&&<p>时间与费用已计算：活动重叠 {benefits.overlaps_before} → {benefits.overlaps_after} 处{benefits.known_savings_cents>0?` · 已列费用节省 ¥${(benefits.known_savings_cents/100).toFixed(2)}`:''}{benefits.quantity_corrections?.length?` · 更正 ${benefits.quantity_corrections.length} 项计费数量`:''}。</p>}
  {changed.length>0&&<p>已调整：{changed.map(c=>names[c]||'相关说明').filter((x,i,a)=>a.indexOf(x)===i).join('、')}。</p>}
  {impact&&<section aria-label="条件变化后的方案对比"><h3>原方案与当前方案</h3><p>保留 {impact.preserved_ids.length} 项活动，调整 {impact.changed.length} 项活动。</p><details><summary>查看具体变化</summary><ul className="plan-change-list">{impact.changed.map(item=><li key={item.activity_id}><b>{item.after?.title||item.before?.title}</b><p>原安排 {item.before?`${time(item.before.start)} 至 ${time(item.before.end)} · ${item.before.location}`:'本轮新增'}</p><p>当前安排 {item.after?`${time(item.after.start)} 至 ${time(item.after.end)} · ${item.after.location}`:'本轮移除'}</p></li>)}</ul></details></section>}
  {quality.experience_hits?.length>0&&<section aria-label="本轮匹配经验"><h3>本轮匹配经验</h3>{quality.experience_hits.map(hit=><p key={hit.id}>{hit.title} · v{hit.version} · {hit.match_reason}</p>)}</section>}
  <WorkflowDecisions events={quality.branches||[]}/>
  {(repair.history?.length||repair.loop)&&<RepairTimeline summary={repair.summary} events={(repair.history?.length?repair.history:[repair.loop]).map(repair_record=>({event_type:'repair.cycle_checked',repair_record}))}/>}
 </details>
}
