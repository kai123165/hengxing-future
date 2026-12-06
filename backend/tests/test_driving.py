import copy
from datetime import datetime, timedelta
import json

import pytest
from mcp.types import CallToolResult, TextContent

from backend.app.conflicts import build_question
from backend.app.contracts import Activity, Cost, Evidence, Plan, Requirements
from backend.app.driving import (driving_costs, evidence_driving, long_drives,
                                 query_round_trip)
from backend.app.journey_time import driving_skeleton, normalize, solve_with_fallback
from backend.app.loop import continue_plan
from backend.app.planning_solver import TravelArc, computation_issues
from backend.app.report import build_map_data, render, render_simple
from backend.app.store import uid
from backend.app.validator import validate


REQ = dict(origin='保定', destination='青岛', transport_mode='driving',
           departure='2026-11-25', returning='2026-11-26', people=2, rooms=1,
           budget_cents=500000)


def freeze_before_departure(monkeypatch):
    from backend.app import main

    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 11, 1, tzinfo=tz)

    monkeypatch.setattr(main, 'datetime', FixedDatetime)


def tool_result(value):
    return CallToolResult(content=[TextContent(type='text', text=json.dumps(value, ensure_ascii=False))])


def route_payload(duration=7200, distance=660000, tolls='65', *, polyline='116.3,39.9;117.1,36.2'):
    return {'route': {'paths': [{'duration': str(duration), 'distance': str(distance),
        'tolls': tolls, 'toll_distance': str(distance - 20000), 'polyline': polyline}]}}


def geo_payload(name):
    point = '116.30,39.90' if name == '保定' else '120.38,36.16'
    return {'geocodes': [{'formatted_address': name, 'location': point}]}


@pytest.mark.asyncio
async def test_amap_driving_queries_both_directions_and_keeps_authoritative_tolls():
    calls = []

    async def call(query):
        calls.append(query)
        if query['name'] == 'maps_geo':
            return tool_result(geo_payload(query['arguments']['address']))
        reverse = query['arguments']['origin'] == '120.38,36.16'
        return tool_result(route_payload(5400 if reverse else 7200, 630000 if reverse else 660000,
                                         '60' if reverse else '65'))

    catalog = [{'service': 'amap-official', 'name': name, 'inputSchema': {'type': 'object'}}
               for name in ('maps_geo', 'maps_direction_driving')]
    evidence = await query_round_trip(Requirements(**REQ), catalog, call)
    journeys, notes = evidence_driving([evidence])
    assert [query['name'] for query in calls].count('maps_direction_driving') == 2
    assert not any(query['name'].startswith('get-') for query in calls)
    assert [(j.direction, j.duration_seconds, j.tolls_cents) for j in journeys] == [
        ('outbound', 7200, 6500), ('return', 5400, 6000)]
    assert evidence.applicable_dates == ['2026-11-25', '2026-11-26']
    assert len(evidence.values['responses']) == 4 and notes
    costs = driving_costs(Requirements(**REQ), [evidence])
    tolls = next(cost for cost in costs if cost.id == 'driving_tolls')
    assert tolls.unit_cents == 12500 and tolls.basis == 'total' and tolls.reliability == 'real'
    fuel = next(cost for cost in costs if cost.id == 'driving_fuel_parking')
    assert fuel.unit_cents is None and fuel.reliability == 'unknown'


@pytest.mark.asyncio
async def test_traffic_adapter_never_calls_rail_tools_for_driving():
    from backend.app.adapters import ToolGateway

    calls = []
    async def call(configs, query, emit, domain):
        calls.append(query['name'])
        if query['name'] == 'maps_geo':
            return tool_result(geo_payload(query['arguments']['address']))
        return tool_result(route_payload())

    gateway = object.__new__(ToolGateway)
    gateway.call = call
    configs = [dict(id='amap-official', allowed_tools=['maps_geo', 'maps_direction_driving'],
                    discovered=[dict(name=name, inputSchema={'type': 'object'})
                                for name in ('maps_geo', 'maps_direction_driving')]),
              dict(id='railway-12306', allowed_tools=['get-tickets'],
                    discovered=[dict(name='get-tickets', inputSchema={'type': 'object'})])]
    evidence = await gateway._execute(dict(capability='traffic', inputs={}, tools=configs),
                                      Requirements(**REQ), lambda *args, **kwargs: None)
    assert 'driving' in evidence.values
    assert calls == ['maps_geo', 'maps_geo', 'maps_direction_driving', 'maps_direction_driving']


