from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app import main
from backend.app.adapters import tool_catalog
from backend.app.contracts import Evidence, Requirements
from backend.app.rental import query_stores, report_lines
from backend.app.store import now, uid
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ, wait


def rail_result(req):
    def journey(direction, start, end, day):
        return {'id': direction, 'direction': direction, 'recommended': True, 'queried_at': now(),
                'evidence_id': 'rail-test', 'segments': [{
                    'id': direction+'-leg', 'train_code': 'G123', 'from_station': start, 'to_station': end,
                    'departure': f'{day}T10:00:00+08:00', 'arrival': f'{day}T12:00:00+08:00', 'duration': '02:00',
                }]}
    return {'source_type': 'real', 'values': {'railway': {'journeys': [
        journey('outbound', '保定东', '青岛北', req.departure),
        journey('return', '青岛', '保定东', req.returning),
    ]}}}


@pytest.mark.asyncio
async def test_stores_follow_rail_endpoints_and_rank_by_route_duration():
    req = Requirements(**REQ, rental_car=True)
    tools = ['maps_text_search', 'maps_around_search', 'maps_search_detail', 'maps_direction_walking']
    endpoints = {'青岛北站': '120.36,36.15', '青岛站': '120.31,36.06'}
    near = '120.361,36.151'
    fast = '120.362,36.152'
    calls = []

    class Gateway:
        async def call(self, configs, tool, emit, domain):
            args, name = tool['arguments'], tool['name']
            calls.append((name, args))
            if name == 'maps_text_search':
                value = {'pois': [{'name': args['keywords'], 'id': args['keywords'], 'typecode': '150200'}]}
            elif name == 'maps_search_detail':
                value = {'poi': {'name': args['id'], 'location': endpoints[args['id']]}}
            elif name == 'maps_around_search':
                value = {'pois': [{'name': '近租车门店', 'id': 'near', 'location': near, 'typecode': '010900'},
                                  {'name': '快租车门店', 'id': 'fast', 'location': fast, 'typecode': '010900'},
                                  {'name': '租车业务办公室', 'location': '120.4,36.2', 'typecode': '170100'}]}
            else:
                link = args['destination'] if args['origin'] in endpoints.values() else args['origin']
                value = {'paths': [{'duration': 1200 if link == near else 300}]}
            return SimpleNamespace(structuredContent=value, model_dump=lambda **kw: {'structuredContent': value})

    config = {'id': 'amap-official', 'allowed_tools': tools,
              'discovered': [{'name': name, 'inputSchema': {'type': 'object'}} for name in tools]}
    evidence = await query_stores(Gateway(), {'tools': [config], 'inputs': {}, 'dependency_results': {'traffic': rail_result(req)}},
                                  req, tool_catalog('rental', [config]), lambda *args, **kw: None)
    pickup, dropoff = (evidence.values['rental'][phase] for phase in ('pickup','dropoff'))
    assert (pickup['anchor'], dropoff['anchor']) == ('青岛北', '青岛')
    assert [row['name'] for row in pickup['stores']] == ['快租车门店', '近租车门店']
    assert [row['rank_minutes'] for row in pickup['stores']] == [5, 20]
    assert ('maps_direction_walking', {'origin': fast, 'destination': endpoints['青岛站']}) in calls
    assert evidence.values['rental_queries']
    plan = fixture_plan(req, 1, 'normal')
    from backend.app.railway import evidence_rail
    plan.rail_journeys, _ = evidence_rail([rail_result(req)])
    output = '\n'.join(report_lines(plan,[evidence]))
    assert '快租车门店' in output and '租金未计入已知费用小计' in output
    plan.rail_journeys[1].segments[0].from_station = '青岛西'
    assert '未能对应' in '\n'.join(report_lines(plan,[evidence]))


def test_rental_task_is_conditional_and_publishes_unverified_cost_separately(monkeypatch):
    original = main.coordinator.scheduler.engine.gateway.execute
    calls = []
    existing = main.store.get('tools', 'test-readonly')
    config = {**existing, 'id': 'amap-official', 'allowed_tools': ['maps_text_search'],
              'discovered': [{'name': 'maps_text_search', 'inputSchema': {'type':'object'}}]}

    async def execute(assignment, req, emit):
        if assignment['capability'] != 'rental':
            return await original(assignment, req, emit)
        calls.append(assignment)
        return Evidence(id=uid(), source_type='unknown', provider='test-rental', queried_at=now(), values={'rental': {}})

    monkeypatch.setattr(main.coordinator.scheduler.engine.gateway, 'execute', execute)
    with TestClient(main.app) as client:
        main.store.put('tools', config)
        try:
            for rental in (False, True):
                sid = client.post('/api/sessions').json()['id']
                started = client.post(f'/api/sessions/{sid}/runs', json={
                    'requirements': {**REQ,'budget_cents':300000,'rental_car':rental}, 'request_id': str(rental),
                }).json()
                run = wait(client, started['id'])
                assert run['status'] == 'completed', run.get('failure')
                planned = [event for event in run['events'] if event['event_type']=='task.planned' and event['node']=='rental']
                assert bool(planned) is rental
                record = client.get('/api/plans/'+run['selected_plan_id']).json()
                assert ('租车门店与取还车接驳' in record['markdown']) is rental
                assert any(i['code']=='RENTAL_COST_UNKNOWN' for i in record['validation']['issues']) is rental
                if rental:
                    assert 'traffic' in calls[0]['dependency_results']
                    assert calls[0]['executor'] == 'rental'
                    assert not run['quality_metrics']['fully_verified']
        finally:
            main.store.delete('tools','amap-official')
    assert len(calls) == 1
