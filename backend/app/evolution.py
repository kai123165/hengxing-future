"""Versioned execution policies and promotion based on paired held-out trials."""
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from pathlib import Path
from statistics import median
from typing import Literal

from pydantic import BaseModel,ConfigDict,Field

from .planning_runtime import digest
from .store import now,uid

current_policy=ContextVar('execution_policy',default=None)
PROTOCOL='paired-frozen-evidence-v1'


class PolicyDraft(BaseModel):
    model_config=ConfigDict(extra='forbid')
    title:str=Field(min_length=2,max_length=100)
    hypothesis:str=Field(min_length=10,max_length=1000)
    applies_when:str=Field(min_length=5,max_length=1000)
    avoid_when:str=Field(min_length=2,max_length=1000)
    planner_instructions:str=Field(max_length=6000)
    repair_instructions:str=Field(max_length=6000)
    narrative_instructions:str=Field(default='',max_length=6000)
    expected_effect:str=Field(min_length=5,max_length=1000)
    failed_attempts:list[str]=Field(default_factory=list,max_length=12)


@contextmanager
def policy_scope(policy):
    token=current_policy.set(policy)
    try:yield
    finally:current_policy.reset(token)


def engine_signature():
    root=Path(__file__).parent
    return digest({path.name:digest(path.read_text(encoding='utf-8')) for path in sorted(root.glob('*.py'))})


def baseline(store):
    with store.lock:
        existing=next((p for p in store.list('execution_policies') if p['id']=='base-v1'),None)
        if existing:return existing
        spec=PolicyDraft(title='基础执行策略',hypothesis='沿用当前结构规划、求解、正文与独立复核流程。',
            applies_when='所有尚无经验证专用策略的任务',avoid_when='无特殊排除条件',planner_instructions='',repair_instructions='',expected_effect='作为匹配条件下的对照基线')
        record=dict(id='base-v1',lineage_id='base',version=1,parent_id=None,transport_mode='any',data_scope='any',
                    spec=spec.model_dump(),development_signatures=[],development_case_ids=[],created_at=now())
        record['content_hash']=digest(record)
        return store.put('execution_policies',record)


def active_policy(store,mode,scope='real'):
    base=baseline(store)
    deployment=next((d for d in store.list('policy_deployments') if d['id']==f'{scope}:{mode}'),None)
    return store.get('execution_policies',deployment['policy_id']) if deployment else base


def freeze_case(store,run_id,split:Literal['development','holdout'],version=None):
    from .experience import scope,case_signature
    from .contracts import Requirements
    run=store.get('runs',run_id)
    if run['status'] not in ('completed','failed','waiting_user','cancelled'):
        raise ValueError('请等待任务结束后冻结案例')
    records=[p for p in store.list('plans') if p['run_id']==run_id and (version is None or p['plan']['version']==version)]
    if not records:raise ValueError('该任务尚无可用方案')
    record=max(records,key=lambda p:p['plan']['version'])
    evidence=[e for e in store.list('evidence') if e.get('run_id')==run_id]
    signature=case_signature(Requirements.model_validate(record['plan']['requirements']))
    with store.lock:
        existing=[c for c in store.list('evolution_cases') if c['signature']==signature]
        if any(c['split']!=split for c in existing):raise ValueError('相同出行条件已分组，不能同时作为开发案例和留出案例')
        exact=next((c for c in existing if c['run_id']==run_id and c['plan_id']==record['id']),None)
        if exact:return exact
        case=dict(id=uid(),run_id=run_id,plan_id=record['id'],split=split,signature=signature,
            data_scope=scope(evidence),transport_mode=record['plan']['requirements'].get('transport_mode','rail'),
            requirements=record['plan']['requirements'],plan=record['plan'],validation=record['validation'],evidence=evidence,
            tool_snapshot=run['tool_snapshot'],planner=next((a for a in run.get('platform_snapshot',{}).get('agents',[]) if a['id']=='planner'),{}),created_at=now())
        case['trajectory']=[{k:e[k] for k in ('event_type','node','summary','plan_version','repair_strategy','repair_record') if k in e}
                            for e in store.events(run_id) if e['event_type'].startswith(('repair.','plan.','schedule.','validation.','semantic_review.'))]
        case['content_hash']=digest(case)
        return store.put('evolution_cases',case)


