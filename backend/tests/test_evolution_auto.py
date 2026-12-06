import asyncio

import pytest

from backend.app.contracts import Requirements
from backend.app.evolution import baseline
from backend.app.evolution_auto import failure_patterns, readiness, start
from backend.app.evolution_runner import EvolutionLab
from backend.app.store import Store
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ


def seed(store, n, code='PLAN_VALIDATION_FAILED', status='failed', mode='rail'):
    req = Requirements(**{**REQ, 'transport_mode': mode, 'budget_cents': REQ['budget_cents'] + n * 10000})
    plan = fixture_plan(req, 1, 'normal').model_dump(mode='json')
    run_id = f'run-{n}'
    store.put('runs', dict(id=run_id, session_id=f'session-{n}', status=status,
                           failure={'code': code, 'message': '测试失败'},
                           requirements=req.model_dump(mode='json'), tool_snapshot=[], platform_snapshot={}))
    store.put('plans', dict(id=f'plan-{n}', run_id=run_id, session_id=f'session-{n}', plan=plan,
                            validation={'status': 'fail', 'issues': []}))
    store.put('evidence', dict(id=f'evidence-{n}', run_id=run_id, source_type='real', provider='fixture',
                               queried_at='2026-12-01T00:00:00+00:00', values={}))
    return run_id


class Lab:
    def __init__(self):
        self.calls = []

    def submit(self, kind, arguments):
        self.calls.append((kind, arguments))
        return dict(id=f'job-{len(self.calls)}')


def test_repeated_plan_failures_are_the_only_evolvable_trigger(tmp_path):
    store = Store(tmp_path / 'evolve.sqlite3')
    seed(store, 0)
    seed(store, 1)
    seed(store, 2, 'MODEL_HTTP_402')
    patterns = failure_patterns(store, 2)
    assert [pattern['code'] for pattern in patterns] == ['PLAN_VALIDATION_FAILED']
    assert patterns[0]['with_plan'] == 2
    assert failure_patterns(store, 3) == []


def test_readiness_reports_missing_holdouts_without_freezing_cases(tmp_path):
    store = Store(tmp_path / 'evolve.sqlite3')
    baseline(store)
    seed(store, 0)
    seed(store, 1)
    state = readiness(store)
    assert state['status'] == 'blocked' and state['missing_holdouts'] >= 1
    assert '留出案例' in state['reason']
    assert store.list('evolution_cases') == []
    assert store.list('evolution_auto_runs') == []


def test_readiness_falls_through_to_a_mode_with_enough_holdouts(tmp_path):
    store = Store(tmp_path / 'evolve.sqlite3')
    baseline(store)
    seed(store, 20, 'PLAN_CONTENT_FAILED', status='completed')
    seed(store, 21, 'PLAN_CONTENT_FAILED', status='completed')
    seed(store, 10, 'PLAN_CONTENT_FAILED')
    seed(store, 11, 'PLAN_CONTENT_FAILED')
    seed(store, 0, 'PLAN_VALIDATION_FAILED', mode='driving')
    seed(store, 1, 'PLAN_VALIDATION_FAILED', mode='driving')
    seed(store, 2, 'PLAN_VALIDATION_FAILED', mode='driving')
    state = readiness(store)
    assert state['status'] == 'ready'
    assert state['transport_mode'] == 'rail'
    assert state['development_count'] >= 1 and state['holdout_count'] >= 2
    assert store.list('evolution_auto_runs') == []


