import copy
import json
from datetime import datetime,timedelta,timezone
import httpx
import pytest
from fastapi.testclient import TestClient
from backend.app import main
from backend.app.contracts import Requirements,Evidence
from backend.app.validator import validate
from backend.app.weather_risk import analyze,query_notice
from backend.app.weather_alerts import fetch_alerts
from backend.app.report import render
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ,wait

def forecast(dayweather='暴雨',nightweather='晴',**extra):
    row={'date':REQ['departure'],'dayweather':dayweather,'nightweather':nightweather,'daypower':'3','nightpower':'3','daytemp':'20','nighttemp':'10',**extra}
    return {'id':'weather-evidence','source_type':'real','provider':'amap-official','queried_at':REQ['departure']+'T00:00:00+08:00','applicable_dates':[REQ['departure']],
        'values':{'responses':[{'tool':'maps_weather','result':{'content':[{'type':'text','text':json.dumps({'forecasts':[{'city':'青岛市','casts':[row]}]},ensure_ascii=False)}]}}]}}

def alert(severity='severe',start=None,end=None,**changes):
    value={'id':'alert-1','eventType':{'name':'暴雪'},'severity':severity,'color':{'code':'orange'},'effectiveTime':start or REQ['departure']+'T08:00:00+08:00','expireTime':end or REQ['departure']+'T23:00:00+08:00','headline':'青岛暴雪预警','messageType':{'code':'alert'},**changes}
    return {'id':'alert-evidence','source_type':'real','provider':'qweather-alerts','queried_at':REQ['departure']+'T09:00:00+08:00','values':{'weather_alerts':{'status':'checked','city':'青岛','alerts':[value]}}}

def checked(evidence,plan=None):
    req=Requirements(**REQ);plan=plan or fixture_plan(req,1,'normal')
    return validate(plan,req,[Evidence.model_validate(e) for e in evidence])

@pytest.mark.parametrize('condition',['暴雨','大暴雨','暴雪','雷阵雨','台风','冰雹','冻雨'])
def test_hazard_blocks_shore_activity(condition):
    report=checked([forecast(condition)])
    assert report['status']=='fail'
    assert any(i['code']=='WEATHER_ACTIVITY_CONFLICT' and '海岸' in i['detail'] for i in report['issues'])

def test_outdoor_title_cannot_be_relabelled_indoor_to_bypass_check():
    req=Requirements(**REQ);plan=fixture_plan(req,1,'normal')
    for a in plan.activities:a.weather_exposure='indoor';a.weather_precautions=['带伞']
    assert any(i['code']=='WEATHER_ACTIVITY_CONFLICT' for i in checked([forecast()],plan)['issues'])

def test_actual_indoor_replacement_resolves_weather_conflict():
    req=Requirements(**REQ);plan=fixture_plan(req,1,'normal')
    for a in plan.activities:
        a.title='酒店室内休息';a.location='酒店';a.weather_exposure='indoor';a.weather_precautions=['取消户外活动，必要接驳另行核实']
    assert not any(i['status']=='fail' and i['code'].startswith('WEATHER_') for i in checked([forecast()],plan)['issues'])

def test_daily_hazard_cannot_be_evaded_by_assuming_an_hourly_safe_window():
    report=checked([forecast('晴','暴雪')])
    assert any(i['code']=='WEATHER_ACTIVITY_CONFLICT' for i in report['issues'])

def test_other_date_or_city_does_not_block_this_trip():
    other=forecast(date='2050-01-01');other_city=forecast()
    raw=other_city['values']['responses'][0]['result']['content'][0];raw['text']=raw['text'].replace('青岛市','北京市')
    report=checked([other,other_city])
    assert not any(i['code']=='WEATHER_ACTIVITY_CONFLICT' for i in report['issues'])
    assert any(i['code']=='WEATHER_COVERAGE_UNKNOWN' for i in report['issues'])

