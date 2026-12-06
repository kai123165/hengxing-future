from datetime import datetime,timedelta,timezone
from fastapi.testclient import TestClient
from backend.app import main
from backend.app.contracts import Requirements,Evidence,RailJourney,RailSegment,RailSeat
from backend.app.autotime import flexible
from backend.app.validator import validate
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ,wait


def station_plan(req,version):
    p=fixture_plan(req,version,'normal');sample=p.activities[-1]
    def at(hour,minute=0):return datetime.combine(req.returning,datetime.min.time(),tzinfo=timezone(timedelta(hours=8))).replace(hour=hour,minute=minute)
    p.activities=[a for a in p.activities if a.start.date()!=req.returning]+[
        sample.model_copy(update=dict(id='pickup',title='酒店取行李',start=at(14,30),end=at(15),transfer_minutes=15,buffer_minutes=0,includes_transfer=True,optional=False)),
        sample.model_copy(update=dict(id='transfer',title='酒店到苏州北站接驳',start=at(15),end=at(15,40),transfer_minutes=40,buffer_minutes=20,includes_transfer=True,location='苏州北站',optional=False)),
        sample.model_copy(update=dict(id='waiting',title='苏州北站候车与进站（条件式）',start=at(15,40),end=at(17),transfer_minutes=0,buffer_minutes=20,location='苏州北站',optional=False))]
    return p


def test_station_buffer_fits_before_observed_conditional_train_without_moving_train():
    req=Requirements(**REQ);p=station_plan(req,4);a=p.activities[-1]
    start=a.start.replace(hour=17,minute=23);end=start.replace(hour=21,minute=32)
    leg=RailSegment(id='candidate-leg',train_code='G26',from_station='苏州北',to_station='北京南',departure=start,arrival=end,duration='04:09',seats=[RailSeat(name='二等座',price_cents=62600,availability='有')])
    j=RailJourney(id='candidate',direction='return',segments=[leg],queried_at=start.isoformat(),evidence_id='rail',recommended=False)
    p.rail_journeys=[j]
    p.activities.append(a.model_copy(update=dict(id='candidate',title='G26候选（条件式）',start=start,end=end,buffer_minutes=0)))
    ev=[Evidence(id='rail',source_type='real',provider='fixture',queried_at=start.isoformat(),values={'railway':{'journeys':[j.model_dump(mode='json')]}})]
    original=p.model_dump_json();q=flexible(p,req);items={a.id:a for a in q.activities}
    assert items['waiting'].start>=items['transfer'].end+timedelta(minutes=20)
    assert items['waiting'].end<=start and items['waiting'].end-items['waiting'].start>=timedelta(minutes=50)
    assert (items['candidate'].start,items['candidate'].end)==(start,end)
    assert all(id in items for id in ('pickup','transfer','waiting'))
    assert validate(q,req,ev)['status']!='fail' and p.model_dump_json()==original


def test_budget_adjustment_then_station_recovery_generates_report(monkeypatch):
    async def plan(req,evidence,version,previous=None,diagnostic=None):return station_plan(req,version)
    monkeypatch.setattr(main.coordinator.supervisor,'plan',plan)
    with TestClient(main.app) as c:
        sid=c.post('/api/sessions').json()['id']
        run=c.post(f'/api/sessions/{sid}/runs',json={'requirements':{**REQ,'budget_cents':180000},'request_id':'station-budget'}).json();run=wait(c,run['id'])
        assert run['status']=='completed' and run['selected_plan_id']
        response=c.post(f'/api/sessions/{sid}/runs',json={'requirements':{**run['requirements'],'budget_cents':340000},'request_id':'station-budget-adjustment'})
        assert response.status_code==200;result=wait(c,response.json()['id'])
        assert result['status']=='completed' and result['requirements']['budget_cents']==340000 and not result.get('question')
        assert any(e['event_type']=='report.ready' for e in result['events'])
        assert any(p.get('markdown') and p['plan']['computation']['status'] in ('OPTIMAL','FEASIBLE') for p in result['plans'])


def test_unresolvable_internal_problem_keeps_specific_diagnostic(monkeypatch):
    async def plan(req,evidence,version,previous=None,diagnostic=None):
        p=fixture_plan(req,version,'normal');p.activities[1].optional=False;p.activities[1].transfer_minutes=1500
        return p
    monkeypatch.setattr(main.coordinator.supervisor,'plan',plan)
    with TestClient(main.app) as c:
        sid=c.post('/api/sessions').json()['id']
        run=c.post(f'/api/sessions/{sid}/runs',json={'requirements':REQ,'request_id':'specific-internal-failure'}).json();run=wait(c,run['id'])
        assert run['status']=='failed' and not run.get('question')
        assert run['failure']['code']=='PLAN_VALIDATION_FAILED' and run['failure']['diagnostic']['issues']
        assert '1500' in run['failure']['message']
        assert c.get('/api/sessions/'+sid).json()['messages'][-1]['text']==run['failure']['message']
        assert any(e['event_type']=='plan.repair_exhausted' for e in run['events'])
        async def route(*args,**kwargs):
            assert args[1]['memory']['validation_conflict']['text']==run['failure']['message']
            return {'intent':'conflict_question'}
        monkeypatch.setattr(main.model,'json',route)
        for question in ('为什么失败了','帮我解释一下这份安排'):
            reply=c.post(f'/api/sessions/{sid}/messages',json={'text':question}).json()['messages'][-1]
            assert reply['run_id']==run['id'] and reply['text']==run['failure']['message']


