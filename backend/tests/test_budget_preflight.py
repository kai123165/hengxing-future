import pytest
from fastapi.testclient import TestClient

from backend.app import main
from backend.app.budget import apply_budget, prepare_budget
from backend.app.contracts import Evidence, Requirements
from backend.app.planning_solver import TravelArc, solve_itinerary
from backend.app.railway import normalize
from backend.app.report import render
from backend.app.store import now
from backend.app.supervisor import Supervisor
from backend.app.validator import validate
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ, wait
from backend.tests.test_railway import train


def quote(req, **overrides):
    return {**dict(category='lodging', label='海站宾馆 · 两间独立房', location='海站宾馆',
                   destination=req.destination, departure=str(req.departure), returning=str(req.returning),
                   people=req.people, rooms=req.rooms, currency='CNY', basis='room_night', unit_cents=16000),
            **overrides}


def evidence(req, values, provider='quote-fixture', source='real'):
    return Evidence(id=provider, source_type=source, provider=provider, queried_at=now(),
                    applicable_dates=[str(req.departure),str(req.returning)], values=values)


def test_budget_uses_scoped_prices_keeps_missing_return_and_ignores_model_amounts():
    req=Requirements(**REQ)
    p=fixture_plan(req,1,'normal')
    p.activities[1].title='海站宾馆入住'
    p.activities[1].location='海站宾馆'
    p.costs[1].unit_cents=900000
    day=str(req.departure)
    journey=normalize([train(day=day)],'outbound',day,'railway-12306',now())[0]
    journey.recommended=True
    journey.segments[0].suggested_seat='二等座'
    sources=[evidence(req,{'railway':{'journeys':[journey.model_dump(mode='json')]}},'railway-12306'),
             evidence(req,{'price_quotes':[quote(req,unit_cents=0)]},'amap-official'),
             evidence(req,{'price_quotes':[
                 quote(req,rooms=req.rooms+1,unit_cents=1),quote(req,location='别的酒店',unit_cents=5),quote(req),
                 quote(req,category='food',label='简餐费用区间',location='',basis='person_day',unit_cents=2200,
                       upper_unit_cents=4000,estimate_basis='来源限定的三餐套餐区间'),
             ]})]
    preflight=prepare_budget(req,sources)
    assert preflight['quoted_cents']==12350*req.people+5*req.rooms*(req.returning-req.departure).days
    assert preflight['estimated_cents']==4000*req.people*((req.returning-req.departure).days+1)
    priced=apply_budget(p,req,preflight)
    assert next(c for c in priced.costs if c.id=='lodging').unit_cents==16000
    assert next(c for c in priced.costs if c.id=='rail_return').unit_cents is None
    assert next(c for c in priced.costs if c.category=='local_transport').unit_cents is None
    assert all(c.unit_cents!=900000 for c in priced.costs)
    text=render(priced,validate(priced,req,sources),sources)
    assert '全程总价待确认' in text and '¥22.00–40.00' in text and '来源限定的三餐套餐区间' in text


def test_budget_keeps_both_affordable_paid_and_free_visits_within_the_day():
    req=Requirements(**REQ)
    plan=fixture_plan(req,1,'normal')
    paid, free=plan.activities[1:3]
    paid.title,paid.location='参观收费展馆','收费展馆'
    free.title,free.location='参观公共展馆','公共展馆'
    for activity in plan.activities:
        activity.location=activity.location or activity.id
        activity.transfer_minutes=10
    quotes=[quote(req,category='tickets',label=name,location=name,basis='person',unit_cents=amount)
            for name,amount in [('收费展馆',5800),('公共展馆',0)]]
    priced=apply_budget(plan,req,prepare_budget(req,[evidence(req,{'price_quotes':quotes})]))
    arcs=[TravelArc(a.id,b.id,10) for a in priced.activities for b in priced.activities if a!=b and a.start.date()==b.start.date()]
    selected=solve_itinerary(priced,req,arcs)
    assert not selected.computation['attempts'][0]['price_first']
    assert paid.id in {a.id for a in selected.activities}
    assert free.id in {a.id for a in selected.activities}
    req.hard_constraints=['必去收费展馆']
    assert paid.id in {a.id for a in solve_itinerary(priced,req,arcs).activities}


@pytest.mark.parametrize('route_missing',[False,True])
def test_first_plan_receives_budget_and_compares_or_preserves_pending_draft(monkeypatch,route_missing):
    class Model:
        async def json(self,prompt,data,**kwargs):
            req=Requirements.model_validate(data['requirements'])
            preflight=data['budget_preflight']
            assert preflight['necessary_costs'] and preflight['unknown']
            assert preflight['quoted_cents']==12000*req.rooms*(req.returning-req.departure).days
            p=fixture_plan(req,data['version'],'normal')
            p.base='贵港宾馆';p.activities[1].title='贵港宾馆休息'
            p.activities[1].location='贵港宾馆';p.activities[1].city=req.destination;p.activities[1].optional=False
            p.costs[1].unit_cents=500000
            for a in p.activities:
                a.city=req.destination
                a.location=a.location or a.id
                a.optional=False
                a.transfer_minutes=None
            return p.model_dump(mode='json')
    async def gateway(assignment,req,emit):
        direction=assignment['capability']
        if direction!='hotel':return evidence(req,{},'fixture-'+direction,'simulated')
        payload={'structuredContent':[{'name':name,'location':point,'cityname':req.destination,'typecode':'100100'}
                                     for name,point in [('贵港宾馆','120.5,36.0'),('海站宾馆','120.6,36.1')]]}
        return evidence(req,{'responses':[{'result':payload}], 'price_quotes':[
            quote(req, location='贵港宾馆',label='贵港宾馆',unit_cents=32000),quote(req,unit_cents=12000)]})
    async def routes(plan,*args):
        return ([TravelArc(a.id,b.id,10) for a in plan.activities for b in plan.activities
                 if a.id!=b.id and a.start.date()==b.start.date()] if not route_missing else []), []
    monkeypatch.setattr(main.coordinator.supervisor,'plan',Supervisor(Model()).plan)
    monkeypatch.setattr(main.coordinator.scheduler.engine.gateway,'execute',gateway)
    monkeypatch.setattr('backend.app.local_routes.travel_matrix',routes)
    with TestClient(main.app) as c:
        session=c.post('/api/sessions').json()['id']
        created=c.post(f'/api/sessions/{session}/runs',json={'requirements':REQ,'request_id':'preflight-sources'}).json()
        run=wait(c,created['id']);assert run['status']=='completed',run.get('failure')
        record=c.get('/api/plans/'+run['selected_plan_id']).json()
        assert 'budget.preflight' in {e['event_type'] for e in run['events']}
        assert '5000.00' not in record['markdown'] and '5,000.00' not in record['markdown']
        if route_missing:
            assert record['status']=='partial_draft'
            assert '接驳待核实草案' in record['markdown'] and '## Day 1' not in record['markdown']
        else:
            assert record['plan']['base']=='海站宾馆' and record['status']=='estimated_draft'
            assert 'budget.candidates_compared' in {e['event_type'] for e in run['events']}
