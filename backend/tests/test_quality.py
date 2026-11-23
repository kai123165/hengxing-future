from datetime import timedelta
from fastapi.testclient import TestClient
from backend.app import main
from backend.app.contracts import Requirements,Evidence,RailJourney,RailSegment,RailSeat
from backend.app.quality import reconcile,ledger,preferences,audit
from backend.app.autotime import flexible
from backend.app.validator import validate
from backend.app.report import render
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ,wait
from backend.app.store import uid

def rail_plan():
    req=Requirements(**REQ);p=fixture_plan(req,1,'normal');a=p.activities[0]
    start=a.start.replace(hour=10)
    leg=RailSegment(id='leg',train_code='G123',from_station='保定东',to_station='青岛北',departure=start,arrival=start+timedelta(hours=2),duration='02:00',seats=[RailSeat(name='二等座',price_cents=17000,availability='有')])
    journey=RailJourney(id='j',direction='outbound',segments=[leg],queried_at=start.isoformat(),evidence_id='rail',recommended=True)
    p.rail_journeys=[journey];a.rail_segment_id='leg';a.start=leg.departure;a.end=leg.arrival;a.transfer_minutes=0;a.buffer_minutes=0
    ev=Evidence(id='rail',source_type='real',provider='synthetic',queried_at=start.isoformat(),values={'railway':{'journeys':[journey.model_dump(mode='json')]}})
    return req,p,[ev]

def test_reconcile_does_not_mutate_input_and_repairs_stale_claims():
    req,p,ev=rail_plan();p.summary='G9999 09:00出发。总预算为999元。';original=p.model_dump_json()
    corrected,changes=reconcile(p,ev)
    assert p.model_dump_json()==original
    assert 'G9999' not in corrected.summary and '10:00' in corrected.summary and '2,000' in corrected.summary
    assert changes and ledger(corrected,ev)['facts'][0]['id']=='req:origin'

def test_typed_references_use_current_cost_quantity_and_preserve_unknown():
    req,p,ev=rail_plan();p.costs[1].unit_cents=None
    p.summary='城市{{fact:req:destination}}，餐饮{{fact:cost:food:total}}，房费{{fact:cost:hotel:total}}。'
    corrected,_=reconcile(p,ev)
    assert '青岛' in corrected.summary and '待核实' in corrected.summary
    assert f'{p.costs[2].quantity*p.costs[2].unit_cents/100:,.2f}' in corrected.summary
    assert '待核实' in render(corrected,validate(corrected,req,ev),ev)

def test_wrong_date_and_clock_in_daily_guide_are_replaced():
    from backend.app.contracts import DayGuide
    req,p,ev=rail_plan();p.daily_guides=[DayGuide(date=req.departure,theme='到达',overview='G123 2020-01-01 09:00出发。',cutbacks=[],rain_plan=[],practical_tips=[])]
    corrected,_=reconcile(p,ev)
    assert '2020-01-01' not in corrected.daily_guides[0].overview and '10:00' in corrected.daily_guides[0].overview

def test_window_repack_does_not_visit_destination_before_arrival():
    req,p,ev=rail_plan();p.activities[1].start=p.activities[0].start
    fixed=p.activities[0].model_dump_json();adjusted=flexible(p,req)
    assert next(a for a in adjusted.activities if a.rail_segment_id).model_dump_json()==fixed
    assert all(a.start>=p.activities[0].end for a in adjusted.activities if not a.rail_segment_id and a.start.date()==req.departure)
    assert not any(i['code']=='TIME_OVERLAP' for i in validate(adjusted,req,ev)['issues'])

def test_unfit_optional_activity_is_explicitly_deferred_not_hidden():
    req,p,ev=rail_plan();a=p.activities[1];a.title='可选远郊点位';a.transfer_minutes=1500
    adjusted=flexible(p,req)
    assert a.id not in {x.id for x in adjusted.activities}
    assert a.id in {x.id for x in adjusted.deferred_activities}
    assert '未放入本轮日程' in render(adjusted,validate(adjusted,req,ev),ev)
    assert sum(c.unit_cents*c.quantity for c in adjusted.costs)==sum(c.unit_cents*c.quantity for c in p.costs)

