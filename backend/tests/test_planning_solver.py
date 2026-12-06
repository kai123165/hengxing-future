from datetime import datetime, timedelta
import json

import pytest
from ortools.sat.python import cp_model

from backend.app.contracts import Requirements, VisitWindow, Cost, RailSegment, RailJourney
from backend.app.planning_solver import (TravelArc, calculate_budget, computation_issues,
                                         schedule_digest, solve_itinerary)
from backend.app.validator import validate
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ


def sample():
    req = Requirements(**REQ)
    plan = fixture_plan(req,1,'normal')
    for a in plan.activities:
        a.location=a.id
        a.transfer_minutes=10
        a.buffer_minutes=0
        a.optional=False
        a.min_duration_minutes=60
    return req,plan


def clock(req,hour,minute=0):
    return datetime.fromisoformat(f'{req.departure}T{hour:02}:{minute:02}:00+08:00')


@pytest.mark.parametrize('mode',['rail','driving'])
def test_administrative_blocks_never_enter_solver_even_when_marked_mandatory(mode):
    from backend.app.journey_time import normalize
    from backend.app.conflicts import explain_issue
    req,plan=sample()
    req.transport_mode=mode
    for index,title in enumerate(['抵达酒店停车并办理入住或寄存行李','退房并取行李','进站安检候车','下车出站']):
        item=plan.activities[0].model_copy(update={
            'id':f'routine-{index}','title':title,'start':clock(req,1),'end':clock(req,2),
            'optional':False,'fixed_time':True,'min_duration_minutes':1200})
        plan.activities.append(item)
    plan.deferred_activities=[plan.activities[-1].model_copy(update={'id':'old-deferred'})]
    plan.time_skeleton={'partial':True,'pending_actions':[{'id':'old-deferred','title':'下车出站'}]}
    before=plan.model_dump_json()
    cleaned=normalize(plan,req)
    assert cleaned.model_dump_json()==normalize(cleaned,req).model_dump_json()
    result=solve_itinerary(plan,req)
    assert result.computation['status']=='OPTIMAL'
    assert all(not a.id.startswith('routine-') for a in result.activities)
    assert not computation_issues(result)
    assert before==plan.model_dump_json()
    issue={'code':'SCHEDULE_INFEASIBLE','detail':'必须保留寄存行李；需要保留当日安排'}
    explanation=explain_issue(issue,result.model_dump(mode='json'),req.model_dump(mode='json'),{})
    assert '寄存行李' not in explanation and '需要保留当日安排' not in explanation


def test_deterministic_search_budget_reproduces_the_same_schedule():
    req,plan=sample()
    first=solve_itinerary(plan,req,deterministic_time_limit=10)
    second=solve_itinerary(plan,req,deterministic_time_limit=10)
    assert first.computation['status']==second.computation['status']=='OPTIMAL'
    assert schedule_digest(first)==schedule_digest(second)


def test_reorders_visits_to_fit_opening_windows_and_uses_correct_direction():
    req,p=sample()
    first,second=p.activities[:2]
    first.title='晚开放展馆';second.title='早闭园景点'
    first.start,first.end=clock(req,9),clock(req,10)
    second.start,second.end=clock(req,11),clock(req,12)
    first.visit_windows=[VisitWindow(opens=clock(req,11),closes=clock(req,14))]
    second.visit_windows=[VisitWindow(opens=clock(req,8),closes=clock(req,10))]
    routes=[TravelArc(second.id,first.id,35,'real',('map',),origin=second.location,destination=first.location),
            TravelArc(first.id,p.activities[2].id,20),TravelArc(second.id,p.activities[2].id,100)]
    before=p.model_dump_json()
    q=solve_itinerary(p,req,routes)
    a,b=next(a for a in q.activities if a.id==first.id),next(a for a in q.activities if a.id==second.id)
    assert q.computation['status']=='OPTIMAL'
    assert b.end<=clock(req,10) and a.start>=clock(req,11)
    assert a.start>=b.end+timedelta(minutes=35)
    assert a.transfer_minutes==35 and a.transfer_predecessor_id==b.id
    assert not computation_issues(q) and p.model_dump_json()==before


