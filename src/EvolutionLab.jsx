import React,{useEffect,useMemo,useState} from 'react';
import {GitBranch,FlaskConical,ShieldCheck,Layers,Gauge,RefreshCw,AlertCircle,ArrowRight} from 'lucide-react';
import {api} from './services/api';
import PolicyEvolution from './PolicyEvolution';
import ExperienceLibrary from './ExperienceLibrary';
import SelfLoopReplay from './SelfLoopReplay';
import './knowledge.css';
import './evolution-lab.css';

const evaluationState={completed:'已完成',running:'执行中',interrupted:'已中断',failed:'失败'};
const autoState={ready:'可启动',submitted:'已启动',evaluating:'对照中',promoted:'已自动启用',rejected:'未通过，保持原策略',blocked:'条件不足',idle:'无可改进模式',busy:'已有任务',active:'进行中',interrupted:'已中断',failed:'失败',cancelled:'已取消'};
const scopeNames={real:'真实查询',simulated:'测试来源',unknown:'来源待核实'};

export default function EvolutionLab() {
  const [data,setData]=useState(null);
  const [error,setError]=useState('');
  const [loading,setLoading]=useState(true);

  async function load() {
    setError('');
    try { setData(await api('/evolution')); }
    catch (e) { setError(e.message); }
    finally { setLoading(false); }
  }
  useEffect(()=>{load()},[]);

  const summary=useMemo(()=>{
    const policies=data?.policies||[];
    const deployments=data?.deployments||[];
    const cases=data?.cases||[];
    const evaluations=data?.evaluations||[];
    const autoRuns=data?.auto_runs||[];
    const development=cases.filter(c=>c.split==='development');
    const holdout=cases.filter(c=>c.split==='holdout');
    const latest=[...evaluations].sort((a,b)=>String(b.finished_at||b.created_at||'').localeCompare(String(a.finished_at||a.created_at||'')))[0];
    const latestAuto=[...autoRuns].sort((a,b)=>String(b.created_at||'').localeCompare(String(a.created_at||'')))[0];
    const readiness=data?.auto_readiness;
    const activeTitles=deployments.map(d=>policies.find(p=>p.id===d.policy_id)?.spec?.title||d.policy_id);
    return {
      policies, deployments, cases, development, holdout, latest, latestAuto, readiness,
      autoLabel: latestAuto ? (autoState[latestAuto.status]||latestAuto.status) : readiness ? (autoState[readiness.status]||readiness.status) : '尚未启动',
      autoHint: latestAuto ? (latestAuto.trigger?.code||'失败驱动') : readiness?.reason || '阈值 2 次同类失败',
      activeTitle: activeTitles.length ? activeTitles.join('、') : '基础策略 v1',
      activeScope: deployments.length ? deployments.map(d=>scopeNames[String(d.id).split(':')[0]]||d.id).join('、') : '全部任务',
      lessonCount: (data?.lessons||[]).length,
    };
  },[data]);

  const latestVerdict=summary.latest?.verdict;
  const latestLabel=!summary.latest?'暂无对照'
    : summary.latest.status!=='completed'?(evaluationState[summary.latest.status]||summary.latest.status)
    : latestVerdict?.passed?'达到启用条件':'未达到启用条件';

  return <div className="feature-page evolution-lab">
    <header className="evolution-lab-heading">
      <div>
        <div className="overline">SELF-LOOP / EVIDENCE GATE</div>
        <h1>进化实验室</h1>
        <p>失败模式先冻结为案例，候选策略再与当前版本成对执行。证据不足时，保持原策略。</p>
      </div>
      <button className="secondary" disabled={loading} onClick={load}><RefreshCw size={16}/>{loading?'读取中…':'刷新证据'}</button>
    </header>

    {error&&<p className="evolution-lab-error" role="alert"><AlertCircle size={16}/>{error}</p>}

    <section className="evolution-lab-metrics" aria-label="进化证据概览">
      <article>
        <span><GitBranch size={15}/>当前策略</span>
        <b>{summary.activeTitle}</b>
        <small>{summary.activeScope} · {summary.deployments.length?`${summary.deployments.length} 个部署`:'尚未切换候选'}</small>
      </article>
      <article>
        <span><Layers size={15}/>冻结案例</span>
        <b>{summary.cases.length} 例</b>
        <small>开发 {summary.development.length} · 留出 {summary.holdout.length}</small>
      </article>
      <article className={latestVerdict?.passed?'is-pass':summary.latest&&summary.latest.status==='completed'?'is-stop':''}>
        <span><ShieldCheck size={15}/>最近对照</span>
        <b>{latestLabel}</b>
        <small>{summary.latest?`${summary.latest.repeats||1} 次重复 · 留出 ${summary.latest.verdict?.holdout_cases??0} 例`:'先冻结案例再开始对照'}</small>
      </article>
      <article>
        <span><FlaskConical size={15}/>自动进化</span>
        <b>{summary.autoLabel}</b>
        <small>{summary.autoHint}</small>
      </article>
    </section>

    <section className="evolution-lab-boundary" aria-label="证据边界">
      <div><span className="evolution-lab-boundary-icon"><ShieldCheck size={16}/></span><b>冻结证据</b><p>成对对照读取同一份已保存证据，不查询实时 MCP。</p></div>
      <div><span className="evolution-lab-boundary-icon"><Layers size={16}/></span><b>留出隔离</b><p>留出案例不参与候选生成，只用于检验迁移效果。</p></div>
      <div><span className="evolution-lab-boundary-icon"><Gauge size={16}/></span><b>门禁启用</b><p>质量、未知项、Token、调用量与耗时不满足，就不切换。</p></div>
    </section>

    <SelfLoopReplay/>

    <div className="evolution-lab-stack">
      <PolicyEvolution defaultOpen/>
      <ExperienceLibrary withEvolution={false}/>
    </div>

    <p className="evolution-lab-footnote"><ArrowRight size={14}/>这里展示的是有限样本的冻结证据验证，不代表所有未来任务都已验证。{summary.lessonCount>0&&` 已有 ${summary.lessonCount} 条开发经验供下一次候选参考。`}</p>
  </div>;
}
