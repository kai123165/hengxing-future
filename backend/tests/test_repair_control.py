import asyncio
from types import SimpleNamespace

import pytest

from backend.app.contracts import Requirements
from backend.app.loop import fingerprint,repair_rank
from backend.app.repair_control import assess,diagnosis,validate_scope
from backend.app.semantic_review import review_data
from backend.app.supervisor import Supervisor
from backend.app.timing import temporal_anchor
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ


def report(*issues):
    return {'status':'fail' if any(i['status']=='fail' for i in issues) else 'unknown',
            'issues':list(issues),'remaining_cents':0,'total_cents':200000}


def issue(code,status='fail',detail='问题',**kwargs):
    return {'code':code,'status':status,'detail':detail,**kwargs}


def test_equivalent_plans_with_new_ids_and_wording_have_same_fingerprint():
    plan=fixture_plan(Requirements(**REQ),1,'normal')
    other=plan.model_copy(deep=True)
    for a in other.activities:
        a.id='new-'+a.id
        a.title+='重新表述'
    for cost in other.costs:
        cost.id='new-'+cost.id
    assert fingerprint(plan)==fingerprint(other)
    other.activities[1].travel_mode='walking'
    assert fingerprint(plan)!=fingerprint(other)


def test_transport_and_missing_evidence_are_diagnosed_before_semantic_symptoms():
    plan=fixture_plan(Requirements(**REQ),1,'normal')
    result=diagnosis(report(issue('SCHEDULE_DATA_MISSING'),issue('SEMANTIC_TIMING')),plan,[])
    assert result['operation']=='evidence'
    result=diagnosis(report(issue('RAIL_TIME_MISMATCH'),issue('SCHEDULE_DATA_MISSING')),plan,[])
    assert result['operation']=='transport'


def test_local_scope_preserves_other_days_and_detects_moved_additions():
    plan=fixture_plan(Requirements(**REQ),1,'normal')
    result=diagnosis(report(issue('TRANSFER_BUFFER_SHORT',detail=plan.activities[1].id+' 与 '+plan.activities[0].id)),plan,[])
    assert result['local'] and len(result['affected_dates'])==1
    validate_scope(plan.model_dump(mode='json'),{'activity_updates':[{'id':plan.activities[0].id,'title':'调整'}]},result)
    with pytest.raises(ValueError,match='影响范围'):
        validate_scope(plan.model_dump(mode='json'),{'activity_removals':[plan.activities[-1].id]},result)
    with pytest.raises(ValueError,match='日期'):
        validate_scope(plan.model_dump(mode='json'),{'activity_updates':[{'id':plan.activities[0].id,
                       'start':plan.activities[-1].start.isoformat()}]},result)


def test_date_scoped_content_failure_only_allows_that_day():
    plan=fixture_plan(Requirements(**REQ),1,'normal')
    day=plan.activities[-1].start.date().isoformat()
    scope=diagnosis(report(issue('SCHEDULE_CONTENT_SPARSE',subject_id=day)),plan,[])
    assert scope['local'] and scope['affected_dates']==[day]
    assert set(scope['allowed_activity_ids'])=={a.id for a in plan.activities if str(a.start.date())==day}


def test_rebalancing_uses_existing_flexible_visit_and_preserves_bookings():
    from backend.app.repair_control import rebalance_visits
    plan=fixture_plan(Requirements(**REQ),1,'normal')
    first,last=str(plan.activities[0].start.date()),str(plan.activities[-1].start.date())
    donor=plan.activities[1]
    donor.location='真实景点'
    donor.title='真实景点游览'
    quality={'itinerary_quality':{'days':[
        {'date':first,'visit_count':3,'minimum_visits':2},
        {'date':last,'visit_count':1,'minimum_visits':2}]}}
    result=rebalance_visits(plan,quality)
    assert result is not None
    assert {a.id for a in result.activities}=={a.id for a in plan.activities}
    assert result.costs==plan.costs
    assert any(a.start.date()!=b.start.date() for a,b in zip(result.activities,plan.activities))
    plan.requirements.hard_constraints=['真实景点已预约']
    plan.activities=[donor]
    assert rebalance_visits(plan,quality) is None


def test_new_hard_violation_is_rejected_even_when_error_count_decreases():
    plan=fixture_plan(Requirements(**REQ),1,'normal')
    before=report(issue('TIME_OVERLAP'),issue('DAY_MISSING'),issue('COST_QUANTITY'))
    after=report(issue('RAIL_TIME_MISMATCH'))
    assert not assess(plan,before,plan,after)['accepted']
    assert repair_rank(after)>repair_rank(before)