@pytest.mark.parametrize('power,blocking',[('≤3',False),('3-4',False),('8-9',True)])
def test_wind_range_rules(power,blocking):
    issues=checked([forecast('晴',daypower=power)])['issues']
    assert any(i['code']=='WEATHER_ACTIVITY_CONFLICT' for i in issues)==blocking

def test_empty_unknown_and_simulated_weather_are_not_treated_as_clear():
    e=forecast('晴');e['source_type']='simulated'
    report=checked([e])
    assert report['weather']['missing_dates']
    assert report['weather']['alert_status']=='not_configured'
    assert any(i['code']=='WEATHER_ALERTS_UNAVAILABLE' for i in report['issues'])

def test_current_active_alert_blocks_outdoor_but_expired_cancelled_do_not():
    assert any(i['code']=='WEATHER_ACTIVITY_CONFLICT' for i in checked([alert()])['issues'])
    old=alert(start='2020-01-01T00:00:00+08:00',end='2020-01-02T00:00:00+08:00')
    cancelled=alert(messageType={'code':'cancel'})
    assert not analyze([old,cancelled],Requirements(**REQ))['alerts']

def test_extreme_alert_requires_user_decision_even_for_indoor_plan():
    req=Requirements(**REQ);plan=fixture_plan(req,1,'normal')
    for a in plan.activities:a.title='酒店室内休息';a.weather_exposure='indoor';a.weather_precautions=['不外出']
    assert any(i['code']=='WEATHER_EXTREME_ALERT' for i in checked([alert('extreme')],plan)['issues'])

def test_red_alert_also_requires_decision():
    assert any(i['code']=='WEATHER_EXTREME_ALERT' for i in checked([alert('moderate',color={'code':'red'})])['issues'])

def test_current_empty_alerts_do_not_establish_future_safety():
    ev=alert();ev['values']['weather_alerts']['alerts']=[]
    report=checked([forecast('晴'),ev])
    assert report['weather']['alert_status']=='checked'
    assert any(i['code']=='WEATHER_FUTURE_ALERTS_UNKNOWN' for i in report['issues'])

def test_superseded_alert_and_expiry_at_trip_midnight_are_not_active():
    ev=alert();replacement=copy.deepcopy(ev['values']['weather_alerts']['alerts'][0]);replacement['id']='replacement';replacement['messageType']={'code':'update','supersedes':['alert-1']}
    ev['values']['weather_alerts']['alerts'].append(replacement)
    assert len(analyze([ev],Requirements(**REQ))['alerts'])==1
    midnight=alert(start=REQ['departure']+'T00:00:00+08:00',end=REQ['departure']+'T00:00:00+08:00')
    assert not analyze([midnight],Requirements(**REQ))['alerts']

def test_weather_risk_is_in_report_and_independent_weather_reply():
    req=Requirements(**REQ);plan=fixture_plan(req,1,'normal');e=forecast()
    report=checked([e],plan);text=render(plan,report,[Evidence.model_validate(e)])
    assert '本次异常天气与调整依据' in text and '暴雨' in text
    from backend.app.contracts import WeatherQuery
    assert '暴雨' in query_notice([e],WeatherQuery(city='青岛',date=REQ['departure']))
    assert query_notice([e],WeatherQuery(city='青岛',date='2050-01-01'))==''

@pytest.mark.asyncio
async def test_alert_credentials_absent_never_send_a_request(monkeypatch):
    def unexpected(*args,**kwargs):raise AssertionError('Unconfigured provider must not connect')
    monkeypatch.setattr(httpx,'AsyncClient',unexpected)
    result=await fetch_alerts('青岛')
    assert result['source_type']=='unknown' and result['values']['weather_alerts']['status']=='not_configured'

