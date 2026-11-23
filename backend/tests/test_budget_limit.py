import pytest
from fastapi.testclient import TestClient

from backend.app import main
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ, wait


@pytest.mark.parametrize('overrun_cents,expected_status,versions',[
    (39999,'completed',4),
    (40000,'completed',4),
    (40001,'waiting_user',6),
])
def test_budget_overrun_boundary_does_not_publish_above_400(monkeypatch,overrun_cents,expected_status,versions):
    calls=[]
    async def plan(req,evidence,version,previous=None,diagnostic=None):
        calls.append((version,diagnostic))
        return fixture_plan(req,version,'normal')
    monkeypatch.setattr(main.coordinator.supervisor,'plan',plan)
    with TestClient(main.app) as client:
        sid=client.post('/api/sessions').json()['id']
        created=client.post(f'/api/sessions/{sid}/runs',json={
            'requirements':{**REQ,'budget_cents':200000-overrun_cents},'request_id':'budget-boundary'}).json()
        run=wait(client,created['id'])
        assert run['status']==expected_status,run.get('failure')
        assert len(calls)==versions
        reports=[m for m in client.get(f'/api/sessions/{sid}').json()['messages'] if m.get('kind')=='report']
        if expected_status=='completed':
            assert len(reports)==1 and not run.get('question')
            record=client.get('/api/plans/'+reports[0]['plan_id']).json()
            assert record['validation']['total_cents']-run['requirements']['budget_cents']==overrun_cents
        else:
            assert not reports and not any(p.get('markdown') for p in run['plans'])
            assert any(e['event_type']=='budget.alternatives_queried' for e in run['events'])
            target=calls[-1][1]['budget_target']
            assert target['max_overrun_cents']==40000 and target['minimum_reduction_cents']==1


def test_excessive_budget_triggers_new_candidates_and_replans_into_allowed_range(monkeypatch):
    calls=[]
    async def plan(req,evidence,version,previous=None,diagnostic=None):
        calls.append((version,diagnostic))
        result=fixture_plan(req,version,'normal')
        if version==5:
            assert diagnostic['budget_target']['minimum_reduction_cents']==10000
            assert len(evidence)>5
            result.costs[1].unit_cents=12500
            result.costs[1].label='新增查询的经济住宿候选'
            result.costs[1].evidence_ids=[evidence[-1]['id']]
        return result
    monkeypatch.setattr(main.coordinator.supervisor,'plan',plan)
    with TestClient(main.app) as client:
        sid=client.post('/api/sessions').json()['id']
        created=client.post(f'/api/sessions/{sid}/runs',json={
            'requirements':{**REQ,'budget_cents':150000},'request_id':'new-economic-options'}).json()
        run=wait(client,created['id'])
        assert run['status']=='completed' and len(calls)==5,run.get('failure')
        assert any(e['event_type']=='budget.alternatives_queried' for e in run['events'])
        record=client.get('/api/plans/'+run['selected_plan_id']).json()
        assert record['validation']['total_cents']==186000
        assert record['plan']['requirements']==run['requirements']
        assert '预计超出 **¥360.00**' in record['markdown']
