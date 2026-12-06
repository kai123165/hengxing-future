import React, {useEffect, useState} from 'react';
import {api} from './services/api';

const scopeNames = {real: '真实查询案例', simulated: '测试案例', unknown: '来源待核实'};
const splitNames = {development: '开发', holdout: '留出'};
const jobNames = {queued: '等待执行', running: '执行中', completed: '已完成', cancelled: '已取消', failed: '失败', interrupted: '已中断'};
const autoNames = {submitted: '已启动', evaluating: '对照中', promoted: '已自动启用', rejected: '未通过，保持原策略', blocked: '条件不足', idle: '无可改进模式', busy: '已有任务', active: '进行中', interrupted: '已中断', failed: '失败', cancelled: '已取消'};
const readinessNames = {ready: '可启动', blocked: '条件不足', idle: '无可改进模式', busy: '已有任务'};
const instructionFields = {planner_instructions: '结构规划', repair_instructions: '局部修复', narrative_instructions: '路书正文'};

export default function PolicyEvolution({defaultOpen=false}) {
  const [open, setOpen] = useState(defaultOpen);
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const [sourceId, setSourceId] = useState('');
  const [split, setSplit] = useState('development');
  const [selected, setSelected] = useState([]);
  const [parentId, setParentId] = useState('base-v1');
  const [candidateId, setCandidateId] = useState('');
  const [repeats, setRepeats] = useState(2);
  const [notice, setNotice] = useState('');

  async function load() { setData(await api('/evolution')); }
  useEffect(() => {
    if (!open) return;
    let alive = true;
    api('/evolution').then(result => { if (alive) setData(result); }).catch(e => { if (alive) setError(e.message); });
    return () => { alive = false; };
  }, [open]);
  const busy = data?.jobs.some(j => ['queued', 'running'].includes(j.status));
  const autoReadiness = data?.auto_readiness;
  const autoReady = autoReadiness?.status === 'ready';
  const autoGap = autoReadiness && autoReadiness.status !== 'ready'
    ? [autoReadiness.missing_development > 0 && `还缺 ${autoReadiness.missing_development} 个开发案例`, autoReadiness.missing_holdouts > 0 && `还缺 ${autoReadiness.missing_holdouts} 个不同留出案例`].filter(Boolean).join('，')
    : '';
  useEffect(() => {
    if (!open || !busy) return;
    const timer = setInterval(() => load().catch(e => setError(e.message)), 2500);
    return () => clearInterval(timer);
  }, [open, busy]);

  async function command(path, body) {
    setPending(true); setError('');
    try { const result = await api('/evolution'+path, body); await load(); return result; }
    catch (e) { setError(e.message); return null; }
    finally { setPending(false); }
  }
  const cases = data?.cases || [];
  const selectedCases = cases.filter(c => selected.includes(c.id));
  const development = selectedCases.filter(c => c.split === 'development');
  const policies = data?.policies || [];
  const candidates = policies.filter(p => p.parent_id);
  const candidate = policies.find(p => p.id === (candidateId || candidates[0]?.id));
  const parent = policies.find(p => p.id === candidate?.parent_id);
  const activeIds = new Set(['base-v1', ...(data?.deployments || []).map(d => d.policy_id)]);
  const comparisons = (data?.evaluations || []).filter(e => e.candidate_id === candidate?.id);
  const available = data?.available_runs || [];
  const chosenSource = available.find(r => r.id === (sourceId || available[0]?.id));
  function activeId(policy) { return data.deployments.find(d => d.id === `${policy.data_scope}:${policy.transport_mode}`)?.policy_id || 'base-v1'; }

  return <section className="experience-library policy-evolution" aria-label="策略进化">
    <header><div><h2>策略进化</h2><p>对照执行方法，再验证它是否适用于新需求。</p></div><button className="secondary" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? '收起策略进化' : '打开策略进化'}</button></header>
    {open && <>
      {error && <p role="alert">{error}</p>}
      {!data ? <p>正在读取策略与评测记录…</p> : <>
        <p>正常任务使用固定的已启用版本。候选试验独立执行，留出案例不参与策略生成。</p>
        <fieldset><legend>自动进化（失败驱动）</legend>
          <p>扫描同一确定性失败码的重复记录，自动冻结开发与留出案例、提出候选并成对对照。只有通过下文的启用门槛才会切换；任一环节不满足就保持当前策略。</p>
          {autoReadiness && <p className={`policy-readiness ${autoReady ? 'is-ready' : ''}`}><b>{readinessNames[autoReadiness.status] || autoReadiness.status}</b> · {autoReadiness.reason}{autoGap && `（${autoGap}）`} · 可冻结开发 {autoReadiness.development_count ?? 0} 例 / 可用留出 {autoReadiness.holdout_count ?? 0} 例</p>}
          <button className="secondary" disabled={pending || busy || !autoReady} onClick={async () => { const result = await command('/auto', {threshold: 2, repeats: 2, auto_promote: true}); if (result) setNotice(result.status === 'submitted' ? `已启动自动对照：开发${result.development_case_ids.length}例、留出${result.holdout_case_ids.length}例。` : (result.reason || autoNames[result.status] || result.status)); }}>{autoReady ? '启动一次完整进化' : '暂无可启动的进化'}</button>
          {notice && <p role="status">{notice}</p>}
          {(data.auto_runs || []).slice(0, 3).map(run => <p className="policy-job" key={run.id}>自动任务 · {run.trigger?.code} · {autoNames[run.status] || run.status}{run.reason && ` · ${run.reason}`}{run.development_case_ids && ` · 开发${run.development_case_ids.length}例/留出${run.holdout_case_ids.length}例`}{run.evaluation_id && ` · 评测 ${String(run.evaluation_id).slice(0, 8)}`}</p>)}
        </fieldset>
        <fieldset><legend>1. 冻结评测案例</legend>
          <label>来源方案<select aria-label="评测来源方案" value={sourceId || available[0]?.id || ''} onChange={e => setSourceId(e.target.value)}>
            {!available.length && <option value="">尚无已保存方案</option>}
            {available.map(r => <option key={r.id} value={r.id}>{(r.title || r.run_id).slice(0, 65)} · v{r.version}</option>)}
          </select></label>
          <label>案例分组<select aria-label="案例分组" value={split} onChange={e => setSplit(e.target.value)}><option value="development">开发：用于提出改进</option><option value="holdout">留出：只用于检验迁移效果</option></select></label>
          <button className="secondary" disabled={pending || !chosenSource} onClick={() => command('/cases', {run_id: chosenSource.run_id, version: chosenSource.version, split})}>冻结案例</button>
          <p>相同出行条件只能属于一个分组；案例保留当时的需求、方案与证据。</p>
        </fieldset>
        <fieldset><legend>2. 选择案例并提出候选</legend>
          {!cases.length && <p>先保存一个开发案例和至少两个不同条件的留出案例。</p>}
          {cases.map(c => <label className="policy-case" key={c.id}><input type="checkbox" aria-label={`选择${splitNames[c.split]}案例 ${c.requirements.origin}到${c.requirements.destination} ${c.requirements.departure} ${c.requirements.budget_cents/100}元`} checked={selected.includes(c.id)} onChange={e => setSelected(e.target.checked ? [...selected, c.id] : selected.filter(id => id !== c.id))}/>
            <span>{splitNames[c.split]} · {c.requirements.origin} → {c.requirements.destination} · {c.requirements.departure} · {c.requirements.people}人 · {c.requirements.budget_cents/100}元 · {scopeNames[c.data_scope]}</span>
          </label>)}
          <label>改进基线<select aria-label="改进基线" value={parentId} onChange={e => setParentId(e.target.value)}>{policies.filter(p => activeIds.has(p.id)).map(p => <option key={p.id} value={p.id}>{p.spec.title} · v{p.version}</option>)}</select></label>
          <button className="secondary" disabled={pending || busy || !development.length} onClick={() => command('/propose', {parent_id: parentId, case_ids: development.map(c => c.id)})}>根据开发案例提出策略</button>
          <p>此操作调用模型分析开发记录，只产生候选，不会自动启用。</p>
        </fieldset>
        <fieldset><legend>3. 新旧策略对照</legend>
          <label>候选策略<select aria-label="候选策略" value={candidateId || candidates[0]?.id || ''} onChange={e => setCandidateId(e.target.value)}>{!candidates.length && <option value="">尚无候选</option>}{candidates.map(p => <option key={p.id} value={p.id}>{p.spec.title} · v{p.version}</option>)}</select></label>
          {candidate && <article className="policy-candidate"><h3>{candidate.spec.title} · v{candidate.version}</h3><p>{candidate.spec.hypothesis}</p><p>适用：{candidate.spec.applies_when}</p><p>不适用：{candidate.spec.avoid_when}</p><p>预期效果：{candidate.spec.expected_effect}</p>
            <details><summary>相对父版本的策略改动</summary>{Object.entries(instructionFields).map(([field, label]) => <div className="policy-diff" key={field}><h4>{label}</h4><div><p>父版本：{parent?.spec[field] || '沿用基础指导'}</p><p>候选版本：{candidate.spec[field] || '沿用基础指导'}</p></div></div>)}{candidate.spec.failed_attempts.length > 0 && <p>已知无效尝试：{candidate.spec.failed_attempts.join('；')}</p>}</details>
          </article>}
          <label>每种策略的重复次数<select aria-label="重复次数" value={repeats} onChange={e => setRepeats(Number(e.target.value))}><option value={1}>1次：仅试跑，不能启用</option><option value={2}>2次</option><option value={3}>3次</option></select></label>
          <button className="secondary" disabled={pending || busy || !candidate || !selectedCases.length} onClick={() => command('/evaluate', {policy_id: candidate.id, case_ids: selected, repeats})}>后台对照评测（{selectedCases.length*repeats*2}次执行）</button>
          <p>新旧策略读取同一份已保存证据，不查询实时MCP；每次执行仍可能调用规划、正文和独立复核模型。默认要求质量、未知项、Token与调用量不退步，耗时中位数不增加。</p>
        </fieldset>
        {data.jobs.slice(0, 5).map(job => <p className="policy-job" key={job.id}>{job.kind === 'propose' ? '候选生成' : '对照评测'}：{jobNames[job.status]} · 已完成{job.completed_trials}次执行 {job.error?.message && `· ${job.error.message}`}{['queued', 'running'].includes(job.status) && <button className="secondary" disabled={pending} onClick={() => command(`/jobs/${job.id}/cancel`, {})}>取消此任务</button>}</p>)}
        {comparisons.map(e => <article className="policy-comparison" key={e.id}><h3>执行对照 · {e.status === 'completed' ? (e.verdict?.passed ? '达到启用条件' : '尚未达到启用条件') : '尚未完成'}</h3>
          {e.verdict?.reasons.map(reason => <p key={reason}>{reason}</p>)}
          <div className="policy-table-wrap"><table><thead><tr><th>案例</th><th>分组</th><th>轮次</th><th>策略</th><th>失败</th><th>未知</th><th>语义复核</th><th>耗时</th><th>模型调用</th><th>Token</th></tr></thead><tbody>{e.rows.map(row => {const req=cases.find(c => c.id === row.case_id)?.requirements;return <tr key={`${row.case_id}-${row.repeat}-${row.arm}`}><td>{req ? `${req.origin}→${req.destination} ${req.budget_cents/100}元` : row.case_id}</td><td>{splitNames[row.split]}</td><td>{row.repeat+1}</td><td>{row.arm === 'baseline' ? '父版本' : '候选版本'}{row.metrics.execution_failed ? '（执行失败）' : ''}</td><td>{row.metrics.failures}</td><td>{row.metrics.unknowns ?? '未完成'}</td><td>{['通过', '提醒', '未完成', '失败'][row.metrics.semantic_severity]}</td><td>{row.metrics.elapsed_seconds}s</td><td>{row.metrics.model_calls}</td><td>{row.metrics.tokens ?? '未取得'}</td></tr>;})}</tbody></table></div>
          {e.verdict && <p>留出案例：{e.verdict.holdout_cases}个。此结果是有限样本的冻结证据验证，不代表所有未来任务都已验证。</p>}
          {e.rows.some(row => row.metrics.execution_failed) && <details><summary>失败执行诊断</summary>{e.rows.filter(row => row.metrics.execution_failed).map(row => <p key={`${row.case_id}-${row.repeat}-${row.arm}`}>{row.arm === 'baseline' ? '父版本' : '候选'}：{row.failure?.message} {row.diagnostic?.patch_error || (row.diagnostic?.format_errors ? JSON.stringify(row.diagnostic.format_errors) : '')}</p>)}</details>}
          <button className="secondary" disabled={pending || e.status !== 'completed' || !e.verdict?.passed || activeId(candidate) !== candidate.parent_id} onClick={() => command('/promote', {policy_id: candidate.id, evaluation_id: e.id, expected_active_id: activeId(candidate)})}>启用到后续任务</button>
        </article>)}
        <h3>已启用策略</h3>
        {!data.deployments.length && <p>当前使用基础策略 v1。候选通过完整对照后才会切换。</p>}
        {data.deployments.map(d => <p key={d.id}>{scopeNames[d.id.split(':')[0]]} · {policies.find(p => p.id === d.policy_id)?.spec.title || d.policy_id}{d.previous_id && <button className="secondary" disabled={pending} onClick={() => command('/rollback', {data_scope: d.id.split(':')[0], transport_mode: d.id.split(':')[1], expected_active_id: d.policy_id})}>回退上一策略</button>}</p>)}
        <details><summary>改进经验（{(data.lessons || []).length}条）</summary><p>只从开发案例的成对执行中提取，供下次提出候选时参考；留出案例的具体内容不进入改进输入。</p>{(data.lessons || []).map(lesson => <div key={lesson.id}><p>{lesson.title} · {scopeNames[lesson.data_scope]} · {lesson.qualified ? '该组达到启用条件' : '该组未达到启用条件'}</p>{lesson.observations.map((o, i) => <p key={i}>{o.arm === 'baseline' ? '父版本' : '候选'}：{o.failure?.message || `${o.metrics.failures}项失败，${o.metrics.unknowns ?? '未完成'}项未知`}</p>)}</div>)}</details>
        <button className="secondary" disabled={pending} onClick={() => load().catch(e => setError(e.message))}>刷新策略记录</button>
      </>}
    </>}
  </section>;
}