@pytest.mark.asyncio
async def test_missing_ambiguous_geocodes_and_routes_fail_explicitly():
    from backend.app.errors import ExecutionError

    catalog = [{'service': 'amap-official', 'name': name, 'inputSchema': {'type': 'object'}}
               for name in ('maps_geo', 'maps_direction_driving')]

    async def ambiguous(query):
        value = geo_payload(query['arguments']['address']) if query['name'] == 'maps_geo' else route_payload()
        if query['name'] == 'maps_geo' and query['arguments']['address'] == '保定':
            value['geocodes'].append({'location': '116.31,39.91'})
        return tool_result(value)

    with pytest.raises(ExecutionError) as exc:
        await query_round_trip(Requirements(**REQ), catalog, ambiguous)
    assert exc.value.code == 'DRIVING_LOCATION_UNRESOLVED'

    async def no_route(query):
        return tool_result(geo_payload(query['arguments']['address']) if query['name'] == 'maps_geo'
                           else {'route': {'paths': []}})

    with pytest.raises(ExecutionError) as exc:
        await query_round_trip(Requirements(**REQ), catalog, no_route)
    assert exc.value.code == 'DRIVING_ROUTE_UNAVAILABLE'

    with pytest.raises(ExecutionError) as exc:
        await query_round_trip(Requirements(**REQ), catalog[:1], ambiguous)
    assert exc.value.code == 'NO_AUTHORIZED_TOOL'


@pytest.fixture
def driving_evidence():
    stamp = '2026-11-24T01:00:00+00:00'
    evidence_id = 'driving-evidence'
    journeys = []
    for direction, day, origin, destination, start, end, duration, distance, tolls in (
        ('outbound', '2026-11-25', '保定', '青岛', '116.30,39.90', '120.38,36.16', 7200, 660000, 6500),
        ('return', '2026-11-26', '青岛', '保定', '120.38,36.16', '116.30,39.90', 5400, 630000, 6000),
    ):
        journeys.append(dict(id=evidence_id + '-' + direction, direction=direction,
            origin=origin, destination=destination, origin_point=start, destination_point=end,
            distance_meters=distance, duration_seconds=duration, tolls_cents=tolls,
            toll_distance_meters=distance - 20000, polyline='116.3,39.9;120.38,36.16',
            queried_at=stamp, evidence_id=evidence_id, recommended=True, note=''))
    return Evidence(id=evidence_id, provider='amap-official', source_type='real', queried_at=stamp,
        applicable_dates=['2026-11-25', '2026-11-26'], values={'driving': {
            'journeys': journeys, 'notes': ['仅使用本次地图路线证据']}})


def activity(identifier, day, start, end, title, location, *, mandatory=False, meal=False):
    stamp = f'{day}T{start}:00+08:00'
    return Activity(id=identifier, start=stamp, end=f'{day}T{end}:00+08:00', title=title,
        reason='按区域顺路游览，减少折返。', location=location, city='青岛市', optional=not mandatory,
        min_duration_minutes=60, evidence_ids=['driving-evidence'],
        alternative='疲劳时取消本项，保留休息。', transportation='市内自驾，邻近步行',
        practical_tips=['提前确认停车与营业安排'])


