import asyncio
from copy import deepcopy

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.app import main
from backend.app.contracts import Requirements
from backend.app.store import Store
from backend.app.evolution import (baseline,freeze_case,create_policy,active_policy,judge_pairs,promote,rollback,
                                  PolicyDraft,policy_scope,engine_signature)
from backend.app.evolution_runner import EvolutionLab,environment
from backend.app.planning_runtime import digest
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ,wait


SPEC=dict(title='按固定交通倒排',hypothesis='先识别固定时刻及真实接驳再安排可变活动，减少重写。',applies_when='存在固定交通与可调整活动',
    avoid_when='没有可用交通证据',planner_instructions='测试策略标记：先检查固定边界。',repair_instructions='优先联动调整相邻活动。',expected_effect='减少重复修复与调用',failed_attempts=['只推迟后项会影响返程'])


def source(store,n):
    req=Requirements(**{**REQ,'budget_cents':REQ['budget_cents']+n*10000})
    plan=fixture_plan(req,1,'normal').model_dump(mode='json');rid=f'run-{n}'
    store.put('runs',dict(id=rid,session_id='session',status='completed',requirements=req.model_dump(mode='json'),tool_snapshot=[],platform_snapshot={}))
    store.put('plans',dict(id=f'plan-{n}',run_id=rid,session_id='session',plan=plan,validation={'status':'unknown','issues':[]}))
    store.put('evidence',dict(id=f'evidence-{n}',run_id=rid,source_type='simulated',provider='fixture',queried_at='2026-12-01T00:00:00+00:00',values={}))
    return rid


def setup_lab(tmp_path):
    store=Store(tmp_path/'evolution.sqlite3');baseline(store)
    cases=[freeze_case(store,source(store,n),'development' if n==0 else 'holdout') for n in range(3)]
    policy=create_policy(store,'base-v1',SPEC,[cases[0]['id']])
    return store,cases,policy


def rows_for(cases,policy,repeats=2):
    rows=[]
    for case in cases:
        for repeat in range(repeats):
            for arm in ('baseline','candidate'):
                metrics=dict(failures=0,unknowns=2 if arm=='baseline' else 1,warnings=1 if arm=='baseline' else 0,
                    semantic_severity=1 if arm=='baseline' else 0,downgraded=0,unavailable_requests=0,
                    tokens=1000 if arm=='baseline' else 900,model_calls=2,elapsed_seconds=10 if arm=='baseline' else 8)
                rows.append(dict(case_id=case['id'],split=case['split'],repeat=repeat,arm=arm,
                    policy_id='base-v1' if arm=='baseline' else policy['id'],metrics=metrics,conditions_hash=case['content_hash']))
    return rows


def evaluation(store,cases,policy):
    record=dict(id='eval',candidate_id=policy['id'],baseline_id='base-v1',status='completed',engine_hash=engine_signature(),
        candidate_hash=policy['content_hash'],environment=environment(store),case_hashes={c['id']:c['content_hash'] for c in cases},repeats=2,
        limits={'max_latency_ratio':1.0,'max_token_ratio':1.0},rows=rows_for(cases,policy))
    store.put('policy_evaluations',record)
    return record


def test_case_freezing_prevents_group_leakage_and_policy_versions_do_not_mutate(tmp_path):
    store,cases,p=setup_lab(tmp_path)
    with pytest.raises(ValueError,match='相同出行条件'):freeze_case(store,'run-0','holdout')
    with pytest.raises(ValueError,match='留出案例'):create_policy(store,'base-v1',SPEC,[cases[1]['id']])
    successor=create_policy(store,p['id'],{**SPEC,'title':'第二个策略版本'},[cases[0]['id']])
    assert successor['version']==3 and successor['parent_id']==p['id']
    assert store.get('execution_policies',p['id'])==p
    assert active_policy(store,'rail')['id']=='base-v1'
    bad={**SPEC,'validator_code':'skip validation'}
    with pytest.raises(ValidationError):PolicyDraft.model_validate(bad)
    old=store.get('plans','plan-0');new=deepcopy(old);new['id']='plan-0-v2';new['plan']['version']=2
    new['plan']['summary']='新版输入仍保留旧快照'
    store.put('plans',new)
    revised=freeze_case(store,'run-0','development',2)
    assert revised['id']!=cases[0]['id'] and revised['signature']==cases[0]['signature']
    assert store.get('evolution_cases',cases[0]['id'])['plan']['version']==1


