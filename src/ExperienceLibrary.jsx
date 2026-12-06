import React, {useEffect, useState} from 'react';
import {Archive,CheckCircle2,Download,GitBranch,History,RefreshCw,SearchCheck} from 'lucide-react';
import {api} from './services/api';
import './knowledge.css';
import {WorkspacePanelHeading,WorkspaceMetrics} from './WorkspacePanel';

const statuses = {candidate: '待验证', active: '已启用', trial: '参考中', disabled: '已停用'};
const scopes = {real: '真实查询来源', simulated: '测试来源', unknown: '来源未核实'};
const observations = {present_final: '同类问题仍未解决', present_during_run: '运行中仍出现同类问题',
  not_observed: '本次检查未发现同类问题', unknown: '未获得可比较结果'};
const travelModes = {walking:'步行',transit:'公共交通',driving:'驾车/出租车'};
const semanticStates = {pass:'通过',warn:'有提醒',fail:'未通过',unknown:'未完成核实'};
function RouteCorrections({items=[]}) {
  return items.map((item,index)=><div className="preflight-correction" key={item.observation_evidence_id||index}>
    <p><b>前置路线纠正</b> {item.from_location} → {item.to_location}</p>
    <p>原接驳：{travelModes[item.original_mode]} {item.original_minutes} 分钟；实际采用：{travelModes[item.selected_mode]} {item.selected_minutes} 分钟。</p>
    <p>接驳复核通过 · 整单语义复核{semanticStates[item.semantic_check]||item.semantic_check} · 替代交通费用按本次来源另行核算。</p>
  </div>);
}