def test_resolved_deterministic_failure_advances_to_semantic_review():
    plan=fixture_plan(Requirements(**REQ),1,'normal')
    previous=report(issue('SCHEDULE_MEAL_MISSING',subject_id='2026-12-04'))
    current=report(issue('SEMANTIC_DAY_COUNT'),issue('SEMANTIC_DUPLICATE_POI'))
    assert assess(plan,previous,plan,current)['improved']


def test_disappeared_failures_marked_unknown_are_not_improvement():
    plan=fixture_plan(Requirements(**REQ),1,'normal')
    before=report(issue('TRANSFER_BUFFER_SHORT',activity_id=plan.activities[1].id))
    after=report(issue('TRANSFER_UNKNOWN','unknown',activity_id=plan.activities[1].id))
    assert assess(plan,before,plan,after)['downgraded_count']==1
    assert not assess(plan,before,plan,after)['accepted']


def test_zero_onsite_duration_for_transfer_does_not_remove_visit_minimum():
    from backend.app.planning_solver import _service_duration
    plan=fixture_plan(Requirements(**REQ),1,'normal')
    visit=plan.activities[1].model_copy(update={'min_duration_minutes':0})
    visit=type(visit).model_validate(visit.model_dump())
    assert _service_duration(visit)[0]>=30
    transfer=visit.model_copy(update={'title':'乘地铁接驳','includes_transfer':True})
    assert _service_duration(transfer)[0]==0


def test_meals_use_named_area_and_do_not_inherit_a_distant_previous_hotel():
    from backend.app.contracts import Evidence
    from backend.app.places import resolve_places
    plan=fixture_plan(Requirements(**REQ),1,'normal')
    plan.activities=plan.activities[:3]
    hotel,visit,meal=plan.activities
    hotel.title='酒店休息';hotel.location='真实酒店'
    visit.title='景山游览';visit.location='景山公园'
    meal.title='景山附近晚餐';meal.location='景山公园附近'
    rows=[{'name':'真实酒店','city':'青岛','location':'120.1,36.1','typecode':'100100'},
          {'name':'景山公园','city':'青岛','location':'120.2,36.2','typecode':'110100'}]
    def evidence(places):
        return Evidence(id='pois',source_type='real',provider='amap-official',queried_at='stamp',
                        values={'responses':[{'result':{'structuredContent':{'pois':places}}}]})
    result=resolve_places(plan,[evidence(rows)])
    assert result.activities[-1].location=='景山公园'
    assert any('餐馆尚未指定' in tip for tip in result.activities[-1].practical_tips)
    result=resolve_places(plan,[evidence(rows[:1])])
    assert result.activities[-1].location=='景山公园附近'


def test_daily_guides_follow_confirmed_calendar_and_preserve_cross_day_advice():
    from datetime import timedelta
    from backend.app.contracts import DayGuide
    from backend.app.roadbook_timeline import synchronize_daily_guides
    plan=fixture_plan(Requirements(**REQ),1,'normal')
    day=plan.requirements.departure
    def guide(date,theme,tips):
        return DayGuide(date=date,theme=theme,overview='原概述',cutbacks=[],rain_plan=[],practical_tips=tips)
    plan.daily_guides=[guide(day,'第4天老城',['第3天返程前确认车次']),guide(day,'重复概述',['准备雨具']),
                       guide(plan.requirements.returning+timedelta(days=1),'额外一天',['额外安排'])]
    plan.activities[-1].title='第4天返程前游览'
    synchronize_daily_guides(plan,plan.requirements)
    assert len(plan.daily_guides)==3 and len({g.date for g in plan.daily_guides})==3
    assert plan.daily_guides[0].theme=='第1天老城'
    assert plan.daily_guides[0].practical_tips==['第3天返程前确认车次','准备雨具']
    assert plan.activities[-1].title=='第3天返程前游览'


@pytest.mark.asyncio
async def test_patch_cost_contract_uses_existing_ids_and_correction_stays_local():
    plan=fixture_plan(Requirements(**REQ),1,'normal')
    previous=plan.model_dump(mode='json')
    calls=[]
    class Model:
        async def json(self,instruction,data,**kwargs):
            calls.append(instruction)
            assert data['repair_schema']['properties']['cost_updates']['items']['properties']['id']['enum']==[c.id for c in plan.costs]
            if len(calls)==1:
                return {'cost_updates':[{'id':'invented-id','unit_cents':100}]}
            assert 'patch_errors' in data and 'editable_cost_ids' in instruction
            return {'activity_updates':[{'id':plan.activities[1].id,'reason':'具体调整说明'}]}
    result=await Supervisor(Model()).plan(plan.requirements,[],2,previous,{'issues':[]})
    assert len(calls)==2 and result.activities[1].reason=='具体调整说明'
    assert result.costs==plan.costs