@pytest.mark.asyncio
async def test_official_alert_request_and_successful_empty_result(monkeypatch):
    monkeypatch.setenv('QWEATHER_API_HOST','test.re.qweatherapi.com');monkeypatch.setenv('QWEATHER_API_KEY','test-key')
    requests=[]
    async def handler(request):
        requests.append(request)
        assert request.headers['X-QW-Api-Key']=='test-key' and 'test-key' not in str(request.url)
        if '/geo/' in request.url.path:return httpx.Response(200,json={'code':'200','location':[{'name':'青岛','adm1':'山东','adm2':'青岛','lat':'36.07','lon':'120.38'}]})
        assert request.url.path=='/weatheralert/v1/current/36.07/120.38'
        return httpx.Response(200,json={'metadata':{'zeroResult':True,'attributions':['source']},'alerts':[]})
    original=httpx.AsyncClient
    monkeypatch.setattr(httpx,'AsyncClient',lambda **kw:original(transport=httpx.MockTransport(handler),**kw))
    result=await fetch_alerts('青岛');assert len(requests)==2
    assert result['values']['weather_alerts']['status']=='checked' and not result['values']['weather_alerts']['alerts']

def test_unresolved_weather_conflict_does_not_publish_report_or_accept_more_budget(monkeypatch):
    async def execute(assignment,req,emit):
        e=forecast() if assignment['capability']=='weather' else {'id':assignment['task_id'],'source_type':'simulated','provider':'test','queried_at':REQ['departure']+'T00:00:00+08:00','values':{}}
        return Evidence.model_validate(e)
    monkeypatch.setattr(main.coordinator.scheduler.engine.gateway,'execute',execute)
    with TestClient(main.app) as c:
        sid=c.post('/api/sessions').json()['id']
        run=c.post(f'/api/sessions/{sid}/runs',json={'requirements':REQ,'request_id':'bad-weather'}).json()
        run=wait(c,run['id']);assert run['status']=='waiting_user' and run['question']['kind']=='weather'
        assert not any(m.get('kind')=='report' for m in c.get(f'/api/sessions/{sid}').json()['messages'])
        q=run['question'];response=c.post('/api/runs/'+run['id']+'/responses',json={'question_id':q['id'],'requirement_version':1,'accept':True,'budget_cents':999999})
        assert response.status_code==409
        response=c.post('/api/runs/'+run['id']+'/responses',json={'question_id':q['id'],'requirement_version':1,'accept':False})
        assert response.status_code==200

def test_weather_repair_changes_actual_activities_then_publishes(monkeypatch):
    async def execute(assignment,req,emit):
        return Evidence.model_validate(forecast() if assignment['capability']=='weather' else {'id':assignment['task_id'],'source_type':'simulated','provider':'test','queried_at':REQ['departure']+'T00:00:00+08:00','values':{}})
    async def plan(req,evidence,version,previous=None,diagnostic=None):
        result=fixture_plan(req,version,'normal')
        if version>1:
            assert any(i['code']=='WEATHER_ACTIVITY_CONFLICT' for i in diagnostic['issues'])
            for a in result.activities:a.title='酒店室内休息';a.location='酒店';a.weather_exposure='indoor';a.weather_precautions=['取消户外行程，必要接驳另行确认']
        return result
    monkeypatch.setattr(main.coordinator.scheduler.engine.gateway,'execute',execute)
    monkeypatch.setattr(main.coordinator.supervisor,'plan',plan)
    with TestClient(main.app) as c:
        sid=c.post('/api/sessions').json()['id'];run=c.post(f'/api/sessions/{sid}/runs',json={'requirements':REQ,'request_id':'weather-repair'}).json()
        run=wait(c,run['id']);assert run['status']=='completed'
        assert len(run['plans'])==2 and {p['plan']['version'] for p in run['plans']}=={1,2}
        latest=max(run['plans'],key=lambda p:p['plan']['version'])
        assert latest['plan']['version']==2 and all(a['title']=='酒店室内休息' for a in latest['plan']['activities'])
