from fastapi.testclient import TestClient
from backend.app import main
from backend.app.conflicts import build_question
from backend.app.contracts import Requirements
from backend.app.autotime import flexible
from backend.app.validator import validate
from backend.app.report import render
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ,wait


def test_time_conflicts_are_solved_before_publishing_without_question(monkeypatch):
    async def plan(req,evidence,version,previous=None,diagnostic=None):
        p=fixture_plan(req,version,'normal');p.activities[1].start=p.activities[0].start
        return p
    monkeypatch.setattr(main.coordinator.supervisor,'plan',plan)
    with TestClient(main.app) as c:
        sid=c.post('/api/sessions').json()['id']
        run=c.post(f'/api/sessions/{sid}/runs',json={'requirements':REQ,'request_id':'no-time-question'}).json()
        run=wait(c,run['id'])
        assert run['status']=='completed' and not run.get('question')
        assert not any(e['event_type']=='user_input.required' for e in run['events'])
        latest=max(run['plans'],key=lambda p:p['plan']['version'])
        assert latest['plan']['computation']['status'] in ('FEASIBLE','OPTIMAL') and latest['status']=='estimated_draft'
        assert latest['plan']['computation']['benefits']['overlaps_after']==0
        assert 'TIME_OVERLAP' not in latest['markdown']
        assert latest['plan']['requirements']==run['requirements']
        assert not any(m.get('kind')=='negotiation' for m in c.get(f'/api/sessions/{sid}').json()['messages'])


def test_confirmation_whitelist_contains_only_budget_and_weather():
    req=Requirements(**REQ);p=fixture_plan(req,4,'conflict')
    report=validate(p,req,[])
    report['issues']+=[{'code':'TIME_OVERLAP','status':'fail','detail':p.activities[1].id},
        {'code':'RAIL_ACTIVITY_MISSING','status':'fail','detail':'需补充真实车次'},
        {'code':'WEATHER_ACTIVITY_CONFLICT','status':'fail','detail':'暴雨户外活动需替换'}]
    q=build_question(report,p,req,business_only=True)
    assert {c['category'] for c in q['conflicts']}=={'budget','weather'}
    assert q['requires_user']


def test_quantity_error_does_not_become_budget_confirmation():
    req=Requirements(**REQ);p=fixture_plan(req,4,'normal');p.costs[1].quantity=100
    q=build_question(validate(p,req,[]),p,req,business_only=True)
    assert not q['conflicts'] and not q['requires_user']


def test_flexible_day_plan_keeps_confirmed_appointments_and_weather_checks():
    req=Requirements(**REQ);p=fixture_plan(req,1,'normal');a=p.activities[0]
    a.fixed_time=True;a.reservation='已预约';start,end=a.start,a.end
    adjusted=flexible(p,req)
    assert adjusted.activities[0].start==start and adjusted.activities[0].end==end
    assert adjusted.activities[1].time_label=='下午弹性安排'
    from backend.tests.test_weather_risk import forecast,REQ as weather_req
    wr=Requirements(**weather_req);wp=flexible(fixture_plan(wr,1,'normal'),wr)
    from backend.app.contracts import Evidence
    check=validate(wp,wr,[Evidence.model_validate(forecast())])
    assert any(i['code']=='WEATHER_ACTIVITY_CONFLICT' and i['status']=='fail' for i in check['issues'])