def driving_plan(req, evidence):
    journeys, notes = evidence_driving([evidence])
    activities = [
        activity('d1-coast', '2026-11-25', '13:00', '14:30', '海岸慢行', '栈桥', mandatory=True),
        activity('d1-lunch', '2026-11-25', '14:30', '15:30', '午餐', '中山路', meal=True),
        activity('d1-oldtown', '2026-11-25', '16:00', '17:30', '老城散步', '中山路'),
        activity('d1-dinner', '2026-11-25', '18:00', '19:00', '晚餐', '闽江路', meal=True),
        activity('d2-museum', '2026-11-26', '09:00', '10:30', '博物馆参观', '青岛市博物馆'),
        activity('d2-lunch', '2026-11-26', '11:30', '12:30', '午餐', '香港中路', meal=True),
        activity('d2-park', '2026-11-26', '13:30', '15:30', '公园休闲', '五四广场', mandatory=True),
        activity('d2-dinner', '2026-11-26', '16:00', '17:00', '晚餐', '香港中路', meal=True),
    ]
    costs = driving_costs(req, [evidence]) + [
        Cost(id='hotel', label='酒店', category='lodging', unit_cents=30000, quantity=1,
             basis='room_night', reliability='estimate', evidence_ids=[evidence.id]),
        Cost(id='food', label='餐饮', category='food', unit_cents=12000, quantity=4,
             basis='person_day', reliability='estimate', evidence_ids=[evidence.id]),
        Cost(id='local', label='市内交通', category='local_transport', unit_cents=10000,
             quantity=1, basis='total', reliability='estimate', evidence_ids=[evidence.id]),
        Cost(id='tickets', label='门票', category='tickets', unit_cents=5000,
             quantity=1, basis='total', reliability='estimate', evidence_ids=[evidence.id]),
        Cost(id='reserve', label='必要预留', category='reserve', unit_cents=10000,
             quantity=1, basis='total', reliability='estimate', evidence_ids=[evidence.id]),
    ]
    plan = Plan(version=1, requirement_version=req.version, requirements=req,
        summary='自驾往返青岛，按海岸、老城与市中心区域顺路游览。', base='青岛市南区，住宿待核实',
        activities=activities, costs=costs, transport=['往返路线来自高德驾驶查询。'],
        lodging_food=['酒店与餐饮需自行确认。'], weather_strategy='下雨时优先室内活动。',
        unknowns=['油费、停车费和实际路况待核实。'], checklist=['检查车辆、轮胎、油量与证件。'],
        driving_journeys=journeys, driving_query_notes=notes)
    return normalize(plan, req)


def complete_routes(plan):
    journeys = {item.id: item for item in plan.driving_journeys}
    routes = []
    for first in plan.activities:
        for second in plan.activities:
            if first is second or first.start.date() != second.start.date():
                continue
            if first.driving_journey_id:
                journey = journeys[first.driving_journey_id]
                origin, destination = journey.destination, second.location
            else:
                origin = first.location
                destination = journeys[second.driving_journey_id].origin if second.driving_journey_id else second.location
            routes.append(TravelArc(first.id, second.id,
                0 if origin == destination else 25, 'real', ('driving-evidence',),
                origin=origin, destination=destination))
    return routes


def test_driving_skeleton_adds_rest_and_normalization_preserves_verified_routes(driving_evidence):
    req = Requirements(**REQ)
    original = driving_plan(req, driving_evidence)
    before = copy.deepcopy(original.model_dump(mode='json'))
    skeleton = driving_skeleton(req, evidence_driving([driving_evidence])[0])
    assert skeleton['arrival'] == '2026-11-25T10:15:00+08:00'
    assert skeleton['leaving'] == '2026-11-26T19:15:00+08:00'
    assert skeleton['lodging_nights'] == 1
    assert original.model_dump(mode='json') == before
    outbound = next(a for a in original.activities if a.driving_journey_id and '去程' in a.title)
    assert outbound.start.hour == 8 and outbound.end.hour == 10 and outbound.end.minute == 15
    assert outbound.travel_mode == 'driving' and not outbound.optional
    assert outbound.end - outbound.start == timedelta(hours=2, minutes=15) and outbound.practical_tips
    assert not any(a.rail_segment_id for a in original.activities)

    changed = original.model_copy(deep=True)
    next(a for a in changed.activities if a.driving_journey_id).end += timedelta(hours=1)
    repaired = normalize(changed, req)
    assert repaired.time_skeleton['arrival'] == skeleton['arrival']
    assert next(a for a in repaired.activities if a.driving_journey_id).end.minute == 15
    assert repaired.driving_journeys == original.driving_journeys