def test_backward_train_math_checkout_transfer_and_entry():
    req,p=sample()
    # One fixed appointment serves as an independently known train departure.
    checkout,transfer,entry=p.activities[:3]
    train=entry.model_copy(deep=True,update={'id':'train','title':'固定发车','fixed_time':True,
                                          'start':clock(req,14,15),'end':clock(req,15),
                                          'location':'车站','min_duration_minutes':None})
    checkout.title='酒店退房';checkout.location='酒店';checkout.min_duration_minutes=15
    checkout.start,checkout.end=clock(req,12,25),clock(req,12,40)
    transfer.title='前往车站接驳';transfer.location='车站';transfer.includes_transfer=True
    transfer.min_duration_minutes=None;transfer.transfer_minutes=65
    transfer.start,transfer.end=clock(req,12,40),clock(req,13,45)
    entry.title='进站安检候车';entry.location='车站';entry.min_duration_minutes=30
    entry.start,entry.end=clock(req,13,45),clock(req,14,15)
    p.activities=[checkout,transfer,entry,train,*p.activities[3:]]
    q=solve_itinerary(p,req,[TravelArc(transfer.id,train.id,0)])
    items={a.id:a for a in q.activities}
    assert q.computation['status']=='OPTIMAL'
    assert checkout.id not in items and entry.id not in items
    assert items[transfer.id].end-items[transfer.id].start>=timedelta(minutes=65)
    assert items[transfer.id].end<=clock(req,14,15)
    assert items['train'].start==clock(req,14,15)


def test_infeasible_mandatory_windows_are_explained_without_moving_booking():
    req,p=sample()
    a,b=p.activities[:2]
    a.fixed_time=b.fixed_time=True
    a.start=b.start=clock(req,10);a.end=b.end=clock(req,11)
    q=solve_itinerary(p,req)
    assert q.computation['status']=='INFEASIBLE'
    assert any('固定' in reason for reason in q.computation['attempts'][-1]['conflicts'])
    assert any(i['code']=='SCHEDULE_INFEASIBLE' for i in computation_issues(q))
    assert q.activities[0].start==clock(req,10)


def test_missing_route_is_not_zero_and_cannot_reuse_other_predecessor():
    req,p=sample()
    a,b,c=p.activities[:3]
    b.transfer_predecessor_id='removed-stop'
    # Only A->B is missing. Remaining original A->B estimate must not survive.
    q=solve_itinerary(p,req)
    assert q.computation['status']=='INFEASIBLE'
    assert any(r['from_id']==a.id and r['to_id']==b.id for r in q.computation['missing_routes'])


def test_corrects_quantities_but_never_changes_price_or_treats_unknown_as_free():
    req,p=sample()
    p.costs[1].quantity=1
    p.costs[2].unit_cents=None
    ledger=calculate_budget(p,req)
    assert next(row for row in ledger['rows'] if row['id']=='hotel')['quantity']==req.rooms*2
    assert ledger['unknown_cost_ids']==['food'] and not ledger['complete']
    assert next(row for row in ledger['rows'] if row['id']=='food')['total_cents'] is None
    q=solve_itinerary(p,req)
    assert q.costs[1].quantity==4
    assert [c.unit_cents for c in q.costs]==[c.unit_cents for c in p.costs]
    assert q.costs[2].unit_cents is None


@pytest.mark.parametrize('excess,needs_alternatives',[(40000,False),(40001,True)])
def test_budget_400_boundary_does_not_fake_a_cheaper_plan(excess,needs_alternatives):
    req,p=sample()
    req.budget_cents=200000-excess
    p.requirements=req
    q=solve_itinerary(p,req)
    assert q.computation['status']=='OPTIMAL'
    assert q.computation['budget_needs_alternatives']==needs_alternatives
    assert q.computation['budget']['total_cents']==200000
    assert q.requirements==req


def test_optional_ticket_removal_has_exact_saving_and_keeps_required_visit():
    req,p=sample()
    optional=p.activities[1];optional.optional=True
    mandatory=p.activities[0]
    req.budget_cents=200000;p.requirements=req
    p.costs.append(Cost(id='optional-ticket',label='可选景点门票',unit_cents=50000,
                        quantity=1,basis='total',category='tickets',reliability='real',
                        activity_ids=[optional.id],evidence_ids=['ticket']))
    routes=[TravelArc(mandatory.id,p.activities[2].id,25)]
    q=solve_itinerary(p,req,routes)
    assert q.computation['status']=='OPTIMAL'
    assert optional.id not in {a.id for a in q.activities}
    assert mandatory.id in {a.id for a in q.activities}
    assert 'optional-ticket' not in {c.id for c in q.costs}
    assert q.computation['budget']['total_cents']==200000


