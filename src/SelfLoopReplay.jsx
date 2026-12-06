import React,{useEffect,useState} from 'react';
import {Database,Play,ShieldCheck,AlertTriangle,ArrowRight,RefreshCw} from 'lucide-react';
import {api} from './services/api';

const stageNames={completed:'完成',passed:'通过',blocked:'拦截',changed:'已切换',kept:'保持原策略'};
const caseState={blocked:'被拦截',improved:'有改善',passed:'通过'};
const splitNames={development:'开发',holdout:'留出'};

function short(id){return id?String(id).slice(0,8):'—';}
function repeat(values){
  if(!values?.length)return '—';
  const unique=[...new Set(values.map(value=>value??'未完成'))];
  return unique.length===1?`${unique[0]} ×${values.length}`:values.map(value=>value??'未完成').join(' / ');
}
function failures(values){return values?.length?values.map(value=>value??'—').join(' / '):'—';}
function money(value){
  if(value===null||value===undefined)return '未取得';
  return value>=10000?`${(value/10000).toFixed(2)}万`:String(value);
}
function seconds(value){return value===null||value===undefined?'—':`${value}s`;}

export default function SelfLoopReplay(){
  const [data,setData]=useState(null);
  const [error,setError]=useState('');
  const [loading,setLoading]=useState(true);

  async function load(){
    setError('');
    try{setData(await api('/evolution/replay'));}
    catch(e){setError(e.message);}
    finally{setLoading(false);}
  }
  useEffect(()=>{load()},[]);

  if(loading)return <section className="self-loop-replay is-loading"><RefreshCw size={16}/>正在读取已保存的评测记录…</section>;
  if(error)return <section className="self-loop-replay is-muted"><AlertTriangle size={16}/>回放读取失败：{error}</section>;
  if(!data||data.status!=='completed')return <section className="self-loop-replay is-muted"><Database size={16}/>{data?.reason||'暂无可回放的已完成评测'}</section>;

  const blocked=!data.gate.passed;
  return <section className="self-loop-replay" aria-label="自循环真实数据回放">
    <header className="replay-heading">
      <div>
        <div className="overline">SELF-LOOP REPLAY / STORED EVIDENCE</div>
        <h2>自循环回放 <span>真实数据</span></h2>
        <p>把已经发生的一次完整进化串成六步。读取已保存的案例、候选与评测，不重新调用模型，也不改写结果。</p>
      </div>
      <div className="replay-proof"><Database size={17}/><b>0 模型调用</b><small>只读回放</small></div>
    </header>

    <div className="replay-meta">
      <span><Play size={13}/>触发 {data.trigger.code||'同类失败'} × {data.trigger.failed_runs??'—'} 次</span>
      <span>候选 {data.candidate.title} · v{data.candidate.version}</span>
      <span>评测 {short(data.source.evaluation_id)} · {data.source.finished_at?new Date(data.source.finished_at).toLocaleString('zh-CN',{hour12:false}):'已完成'}</span>
    </div>

    <ol className="replay-timeline">
      {data.stages.map((stage,index)=><li className={`replay-stage is-${stage.status}`} key={stage.id}>
        <span className="replay-stage-index">{index+1}</span>
        <div className="replay-stage-body">
          <header><b>{stage.title}</b><em>{stageNames[stage.status]||stage.status}</em></header>
          <p>{stage.summary}</p>
          <small title={stage.detail}>{stage.detail}</small>
        </div>
      </li>)}
    </ol>

    <div className="replay-verdict">
      <span className={blocked?'is-stop':'is-pass'}><ShieldCheck size={17}/>{blocked?'门禁拦截，保持原策略':'门禁通过，已切换策略'}</span>
      <p>{blocked?`${data.gate.holdout_cases} 个留出案例 × ${data.gate.repeats} 次重复，共 ${data.gate.runs} 次成对执行。`:`${data.gate.runs} 次成对执行均达到要求。`} 当前生效：{data.active.title} · v{data.active.version}。</p>
    </div>

    <div className="replay-cases">
      {data.comparisons.map(comparison=><article className={`replay-case is-${comparison.status}`} key={comparison.case_id}>
        <header><div><b>{comparison.label}</b><span>{splitNames[comparison.split]||comparison.split}</span></div><em>{caseState[comparison.status]||comparison.status}</em></header>
        <div className="replay-case-metrics">
          <div><span>失败数</span><b>{failures(comparison.baseline.failures)} <ArrowRight size={11}/> {failures(comparison.candidate.failures)}</b></div>
          <div><span>语义复核</span><b>{repeat(comparison.baseline.semantic)} <ArrowRight size={11}/> {repeat(comparison.candidate.semantic)}</b></div>
          <div><span>耗时中位数</span><b>{seconds(comparison.baseline.elapsed_seconds)} <ArrowRight size={11}/> {seconds(comparison.candidate.elapsed_seconds)}</b></div>
          <div><span>Token 总量</span><b>{money(comparison.baseline.tokens)} <ArrowRight size={11}/> {money(comparison.candidate.tokens)}</b></div>
        </div>
        <ul>{comparison.findings.map(finding=><li key={finding}>{finding}</li>)}</ul>
      </article>)}
    </div>

    <p className="replay-boundary"><ArrowRight size={13}/>{data.boundary} 回放不会改变当前策略，也不会生成新的成功记录。</p>
  </section>;
}