@pytest.mark.parametrize('extra_seconds',[1,2,29,30,59])
def test_second_precision_driving_routes_fit_integer_minute_solver(driving_evidence,extra_seconds):
    req=Requirements(**REQ)
    source=driving_evidence.model_copy(deep=True)
    for journey in source.values['driving']['journeys']:
        journey['duration_seconds']+=extra_seconds
    plan=driving_plan(req,source)
    result=solve_with_fallback(plan,req,complete_routes(plan),time_limit=4)
    assert result.computation['status'] in ('OPTIMAL','FEASIBLE')
    assert not any(issue['status']=='fail' for issue in validate(result,req,[source])['issues'])
    assert result.driving_journeys==evidence_driving([source])[0]
    for activity in result.activities:
        if not activity.driving_journey_id:continue
        assert activity.start.second==activity.end.second==0
        journey=next(j for j in result.driving_journeys if j.id==activity.driving_journey_id)
        assert (activity.end-activity.start).total_seconds()>=journey.duration_seconds


def test_driving_solver_reorders_daily_visits_and_keeps_route_anchors(driving_evidence):
    req = Requirements(**REQ)
    plan = driving_plan(req, driving_evidence)
    plan.activities[-3].visit_windows = []
    result = solve_with_fallback(plan, req, complete_routes(plan), time_limit=4)
    assert result.computation['status'] in ('OPTIMAL', 'FEASIBLE')
    assert not computation_issues(result)
    anchors = [a for a in result.activities if a.driving_journey_id]
    assert len(anchors) == 2
    assert next(a for a in anchors if '去程' in a.title).start.hour == 8
    assert all(a.end <= next(a for a in anchors if '返程' in a.title).start
               for a in result.activities if not a.driving_journey_id)
    assert next(c for c in result.costs if c.id == 'driving_tolls').unit_cents == 12500
    assert all(leg.mode == '自驾' for leg in result.transport_legs)


def test_validator_rejects_rail_leakage_and_modified_driving_facts(driving_evidence):
    req = Requirements(**REQ)
    plan = driving_plan(req, driving_evidence)
    plan = solve_with_fallback(plan, req, complete_routes(plan), time_limit=4)
    report = validate(plan, req, [driving_evidence])
    assert not any(issue['status'] == 'fail' for issue in report['issues']), report['issues']

    changed = plan.model_copy(deep=True)
    changed.transport.append('高铁车次 G123，二等座有票')
    assert any(issue['code'] == 'DRIVING_LOGISTICS_LEAK'
               for issue in validate(changed, req, [driving_evidence])['issues'])

    changed = plan.model_copy(deep=True)
    next(a for a in changed.activities if a.driving_journey_id).end += timedelta(minutes=1)
    assert any(issue['code'] in ('DRIVING_TIME_MISMATCH', 'SCHEDULE_RESULT_CHANGED')
               for issue in validate(changed, req, [driving_evidence])['issues'])

    changed = plan.model_copy(deep=True)
    changed.costs = [c for c in changed.costs if c.id != 'driving_tolls']
    assert any(issue['code'] == 'DRIVING_TOLLS_MISSING'
               for issue in validate(changed, req, [driving_evidence])['issues'])


def test_full_simple_and_map_outputs_use_driving_without_ticket_details(driving_evidence):
    req = Requirements(**REQ)
    plan = solve_with_fallback(driving_plan(req, driving_evidence), req, complete_routes(driving_plan(req, driving_evidence)), time_limit=4)
    report = validate(plan, req, [driving_evidence])
    assert not any(issue['status'] == 'fail' for issue in report['issues'])
    full = render(plan, report, [driving_evidence])
    simple = render_simple(plan, report, [driving_evidence])
    data = build_map_data(plan, report, [driving_evidence])
    assert '去程驾驶路线' in full and '过路费 ¥65.00' in full and '检查车辆' in full
    assert '车次' not in full and '余票' not in full and '12306' not in full
    assert '栈桥' in simple and '午餐' in simple and '天气' in simple
    assert '保定 → 青岛 · 预计驾驶 120 分钟' in simple and '过路费' not in simple
    assert data['transport_mode'] == 'driving'
    assert data['days'][0]['driving']['distance_meters'] == 660000
    assert data['days'][0]['driving']['distance_complete'] is False
    first = data['days'][0]['stops'][0]
    assert first['kind'] == 'transit' and first['destination_name'] == '青岛'
    assert first['point'] == [120.38, 36.16]