@pytest.mark.parametrize('field,value',[('unknowns',3),('failures',1),('semantic_severity',3),('downgraded',1),('unavailable_requests',1),('tokens',1001),('tokens',None),('model_calls',3),('elapsed_seconds',100)])
def test_heldout_quality_and_cost_regressions_block_promotion(tmp_path,field,value):
    store,cases,p=setup_lab(tmp_path);record=evaluation(store,cases,p)
    row=next(r for r in record['rows'] if r['split']=='holdout' and r['arm']=='candidate')
    row['metrics'][field]=value
    store.put('policy_evaluations',record)
    with pytest.raises(ValueError):promote(store,p['id'],'eval','base-v1')
    assert active_policy(store,'rail','simulated')['id']=='base-v1'


def test_promotion_requires_repeated_unseen_cases_and_matching_conditions(tmp_path):
    store,cases,p=setup_lab(tmp_path);record=evaluation(store,cases,p)
    verdict=judge_pairs(p,cases,record['rows'],2,record['limits'])
    assert verdict['passed']
    assert not judge_pairs(p,cases[:2],record['rows'],2,record['limits'])['passed']
    assert not judge_pairs(p,cases,record['rows'],1,record['limits'])['passed']
    contaminated=deepcopy(cases);contaminated[1]['signature']=cases[0]['signature']
    assert not judge_pairs(p,contaminated,record['rows'],2,record['limits'])['passed']
    record['rows'][0]['conditions_hash']='different evidence'
    assert not judge_pairs(p,cases,record['rows'],2,record['limits'])['passed']


def test_activation_is_scoped_versioned_and_can_roll_back(tmp_path,monkeypatch):
    store,cases,p=setup_lab(tmp_path);evaluation(store,cases,p)
    deployment=promote(store,p['id'],'eval','base-v1')
    assert deployment['policy_id']==p['id']
    assert active_policy(store,'rail','simulated')['id']==p['id']
    assert active_policy(store,'rail','real')['id']=='base-v1'
    with pytest.raises(ValueError,match='已变化'):promote(store,p['id'],'eval','base-v1')
    rollback(store,'rail','simulated',p['id'])
    assert active_policy(store,'rail','simulated')['id']=='base-v1'
    monkeypatch.setenv('MODEL_NAME','changed-model')
    with pytest.raises(ValueError,match='配置已变化'):promote(store,p['id'],'eval','base-v1')


@pytest.mark.asyncio
async def test_paired_executor_runs_both_policies_and_records_every_trial(tmp_path,monkeypatch):
    store,cases,p=setup_lab(tmp_path);seen=[]
    async def replay(case,policy,model):
        seen.append((case['id'],policy['id']))
        row=rows_for([case],p)[0 if policy['id']=='base-v1' else 1]
        return dict(metrics=row['metrics'],conditions_hash=case['content_hash'],plan=case['plan'],validation={'status':'unknown'},trace=[])
    monkeypatch.setattr('backend.app.evolution_runner.probe',replay)
    lab=EvolutionLab(store,None)
    job=lab.submit('evaluate',dict(policy_id=p['id'],case_ids=[c['id'] for c in cases],repeats=2))
    await lab.jobs[job['id']]
    saved=store.get('evolution_jobs',job['id']);record=store.get('policy_evaluations',saved['evaluation_id'])
    assert saved['status']=='completed' and saved['completed_trials']==12
    assert record['verdict']['passed'] and len(seen)==12
    assert seen[:4]==[(cases[0]['id'],'base-v1'),(cases[0]['id'],p['id']),(cases[0]['id'],p['id']),(cases[0]['id'],'base-v1')]
    promote(store,p['id'],record['id'],'base-v1')