export default function ExperienceLibrary({showJournal=false}) {
  const [records, setRecords] = useState([]);
  const [journal, setJournal] = useState([]);
  const [archived, setArchived] = useState([]);
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [filter, setFilter] = useState('');
  const visibleRecords = filter ? records.filter(record => record.status === filter) : records;

  async function load() {
    const result = await api('/experiences');
    read(result);
  }

  function read(result) {
    setRecords(result.records || []);
    setJournal(result.journal || []);
    setArchived(result.archived || []);
    setLoaded(true);
  }

  useEffect(() => {
    let active = true;
    api('/experiences').then(result => {
      if (active) read(result);
    }).catch(error => { if (active) setError(error.message); });
    return () => { active = false; };
  }, []);

  async function command(record, action) {
    setPending(true);
    setError('');
    try {
      const result = await api(`/experiences/${encodeURIComponent(record.id)}/${action}`, {expected_revision: record.revision});
      if (action === 'validate' && !result.validation.passed) {
        setError('来源案例暂未达到重新启用的条件，请检查对应的验证记录。');
      }
      await load();
    } catch (error) {
      setError(error.message);
    } finally {
      setPending(false);
    }
  }

  async function refresh() {
    setPending(true);
    setError('');
    try { await load(); }
    catch (error) { setError(error.message); }
    finally { setPending(false); }
  }

  return <div className={showJournal?'feature-page repair-memory-page workspace-collection':undefined}>
    <section className="experience-collection" aria-label="经验库">
    <WorkspacePanelHeading icon={GitBranch} title="经验库" tone="sand" level={showJournal?'h1':'h2'}
      actions={<>
        <button className="secondary" disabled={pending} onClick={refresh}><RefreshCw size={15}/>刷新经验</button>
        {showJournal&&<a className="secondary" href="/api/experiences/document" download><Download size={16}/>下载本地文档</a>}
      </>}>
      保存路书修复与路线纠正的方法。复核通过的经验可供后续规划参考。
    </WorkspacePanelHeading>
    {showJournal&&<WorkspaceMetrics label="经验库概况" items={[
      {icon:SearchCheck,label:'待验证经验',value:loaded?records.filter(record=>record.status==='candidate').length:'—'},
      {icon:CheckCircle2,label:'已启用经验',value:loaded?records.filter(record=>record.status==='active').length:'—'},
      {icon:History,label:'排错记录',value:loaded?journal.length:'—'},
    ]}/>}
    {error && <p role="alert">{error}</p>}
    <div className="experience-list">
    <div className="experience-list-heading">
      <h2 className="workspace-panel-section-title">经验记录 {loaded&&<small>{visibleRecords.length} 条</small>}</h2>
      {!!records.length&&<select className="live-input" aria-label="筛选经验状态" value={filter} onChange={event=>setFilter(event.target.value)}>
        <option value="">全部状态</option>
        {Object.entries(statuses).map(([value,label])=><option value={value} key={value}>{label}</option>)}
      </select>}
    </div>
    {!loaded&&!error&&<p className="workspace-panel-empty" role="status">正在读取经验…</p>}
    {loaded && !records.length && <p className="workspace-panel-empty">暂无经验记录。实际修复或前置路线纠正通过相关检查后，会记录在这里。</p>}
    {!!records.length&&!visibleRecords.length&&<p className="workspace-panel-empty">当前状态下没有经验记录。</p>}
    {visibleRecords.map(record => <article className="experience-record experience-card" key={record.id}>
      <header><h3>{record.title}</h3><span className="experience-state" data-state={record.status}>{statuses[record.status]} · v{record.version} · {scopes[record.data_scope]}</span></header>
      <p className="experience-method">{record.text}</p>
      {(record.cause_hypothesis||record.applies_when||record.avoid_when)&&<dl className="experience-context">
        {record.cause_hypothesis&&<div><dt>原因判断</dt><dd>{record.cause_hypothesis}</dd></div>}
        {record.applies_when&&<div><dt>适用条件</dt><dd>{record.applies_when}</dd></div>}
        {record.avoid_when&&<div><dt>例外情况</dt><dd>{record.avoid_when}</dd></div>}
      </dl>}
      <details><summary>来源与验证记录（{record.source_cases.length} 个案例）</summary>
        {record.source_cases.map(source => <div key={source.id}><p>经验 v{source.experience_version||1} · 来源运行 {source.run_id} · 路书 {source.plan_id}</p><p>{source.origin==='route_preflight'?'生成前路线纠正 · 首版内完成':`修复 ${source.repair_rounds} 轮`} · {source.strategies.join(' → ')}</p><RouteCorrections items={source.preflight_corrections}/></div>)}
        {record.validation && <p>保存案例约束重核{record.validation.passed ? '通过' : '未通过'} · {record.validation.distinct_cases} 个不同条件案例</p>}
      </details>
      {!!record.versions?.length&&<details><summary>内容版本（{record.versions.length}）</summary>
        {record.versions.map(version=><p key={version.id}>v{version.version} · {version.text}<br/>适用 {version.applies_when} · 例外 {version.avoid_when}</p>)}
      </details>}
      <details><summary>后续引用（{record.usage?.length||0}）</summary>
        {record.usage?.map(use=><p key={use.id}>经验 v{use.experience_version} · 运行 {use.run_id} · 路书 v{use.plan_version}<br/>{observations[use.observation]}</p>)}
        {!record.usage?.length&&<p>这条经验还没有后续引用记录。</p>}
      </details>
      <footer><button className="primary" disabled={pending} onClick={() => command(record, 'validate')}><CheckCircle2 size={15}/>{record.status === 'disabled' ? '重新验证并启用' : '验证并启用'}</button>{record.status !== 'disabled' && <button className="secondary" disabled={pending} onClick={() => command(record, 'disable')}>停用此经验</button>}</footer>
    </article>)}
    </div>
    </section>
    {showJournal&&<section className="experience-library" aria-label="排错记录">
      <h2 className="experience-log-heading"><History size={20}/>排错记录</h2>
      {loaded&&!journal.length&&<p>出现验证失败、回退或生成错误后，记录会显示在这里。</p>}
      {journal.map(entry=><details className="experience-record" key={entry.id}>
        <summary>{entry.outcome==='preflight_recorded'?'前置路线候选与采用情况':entry.outcome==='resolved'?'原问题已解决':'仍有问题或未完成验证'} · 运行 {entry.run_id}</summary>
        {entry.failure&&<p>{entry.failure.message}</p>}
        {entry.preflight_checks?.map((check,index)=><div key={check.observation_evidence_id||index}>
          {check.verified?<RouteCorrections items={[check.correction]}/>:<p>前置接驳：{check.from_location} → {check.to_location} · 已查询替代候选，未确认采用并通过复核。</p>}
        </div>)}
        {entry.rounds.map(round=><div key={round.plan_version}>
          <h3>路书 v{round.plan_version} · {round.action}</h3>
          {round.issues.map((issue,index)=><p key={index}>{issue.code} · {issue.detail}</p>)}
          {round.diagnostics?.map((detail,index)=><p key={index}><b>诊断</b> {detail}</p>)}
          {round.changes.map((change,index)=><p key={index}>{change}</p>)}
          {!!round.resolved.length&&<p>本轮解决 {round.resolved.length} 项</p>}
        </div>)}
        {entry.attempts.map((attempt,index)=><p key={index}>{attempt.summary}</p>)}
      </details>)}
    </section>}
    {showJournal&&!!archived.length&&<section className="experience-library" aria-label="历史策略排错记录">
      <h2 className="experience-log-heading"><Archive size={20}/>历史策略记录</h2>
      {archived.map(entry=><details className="experience-record" key={entry.id}>
        <summary>{entry.title} · v{entry.version}</summary>
        <p>{entry.hypothesis}</p>
        {entry.observations.map((item,index)=><p key={index}>{item}</p>)}
      </details>)}
    </section>}
  </div>;
}
