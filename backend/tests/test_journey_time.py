import json
from datetime import timedelta
from pathlib import Path

import pytest

from backend.app.contracts import Plan,Evidence
from backend.app.journey_time import normalize,solve_with_fallback,lodging_nights
from backend.app.planning_solver import TravelArc,computation_issues
from backend.app.report import build_map_data, render, render_simple
from backend.app.store import now
from backend.app.validator import validate


def case():
    return Plan.model_validate(json.loads((Path(__file__).parent/'data/overnight_early_return.json').read_text(encoding='utf-8'))['plan'])


def evidence(plan):
    refs={ref for item in [*plan.activities,*plan.costs] for ref in item.evidence_ids}|{'test-map'}
    refs.update(j.evidence_id for j in plan.rail_journeys)
    return [Evidence(id=ref,provider='offline-fixture',source_type='real',queried_at=now(),
        applicable_dates=[str(plan.requirements.departure),str(plan.requirements.returning)],
        values={'railway':{'journeys':[j.model_dump(mode='json') for j in plan.rail_journeys if j.evidence_id==ref]}})
        for ref in refs]


def test_routes(plan):
    """Synthetic complete intra-city routes isolate the real plan's time defects."""
    legs={s.id:s for j in plan.rail_journeys for s in j.segments}
    def endpoint(a,exit=False):
        if a.rail_segment_id in legs:
            leg=legs[a.rail_segment_id];place=leg.to_station if exit else leg.from_station
            return place,next((city for city in ['青岛','保定','石家庄'] if place.startswith(city)),'')
        return a.location,a.city.removesuffix('市')
    result=[]
    for a in plan.activities:
        for b in plan.activities:
            if a is b:continue
            start,city=endpoint(a,True);end,other=endpoint(b)
            if city and city==other:
                result.append(TravelArc(a.id,b.id,0 if start.removesuffix('站')==end.removesuffix('站') else 45,
                    'real',('test-map',),'driving',start,end))
    return result
test_routes.__test__=False


def test_real_failed_plan_rebases_to_actual_arrival_and_departure():
    p=case();before=p.model_dump_json();q=normalize(p,p.requirements)
    assert p.model_dump_json()==before
    assert q.time_skeleton['arrival'].startswith('2026-11-21T05:15')
    assert q.time_skeleton['leaving'].startswith('2026-11-22T09:59')
    assert q.time_skeleton['lodging_nights']==1
    assert next(a for a in q.activities if a.id=='a-d2-lunch').optional
    # Missing and duplicate train activities are repaired from source facts.
    q.activities=[a for a in q.activities if a.id!='a-ret-k1216']
    q.activities.append(q.activities[0].model_copy(update={'id':'duplicate'}))
    restored=normalize(q,q.requirements)
    ids=[a.rail_segment_id for a in restored.activities if a.rail_segment_id]
    assert len(ids)==len(set(ids))==4


def test_replay_with_known_test_routes_moves_or_drops_visits_and_keeps_semantic_order():
    p=normalize(case(),case().requirements)
    q=solve_with_fallback(p,p.requirements,test_routes(p),time_limit=4)
    assert q.computation['status'] in ('OPTIMAL','FEASIBLE')
    assert not q.time_skeleton.get('partial')
    assert not computation_issues(q)
    assert not any(i['status']=='fail' for i in validate(q,q.requirements,evidence(q))['issues'])
    items={a.id:a for a in q.activities}
    assert items['a-d1-checkin-rest'].title == '回酒店休息'
    assert {'a-d1-transfer-hotel','a-d2-checkout','a-d2-dinner-early'}.isdisjoint(items)
    departure=items['a-ret-k1216'].start
    assert items['a-ret-k1216'].buffer_minutes == 20
    for a in q.activities:
        if a.rail_segment_id:continue
        assert a.end<=departure
        if '午餐' in a.title:assert 11<=a.start.hour and a.end.hour<=14
        if '晚餐' in a.title:assert a.start.hour>=17
    assert next(c for c in q.costs if c.category=='lodging').quantity==2
    ev=evidence(q)
    report=validate(q,q.requirements,ev)
    q.summary='23:57 去景区，22点半回酒店。'
    q.transport=['23:57 到站。']
    for guide in q.daily_guides:
        guide.overview='23:57 出发去景区。'
        guide.practical_tips=['23:57 到站。','提前准备身份证。']
    train=items['a-ret-k1216']
    train.time_label='23:57'
    train.practical_tips=['23:57 到站。','提前准备身份证。']
    arrival=train.start-timedelta(minutes=train.buffer_minutes)
    arrival_note=f'{arrival:%m-%d %H:%M} 前到站'
    full,simple=render(q,report,ev),render_simple(q,report,ev)
    data=build_map_data(q,report,ev)
    stops=[stop for day in data['days'] for stop in day['stops']]
    station=next(stop for stop in stops if stop['id']==train.id)
    assert station['time'].startswith('09:59—')
    assert all(station['time'] in text and arrival_note in text and '23:57' not in text for text in (full,simple))
    assert arrival_note in station['note']
    assert '提前准备身份证' in full
    assert {'a-d2-checkout','a-d2-dinner-early'}.isdisjoint(stop['id'] for stop in stops)
    assert not any('| 青岛北站进站安检候车 |' in line for line in full.splitlines())
    assert '接续前一晚' in full and '实际 1 晚' in full