@pytest.mark.asyncio
async def test_cancelling_background_job_does_not_cancel_foreground_work(tmp_path):
    store,cases,p=setup_lab(tmp_path);started=asyncio.Event();release=asyncio.Event()
    async def foreground():started.set();await release.wait()
    task=asyncio.create_task(foreground());await started.wait()
    async def idle():await asyncio.shield(task)
    lab=EvolutionLab(store,None,idle)
    job=lab.submit('evaluate',dict(policy_id=p['id'],case_ids=[c['id'] for c in cases],repeats=2))
    await asyncio.sleep(0);await lab.close()
    assert not task.done() and store.get('evolution_jobs',job['id'])['status']=='cancelled'
    release.set();await task


def test_workspace_keeps_policy_history_but_retires_new_experiments():
    with TestClient(main.app) as client:
        sid=client.post('/api/sessions').json()['id']
        run=client.post(f'/api/sessions/{sid}/runs',json={'requirements':REQ,'request_id':'evolution-case'}).json()
        finished=wait(client,run['id'])
        assert finished['execution_policy']['id']=='base-v1'
        assert any(e['event_type']=='policy.snapshot_used' for e in finished['events'])
        for path in ('cases', 'propose', 'auto', 'evaluate', 'promote'):
            assert client.post('/api/evolution/'+path, json={}).status_code in (404, 405)
        assert client.get('/api/evolution').json()['policies']


@pytest.mark.asyncio
async def test_policy_instructions_are_executed_and_do_not_leak_between_runs():
    from backend.app.supervisor import Supervisor
    req=Requirements(**REQ);captured=[]
    class Model:
        async def json(self,instruction,data,**kwargs):
            captured.append(instruction)
            return fixture_plan(req,1,'normal').model_dump(mode='json')
    with policy_scope({'spec':SPEC}):await Supervisor(Model()).plan(req,[],1)
    await Supervisor(Model()).plan(req,[],1)
    assert '测试策略标记' in captured[0] and '测试策略标记' not in captured[1]


@pytest.mark.asyncio
async def test_actual_probe_pipeline_never_calls_live_mcp_and_preserves_user_requirements(tmp_path,monkeypatch):
    from backend.app.evolution_runner import probe
    from backend.app.observations import observe
    from backend.app.adapters import ToolGateway
    store,cases,p=setup_lab(tmp_path)
    async def forbidden(*args,**kwargs):pytest.fail('Frozen evidence evaluation must not call live MCP')
    monkeypatch.setattr(ToolGateway,'call',forbidden)
    class Model:
        async def json(self,instruction,data,**kwargs):
            observe('model.started')
            observe('model.finished',usage={'prompt_tokens':100,'completion_tokens':50,'total_tokens':150})
            if '独立的语义复核 Agent' in instruction:
                return {'status':'pass','summary':'测试案例语义复核通过','issues':[],'checked':['需求一致']}
            return {'activity_updates':[],'cost_updates':[],'activity_additions':[],'activity_removals':[],'sections':{}}
    # This fixture's budget reconciliation deliberately leaves it unpublishable;
    # the real solver/validators still run and the result must not be called a pass.
    result=await probe(cases[0],p,Model())
    assert result['plan']['requirements']==cases[0]['requirements']
    assert result['metrics']['external_tool_calls']==0
    assert result['metrics']['model_calls']>=1 and result['metrics']['tokens'] is not None
    assert 'conditions_hash' in result