def test_mandatory_stop_is_not_silently_dropped():
    req,p,ev=rail_plan();req.hard_constraints=['必去故宫'];p.requirements=req
    a=p.activities[1];a.title='故宫参观';a.transfer_minutes=1500
    adjusted=flexible(p,req)
    assert a.id in {x.id for x in adjusted.activities}
    assert any(i['status']=='fail' for i in validate(adjusted,req,ev)['issues'])
    adjusted.activities=[x for x in adjusted.activities if x.id!=a.id]
    assert any(i['code']=='PREFERENCE_VIOLATION' for i in preferences(adjusted))

def test_soft_preferences_do_not_invent_user_limits():
    req,p,ev=rail_plan();req.preferences=['少走路'];p.requirements=req;p.activities[1].travel_mode='walking';p.activities[1].transfer_minutes=90
    issues=preferences(p)
    assert issues[0]['status']=='unknown' and '并非用户指定上限' in issues[0]['detail']

def test_actual_generation_stores_versioned_quality_and_legacy_stays_unchanged(monkeypatch):
    async def plan(req,evidence,version,previous=None,diagnostic=None):
        p=fixture_plan(req,version,'normal');p.summary='总预算为999元。';return p
    monkeypatch.setattr(main.coordinator.supervisor,'plan',plan)
    with TestClient(main.app) as c:
        sid=c.post('/api/sessions').json()['id'];run=c.post(f'/api/sessions/{sid}/runs',json={'requirements':REQ,'request_id':'quality'}).json();run=wait(c,run['id'])
        assert run['status']=='completed' and run['quality_metrics']['generated']
        record=max(run['plans'],key=lambda r:r['plan']['version'])
        q=c.get('/api/plans/'+record['id']+'/quality').json();assert q['available'] and q['quality']['facts']['plan_version']==record['plan']['version']
        assert q['quality']['repair']['changes'] and '999元' not in record['markdown']
        old={**record,'id':uid(),'markdown':'历史路书原文：999元。','quality':None,'document_format_version':4};main.store.put('plans',old)
        assert c.get('/api/plans/'+old['id']).json()['markdown']==old['markdown']
        assert not c.get('/api/plans/'+old['id']+'/quality').json()['available']

def test_repair_audit_records_resolved_and_introduced_issues():
    req,p,ev=rail_plan();old={'issues':[{'code':'TIME_OVERLAP','status':'fail','detail':'a'}]};new={'issues':[{'code':'BUDGET_EXCEEDED','status':'fail','detail':'cost'}]}
    record=audit(old,p,new,previous_plan={**p.model_dump(mode='json'),'summary':'旧摘要'})
    assert record['resolved']==1 and record['introduced']==1 and record['changes'][0]['field']=='summary'

def test_map_places_do_not_become_verified_hotel_quotes():
    req,p,ev=rail_plan();p.costs[1].category='lodging';p.costs[1].reliability='real';p.costs[1].evidence_ids=['map']
    ev.append(Evidence(id='map',provider='amap-official',source_type='real',queried_at=p.activities[0].start.isoformat(),values={'pois':[]}))
    old=p.costs[1].unit_cents
    checked,changes=reconcile(p,ev)
    assert checked.costs[1].reliability=='estimate' and checked.costs[1].unit_cents==old
    assert any(c['action']=='correct_price_scope' for c in changes)

def test_quality_can_be_rolled_back_without_changing_existing_data(monkeypatch):
    req,p,ev=rail_plan();p.summary='G9999旧正文。';p.activities[1].start=p.activities[0].start
    monkeypatch.setenv('QUALITY_IMPROVEMENTS_ENABLED','0')
    q,changes=reconcile(p,ev);assert q.summary==p.summary and not changes
    adjusted=flexible(p,req)
    assert adjusted.activities[1].start==p.activities[1].start