def test_missing_tolls_stay_unknown_and_long_drive_requires_user_decision(driving_evidence):
    req = Requirements(**REQ)
    raw = driving_evidence.model_dump(mode='json')
    raw['values']['driving']['journeys'][0]['tolls_cents'] = None
    unknown = Evidence.model_validate(raw)
    tolls = next(c for c in driving_costs(req, [unknown]) if c.id == 'driving_tolls')
    assert tolls.unit_cents is None and tolls.reliability == 'unknown'
    raw['values']['driving']['journeys'][0]['duration_seconds'] = 11 * 3600
    long_route = Evidence.model_validate(raw)
    assert len(long_drives(evidence_driving([long_route])[0])) == 1
    plan = driving_plan(req, long_route)
    question = build_question(validate(plan, req, [long_route]), plan, req)
    assert question['requires_user'] is True
    assert any(item['code'] == 'DRIVING_SINGLE_LEG_TOO_LONG' for item in question['conflicts'])
    assert not any(action['id'] == 'retry' for action in question['actions'])
    assert '增加行程天数' in question['text']


def test_mode_switch_invalidates_continuation_and_identical_driving_can_continue(driving_evidence):
    req = Requirements(**REQ)
    plan = driving_plan(req, driving_evidence)
    record = dict(id=uid(), run_id='old-driving-run', session_id='session', status='completed',
                  plan=plan.model_dump(mode='json'))
    assert continue_plan(record, req, [driving_evidence]) is not None
    assert continue_plan(record, req.model_copy(update={'transport_mode': 'rail'}), [driving_evidence]) is None

    fresh = driving_evidence.model_copy(deep=True)
    old_id = fresh.id
    fresh.id = 'fresh-driving-evidence'
    for journey in fresh.values['driving']['journeys']:
        journey['id'] = fresh.id + '-' + journey['direction']
        journey['evidence_id'] = fresh.id
    fresh_data = fresh.model_dump(mode='json')
    fresh_data['reused_from'] = {'run_id': 'old-driving-run', 'evidence_id': old_id, 'queried_at': fresh.queried_at}
    continued = continue_plan(record, req, [fresh_data])
    assert continued is not None
    assert all(a['driving_journey_id'].startswith(fresh.id) for a in continued['activities'] if a.get('driving_journey_id'))
    assert next(c for c in continued['costs'] if c['id'] == 'driving_tolls')['evidence_ids'] == [fresh.id]

    changed = copy.deepcopy(fresh_data)
    changed['values']['driving']['journeys'][0]['distance_meters'] += 1
    assert continue_plan(record, req, [changed]) is None


def test_coordinator_stops_long_drive_and_asks_for_days_or_intermediate_stop(driving_evidence, monkeypatch):
    from fastapi.testclient import TestClient
    from backend.app import main
    from backend.tests.test_core import wait

    freeze_before_departure(monkeypatch)

    raw = driving_evidence.model_dump(mode='json')
    raw['values']['driving']['journeys'][0]['duration_seconds'] = 11 * 3600
    long_evidence = raw | {'run_id': 'pending'}
    original = main.coordinator.scheduler.engine.gateway.execute

    async def execute(assignment, req, emit):
        if assignment['capability'] == 'traffic':
            return Evidence.model_validate(copy.deepcopy(long_evidence))
        return await original(assignment, req, emit)

    monkeypatch.setattr(main.coordinator.scheduler.engine.gateway, 'execute', execute)
    with TestClient(main.app) as client:
        session = client.post('/api/sessions').json()
        response = client.post(f'/api/sessions/{session["id"]}/runs',
                               json={'requirements': REQ, 'request_id': 'long-driving-test'})
        assert response.status_code == 200, response.text
        run = wait(client, response.json()['id'])
        assert run['status'] == 'waiting_user', run.get('failure')
        assert run['question']['requires_user'] is True
        assert '单程驾驶过长' in run['question']['text']
        assert '增加行程天数' in run['question']['text']
        assert not any(action['id'] == 'retry' for action in run['question']['actions'])
        assert main.store.get('plans', run['selected_plan_id'])['status'] == 'driving_confirmation'


