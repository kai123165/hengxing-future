import React from 'react';
import {CheckCircle2,RefreshCw} from 'lucide-react';
import './repair-timeline.css';

const outcomes={baseline:'首次核对',improved:'检查问题减少',mixed:'有改善，也有新增问题',regressed:'出现新增问题',unverified:'问题转为待核实',unchanged:'未确认改善'};
const issueGroups=[['resolved_issues','已解决'],['persisting_issues','仍存在'],['introduced_issues','新增问题'],['downgraded_issues','转为待核实，未计作解决']];

function Benefit({record:r}){
 const o=r.observations;
 return <><div><dt>修复收益</dt><dd><p>{outcomes[r.outcome]||'本轮复核'}{r.before_count!=null?(r.outcome==='baseline'?` · 首版硬冲突 ${r.remaining_count} 项`:` · 硬冲突 ${r.before_count} → ${r.remaining_count} 项`):''}</p>{r.comparison_scope==='requirements_changed'&&<p>出行条件已修改，本轮属于新条件复核，不能作为原条件下的修复收益。</p>}{issueGroups.filter(([key])=>r[key]?.length>0).map(([key,label])=><div key={key}><strong>{label}（{r[key].length}）</strong><ul>{r[key].map((issue,i)=><li key={i}>{issue.detail} <small>〔{issue.code}〕</small></li>)}</ul></div>)}</dd></div>{o&&<div><dt>本轮开销</dt><dd><p>耗时 {o.elapsed_seconds} 秒 · 工具调用 {o.tool_calls} 次 · 模型请求 {o.model_calls} 次</p><p>{o.token_usage?`Token ${o.token_usage.total_tokens}，${o.token_usage_complete?'供应商用量完整':'仅含部分已返回用量'}`:'Token 用量未返回'} · 金额成本未计量</p></dd></div>}</>;
}

export default function RepairTimeline({events=[],summary}){
 const records=events.filter(e=>e.event_type==='repair.cycle_checked'&&e.repair_record);
 if(!records.length)return null;
 const latest=records.at(-1).repair_record;
 return <section className="repair-timeline" aria-label="方案修复记录"><header><h3><RefreshCw size={16}/>方案修复记录</h3><span>{records.length} 次复核</span></header><p className="repair-current">{latest.status==='fail'?`仍有 ${latest.remaining_count} 项需要修复`:latest.unknown_count?'未发现硬冲突，仍有待核实项':'本轮检查通过'}</p>{summary&&<div className="repair-benefit" aria-label="修复收益汇总"><h4>首版与当前方案对比</h4><p>硬冲突 {summary.initial_failures} → {summary.final_failures} 项；确认解决 {summary.resolved} 项，新增 {summary.introduced} 项，转待核实 {summary.downgraded} 项。</p><p>{summary.rounds} 轮修复 · 记录耗时 {summary.elapsed_seconds} 秒 · 工具调用 {summary.tool_calls} 次 · 模型请求 {summary.model_calls} 次</p><p>当前待核实 {summary.final_unknowns} 项。金额成本未计量。</p></div>}<ol>{records.map((e,index)=>{const r=e.repair_record;return <li key={e.event_id||index}><details open={index===records.length-1}><summary><span>方案 v{r.plan_version}</span><span>{r.status==='fail'?`待修复 ${r.remaining_count} 项`:<><CheckCircle2 size={13}/>复核完成</>}</span></summary><dl><div><dt>发现问题</dt><dd>{r.problems?.length?r.problems.join('；'):'首次核对，或按新条件重新检查原方案。'}</dd></div><div><dt>采取调整</dt><dd><p>本轮策略：{r.action}</p>{r.changes?.length?<ul>{r.changes.map((c,i)=><li key={i}>{c}</li>)}</ul>:<p>活动和费用明细保持原样。</p>}</dd></div><div><dt>复核结果</dt><dd><p>解决 {r.resolved} 项 · 新增 {r.introduced} 项 · 待核实 {r.unknown_count} 项</p>{r.remaining?.map((c,i)=><p key={i}>{c}</p>)}<p>已列费用 ¥{(r.total_cents/100).toLocaleString('zh-CN')} / 预算 ¥{(r.budget_cents/100).toLocaleString('zh-CN')}{!r.budget_verified?' · 费用完整性或金额仍需核实':''}</p></dd></div><Benefit record={r}/></dl></details></li>})}</ol></section>
}
