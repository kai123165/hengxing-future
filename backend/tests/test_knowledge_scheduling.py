import pytest
from fastapi.testclient import TestClient

from backend.app import main
from backend.app.adapters import ToolGateway
from backend.app.contracts import CAPABILITIES, DOMAINS, Evidence, Requirements
from backend.app.knowledge import knowledge_evidence, list_gaps
from backend.app.platform import FlowNode, WorkflowSpec, publish, snapshot
from backend.app.store import Store
from backend.app.supervisor import Supervisor
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ, wait


def test_local_knowledge_is_labeled_static_and_unmatched_cities_stay_unknown():
    hit = knowledge_evidence('青岛')
    assert hit.provider == 'local-knowledge' and hit.source_type == 'real'
    assert hit.values['knowledge']['records'][0]['city'] == '青岛'
    assert any('实时' in item for item in hit.missing)
    assert hit.values['knowledge']['records'][0]['tags'] == []
    miss = knowledge_evidence('虚构城')
    assert miss.values['knowledge']['records'] == []
    assert any('未收录' in item for item in miss.missing)
    assert any(gap['query'] == '虚构城' for gap in list_gaps())


@pytest.mark.asyncio
async def test_knowledge_executor_returns_local_evidence_without_tool_calls():
    events = []
    result = await ToolGateway(None)._execute(
        {'capability': 'knowledge', 'task_id': 'knowledge', 'inputs': {}, 'tools': []},
        Requirements(**REQ), lambda *args, **kwargs: events.append((args, kwargs)))
    assert result.provider == 'local-knowledge'
    assert result.values['knowledge']['records'][0]['city'] == '青岛'
    assert events[0][0][0] == 'knowledge.retrieved'


@pytest.mark.asyncio
async def test_planner_receives_knowledge_evidence_id_and_static_boundary():
    req = Requirements(**REQ)
    captured = {}

    class Model:
        async def json(self, instruction, data, **kwargs):
            captured['instruction'] = instruction
            captured['data'] = data
            return fixture_plan(req, 1, 'normal').model_dump(mode='json')

    evidence = knowledge_evidence('青岛').model_dump(mode='json')
    await Supervisor(Model()).plan(req, [evidence], 1)
    assert captured['data']['knowledge_evidence_ids'] == [evidence['id']]
    assert captured['data']['knowledge_evidence'][0]['records'][0]['city'] == '青岛'
    assert '本地静态城市资料' in captured['instruction']


def test_seed_upgrades_only_the_untouched_five_domain_workflow(tmp_path):
    store = Store(tmp_path / 'knowledge.sqlite3')
    legacy = WorkflowSpec(id='travel-default', name='默认旅行查询', description='五项查询并行',
                          root=FlowNode(id='queries', kind='parallel',
                                        children=[FlowNode(id=domain, capability=domain) for domain in DOMAINS])).model_dump()
    publish(store, 'workflow', legacy, None)
    snapshot(store)
    current = store.get('platform_workflows', 'travel-default')
    assert current['version'] == 2
    assert [child['capability'] for child in current['root']['children']] == list(CAPABILITIES)


def test_knowledge_is_a_builtin_task_not_a_configurable_agent():
    with TestClient(main.app) as client:
        platform = client.get('/api/platform').json()
        assert not any(agent['id'] == 'knowledge' for agent in platform['agents'])
        assert any(child['capability'] == 'knowledge' for child in
                   next(item for item in platform['workflows'] if item['id'] == 'travel-default')['root']['children'])
        assert client.get('/api/agents?capability=knowledge').json() == []
        sid = client.post('/api/sessions').json()['id']
        run = client.post(f'/api/sessions/{sid}/runs', json={'requirements': REQ, 'request_id': 'knowledge-event'}).json()
        finished = wait(client, run['id'])
        events = finished['events']
        assert any(event['event_type'] == 'task.assigned' and event['node'] == 'knowledge' for event in events)
        assert any(event['event_type'] == 'task.succeeded' and event['node'] == 'knowledge' for event in events)


def test_scheduled_knowledge_task_persists_the_local_evidence(monkeypatch):
    original = ToolGateway._execute
    async def execute(assignment, req, emit):
        if assignment['capability'] == 'knowledge':
            return await original(main.coordinator.scheduler.engine.gateway, assignment, req, emit)
        return Evidence(id='fixture-' + assignment['task_id'], source_type='simulated', provider='fixture',
                        queried_at='2030-01-01T00:00:00+00:00')
    monkeypatch.setattr(main.coordinator.scheduler.engine.gateway, 'execute', execute)
    with TestClient(main.app) as client:
        sid = client.post('/api/sessions').json()['id']
        run = client.post(f'/api/sessions/{sid}/runs', json={'requirements': REQ, 'request_id': 'knowledge-evidence'}).json()
        finished = wait(client, run['id'])
        evidence = [item for item in main.store.list('evidence')
                    if item['run_id'] == run['id'] and item['provider'] == 'local-knowledge']
        assert evidence and evidence[0]['values']['knowledge']['records'][0]['city'] == '青岛'
        assert any(event['event_type'] == 'knowledge.retrieved' for event in finished['events'])