def test_coordinator_stops_incomplete_round_trip_without_inventing_routes(driving_evidence, monkeypatch):
    from fastapi.testclient import TestClient
    from backend.app import main
    from backend.tests.test_core import wait

    freeze_before_departure(monkeypatch)

    raw = driving_evidence.model_dump(mode='json')
    raw['values']['driving']['journeys'] = raw['values']['driving']['journeys'][:1]
    incomplete = Evidence.model_validate(raw)
    original = main.coordinator.scheduler.engine.gateway.execute

    async def execute(assignment, req, emit):
        if assignment['capability'] == 'traffic':
            return incomplete
        return await original(assignment, req, emit)

    monkeypatch.setattr(main.coordinator.scheduler.engine.gateway, 'execute', execute)
    with TestClient(main.app) as client:
        session = client.post('/api/sessions').json()
        response = client.post(f'/api/sessions/{session["id"]}/runs',
                               json={'requirements': REQ, 'request_id': 'incomplete-driving-test'})
        assert response.status_code == 200, response.text
        run = wait(client, response.json()['id'])
        assert run['status'] == 'failed'
        record = main.store.get('plans', run['selected_plan_id'])
        assert record['validation']['issues'][0]['code'] == 'DRIVING_ROUTE_MISSING'
        assert not record['plan']['activities']
        assert not record['plan']['rail_journeys']


def test_complete_driving_run_publishes_full_simple_and_map_outputs(driving_evidence, monkeypatch):
    from fastapi.testclient import TestClient
    from backend.app import main
    from backend.tests.test_core import wait

    freeze_before_departure(monkeypatch)

    original = main.coordinator.scheduler.engine.gateway.execute

    async def execute(assignment, req, emit):
        if assignment['capability'] == 'traffic':
            return driving_evidence
        return await original(assignment, req, emit)

    async def plan(req, evidence, version, previous=None, diagnostic=None):
        return driving_plan(req, driving_evidence)

    async def no_enrich(candidate, configs, gateway, emit, cache):
        return []

    async def known_matrix(candidate, configs, gateway, emit, cache):
        return complete_routes(candidate), []

    monkeypatch.setattr(main.coordinator.scheduler.engine.gateway, 'execute', execute)
    monkeypatch.setattr(main.coordinator.supervisor, 'plan', plan)
    monkeypatch.setattr('backend.app.local_routes.enrich', no_enrich)
    monkeypatch.setattr('backend.app.local_routes.travel_matrix', known_matrix)
    with TestClient(main.app) as client:
        session = client.post('/api/sessions').json()
        response = client.post(f'/api/sessions/{session["id"]}/runs',
                               json={'requirements': REQ, 'request_id': 'complete-driving-test'})
        assert response.status_code == 200, response.text
        run = wait(client, response.json()['id'])
        assert run['status'] == 'completed', run.get('failure')
        record = main.store.get('plans', run['selected_plan_id'])
        assert record['plan']['requirements']['transport_mode'] == 'driving'
        assert not record['plan']['rail_journeys']
        assert len(record['plan']['driving_journeys']) == 2
        assert '去程驾驶路线' in record['markdown']
        assert '过路费' not in record['simple_markdown']
        assert record['map_data']['transport_mode'] == 'driving'
        assert record['map_data']['days'][0]['driving']['distance_meters'] == 660000


def test_raw_driving_geometry_is_not_resent_to_model(driving_evidence):
    from backend.app.supervisor import model_sources
    raw = driving_evidence.model_dump(mode='json')
    raw['values']['responses'] = [{'tool': 'maps_direction_driving', 'result': route_payload()}]
    compact = model_sources([raw])[0]
    assert set(compact['values']) == {'driving'}
    assert 'polyline' not in json.dumps(compact)
    assert 'polyline' in json.dumps(raw)