def test_unverified_round_trip_stops_before_planning_and_preserves_query_result(monkeypatch):
    from backend.app.railway import normalize
    from backend.app.store import uid,now
    from backend.tests.test_railway import train

    async def execute(assignment,req,emit):
        evidence_id=uid();stamp=now()
        if assignment['capability']!='traffic':
            return Evidence(id=evidence_id,source_type='simulated',provider='fixture',queried_at=stamp)
        day=str(req.departure)
        first=train(start='09:00',end='11:00',dest='天津西',day=day)
        second=train(code='G743',start='12:00',end='14:00',origin='天津南',day=day)
        journeys=normalize([{'ticketList':[first,second]}],'outbound',day,evidence_id,stamp)
        return Evidence(id=evidence_id,source_type='real',provider='railway-12306',queried_at=stamp,
            values={'railway':{'journeys':[journey.model_dump(mode='json') for journey in journeys],
                              'notes':['去程查到班次，但换乘余量未满足当前规划条件。']}})

    async def unnecessary_plan(*args,**kwargs):
        raise AssertionError('An unverified rail round trip must stop before synthesis')

    monkeypatch.setattr(main.coordinator.scheduler.engine.gateway,'execute',execute)
    monkeypatch.setattr(main.coordinator.supervisor,'plan',unnecessary_plan)
    with TestClient(main.app) as client:
        sid=client.post('/api/sessions').json()['id']
        created=client.post(f'/api/sessions/{sid}/runs',json={'requirements':REQ,'request_id':'unverified-rail'}).json()
        run=wait(client,created['id'])
        assert run['status']=='failed' and run['failure']['code']=='RAIL_ROUND_TRIP_UNAVAILABLE'
        assert not run['plans'] and run['quality_metrics']['model_calls']==0
        assert '换乘余量未满足' in run['failure']['message']
        assert any(e.get('run_id')==run['id'] and e['provider']=='railway-12306' for e in main.store.list('evidence'))


def test_train_conflict_runs_deterministic_schedule_before_another_model_call(monkeypatch):
    from backend.app.store import now

    def journey(req):
        start=datetime.combine(req.returning,datetime.min.time(),tzinfo=timezone(timedelta(hours=8))).replace(hour=16,minute=35)
        leg=RailSegment(id='verified-leg',train_code='G26',from_station='苏州北',to_station='北京南',
            departure=start,arrival=start+timedelta(hours=4),duration='04:00',seats=[])
        return RailJourney(id='verified',direction='return',segments=[leg],queried_at=start.isoformat(),evidence_id='verified-rail',recommended=True)

    async def execute(assignment,req,emit):
        railway=assignment['capability']=='traffic'
        return Evidence(id='verified-rail' if railway else assignment['capability'],source_type='real',provider='fixture',
            queried_at=now(),values={'railway':{'journeys':[journey(req).model_dump(mode='json')]}} if railway else {})

    calls=[]
    async def plan(req,evidence,version,previous=None,diagnostic=None):
        calls.append(version)
        p=station_plan(req,version)
        j=journey(req);leg=j.segments[0];p.rail_journeys=[j]
        transfer,waiting=p.activities[-2:]
        transfer.fixed_time=True;waiting.fixed_time=True
        waiting.location='苏州北';waiting.transfer_minutes=420;waiting.transfer_reliability='real'
        p.activities.append(waiting.model_copy(update=dict(id='rail',title='G26返程',location='苏州北站',
            rail_segment_id=leg.id,start=leg.departure,end=leg.arrival,buffer_minutes=0,transfer_minutes=0)))
        return p

    monkeypatch.setattr(main.coordinator.scheduler.engine.gateway,'execute',execute)
    monkeypatch.setattr(main.coordinator.supervisor,'plan',plan)
    with TestClient(main.app) as c:
        sid=c.post('/api/sessions').json()['id']
        created=c.post(f'/api/sessions/{sid}/runs',json={'requirements':REQ,'request_id':'known-station'}).json()
        run=wait(c,created['id'])
        assert run['status']=='completed',run.get('failure')
        assert calls==[1]
        assert any(e['event_type']=='schedule.solved' for e in run['events'])
        latest=max(run['plans'],key=lambda record:record['plan']['version'])
        items={a['id']:a for a in latest['plan']['activities']}
        assert 'waiting' not in items
        assert items['transfer']['end']<=items['rail']['start']
        assert items['rail']['start']==journey(Requirements(**REQ)).segments[0].departure.isoformat()