def test_affordable_paid_visit_is_not_deleted_to_minimize_spending():
    req,p=sample()
    visit=p.activities[1];visit.optional=True
    p.budget_preflight={'version':1}
    req.budget_cents=500000;p.requirements=req
    p.costs.append(Cost(id='affordable-ticket',label='景点门票',unit_cents=5000,
        category='tickets',basis='person',quantity=req.people,reliability='real',
        activity_ids=[visit.id],evidence_ids=['ticket']))
    routes=[TravelArc(a.id,b.id,10) for a in p.activities for b in p.activities if a.id!=b.id and a.start.date()==b.start.date()]
    q=solve_itinerary(p,req,routes)
    assert q.computation['status'] in ('OPTIMAL','FEASIBLE')
    assert visit.id in {a.id for a in q.activities}
    assert 'affordable-ticket' in {c.id for c in q.costs}
    assert all(c.unit_cents==next(old.unit_cents for old in p.costs if old.id==c.id) for c in q.costs)


def test_result_mutation_is_rejected_by_independent_validator():
    req,p=sample();q=solve_itinerary(p,req)
    q.activities[0].end+=timedelta(minutes=1)
    assert any(i['code']=='SCHEDULE_RESULT_CHANGED' for i in validate(q,req,[])['issues'])


def test_overnight_arrival_precedes_next_day_activities_and_their_transfer():
    req,p=sample()
    night=p.activities[0].model_copy(deep=True,update={'id':'overnight','title':'已确认夜间列车',
        'start':clock(req,23),'end':clock(req,9)+timedelta(days=1),'fixed_time':True,
        'location':'到达站','min_duration_minutes':None})
    p.activities=[night,*p.activities[3:]]
    next_morning=p.activities[1]
    q=solve_itinerary(p,req,[TravelArc(night.id,next_morning.id,65,'real',('arrival-route',),origin='到达站',destination=next_morning.location)])
    assert q.computation['status']=='OPTIMAL'
    morning=next(a for a in q.activities if a.id==next_morning.id)
    assert morning.start>=night.end+timedelta(minutes=65)
    assert morning.transfer_minutes==65 and morning.transfer_predecessor_id==night.id
    assert not computation_issues(q)


def test_actual_zero_duration_between_different_places_is_not_a_valid_route():
    req,p=sample();p.activities[1].transfer_minutes=0
    q=solve_itinerary(p,req)
    assert q.computation['status']=='INFEASIBLE'


def test_generated_summary_and_transport_do_not_keep_the_old_order_or_slots():
    req,p=sample();a,b=p.activities[:2]
    a.title='下午展馆';b.title='上午景点'
    a.visit_windows=[VisitWindow(opens=clock(req,14),closes=clock(req,16))]
    b.visit_windows=[VisitWindow(opens=clock(req,8),closes=clock(req,10))]
    p.summary='先去下午展馆，09:00开始。'
    q=solve_itinerary(p,req,[TravelArc(b.id,a.id,25),TravelArc(a.id,p.activities[2].id,25)])
    assert q.computation['status']=='OPTIMAL'
    assert q.summary.index('上午景点')<q.summary.index('下午展馆')
    assert '09:00开始' not in q.summary
    item=next(t for t in q.transport_legs if t.label==a.title)
    updated=next(x for x in q.activities if x.id==a.id)
    assert updated.start.strftime('%H:%M') in item.timing


