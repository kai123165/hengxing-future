"""Search-space, provenance and scheduling lifecycle regressions across scenarios."""
from datetime import datetime,timedelta
from copy import deepcopy
import json

import pytest

from backend.app.contracts import Requirements,Plan,Activity,Cost,Evidence
from backend.app.planning_candidates import planning_view
from backend.app.planning_solver import solve_itinerary,TravelArc
from backend.app.repair import apply_activity_patch
from backend.app.repair_control import diagnosis
from backend.app.supervisor import Supervisor
from backend.app.validator import validate


def sample(city,mode,days):
    req=Requirements(origin='保定',destination=city,transport_mode=mode,departure='2026-12-02',
        returning=str(datetime.fromisoformat('2026-12-02').date()+timedelta(days=days-1)),people=1,rooms=1,budget_cents=500000)
    activities=[]
    for n in range(days):
        day=req.departure+timedelta(days=n)
        for k in range(2):
            start=datetime.fromisoformat(f'{day}T{9+k*4:02d}:00:00+08:00')
            activities.append(Activity(id=f'd{n}-{k}',title=f'参观{city}场馆{n}-{k}',reason='同区域参观',
                location=f'{city}场馆{n}-{k}',city=city,start=start,end=start+timedelta(minutes=60),
                min_duration_minutes=45,transfer_minutes=None,buffer_minutes=0,optional=True,constraint_source='model'))
    target=activities[-1].id
    for activity in activities:
        activity.optional=activity.id==target
    cost=Cost(id='optional-ticket',label='候选场馆门票',category='tickets',basis='person',unit_cents=8800,quantity=1,
              reliability='simulated',activity_ids=[target])
    plan=Plan(version=1,requirement_version=1,requirements=req,summary='候选生命周期测试',base='住宿区域',activities=activities,
        costs=[cost],transport=[],lodging_food=[],weather_strategy='',unknowns=[],checklist=[])
    routes=[TravelArc(a.id,b.id,10,'estimate',(),b.travel_mode,a.location,b.location)
            for a in activities for b in activities if a.id!=b.id and a.start.date()==b.start.date()]
    return req,plan,target,routes


@pytest.mark.parametrize('city,mode,days', [('青岛','rail',3),('西安','rail',2),('杭州','rail',4),
                                         ('青岛','driving',2),('西安','driving',3),('杭州','driving',4)])
def test_repeated_solving_reconsiders_unselected_candidates_and_restores_their_costs(city,mode,days):
    req,plan,target,routes=sample(city,mode,days)
    sparse=[r for r in routes if target not in (r.from_id,r.to_id)]
    first=solve_itinerary(plan,req,sparse)
    assert first.computation['status'] in ('OPTIMAL','FEASIBLE')
    assert target not in {a.id for a in first.activities}
    assert target in {a.id for a in first.candidate_activities}
    assert 'optional-ticket' not in {c.id for c in first.costs}
    second=solve_itinerary(first,req,routes)
    assert target in {a.id for a in second.activities}
    ticket=next(c for c in second.costs if c.id=='optional-ticket')
    assert ticket.unit_cents==8800 and ticket.quantity==1
    assert len(second.candidate_activities)==len(plan.activities)


def test_explicit_candidate_removal_is_respected_and_not_resurrected():
    req,plan,target,routes=sample('青岛','rail',3)
    first=solve_itinerary(plan,req,[r for r in routes if target not in (r.from_id,r.to_id)])
    view=planning_view(first)
    data=view.model_dump(mode='json')
    data['activities']=apply_activity_patch(data,{'activity_removals':[target]})
    changed=Plan.model_validate(data)
    result=solve_itinerary(changed,req,routes)
    assert target not in {a.id for a in result.activities+result.candidate_activities+result.deferred_activities}


def test_continuation_rebases_the_full_search_space():
    from backend.app.loop import continue_plan
    req,plan,target,routes=sample('杭州','rail',4)
    first=solve_itinerary(plan,req,[r for r in routes if target not in (r.from_id,r.to_id)])
    assert target not in {a.id for a in first.activities}
    continued=continue_plan({'plan':first.model_dump(mode='json'),'status':'failed'},req,[])
    assert target in {a['id'] for a in continued['activities']}
    assert not continued['candidate_activities'] and not continued['deferred_activities']
    result=solve_itinerary(Plan.model_validate(continued),req,routes)
    assert target in {a.id for a in result.activities}
    assert next(c for c in result.costs if c.id=='optional-ticket').unit_cents==8800


