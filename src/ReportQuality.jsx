import React from 'react';
import RepairTimeline from './RepairTimeline';
import WorkflowDecisions from './WorkflowDecisions';
export default function ReportQuality({quality,validation}){
 if(!quality)return null;
 const repair=quality.repair||{},facts=quality.facts?.facts||[],calculation=quality.computation,benefits=calculation?.benefits;
 const changed=[...new Set((repair.changes||[]).map(c=>c.field.split('.')[0]))];
 const names={summary:'行程摘要',activities:'活动安排',daily_guides:'每日主线',transport:'交通说明',costs:'费用明细',transport_legs:'接驳说明',budget_advice:'预算建议',booking_timeline:'预订提醒',deferred_activities:'可选点位'};
 return <details className="report-quality"><summary>查看本轮核对记录</summary><p>方案 v{quality.facts?.plan_version} · {facts.length} 项事实记录 · 本轮解决 {repair.resolved||0} 项检查问题{validation?.status==='unknown'?' · 仍有待核实项':''}</p>{benefits&&<p>时间与费用已计算：活动重叠 {benefits.overlaps_before} → {benefits.overlaps_after} 处{benefits.known_savings_cents>0?` · 已列费用节省 ¥${(benefits.known_savings_cents/100).toFixed(2)}`:''}{benefits.quantity_corrections?.length?` · 更正 ${benefits.quantity_corrections.length} 项计费数量`:''}。</p>}{changed.length>0&&<p>已调整：{changed.map(c=>names[c]||'相关说明').filter((x,i,a)=>a.indexOf(x)===i).join('、')}。</p>}<WorkflowDecisions events={quality.branches||[]}/>{(repair.history?.length||repair.loop)&&<RepairTimeline summary={repair.summary} events={(repair.history?.length?repair.history:[repair.loop]).map(repair_record=>({event_type:"repair.cycle_checked",repair_record}))}/>}</details>
}
