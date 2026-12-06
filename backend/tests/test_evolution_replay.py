from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.evolution import active_policy, judge_pairs
from backend.app.evolution_api import router
from backend.app.evolution_replay import build_replay
from backend.app.store import Store
from backend.tests.test_evolution import evaluation, setup_lab


class Lab:
    jobs = {}


def completed(store, cases, policy):
    record = evaluation(store, cases, policy)
    next(row for row in record['rows'] if row['arm'] == 'candidate')['metrics']['failures'] = 1
    record['verdict'] = judge_pairs(policy, cases, record['rows'], 2, record['limits'])
    store.put('policy_evaluations', record)
    return record


def test_replay_reconstructs_a_completed_rejected_loop_without_writing_records(tmp_path):
    store, cases, policy = setup_lab(tmp_path)
    record = completed(store, cases, policy)
    before = (len(store.list('policy_evaluations')), len(store.list('evolution_jobs')),
              len(store.list('policy_deployments')))
    replay = build_replay(store)
    after = (len(store.list('policy_evaluations')), len(store.list('evolution_jobs')),
             len(store.list('policy_deployments')))

    assert replay['status'] == 'completed' and replay['real'] and replay['replay']
    assert replay['model_calls'] == 0 and before == after
    assert replay['source']['evaluation_id'] == record['id']
    assert replay['candidate']['id'] == policy['id']
    assert replay['active']['id'] == 'base-v1'
    assert replay['gate']['passed'] is False and replay['gate']['runs'] == 12
    assert replay['deployment']['changed'] is False
    assert len(replay['comparisons']) == 3
    assert [stage['id'] for stage in replay['stages']] == ['observe', 'freeze', 'propose', 'evaluate', 'gate', 'deploy']
    assert replay['stages'][-1]['summary'].startswith('保持')
    assert active_policy(store, 'rail', 'simulated')['id'] == 'base-v1'


def test_replay_reports_missing_source_instead_of_inventing_a_loop(tmp_path):
    store = Store(tmp_path / 'empty.sqlite3')
    replay = build_replay(store)
    assert replay['status'] == 'unavailable' and replay['model_calls'] == 0
    assert '没有已完成' in replay['reason']


def test_replay_endpoint_is_read_only(tmp_path):
    store, cases, policy = setup_lab(tmp_path)
    completed(store, cases, policy)
    app = FastAPI()
    app.include_router(router(store, Lab()))
    with TestClient(app) as client:
        response = client.get('/api/evolution/replay')
    assert response.status_code == 200
    body = response.json()
    assert body['real'] is True and body['model_calls'] == 0
    assert body['gate']['passed'] is False