def test_interchange_is_between_verified_segments_even_when_old_time_is_wrong():
    req,p=sample();a,b,c=p.activities[:3]
    first=RailSegment(id='leg1',train_code='G100',from_station='保定东',to_station='中转',
        departure=clock(req,8),arrival=clock(req,9),duration='01:00')
    second=RailSegment(id='leg2',train_code='G200',from_station='中转',to_station='青岛',
        departure=clock(req,10),arrival=clock(req,11),duration='01:00')
    p.rail_journeys=[RailJourney(id='journey',direction='outbound',segments=[first,second],queried_at=clock(req,7).isoformat(),evidence_id='rail',recommended=True)]
    a.rail_segment_id=first.id;a.start=first.departure;a.end=first.arrival;a.title='G100';a.location='保定东站';a.min_duration_minutes=None
    c.rail_segment_id=second.id;c.start=second.departure;c.end=second.arrival;c.title='G200';c.location='中转站';c.transfer_minutes=0;c.min_duration_minutes=None
    b.title='中转站内换乘等待（G100—G200）';b.start=clock(req,7);b.end=clock(req,7,40)
    b.location='错误旧地点';b.includes_transfer=True;b.transfer_minutes=None;b.min_duration_minutes=None
    q=solve_itinerary(p,req)
    assert q.computation['status']=='OPTIMAL'
    assert all(x.id!=b.id for x in q.activities)
    trains={x.rail_segment_id:x for x in q.activities if x.rail_segment_id}
    assert trains[first.id].end==first.arrival and trains[second.id].start==second.departure
    assert not computation_issues(q)


def test_visit_block_including_travel_keeps_its_actual_visit_minimum():
    req,p=sample();a=p.activities[1]
    a.title='博物馆参观';a.includes_transfer=True;a.min_duration_minutes=90;a.transfer_minutes=25
    q=solve_itinerary(p,req)
    assert q.computation['status']=='OPTIMAL'
    updated=next(x for x in q.activities if x.id==a.id)
    assert (updated.end-updated.start).total_seconds()/60>=updated.transfer_minutes+90
    assert not computation_issues(q)


def test_map_geometry_is_not_resent_to_the_model_during_repairs():
    from backend.app.supervisor import model_sources
    source={'id':'route','values':{'tool':'maps_direction_driving','arguments':{'origin':'1,2','destination':'3,4'},
        'result':{'structuredContent':{'route':{'paths':[{'duration':'3900','steps':[{'polyline':'large-geometry'}]}]}}}}}
    compact=model_sources([source])[0]
    assert compact['values']['route_minutes']==65
    assert 'polyline' not in json.dumps(compact)
    assert 'polyline' in json.dumps(source)


def test_remote_disconnect_during_specialist_query_is_retried(monkeypatch):
    import httpx
    from fastapi.testclient import TestClient
    from backend.app import main
    from backend.tests.test_core import wait
    original=main.coordinator.scheduler.engine.gateway.execute
    attempts=[]
    async def execute(assignment,req,emit):
        if assignment['capability']=='food':
            attempts.append(assignment['attempt'])
            if assignment['attempt']==1:raise httpx.RemoteProtocolError('Server disconnected')
        return await original(assignment,req,emit)
    monkeypatch.setattr(main.coordinator.scheduler.engine.gateway,'execute',execute)
    with TestClient(main.app) as client:
        session=client.post('/api/sessions').json()
        run=client.post(f'/api/sessions/{session["id"]}/runs',json={'requirements':REQ,'request_id':'protocol-retry'}).json()
        completed=wait(client,run['id'])
        assert completed['status']=='completed' and attempts==[1,2]
        assert any(e['event_type']=='task.failed' and e['node']=='food' for e in completed['events'])


def test_search_limit_is_not_reported_as_proven_infeasible(monkeypatch):
    monkeypatch.setattr(cp_model.CpSolver,'solve',lambda self,model:cp_model.UNKNOWN)
    monkeypatch.setattr(cp_model.CpSolver,'status_name',lambda self,status:'UNKNOWN')
    monkeypatch.setattr(cp_model.CpSolver,'wall_time',property(lambda self:0))
    req,p=sample();q=solve_itinerary(p,req)
    assert q.computation['status']=='UNKNOWN'
    assert q.computation['issues'][0]['code']=='SCHEDULE_SEARCH_LIMIT'
    assert len(q.computation['attempts'])==1 and not q.computation['attempts'][0]['conflicts']


@pytest.mark.asyncio
async def test_mcp_exposes_the_same_budget_and_solver_functions():
    from backend.app.planning_mcp import server
    req,p=sample()
    tools=await server.list_tools()
    assert {'solve_itinerary','calculate_budget'}=={tool.name for tool in tools}
    response=json.loads((await server.call_tool('calculate_budget',{'plan':p.model_dump(mode='json')}))[0].text)
    assert response['total_cents']==200000 and response['complete']
    response=json.loads((await server.call_tool('solve_itinerary',{'plan':p.model_dump(mode='json'),'routes':[]}))[0].text)
    assert response['computation']['status']=='OPTIMAL'