@pytest.mark.asyncio
async def test_model_cannot_mark_its_own_suggestion_as_confirmed_appointment():
    req=Requirements(**REQ)
    plan=fixture_plan(req,1,'normal')
    plan.activities[0].fixed_time=True
    plan.activities[0].reservation='已预约'
    plan.activities[0].constraint_source='user'
    class Model:
        async def json(self,*args,**kwargs):return plan.model_dump(mode='json')
    result=await Supervisor(Model()).plan(req,[],1)
    assert result.activities[0].constraint_source=='model'
    assert not temporal_anchor(result.activities[0])
    booked=req.model_copy(update={'hard_constraints':[plan.activities[0].location+'已预约']})
    plan.activities[0].location='用户预约场馆'
    booked.hard_constraints=['用户预约场馆已预约']
    result=await Supervisor(Model()).plan(booked,[],1)
    assert result.activities[0].constraint_source=='user' and temporal_anchor(result.activities[0])


def test_semantic_review_input_is_stable_across_solver_runtime_metadata():
    plan=fixture_plan(Requirements(**REQ),1,'normal')
    before={**report(),'computation':{'wall_seconds':1}}
    after={**before,'computation':{'wall_seconds':2}}
    assert review_data(plan,plan.requirements,before)==review_data(plan,plan.requirements,after)


@pytest.mark.asyncio
async def test_scoped_mcp_sessions_reuse_connections_and_close_in_owner_task(monkeypatch):
    from contextlib import asynccontextmanager
    from backend.app.tool_sessions import ToolSessions,current_sessions
    from backend.app import adapters
    opened=[];closed=[];calls=[]
    @asynccontextmanager
    async def connect(config):
        owner=asyncio.current_task()
        opened.append(owner)
        class Session:
            async def call_tool(self,name,arguments):
                assert asyncio.current_task() is owner
                calls.append(arguments['id'])
                await asyncio.sleep(.001)
                return SimpleNamespace(isError=False,content=[])
        try:
            yield Session()
        finally:
            assert asyncio.current_task() is owner
            closed.append(owner)
    monkeypatch.setattr(adapters,'connect',connect)
    sessions=ToolSessions()
    token=current_sessions.set(sessions)
    gateway=adapters.ToolGateway(None)
    try:
        for batch in range(4):
            await asyncio.gather(*(gateway.call([{'id':'map'}],{'service':'map','name':'maps_geo',
                'arguments':{'id':batch*3+i}},lambda *args,**kwargs:None,'traffic') for i in range(3)))
    finally:
        await sessions.close()
        current_sessions.reset(token)
    assert len(opened)==3 and len(closed)==3 and len(calls)==12


@pytest.mark.asyncio
async def test_route_matrix_keeps_station_to_venue_arcs_with_city_suffix_difference(monkeypatch):
    from backend.app import local_routes
    from backend.app.contracts import Evidence
    from backend.tests.test_railway import train,normalize
    req=Requirements(**REQ)
    plan=fixture_plan(req,1,'normal')
    journey=normalize([train(day=str(req.departure))],'outbound',str(req.departure),'rail','stamp')[0]
    journey.recommended=True
    plan.rail_journeys=[journey]
    plan.activities=plan.activities[:3]
    first=plan.activities[0]
    first.rail_segment_id=journey.segments[0].id
    first.start=journey.segments[0].departure
    first.end=journey.segments[0].arrival
    first.location='保定东站'
    for activity in plan.activities[1:]:
        activity.city='青岛市'
        activity.location=activity.id
    async def point(self,city,name):return '120.1,36.1'
    async def query(self,name,args):
        return {'route':{'duration':'600'}},Evidence(id='map',source_type='real',provider='amap',queried_at='stamp')
    monkeypatch.setattr(local_routes.RouteQueries,'point',point)
    monkeypatch.setattr(local_routes.RouteQueries,'query',query)
    names=('maps_geo','maps_direction_driving')
    monkeypatch.setattr(local_routes,'tool_catalog',lambda *args:[{'service':'amap-official','name':name} for name in names])
    arcs,_=await local_routes.travel_matrix(plan,[],None,lambda *args,**kwargs:None,{})
    assert any(arc.from_id==first.id and arc.to_id==plan.activities[1].id for arc in arcs)


