import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app import main
from backend.app.contracts import Requirements
from backend.app.local_routes import RouteQueries
from backend.app.planning_context import budget_context, planning_schema, previous_context
from backend.app.supervisor import model_sources
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ, wait


def test_planning_context_keeps_facts_without_repeating_geometry_and_managed_fields():
    raw = {'content': [{'type': 'text', 'text': json.dumps({'pois': [
        {'id': str(i), 'name': '场馆'+str(i), 'cityname': '青岛市', 'location': '120.1,36.1',
         'business': {'opentime_week': '09:00-17:00'}, 'photos': ['large-photo-data'*1000]}
        for i in range(30)]})}]}
    source = {'id': 'places', 'values': {'responses': [{'tool': 'maps_text_search', 'result': raw}]}}
    compact = model_sources([source])[0]
    places = compact['values']['responses'][0]['result']['places']
    assert places[0]['business']['opentime_week'] == '09:00-17:00'
    assert len(json.dumps(compact)) < len(json.dumps(source))/10
    schema = planning_schema()
    assert 'activities' in schema['properties']
    assert not {'requirements', 'computation', 'rail_journeys'} & schema['properties'].keys()
    assert 'RailJourney' not in schema['$defs']


def test_repair_context_keeps_all_activity_ids():
    plan = fixture_plan(Requirements(**REQ), 1, 'normal').model_dump(mode='json')
    plan['activities'] = [{**plan['activities'][0], 'id': str(i)} for i in range(45)]
    compact = previous_context(plan)
    assert len(compact['activities']) == 45
    assert 'computation' not in compact and 'requirements' not in compact


def test_budget_context_retains_selected_hotels_and_all_accounting_inputs():
    references=[{'location':str(i),'price_status':'reference_only','note':'repeated scope'} for i in range(20)]
    preflight={'hotel_references':references,'quotes':[{'amount_cents':12000}],
               'necessary_costs':[{'category':'lodging','unit_cents':None}],'allocation':{'available_cents':80000}}
    compact=budget_context(preflight,{'activities':[{'location':'19'}]})
    assert compact['hotel_references'][0]['location']=='19'
    assert compact['omitted_hotel_references']==0
    assert len(compact['hotel_references'])==20
    for field in ('quotes','necessary_costs','allocation'):
        assert compact[field]==preflight[field]
    assert len(preflight['hotel_references'])==20


@pytest.mark.asyncio
async def test_duplicate_parallel_map_queries_make_one_provider_request():
    calls = []
    class Gateway:
        async def call(self, configs, call, emit, domain):
            calls.append(call)
            await asyncio.sleep(0)
            payload = {'route': {'paths': [{'duration': '600'}]}}
            return SimpleNamespace(structuredContent=payload, model_dump=lambda **kwargs: {'structuredContent': payload})
    configs = [{'id': 'amap-official', 'allowed_tools': ['maps_direction_walking'],
                'discovered': [{'name': 'maps_direction_walking', 'inputSchema': {'type': 'object'}}]}]
    client = RouteQueries(fixture_plan(Requirements(**REQ), 1, 'normal'), configs, Gateway(), lambda *args, **kwargs: None, {})
    results = await asyncio.gather(*(client.query('maps_direction_walking', {'origin': '1,2', 'destination': '3,4'}) for _ in range(3)))
    assert len(calls) == 1
    assert len({evidence.id for _, evidence in results}) == 1


@pytest.mark.parametrize('scenario',['normal','conflict'])
def test_time_feasible_run_skips_candidate_matrix_including_budget_only_failure(monkeypatch,scenario):
    async def unnecessary_matrix(*args):
        pytest.fail('A normal feasible plan must not expand the candidate route matrix')
    monkeypatch.setattr('backend.app.local_routes.travel_matrix', unnecessary_matrix)
    with TestClient(main.app) as client:
        sid = client.post('/api/sessions').json()['id']
        created = client.post(f'/api/sessions/{sid}/runs', json={'requirements': REQ, 'request_id': 'fast-normal-path'}).json()
        run = wait(client, created['id'])
        assert run['status'] == ('completed' if scenario=='normal' else 'waiting_user'), run.get('failure')
        assert any(event['event_type'] == 'schedule.matrix_skipped' for event in run['events'])
        if scenario=='conflict':
            assert any(issue['code']=='BUDGET_EXCEEDED' for issue in run['plans'][-1]['validation']['issues'])


@pytest.mark.asyncio
async def test_provider_gate_allows_three_requests_to_run_concurrently(monkeypatch):
    from backend.app import adapters
    active = 0
    peak = 0
    class Session:
        async def call_tool(self, name, arguments):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(.01)
            active -= 1
            return SimpleNamespace(isError=False, content=[])
    @asynccontextmanager
    async def connect(config):
        yield Session()
    monkeypatch.setattr(adapters, 'connect', connect)
    gateway = adapters.ToolGateway(None)
    call = {'service': 'map', 'name': 'maps_direction_walking', 'arguments': {}}
    await asyncio.gather(*(gateway.call([{'id': 'map'}], call, lambda *args, **kwargs: None, 'traffic') for _ in range(3)))
    assert peak == 3


@pytest.mark.asyncio
async def test_matrix_resolves_unique_places_concurrently_without_changing_arc_times(monkeypatch):
    from backend.app import local_routes
    from backend.app.contracts import Evidence
    active=0;peak=0;lookups=[]
    async def point(self,city,name):
        nonlocal active,peak
        lookups.append((city,name));active+=1;peak=max(peak,active)
        await asyncio.sleep(.01)
        active-=1
        return '120.1,36.1'
    async def query(self,name,args):
        evidence=Evidence(id=name,source_type='real',provider='amap-official',queried_at='now',values={})
        return {'route':{'paths':[{'duration':'600'}]}},evidence
    monkeypatch.setattr(RouteQueries,'point',point)
    monkeypatch.setattr(RouteQueries,'query',query)
    names=('maps_geo','maps_direction_walking','maps_direction_driving','maps_direction_transit_integrated')
    monkeypatch.setattr(local_routes,'tool_catalog',lambda *args:[{'service':'amap-official','name':n} for n in names])
    plan=fixture_plan(Requirements(**REQ),1,'normal')
    for i,activity in enumerate(plan.activities):
        activity.location='地点'+str(i)
    arcs,_=await local_routes.travel_matrix(plan,[],None,lambda *args,**kwargs:None,{})
    assert peak==3 and len(lookups)==len(set(lookups))
    assert arcs and all(arc.minutes==10 for arc in arcs)