def test_missing_routes_cannot_turn_a_transport_only_schedule_into_a_complete_trip():
    p=case();q=solve_with_fallback(p,p.requirements,[])
    report=validate(q,q.requirements,evidence(q))
    assert q.computation['status'] in ('OPTIMAL','FEASIBLE')
    assert any(i['code']=='SCHEDULE_CONTENT_SPARSE' and i['status']=='fail' for i in report['issues'])
    assert all('取行李' not in a.title and '寄存' not in a.title for a in q.activities)
    from backend.app.loop import guard_repair
    assert any(i['code']=='SCHEDULE_CONTENT_SPARSE' for i in guard_repair(q,p.model_dump(mode='json'),report)['issues'])
    text=render(q,report,evidence(q))
    assert '取行李' not in '\n'.join(a.title for a in q.activities)
    assert '11:00—12:00' not in text


def test_user_must_visit_is_not_removed_by_resource_fallback():
    p=case();p.requirements.hard_constraints=['必去五四广场']
    q=solve_with_fallback(p,p.requirements,[])
    assert any('五四广场' in a.title for a in q.activities)
    assert q.computation['status'] not in ('OPTIMAL','FEASIBLE')
    with pytest.raises(ValueError,match='不能把未求解成功'):
        render(q,{'remaining_cents':0,'total_cents':0},[])
    assert '五四广场' not in render_simple(q,{},evidence(q))
    data=build_map_data(q,{},evidence(q))
    assert data['partial'] and all(stop['kind']=='transit' for day in data['days'] for stop in day['stops'])


def test_actual_stay_nights_do_not_reduce_confirmed_booked_stay():
    p=case()
    assert lodging_nights(p.requirements,p.rail_journeys)==1
    p.requirements.hard_constraints=['酒店已预订，连住两晚']
    assert lodging_nights(p.requirements,p.rail_journeys)==2


def test_model_cannot_create_confirmed_booking_or_lose_partial_warning_on_retry():
    p=case();a=next(a for a in p.activities if a.id=='a-d2-wusi')
    a.fixed_time=True;a.reservation='已预约，固定时段不可迟到'
    q=normalize(p,p.requirements)
    assert not next(a for a in q.activities if a.id=='a-d2-wusi').fixed_time
    p.requirements.hard_constraints=[f'已预约{a.location}，固定时段不可迟到']
    assert next(item for item in normalize(p,p.requirements).activities if item.id=='a-d2-wusi').fixed_time
    p=case();partial=solve_with_fallback(p,p.requirements,[])
    partial.time_skeleton.update(partial=True,pending_actions=[{'id':'unconfirmed-visit','title':'待核实的参观'}])
    assert normalize(partial,p.requirements).time_skeleton['partial']


@pytest.mark.asyncio
async def test_poi_search_without_coordinates_uses_exact_id_details():
    from backend.app.local_routes import RouteQueries
    from mcp.types import CallToolResult,TextContent
    class Gateway:
        calls=[]
        async def call(self,configs,call,emit,domain):
            self.calls.append(call['name'])
            if call['name']=='maps_geo':payload={'geocodes':[{'location':'120,36','level':'道路','city':'青岛'}]}
            elif call['name']=='maps_text_search':payload={'pois':[{'id':'station-poi','name':'青岛北站'}]}
            else:payload={'id':'station-poi','name':'青岛北站','city':'青岛','location':'120.37,36.16'}
            return CallToolResult(content=[TextContent(type='text',text=json.dumps(payload))])
    names=['maps_geo','maps_text_search','maps_search_detail']
    configs=[{'id':'amap-official','allowed_tools':names,'discovered':[
        {'name':name,'inputSchema':{'type':'object'}} for name in names]}]
    gateway=Gateway();client=RouteQueries(case(),configs,gateway,lambda *a,**k:None,{})
    assert await client.point('青岛','青岛北站')=='120.37,36.16'
    assert gateway.calls==names