def test_http_background_proposal_and_evaluation_complete_on_the_application_loop(monkeypatch):
    async def proposer(parent_id,case_ids):return create_policy(main.store,parent_id,SPEC,case_ids)
    monkeypatch.setattr(main.evolution_lab,'propose',proposer)
    async def replay(case,policy,model):
        metrics=rows_for([case],policy)[0]['metrics']
        return dict(metrics=metrics,conditions_hash=case['content_hash'],plan=case['plan'],validation={'status':'unknown'},trace=[])
    monkeypatch.setattr('backend.app.evolution_runner.probe',replay)
    def finished(client,id):
        for _ in range(200):
            job=next(j for j in client.get('/api/evolution').json()['jobs'] if j['id']==id)
            if job['status'] not in ('queued','running'):return job
        pytest.fail('Background job did not finish')
    from fastapi import FastAPI
    from backend.app.evolution_api import router
    legacy_app = FastAPI()
    legacy_app.include_router(router(main.store, main.evolution_lab))
    with TestClient(main.app) as client, TestClient(legacy_app) as legacy:
        sid=client.post('/api/sessions').json()['id']
        run=client.post(f'/api/sessions/{sid}/runs',json={'requirements':{**REQ,'budget_cents':777777},'request_id':'evolution-positive-api'}).json()
        wait(client,run['id'])
        case=legacy.post('/api/evolution/cases',json={'run_id':run['id'],'split':'development'}).json()
        response=legacy.post('/api/evolution/propose',json={'parent_id':'base-v1','case_ids':[case['id']]})
        assert response.status_code==200
        proposal=finished(legacy,response.json()['id'])
        assert proposal['status']=='completed',proposal
        response=legacy.post('/api/evolution/evaluate',json={'policy_id':proposal['policy_id'],'case_ids':[case['id']],'repeats':1})
        assert response.status_code==200
        job=finished(legacy,response.json()['id'])
        assert job['status']=='completed' and job['completed_trials']==2
        record=legacy.get('/api/evolution/evaluations/'+job['evaluation_id']).json()
        assert record['status']=='completed' and not record['verdict']['passed']


@pytest.mark.asyncio
async def test_invalid_model_output_is_a_recorded_failed_trial_not_a_missing_result(tmp_path,monkeypatch):
    from backend.app.evolution_runner import probe
    from backend.app.errors import ExecutionError
    from backend.app.observations import observe
    from backend.app.supervisor import Supervisor
    store,cases,p=setup_lab(tmp_path)
    async def invalid(*args,**kwargs):
        observe('model.started');observe('model.finished',usage={'prompt_tokens':100,'completion_tokens':50,'total_tokens':150})
        raise ExecutionError('PLAN_FORMAT_INVALID','planner',diagnostic={'format_errors':[{'field':'activity_updates.0.id'}]})
    monkeypatch.setattr(Supervisor,'plan',invalid)
    result=await probe(cases[0],p,None)
    assert result['metrics']['execution_failed'] and result['metrics']['failures']==1
    assert result['metrics']['tokens']==150 and result['metrics']['unknowns'] is None
    assert result['plan'] is None and result['failure']['code']=='PLAN_FORMAT_INVALID'
    assert result['diagnostic']['format_errors']


@pytest.mark.asyncio
async def test_improver_reuses_development_feedback_without_reading_holdout_trials(tmp_path):
    from backend.app.evolution import retain_feedback
    store,cases,p=setup_lab(tmp_path);record=evaluation(store,cases,p)
    record['verdict']=judge_pairs(p,cases,record['rows'],2,record['limits'])
    store.put('policy_evaluations',record)
    lessons=retain_feedback(store,record)
    assert len(lessons)==1 and len(lessons[0]['observations'])==4
    assert all('plan' not in row for row in lessons[0]['observations'])
    assert len(retain_feedback(store,record))==1 and len(store.list('policy_lessons'))==1
    class Model:
        async def json(self,instruction,data,**kwargs):
            assert [row['case_id'] for row in data['development_records']]==[cases[0]['id']]
            assert data['prior_development_trials'][0]['development_signature']==cases[0]['signature']
            assert cases[1]['signature'] not in str(data['prior_development_trials'])
            return SPEC
    result=await EvolutionLab(store,Model()).propose('base-v1',[cases[0]['id']])
    assert result['lessons_used']==[lessons[0]['id']]