def test_repair_scope_includes_available_candidates_on_the_affected_day():
    req,plan,target,routes=sample('西安','rail',3)
    first=solve_itinerary(plan,req,[r for r in routes if target not in (r.from_id,r.to_id)])
    scope=diagnosis({'issues':[{'code':'SCHEDULE_CONTENT_SPARSE','status':'fail','subject_id':str(req.returning),'detail':'返程日缺少景点'}]},first,[])
    assert scope['local'] and target in scope['allowed_activity_ids']


@pytest.mark.asyncio
@pytest.mark.parametrize('city', ['青岛','西安','杭州'])
async def test_source_identity_is_bound_by_the_compiler_instead_of_the_model(city):
    req,plan,_,_=sample(city,'rail',2)
    source_id='actual-tool-source'
    rows=[{'name':a.location,'cityname':city,'location':'120.1,36.1'} for a in plan.activities]
    evidence=Evidence(id=source_id,source_type='real',provider='amap-official',queried_at='2026-12-01T00:00:00+00:00',
        values={'responses':[{'tool':'maps_text_search','result':{'structuredContent':{'pois':rows}}}]})
    raw=plan.model_dump(mode='json')
    for a in raw['activities']:a['evidence_ids']=['f5afe8a1dac90bfc74b2e']
    class Model:
        async def json(self,instruction,data,**kwargs):
            assert 'context_facts' not in data and '$fact' not in json.dumps(data)
            return deepcopy(raw)
    result=await Supervisor(Model()).plan(req,[evidence.model_dump(mode='json')],1)
    assert all(a.evidence_ids==[source_id] for a in result.activities)
    assert not any(i['code']=='EVIDENCE_MISSING' for i in validate(result,req,[evidence])['issues'])
    result.activities[0].evidence_ids.append('invented-reference')
    assert any(i['code']=='EVIDENCE_MISSING' for i in validate(result,req,[evidence])['issues'])


def test_feasible_but_sparse_schedule_still_requires_route_expansion():
    from backend.app.itinerary_policy import content_gaps,visit_activity
    _,plan,_,_=sample('杭州','rail',3)
    activity=plan.activities[0].model_copy(update={'title':'机场→酒店接驳','includes_transfer':True})
    assert not visit_activity(activity)
    for code in ('DAY_MISSING','SCHEDULE_CONTENT_SPARSE','SCHEDULE_VISIT_TOO_SHORT','SCHEDULE_MEAL_MISSING'):
        assert content_gaps({'status':'warn','itinerary_quality':{'issues':[{'code':code,'status':'warn'}]}})
    assert not content_gaps({'itinerary_quality':{'issues':[{'code':'SCHEDULE_EARLY_RETURN','status':'unknown'}]}})


@pytest.mark.parametrize('title',['机场→酒店接驳','前往博物馆','酒店到车站接驳'])
def test_transfer_time_is_not_counted_again_as_onsite_service_or_a_visit(title):
    from backend.app.journey_time import mainline_activities
    from backend.app.planning_solver import _service_duration
    from backend.app.itinerary_policy import visit_activity
    req,plan,_,_=sample('杭州','rail',2)
    transfer=plan.activities[0]
    transfer.title=title;transfer.transfer_minutes=98;transfer.min_duration_minutes=60;transfer.includes_transfer=False
    compiled=mainline_activities(plan,req).activities[0]
    assert compiled.includes_transfer and _service_duration(compiled)==(1,1)
    assert not visit_activity(compiled)


@pytest.mark.asyncio
async def test_limited_matrix_reserves_incoming_and_outgoing_edges_for_every_candidate(monkeypatch):
    from backend.app import local_routes
    req,plan,_,_=sample('青岛','rail',4)
    plan.time_skeleton={'complete':True}
    async_calls=[]
    class Routes:
        allowed=['maps_geo','maps_direction_driving']
        evidence=[]
        def __init__(self,*args):pass
        async def point(self,city,name):return name
        async def query(self,name,args):
            async_calls.append(args)
            return {'route':{'paths':[{'duration':'600'}]}},type('Source',(),{'id':'route-source'})()
    monkeypatch.setattr(local_routes,'RouteQueries',Routes)
    monkeypatch.setattr('backend.app.journey_time.bounds',lambda *a:[(plan.activities[0].start,plan.activities[-1].end)])
    arcs,_=await local_routes.travel_matrix(plan,[],None,lambda *a,**k:None,{},max_pairs=16)
    assert len(async_calls)==16
    assert {a.from_id for a in arcs}=={a.id for a in plan.activities}
    assert {a.to_id for a in arcs}=={a.id for a in plan.activities}