def create_policy(store,parent_id,spec,development_case_ids,lesson_ids=()):
    baseline(store)
    spec=PolicyDraft.model_validate(spec)
    parent=store.get('execution_policies',parent_id)
    cases=[store.get('evolution_cases',id) for id in dict.fromkeys(development_case_ids)]
    if not cases or any(c['split']!='development' for c in cases):raise ValueError('改进只能读取开发案例，留出案例不能用于提出策略')
    modes={c['transport_mode'] for c in cases};scopes={c['data_scope'] for c in cases}
    if len(modes)!=1 or len(scopes)!=1:raise ValueError('同一候选策略的案例需使用相同交通方式和来源类型')
    mode=next(iter(modes));scope=next(iter(scopes))
    if parent['transport_mode'] not in ('any',mode) or parent['data_scope'] not in ('any',scope):raise ValueError('父策略与案例范围不同')
    lessons=[store.get('policy_lessons',id) for id in lesson_ids]
    if any((lesson['transport_mode'],lesson['data_scope'])!=(mode,scope) for lesson in lessons):raise ValueError('改进经验与案例范围不同')
    inherited=set(parent['development_signatures'])|{lesson['development_signature'] for lesson in lessons}
    record=dict(id=uid(),lineage_id=parent['lineage_id'] if parent_id!='base-v1' else uid(),version=parent['version']+1,parent_id=parent_id,
        transport_mode=mode,data_scope=scope,spec=spec.model_dump(),
        development_signatures=sorted(inherited|{c['signature'] for c in cases}),
        development_case_ids=sorted(set(parent['development_case_ids'])|{c['id'] for c in cases}),
        lessons_used=list(lesson_ids),created_at=now())
    record['content_hash']=digest(record)
    return store.put('execution_policies',record)


def retain_feedback(store,evaluation):
    """The improver learns from development trials; held-out contents stay unread."""
    if evaluation['status']!='completed':return []
    policy=store.get('execution_policies',evaluation['candidate_id']);lessons=[]
    for case_id in evaluation['case_hashes']:
        case=store.get('evolution_cases',case_id)
        if case['split']!='development':continue
        observations=[{k:r[k] for k in ('arm','repeat','metrics','failure','diagnostic') if k in r}
                      for r in evaluation['rows'] if r['case_id']==case_id]
        if not observations:continue
        lesson=dict(id=evaluation['id']+':'+case_id,evaluation_id=evaluation['id'],policy_id=policy['id'],
            title=policy['spec']['title'],tested_method=policy['spec'],development_signature=case['signature'],
            transport_mode=case['transport_mode'],data_scope=case['data_scope'],observations=observations,
            qualified=evaluation['verdict']['passed'],engine_hash=evaluation['engine_hash'],created_at=evaluation.get('finished_at',now()))
        lessons.append(store.put('policy_lessons',lesson))
    return lessons


def instructions(stage):
    policy=current_policy.get()
    if not policy:return ''
    text=policy['spec'].get(stage+'_instructions','')
    if not text:return ''
    return ('\n本轮固定执行策略：'+text+' 适用条件：'+policy['spec']['applies_when']+
            ' 不适用条件：'+policy['spec']['avoid_when']+'。策略指导不能修改用户确认条件、实时事实或独立验收规则。')