@pytest.mark.asyncio
@pytest.mark.parametrize('rules,mode',[([], 'driving'),(['不打车'],'transit'),(['全程步行'],'walking')])
async def test_anchor_connections_compare_verified_modes_and_respect_user_rules(monkeypatch,rules,mode):
    from backend.app import local_routes
    from backend.app.contracts import Evidence
    plan=fixture_plan(Requirements(**{**REQ,'hard_constraints':rules}),1,'normal')
    plan.activities=plan.activities[:2]
    before,after=plan.activities
    before.location='地点甲';after.location='地点乙'
    after.fixed_time=True;after.constraint_source='user';after.travel_mode='walking'
    async def point(self,city,name):return '120.1,36.1'
    async def query(self,name,args):
        seconds={'maps_direction_walking':3600,'maps_direction_driving':600,'maps_direction_transit_integrated':1200}[name]
        return {'route':{'duration':str(seconds)}},Evidence(id=name,source_type='real',provider='amap',queried_at='stamp')
    names=('maps_geo','maps_direction_walking','maps_direction_driving','maps_direction_transit_integrated')
    monkeypatch.setattr(local_routes,'tool_catalog',lambda *args:[{'service':'amap-official','name':name} for name in names])
    monkeypatch.setattr(local_routes.RouteQueries,'point',point)
    monkeypatch.setattr(local_routes.RouteQueries,'query',query)
    arcs,_=await local_routes.travel_matrix(plan,[],None,lambda *args,**kwargs:None,{})
    selected=next(arc for arc in arcs if arc.from_id==before.id and arc.to_id==after.id)
    assert selected.mode==mode


@pytest.mark.asyncio
async def test_failed_mcp_connection_is_reported_and_next_call_can_reconnect():
    from contextlib import asynccontextmanager
    from backend.app.tool_sessions import ToolSessions
    attempts=[]
    @asynccontextmanager
    async def connect(config):
        attempts.append(config)
        if len(attempts)==1:
            raise ConnectionError('unavailable')
        class Session:
            async def call_tool(self,name,arguments):return arguments
        yield Session()
    sessions=ToolSessions()
    selection={'name':'maps_geo','arguments':{'address':'场馆'}}
    try:
        with pytest.raises(ConnectionError):
            await asyncio.wait_for(sessions.call({'id':'map'},selection,connect),1)
        assert await sessions.call({'id':'map'},selection,connect)==selection['arguments']
    finally:
        await sessions.close()


@pytest.mark.asyncio
async def test_parallel_route_enrichment_preserves_queries_durations_and_activity_order(monkeypatch):
    from backend.app import local_routes
    names=('maps_geo','maps_direction_driving')
    monkeypatch.setattr(local_routes,'tool_catalog',lambda *args:[{'service':'amap-official','name':name} for name in names])
    monkeypatch.setattr(local_routes,'validate_calls',lambda *args:None)
    class Gateway:
        def __init__(self):self.calls=[];self.active=0;self.peak=0
        async def call(self,configs,call,emit,domain):
            self.calls.append(call)
            self.active+=1;self.peak=max(self.peak,self.active)
            await asyncio.sleep(.01)
            self.active-=1
            if call['name']=='maps_geo':
                number=int(call['arguments']['address'].removeprefix('地点'))
                payload={'results':[{'location':f'120.{number+1},36.1','level':'兴趣点'}]}
            else:
                payload={'route':{'paths':[{'duration':'600'}]}}
            return SimpleNamespace(structuredContent=payload,model_dump=lambda **kwargs:{'structuredContent':payload})
    original=fixture_plan(Requirements(**REQ),1,'normal')
    for index,activity in enumerate(original.activities):
        activity.location='地点'+str(index)
    serial,parallel=original.model_copy(deep=True),original.model_copy(deep=True)
    slow,fast=Gateway(),Gateway()
    await local_routes.enrich(serial,[],slow,lambda *args,**kwargs:None,{},parallelism=1)
    await local_routes.enrich(parallel,[],fast,lambda *args,**kwargs:None,{})
    import json
    assert {json.dumps(c,sort_keys=True) for c in slow.calls}=={json.dumps(c,sort_keys=True) for c in fast.calls}
    for before,after in zip(serial.activities,parallel.activities):
        assert before.model_dump(exclude={'evidence_ids'})==after.model_dump(exclude={'evidence_ids'})
    assert fast.peak>slow.peak


@pytest.mark.parametrize('repeat',range(3))
def test_stagnant_run_switches_strategy_then_stops_with_best_record(monkeypatch,repeat):
    from fastapi.testclient import TestClient
    from backend.app import main
    from backend.tests.test_core import wait
    calls=[]
    async def plan(req,evidence,version,previous=None,diagnostic=None):
        calls.append(previous is None)
        result=fixture_plan(req,version,'normal')
        result.activities[1].transfer_minutes=1500
        result.activities[1].optional=False
        return result
    monkeypatch.setattr(main.coordinator.supervisor,'plan',plan)
    with TestClient(main.app) as client:
        sid=client.post('/api/sessions').json()['id']
        created=client.post(f'/api/sessions/{sid}/runs',json={'requirements':REQ,'request_id':str(repeat)}).json()
        run=wait(client,created['id'])
        assert run['status']=='failed' and len(calls)==3
        assert calls==[True,False,True]
        assert any(e['event_type']=='repair.stalled' for e in run['events'])
        assert run['quality_metrics']['model_calls']==0
        assert all(record['quality']['constraint_sources'] for record in run['plans'])
