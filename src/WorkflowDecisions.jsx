import React from 'react';
import './repair-timeline.css';
const labels={true:'满足条件',false:'不满足条件',unknown:'结果未知'};
export default function WorkflowDecisions({events=[]}){
 const decisions=events.filter(e=>e.event_type==='workflow.branch_decided');
 if(!decisions.length)return null;
 return <section className="repair-timeline" aria-label="执行结果分支"><header><h3>执行结果分支</h3><span>{decisions.length} 次判断</span></header><ol>{decisions.map((e,i)=><li key={e.condition_id||i}><details><summary><span>{e.condition_id}</span><span>{labels[e.branch]}</span></summary><dl><div><dt>判断依据</dt><dd>前置任务 {e.source_task_id} · 字段 {e.result_path}<p>实际结果：{e.observed==null?'未知':JSON.stringify(e.observed)} · 比较：{e.operator} {JSON.stringify(e.expected)}</p></dd></div><div><dt>执行选择</dt><dd>{labels[e.branch]}，仅执行对应分支。{e.reason}<p>证据：{e.source_evidence_id||'未取得有效结果'}</p></dd></div></dl></details></li>)}</ol></section>;
}