def test_overview_reports_auto_readiness_without_starting_a_job(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from backend.app.evolution_api import router
    store = Store(tmp_path / 'evolve.sqlite3')
    baseline(store)
    seed(store, 0)
    seed(store, 1)
    app = FastAPI(); app.include_router(router(store, Lab()))
    with TestClient(app) as client:
        overview = client.get('/api/evolution').json()
    assert overview['auto_readiness']['status'] == 'blocked'
    assert overview['auto_readiness']['missing_holdouts'] >= 1
    assert overview['jobs'] == []


def test_auto_start_freezes_development_and_holdout_cases_before_any_model_call(tmp_path):
    store = Store(tmp_path / 'evolve.sqlite3')
    baseline(store)
    for n in (0, 1):
        seed(store, n)
    for n in (10, 11):
        seed(store, n, 'PLAN_CONTENT_FAILED')
    lab = Lab()
    result = start(store, lab)
    assert result['status'] == 'submitted' and len(result['development_case_ids']) == 2
    assert len(result['holdout_case_ids']) == 2
    assert len({case['signature'] for case in store.list('evolution_cases') if case['split'] == 'holdout'}) == 2
    kind, arguments = lab.calls[0]
    assert kind == 'propose' and arguments['parent_id'] == 'base-v1'
    chain = arguments['auto_chain']
    assert chain['auto_promote'] is True and chain['expected_active_id'] == 'base-v1'
    assert len(chain['case_ids']) == 4 and chain['auto_id'] == result['id']
    assert store.get('evolution_auto_runs', result['id'])['job_id'] == 'job-1'


def test_auto_start_blocks_promotion_evidence_without_two_holdout_signatures(tmp_path):
    store = Store(tmp_path / 'evolve.sqlite3')
    baseline(store)
    for n in (0, 1):
        seed(store, n)
    seed(store, 10, 'PLAN_CONTENT_FAILED')
    lab = Lab()
    result = start(store, lab)
    assert result['status'] == 'blocked' and '留出案例' in result['reason']
    assert lab.calls == []
    assert not store.list('policy_deployments')


def test_auto_start_is_idle_below_threshold_or_when_a_job_is_running(tmp_path):
    store = Store(tmp_path / 'evolve.sqlite3')
    baseline(store)
    seed(store, 0)
    assert start(store, Lab())['status'] == 'idle'
    seed(store, 1)
    store.put('evolution_jobs', dict(id='manual', kind='propose', arguments={}, status='running', created_at='now'))
    assert start(store, Lab())['status'] == 'busy'


def test_auto_endpoint_reports_a_blocked_chain_without_submitting(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from backend.app.evolution_api import router
    store = Store(tmp_path / 'evolve.sqlite3')
    baseline(store)
    for n in (0, 1):
        seed(store, n)
    seed(store, 10, 'PLAN_CONTENT_FAILED')
    lab = Lab()
    app = FastAPI(); app.include_router(router(store, lab))
    with TestClient(app) as client:
        response = client.post('/api/evolution/auto', json={'threshold': 2})
    assert response.status_code == 200 and response.json()['status'] == 'blocked'
    assert lab.calls == []


@pytest.mark.asyncio
async def test_auto_chain_evaluates_and_promotes_only_through_the_guard(tmp_path, monkeypatch):
    store = Store(tmp_path / 'evolve.sqlite3')
    baseline(store)
    lab = EvolutionLab(store, None)

    async def propose(parent_id, case_ids):
        return {'id': 'candidate'}

    async def evaluate(job, **options):
        return {'id': 'evaluation-1', 'status': 'completed', 'verdict': {'passed': True, 'reasons': []}}

    monkeypatch.setattr(lab, 'propose', propose)
    monkeypatch.setattr(lab, 'evaluate', evaluate)
    called = {}
    def promoted(store, policy_id, evaluation_id, expected_active_id):
        called.update(policy_id=policy_id, evaluation_id=evaluation_id, expected=expected_active_id)
        return {'id': 'real:rail', 'policy_id': policy_id}
    monkeypatch.setattr('backend.app.evolution.promote', promoted)
    store.put('evolution_auto_runs', dict(id='auto-1', trigger={'code': 'PLAN_VALIDATION_FAILED'},
                                         status='submitted', created_at='now'))
    lab.submit('propose', dict(parent_id='base-v1', case_ids=['dev-1'],
                               auto_chain=dict(case_ids=['dev-1', 'hold-1', 'hold-2'], repeats=2,
                                               auto_promote=True, expected_active_id='base-v1', auto_id='auto-1')))
    while lab.jobs:
        await asyncio.gather(*list(lab.jobs.values()))
    jobs = store.list('evolution_jobs')
    proposal = next(job for job in jobs if job['kind'] == 'propose')
    evaluation = next(job for job in jobs if job['kind'] == 'evaluate')
    assert proposal['status'] == 'completed' and proposal['auto_chained'] is True
    assert evaluation['auto_promotion']['status'] == 'promoted'
    assert called == {'policy_id': 'candidate', 'evaluation_id': 'evaluation-1', 'expected': 'base-v1'}
    auto = store.get('evolution_auto_runs', 'auto-1')
    assert auto['status'] == 'promoted' and auto['evaluation_id'] == 'evaluation-1'


@pytest.mark.asyncio
async def test_auto_chain_records_a_rejection_and_keeps_the_base_policy(tmp_path, monkeypatch):
    store = Store(tmp_path / 'evolve.sqlite3')
    baseline(store)
    lab = EvolutionLab(store, None)

    async def propose(parent_id, case_ids):
        return {'id': 'candidate'}

    async def evaluate(job, **options):
        return {'id': 'evaluation-2', 'status': 'completed', 'verdict': {'passed': False, 'reasons': ['留出案例不足']}}

    monkeypatch.setattr(lab, 'propose', propose)
    monkeypatch.setattr(lab, 'evaluate', evaluate)
    def rejected(store, policy_id, evaluation_id, expected_active_id):
        raise ValueError('；'.join(['留出案例不足']))
    monkeypatch.setattr('backend.app.evolution.promote', rejected)
    store.put('evolution_auto_runs', dict(id='auto-2', trigger={'code': 'PLAN_VALIDATION_FAILED'},
                                         status='submitted', created_at='now'))
    lab.submit('propose', dict(parent_id='base-v1', case_ids=['dev-1'],
                               auto_chain=dict(case_ids=['dev-1', 'hold-1', 'hold-2'], repeats=2,
                                               auto_promote=True, expected_active_id='base-v1', auto_id='auto-2')))
    while lab.jobs:
        await asyncio.gather(*list(lab.jobs.values()))
    evaluation = next(job for job in store.list('evolution_jobs') if job['kind'] == 'evaluate')
    assert evaluation['status'] == 'completed'
    assert evaluation['auto_promotion']['status'] == 'rejected' and '留出' in evaluation['auto_promotion']['reason']
    auto = store.get('evolution_auto_runs', 'auto-2')
    assert auto['status'] == 'rejected' and store.list('policy_deployments') == []