def judge_pairs(policy,cases,rows,repeats,limits):
    reasons=[];checks=[]
    development=[c for c in cases if c['split']=='development'];holdout=[c for c in cases if c['split']=='holdout']
    if not development:reasons.append('至少需要一个开发案例')
    if len({c['signature'] for c in holdout})<2:reasons.append('至少需要两个不同出行条件的留出案例')
    if repeats<2:reasons.append('每个案例的每种策略至少重复两次')
    if any(c['signature'] in policy['development_signatures'] for c in holdout):reasons.append('留出案例已用于策略开发，不能用于证明泛化')
    if any(c['data_scope']!=policy['data_scope'] or c['transport_mode']!=policy['transport_mode'] for c in cases):reasons.append('评测案例与候选策略范围不同')
    gains=False
    for case in cases:
        pairs=[]
        for repeat in range(repeats):
            selected=[r for r in rows if r['case_id']==case['id'] and r['repeat']==repeat]
            base=next((r for r in selected if r['arm']=='baseline'),None)
            candidate=next((r for r in selected if r['arm']=='candidate'),None)
            if base is None or candidate is None:
                reasons.append('存在尚未完成的成对执行');continue
            b,c=base['metrics'],candidate['metrics']
            comparable=base['conditions_hash']==candidate['conditions_hash']
            quality=(not c.get('execution_failed') and c['failures']==0 and c['semantic_severity']<=b['semantic_severity']
                and c['downgraded']==0 and c['unavailable_requests']<=b['unavailable_requests']
                and (b.get('execution_failed') or c['unknowns']<=b['unknowns'] and c['warnings']<=b['warnings']))
            tokens=(b['tokens'] is not None and c['tokens'] is not None and c['tokens']<=b['tokens']*limits['max_token_ratio'])
            calls=c['model_calls']<=b['model_calls']
            pairs.append(dict(repeat=repeat,conditions_match=comparable,quality_nonregression=quality,tokens_within_limit=tokens,calls_nonregression=calls))
            if not (comparable and quality and tokens and calls):reasons.append(f"案例 {case['id']} 第{repeat+1}组成对执行未满足结果或成本要求")
            gains |= quality and (b.get('execution_failed') or c['failures']<b['failures'] or c['unknowns']<b['unknowns'] or c['warnings']<b['warnings'] or c['semantic_severity']<b['semantic_severity'])
        btimes=[r['metrics']['elapsed_seconds'] for r in rows if r['case_id']==case['id'] and r['arm']=='baseline']
        ctimes=[r['metrics']['elapsed_seconds'] for r in rows if r['case_id']==case['id'] and r['arm']=='candidate']
        latency=bool(btimes and ctimes and median(ctimes)<=median(btimes)*limits['max_latency_ratio'])
        if not latency:reasons.append(f"案例 {case['id']} 的耗时中位数超出要求")
        if latency and btimes and ctimes and median(ctimes)<median(btimes):gains=True
        checks.append(dict(case_id=case['id'],split=case['split'],pairs=pairs,latency_within_limit=latency,
                           baseline_median_seconds=median(btimes) if btimes else None,candidate_median_seconds=median(ctimes) if ctimes else None))
    if not gains:reasons.append('尚未观察到结果质量或耗时收益')
    return dict(passed=not reasons,reasons=list(dict.fromkeys(reasons)),checks=checks,scope='finite_sample_frozen_evidence',holdout_cases=len(holdout))


def promote(store,policy_id,evaluation_id,expected_active_id):
    from .evolution_runner import environment
    with store.lock:
        policy=store.get('execution_policies',policy_id);evaluation=store.get('policy_evaluations',evaluation_id)
        if active_policy(store,policy['transport_mode'],policy['data_scope'])['id']!=expected_active_id or policy['parent_id']!=expected_active_id:
            raise ValueError('当前策略已变化，请针对当前版本重新对照')
        if evaluation['candidate_id']!=policy_id or evaluation['status']!='completed':raise ValueError('该评测尚未完整执行或不属于此策略')
        if evaluation['engine_hash']!=engine_signature() or evaluation['candidate_hash']!=policy['content_hash']:raise ValueError('执行代码或策略已变化，需要重新评测')
        if evaluation['environment']!=environment(store):raise ValueError('模型或主智能体配置已变化，需要重新评测')
        cases=[store.get('evolution_cases',id) for id in evaluation['case_hashes']]
        if any(c['content_hash']!=evaluation['case_hashes'][c['id']] for c in cases):raise ValueError('案例版本已变化')
        verdict=judge_pairs(policy,cases,evaluation['rows'],evaluation['repeats'],evaluation['limits'])
        if not verdict['passed']:raise ValueError('；'.join(verdict['reasons']))
        deployment=dict(id=f"{policy['data_scope']}:{policy['transport_mode']}",policy_id=policy_id,previous_id=expected_active_id,evaluation_id=evaluation_id,updated_at=now())
        store.put('policy_deployments',deployment)
        store.put('policy_deployment_history',dict(id=uid(),**{k:v for k,v in deployment.items() if k!='id'},deployment_key=deployment['id'],action='promote'))
        return deployment


def rollback(store,mode,scope,expected_active_id):
    with store.lock:
        deployment=store.get('policy_deployments',f'{scope}:{mode}')
        if deployment['policy_id']!=expected_active_id:raise ValueError('当前策略已变化，请刷新后重试')
        target=deployment['previous_id']
        store.get('execution_policies',target)
        restored={**deployment,'policy_id':target,'previous_id':expected_active_id,'updated_at':now(),'evaluation_id':None}
        store.put('policy_deployments',restored)
        store.put('policy_deployment_history',dict(id=uid(),**{k:v for k,v in restored.items() if k!='id'},deployment_key=restored['id'],action='rollback'))
        return restored
