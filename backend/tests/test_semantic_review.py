import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.app import main
from backend.app.contracts import Requirements
from backend.app.platform import AgentSpec, agent_context
from backend.app.repair import repair_context
from backend.app.semantic_review import merge, review
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ, wait


class Model:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error

    async def json(self, instruction, data, **kwargs):
        if self.error:
            raise self.error
        return self.result


@pytest.mark.asyncio
async def test_semantic_review_pass_does_not_override_deterministic_failure():
    req = Requirements(**REQ)
    plan = fixture_plan(req, 1, 'normal')
    deterministic = {'status': 'fail', 'issues': [{'code': 'BUDGET_EXCEEDED', 'status': 'fail', 'detail': '超预算'}]}
    semantic = await review(Model({'status': 'pass', 'summary': '语义一致', 'issues': [], 'checked': ['用户意图']}), plan, req, deterministic)
    merged = merge(deterministic, semantic)
    assert merged['status'] == 'fail'
    assert merged['semantic_review']['status'] == 'pass'
    assert merged['issues'] == deterministic['issues']


@pytest.mark.asyncio
async def test_semantic_review_failure_becomes_repairable_issue():
    req = Requirements(**REQ)
    plan = fixture_plan(req, 1, 'normal')
    semantic = await review(Model({
        'status': 'fail',
        'summary': '目的地游览意图未落实',
        'issues': [{'code': 'DESTINATION_INTENT', 'status': 'fail', 'detail': '未安排目的地游览', 'suggestion': '加入目标景区'}],
        'checked': ['目的地意图'],
    }), plan, req, {'status': 'pass', 'issues': []})
    merged = merge({'status': 'pass', 'issues': []}, semantic)
    assert merged['status'] == 'fail'
    assert merged['issues'][0]['code'] == 'SEMANTIC_DESTINATION_INTENT'
    assert merged['issues'][0]['source'] == 'semantic_review'
    context = repair_context(merged, plan, req, [])
    assert context['strategy_family'] == 'semantic'
    assert context['repair_targets'][0]['suggestion'] == '加入目标景区'


@pytest.mark.asyncio
async def test_semantic_review_rejects_invalid_model_output():
    req = Requirements(**REQ)
    plan = fixture_plan(req, 1, 'normal')
    with pytest.raises(ValidationError):
        await review(Model({'status': 'unknown'}), plan, req, {'status': 'pass', 'issues': []})


@pytest.mark.parametrize('legacy_snapshot', [False, True])
def test_coordinator_emits_semantic_review_agent_event(monkeypatch, legacy_snapshot):
    reviewer_contexts = []

    async def route(instruction, data, **kwargs):
        if '独立的语义复核 Agent' in instruction:
            reviewer_contexts.append(agent_context.get().copy())
            return {'status': 'pass', 'summary': '未发现语义矛盾', 'issues': [], 'checked': ['用户意图', '叙事一致性']}
        return {
            'intent': 'trip_planning',
            'planning_action': 'start',
            'planning_evidence': '我想去青岛',
            'requirements': {'destination': '青岛'},
        }

    monkeypatch.setattr(main.model, 'json', route)
    start = main.coordinator.start

    def start_run(run):
        if legacy_snapshot:
            run['platform_snapshot']['agents'] = [agent for agent in run['platform_snapshot']['agents']
                                                 if agent['role'] not in ('validator', 'semantic_reviewer')]
            main.store.put('runs', run)
        start(run)

    monkeypatch.setattr(main.coordinator, 'start', start_run)
    with TestClient(main.app) as client:
        platform = client.get('/api/platform').json()
        reviewer = next(agent for agent in platform['agents'] if agent['role'] == 'semantic_reviewer')
        reviewer_body = {key: reviewer[key] for key in AgentSpec.model_fields}
        reviewer_body.update(model_name='test-reviewer-model', prompt='按固定活动 ID 检查语义一致性')
        response = client.put(f"/api/platform/agents/{reviewer['id']}?expected_version={reviewer['version']}", json=reviewer_body)
        assert response.status_code == 200
        reviewer_version = response.json()['version']
        sid = client.post('/api/sessions').json()['id']
        url = f'/api/sessions/{sid}'
        chat = client.post(url + '/messages', json={'text': '我想去青岛'}).json()
        message = chat['messages'][-1]
        selected = client.post(url + '/requirements', json={
            'values': {**REQ, 'destination': '青岛'},
            'expected_message_id': message['id'],
        }).json()
        run = client.post(url + '/runs', json={'requirements': selected['requirements'], 'request_id': 'semantic-review-event'}).json()
        run = wait(client, run['id'])
        assert run['status'] == 'completed'
        completed = next(event for event in run['events'] if event['event_type'] == 'semantic_review.completed')
        validation = next(event for event in run['events'] if event['event_type'] == 'validation.completed')
        assert completed['node'] == 'semantic_reviewer'
        if legacy_snapshot:
            assert all(not config for config in reviewer_contexts)
            assert 'agent_version' not in completed and 'agent_version' not in validation
        else:
            assert completed['executor_agent_id'] == reviewer['id'] and completed['agent_version'] == reviewer_version
            assert validation['executor_agent_id'] == 'validator' and validation['agent_version'] == 1
            assert reviewer_contexts[0]['model_name'] == reviewer_body['model_name']
            assert reviewer_contexts[0]['prompt'] == reviewer_body['prompt']
        assert run['plans'][0]['validation']['semantic_review']['status'] == 'pass'
