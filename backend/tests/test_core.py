import asyncio
import pytest
from fastapi.testclient import TestClient
from backend.app.main import app, store
from backend.app.contracts import Requirements, Task, Evidence
from backend.app.scheduler import Scheduler, Registry
from backend.tests.fixtures import fixture_plan
from backend.app.validator import validate

from backend.tests.conftest import CONFIG

from datetime import datetime, timezone, timedelta
_test_departure=datetime.now(timezone(timedelta(hours=8))).date()+timedelta(days=1)
REQ=dict(origin='保定',destination='青岛',departure=str(_test_departure),returning=str(_test_departure+timedelta(days=2)),people=2,rooms=2,budget_cents=200000)

def test_province_destination_auto_recommends_city_and_starts():
    with TestClient(app) as client:
        session_id=client.post('/api/sessions').json()['id']
        url=f'/api/sessions/{session_id}'
        values={**REQ,'destination':'云南省'}
        response=client.post(url+'/requirements',json={'values':values})
        assert response.status_code==200
        selected=response.json()
        assert selected['requirements'] is not None and selected['run_id'] is None
        assert selected['requirements']['destination']=='昆明'
        assert selected['requirements_draft']['budget_cents']==REQ['budget_cents']
        assert selected['trip_card']['message_id']==selected['messages'][-1]['id']
        assert '昆明' in selected['messages'][-1]['text'] and '省级区域' in selected['messages'][-1]['text']
        direct=client.post(url+'/runs',json={'requirements':values,'request_id':'province'})
        assert direct.status_code==200
        assert wait(client,direct.json()['id'])['status']=='completed'


def test_every_province_level_destination_is_accepted_without_city_prompt():
    from backend.app.intake import PROVINCES, REGIONS, RECOMMENDED_CITIES
    expected={name:RECOMMENDED_CITIES[name] for name in [*PROVINCES,*REGIONS.values()]}
    with TestClient(app) as client:
        for name,city in sorted(expected.items()):
            session_id=client.post('/api/sessions').json()['id']
            url=f'/api/sessions/{session_id}/requirements'
            response=client.post(url,json={'values':{**REQ,'destination':name}})
            assert response.status_code==200,name
            body=response.json()
            assert body['requirements'] is not None,name
            assert body['requirements']['destination']==city,name
            assert '省级区域' in body['messages'][-1]['text'],name
            assert '请填写具体的目的地城市' not in body['messages'][-1]['text'],name


def test_province_recommendation_and_inferred_preferences():
    from backend.app.intake import province_recommendation, inferred_preferences, trip_location_issue
    city,note=province_recommendation('河南')
    assert city=='郑州' and '郑州' in note
    assert province_recommendation('河南省')[0]=='郑州'
    assert province_recommendation('新疆维吾尔自治区')[0]=='乌鲁木齐'
    assert province_recommendation('青岛')==(None,'')
    assert '出发地' in trip_location_issue('河南',None) and '目的地' in trip_location_issue(None,'河南')
    rules=inferred_preferences('两个大学生想去玩，多安排一些好看好玩的景点')
    assert rules==['多安排一些好看好玩的景点']


def test_dag_validation():
    for tasks in ([Task(task_id='a',capability='weather',dependencies=['missing'])],[Task(task_id='a',capability='weather',dependencies=['b']),Task(task_id='b',capability='traffic',dependencies=['a'])],[Task(task_id='a',capability='weather'),Task(task_id='a',capability='weather')]):
        with pytest.raises(ValueError): Scheduler.validate(tasks)

def test_budget_rooms_unknown_and_overlap():
    req=Requirements(**REQ); p=fixture_plan(req,1,'normal'); report=validate(p,req,[])
    assert report['total_cents']==200000
    assert report['status']=='unknown'
    assert next(c for c in p.costs if c.id=='hotel').quantity==4
    p.costs[1].quantity=2
    assert any(i['code']=='COST_QUANTITY' for i in validate(p,req,[])['issues'])
    p=fixture_plan(req,1,'normal'); p.costs[0].unit_cents=None
    assert any(i['code']=='PRICE_UNKNOWN' for i in validate(p,req,[])['issues'])
    p.activities[1].start=p.activities[0].start
    assert any(i['code']=='TIME_OVERLAP' for i in validate(p,req,[])['issues'])

def wait(client,id):
    import time
    for _ in range(200):
        r=client.get('/api/runs/'+id).json()
        if r['status'] in ('completed','waiting_user','failed','cancelled'): return r
        time.sleep(.05)
    raise AssertionError('run did not terminate: '+repr({'status':r.get('status'),'events':r.get('events',[])[-4:],'failure':r.get('failure')}))

@pytest.mark.parametrize('scenario',['normal','repair','conflict'])
def test_end_to_end(scenario):
    with TestClient(app) as c:
        s=c.post('/api/sessions').json(); body=dict(requirements=REQ,request_id='same')
        r=c.post('/api/sessions/'+s['id']+'/runs',json=body); assert r.status_code==200,r.text
        id=r.json()['id']; assert c.post('/api/sessions/'+s['id']+'/runs',json=body).json()['id']==id
        r=wait(c,id)
        assert r['status']==('waiting_user' if scenario=='conflict' else 'completed'),r.get('failure')
        events=r['events']; assert [e['sequence'] for e in events]==list(range(1,len(events)+1))
        if scenario=='repair':
            assert any(e['event_type']=='task.failed' and e.get('attempt')==1 for e in events)
            assert any(e['event_type']=='task.succeeded' and e.get('attempt')==2 for e in events)
        if scenario=='conflict':
            assert len(r['plans'])==3
            assert any(e['event_type']=='repair.stalled' for e in events)
            assert any(e['event_type']=='budget.alternatives_queried' for e in events)
            assert not any(p.get('markdown') for p in r['plans'])
            assert r['question']['planned_total_cents']-r['question']['budget_cents']==48000
            assert r['requirements']['budget_cents']==REQ['budget_cents']
        else:
            p=r['plans'][0]; assert p['status']=='estimated_draft'; assert '预订时间线' in p['markdown']; assert '2,000.00' in p['markdown']
        replay=c.get('/api/runs/'+id+'/events?after=2').text
        assert 'id: 3' in replay and 'id: 1\n' not in replay

def test_cancel_and_simple_weather_and_random_input():
    with TestClient(app) as c:
        s=c.post('/api/sessions').json(); id=s['id']
        c.post('/api/sessions/'+id+'/messages',json={'text':'asdf123','mode':'live'})
        assert c.get('/api/sessions/'+id).json()['requirements'] is None
        c.post('/api/sessions/'+id+'/messages',json={'text':'青岛天气','mode':'live'})
        r=wait(c,c.get('/api/sessions/'+id).json()['run_id'])
        assert 'planner' not in [e['node'] for e in r['events']]
        assert set(e['node'] for e in r['events'])<=set(['router','scheduler','engine','weather'])
        body=dict(requirements=REQ,request_id='cancel')
        r=c.post('/api/sessions/'+id+'/runs',json=body).json()
        assert c.post('/api/runs/'+r['id']+'/commands/cancel').status_code==200
        assert wait(c,r['id'])['status']=='cancelled'

def test_tool_management_and_live_configuration():
    with TestClient(app) as c:
        tool=dict(id='test',name='test',url='https://example.invalid/other',capabilities=['weather'])
        assert c.put('/api/tools/test',json=tool).status_code==200
        assert next(t for t in c.get('/api/tools').json() if t['id']=='test')['status']=='configured'
        tool['url']='stdio://command'
        assert c.put('/api/tools/test',json=tool).status_code==422
        c.delete('/api/tools/test')
        assert not any(t['id']=='test' for t in c.get('/api/tools').json())

@pytest.mark.asyncio
async def test_concurrency_dependencies_and_release():
    active=0; maximum=0; order=[]
    class Engine:
        async def execute(self,a,*args):
            nonlocal active, maximum
            active+=1; maximum=max(maximum,active)
            try:
                await asyncio.sleep(.02); order.append(a['task_id']); return {'id':a['task_id']}
            finally: active-=1
    scheduler=Scheduler(Engine(),Registry(),3); gate=asyncio.Event();gate.set()
    tasks=[Task(task_id=d,capability=d) for d in ('traffic','hotel','weather')]+[Task(task_id='spots',capability='spots',dependencies=['traffic'])]
    result=await scheduler.run(tasks,Requirements(**REQ),CONFIG,lambda *a,**k:None,'test',gate,lambda:False,lambda *a:None)
    assert maximum==3 and active==0 and order.index('traffic')<order.index('spots') and len(result)==4


def test_reject_negotiation_keeps_constraints_and_no_report():
    from backend.tests.test_conflicts import seed
    with TestClient(app) as c:
        sid,r=seed(c,'budget');q=r['question']
        result=c.post('/api/runs/'+r['id']+'/responses',json=dict(question_id=q['id'],requirement_version=1,accept=False))
        assert result.status_code==200
        assert c.get('/api/sessions/'+sid).json()['requirements']['budget_cents']==200000
        assert not any(m.get('kind')=='report' for m in c.get('/api/sessions/'+sid).json()['messages'])
        assert c.post('/api/runs/'+r['id']+'/responses',json=dict(question_id=q['id'],requirement_version=1,accept=False)).status_code==409


def test_pause_resume_and_invalid_negotiation_does_not_resolve():
    from backend.tests.test_conflicts import seed
    with TestClient(app) as c:
        s=c.post('/api/sessions').json()
        r=c.post('/api/sessions/'+s['id']+'/runs',json=dict(requirements=REQ,request_id='pause')).json()
        id=r['id']; assert c.post('/api/runs/'+id+'/commands/pause').status_code==200
        assert c.get('/api/runs/'+id).json()['status']=='paused'
        assert c.post('/api/runs/'+id+'/commands/resume').status_code==200
        assert wait(c,id)['status']=='waiting_user'
        _,legacy=seed(c,'budget')
        assert c.post('/api/runs/'+legacy['id']+'/responses',json=dict(question_id=legacy['question']['id'],requirement_version=1,accept=True)).status_code==422
        assert c.get('/api/runs/'+legacy['id']).json()['status']=='waiting_user'


def test_constraints_and_evidence_mismatch():
    req=Requirements(**REQ);p=fixture_plan(req,1,'normal');p.requirements=req.model_copy(update={'rooms':1})
    assert any(i['code']=='CONSTRAINT_CHANGED' for i in validate(p,req,[])['issues'])
    p=fixture_plan(req,1,'normal');p.costs[0].evidence_ids=['does-not-exist']
    assert any(i['code']=='EVIDENCE_MISSING' for i in validate(p,req,[])['issues'])
    with pytest.raises(ValueError): Registry().match(Task(task_id='x',capability='traffic'),[])

@pytest.mark.asyncio
async def test_non_transient_failure_degrades_to_unknown_and_releases_slot():
    class Engine:
        async def execute(self,*args): raise RuntimeError('permission failure')
    registry=Registry(); scheduler=Scheduler(Engine(),registry);gate=asyncio.Event();gate.set();events=[];saved=[]
    result=await scheduler.run([Task(task_id='weather',capability='weather')],Requirements(**REQ),CONFIG,lambda *a,**k:events.append(a),'failure',gate,lambda:False,lambda *a:saved.append(a))
    assert events[-1][0]=='task.failed'
    assert saved[-1][1]['status']=='failed'
    assert result[0]['source_type']=='unknown' and result[0]['missing']
    assert not registry.slots['weather'].locked()


def test_multiple_sessions_share_checkpoint_without_lock_errors():
    with TestClient(app) as c:
        ids=[]
        for i in range(5):
            s=c.post('/api/sessions').json()
            r=c.post('/api/sessions/'+s['id']+'/runs',json=dict(requirements=REQ,request_id='parallel-'+str(i))).json()
            ids.append(r['id'])
        for id in ids: assert wait(c,id)['status']=='completed'


def test_amap_auth_only_allows_official_endpoint():
    from backend.app.contracts import ToolConfig
    config=dict(id='amap',name='高德',url='https://mcp.amap.com/mcp',credential_env='AMAP_API_KEY',auth_mode='amap_key',capabilities=['weather'])
    assert ToolConfig(**config).auth_mode=='amap_key'
    for url in ('https://example.com/mcp','https://mcp.amap.com.evil.test/mcp','http://mcp.amap.com/mcp','https://mcp.amap.com/mcp?key=secret'):
        with pytest.raises(ValueError): ToolConfig(**{**config,'url':url})
    with pytest.raises(ValueError): ToolConfig(**{**config,'credential_env':'MODEL_API_KEY'})


def test_custom_tool_credentials_cannot_read_model_or_amap_secrets():
    from backend.app.contracts import ToolConfig
    config=dict(id='custom',name='自定义',url='https://example.invalid/mcp',credential_env='',auth_mode='bearer',capabilities=['weather'])
    for env in ('MODEL_API_KEY','AMAP_API_KEY','RAIL_TOKEN','CUSTOM_TOKEN'):
        with pytest.raises(ValueError): ToolConfig(**{**config,'credential_env':env})
    assert ToolConfig(**{**config,'credential_env':'MCP_WEATHER_TOKEN'}).credential_env=='MCP_WEATHER_TOKEN'
    with pytest.raises(ValueError): ToolConfig(**{**config,'url':'http://169.254.169.254/latest/meta-data'})

@pytest.mark.asyncio
async def test_amap_key_injected_only_in_transport(monkeypatch):
    from contextlib import asynccontextmanager
    from backend.app import adapters
    seen={}
    @asynccontextmanager
    async def transport(url,**kwargs):
        seen.update(url=url,**kwargs);yield (None,None,None)
    class Session:
        def __init__(self,*args):pass
        async def __aenter__(self):return self
        async def __aexit__(self,*args):pass
        async def initialize(self):pass
    monkeypatch.setenv('TEST_AMAP_KEY','test-key-not-real')
    monkeypatch.setattr(adapters,'streamablehttp_client',transport)
    monkeypatch.setattr(adapters,'ClientSession',Session)
    config=dict(url='https://mcp.amap.com/mcp',auth_mode='amap_key',credential_env='TEST_AMAP_KEY')
    async with adapters.connect(config):pass
    assert seen['url']=='https://mcp.amap.com/mcp?key=test-key-not-real'
    assert config['url']=='https://mcp.amap.com/mcp' and seen['headers']=={}


def test_railway_text_errors_and_log_redaction():
    import logging
    from backend.app.adapters import check_tool_result, SafeMCPLog
    from mcp.types import CallToolResult,TextContent
    with pytest.raises(RuntimeError): check_tool_result(CallToolResult(content=[TextContent(type='text',text='Error: get tickets data failed.')]))
    check_tool_result(CallToolResult(content=[TextContent(type='text',text='[]')]))
    record=logging.LogRecord('test',logging.ERROR,'',1,'url https://mcp.amap.com/mcp?key=do-not-log',(),None)
    SafeMCPLog().filter(record)
    assert 'do-not-log' not in record.getMessage()

@pytest.mark.asyncio
async def test_cloud_json_request_for_deepseek(monkeypatch):
    import httpx,json
    from backend.app.adapters import CloudModel
    real_client=httpx.AsyncClient
    seen={}
    def handle(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200,json={'choices':[{'message':{'content':'{"ok":true}'}}]})
    monkeypatch.setattr(httpx,'AsyncClient',lambda **kwargs:real_client(transport=httpx.MockTransport(handle),**kwargs))
    monkeypatch.setenv('MODEL_BASE_URL','https://api.deepseek.com/v1');monkeypatch.setenv('MODEL_NAME','deepseek-flash');monkeypatch.setenv('MODEL_API_KEY','test-not-real');monkeypatch.setenv('MODEL_THINKING','disabled')
    assert await CloudModel().json('返回 JSON',{})=={'ok':True}
    assert seen['thinking']=={'type':'disabled'} and seen['response_format']=={'type':'json_object'}


@pytest.mark.asyncio
async def test_cloud_json_retries_format_only_without_changing_the_trip_data(monkeypatch):
    import httpx,json
    from backend.app.adapters import CloudModel
    real_client=httpx.AsyncClient
    seen=[]
    def handle(request):
        seen.append(json.loads(request.content))
        content='{"ok":' if len(seen)==1 else '{"ok":true}'
        return httpx.Response(200,json={'choices':[{'message':{'content':content}}]})
    monkeypatch.setattr(httpx,'AsyncClient',lambda **kwargs:real_client(transport=httpx.MockTransport(handle),**kwargs))
    monkeypatch.setenv('MODEL_BASE_URL','https://api.deepseek.com/v1');monkeypatch.setenv('MODEL_NAME','deepseek-flash');monkeypatch.setenv('MODEL_API_KEY','test-not-real')
    assert await CloudModel().json('返回 JSON',{'trip':'unchanged'})=={'ok':True}
    assert len(seen)==2
    assert seen[0]['messages'][1]['content']==seen[1]['messages'][1]['content']
    assert '只修正 JSON 语法' in seen[1]['messages'][-1]['content']


def test_live_default_and_demo_rejected():
    with TestClient(app) as c:
        s=c.post('/api/sessions').json()
        assert c.get('/api/health').json()['mode']=='live'
        assert c.post('/api/sessions/'+s['id']+'/messages',json={'text':'北京天气','mode':'demo'}).status_code==422
        assert c.post('/api/sessions/'+s['id']+'/runs',json=dict(requirements=REQ,request_id='bad',mode='demo')).status_code==422
        assert c.post('/api/sessions/'+s['id']+'/runs',json=dict(requirements=REQ,request_id='bad',scenario='repair')).status_code==422


def test_beijing_weather_without_travel_requirements():
    with TestClient(app) as c:
        s=c.post('/api/sessions').json()
        response=c.post('/api/sessions/'+s['id']+'/messages',json={'text':'查看一下北京的天气'})
        assert response.status_code==200,response.text
        r=wait(c,response.json()['run_id'])
        assert r['status']=='completed'
        assert r['query']['city']=='北京' and r['requirements'] is None
        assert {e['node'] for e in r['events']}<=set(['router','scheduler','engine','weather'])
        s=c.get('/api/sessions/'+s['id']).json()
        assert s['requirements'] is None and not any(m.get('kind')=='confirm' for m in s['messages'])
        assert '北京天气' in s['messages'][-1]['text']


def test_weather_formatter_does_not_invent_missing_forecast():
    import json
    from backend.app.weather import weather_reply
    from backend.app.contracts import WeatherQuery
    evidence=[{'queried_at':'2026-11-14T00:00:00+00:00','values':{'responses':[{'tool':'maps_weather','result':{'content':[{'type':'text','text':json.dumps({'city':'北京','forecasts':[{'date':'2026-11-14','dayweather':'晴'}]})}]}}]}}]
    answer=weather_reply(WeatherQuery(city='北京',date='2050-01-01'),evidence)
    assert '未覆盖' in answer and '2050-01-01' in answer
    with pytest.raises(RuntimeError):weather_reply(WeatherQuery(city='北京'),[])


def test_empty_return_date_is_partial_draft():
    from backend.app.contracts import RouteDecision
    r=RouteDecision.model_validate({'intent':'needs_clarification','requirements':{'departure':'2026-11-20','returning':'','people':2,'rooms':1,'budget_cents':300000}})
    assert r.requirements.returning is None and r.requirements.departure.isoformat()=='2026-11-20'
    # Unrelated model fields must not break greetings or independent weather.
    r=RouteDecision.model_validate({'intent':'greeting','requirements':{'returning':'not-a-date'}})
    assert r.requirements is None
    r=RouteDecision.model_validate({'intent':'simple_query','query':{'city':'北京','date':''},'requirements':{'returning':'bad'}})
    assert r.query.date is None and r.requirements is None


def test_partial_requirements_merge_and_targeted_question():
    from backend.app.intake import collect
    from backend.app.contracts import RouteDecision
    s={}
    result=RouteDecision.model_validate({'intent':'needs_clarification','requirements':{'origin':'保定','destination':'青岛','departure':'2026-11-20','returning':'','people':2,'rooms':1,'budget_cents':300000}})
    req,reply=collect(s,result,'m1','2026-11-14')
    assert req is None
    assert reply.split('还需要确认：')[1]=='返程日期。'
    assert s['requirements_draft']['budget_cents']==300000
    req,reply=collect(s,RouteDecision.model_validate({'intent':'trip_planning','requirements':{'returning':'2026-11-22'}}),'m2','2026-11-14')
    assert req.returning.isoformat()=='2026-11-22' and req.rooms==1 and req.people==2 and req.budget_cents==300000
    assert req.source_message_ids==['m1','m2']
    assert s['collecting_requirements'] is False


def test_missing_return_date_conversation_api(monkeypatch):
    from backend.app import main
    start=_test_departure.isoformat();end=(_test_departure+timedelta(days=2)).isoformat()
    outputs=iter([{'intent':'trip_planning','planning_action':'start','planning_evidence':'保定去青岛','requirements':{'origin':'保定','destination':'青岛','departure':start,'returning':'','people':2,'rooms':1,'budget_cents':300000}}, {'intent':'trip_change','planning_action':'update','planning_evidence':'两天后回来','requirements':{'returning':end}}])
    async def route(*args):return next(outputs)
    monkeypatch.setattr(main.model,'json',route)
    with TestClient(app) as c:
        id=c.post('/api/sessions').json()['id']
        response=c.post('/api/sessions/'+id+'/messages',json={'text':'保定去青岛，出发日期已定，返程没定，2人1间预算3000元'})
        assert response.status_code==200 and response.json()['run_id'] is None
        assert response.json()['messages'][-1]['text'].split('还需要确认：')[1]=='返程日期。'
        response=c.post('/api/sessions/'+id+'/messages',json={'text':'两天后回来'})
        s=response.json();assert response.status_code==200 and s['messages'][-1]['kind']=='confirm'
        assert s['requirements']['departure']==start and s['requirements']['returning']==end
        assert s['requirements']['budget_cents']==300000 and s['requirements']['rooms']==1

@pytest.mark.asyncio
async def test_model_invalid_format_repaired_once(monkeypatch):
    from backend.app.intake import interpret
    class Model:
        calls=0
        async def json(self,*args,**kwargs):
            self.calls+=1
            if self.calls==1:return {'intent':'trip_planning','requirements':{'returning':'not-a-date'}}
            return {'intent':'needs_clarification','requirements':{'people':2,'returning':None}}
    m=Model();r=await interpret(m,{},'返程没定','2026-11-14')
    assert m.calls==2 and r.requirements.people==2
    class BadModel:
        calls=0
        async def json(self,*args,**kwargs):
            self.calls+=1;return {'intent':'bad-unknown-intent'}
    m=BadModel();assert await interpret(m,{},'x','2026-11-14') is None and m.calls==2


def test_invalid_model_output_does_not_leak_pydantic(monkeypatch):
    from backend.app import main
    async def invalid(*args):return {'intent':'trip_planning','requirements':{'returning':'invalid'}}
    monkeypatch.setattr(main.model,'json',invalid)
    with TestClient(app) as c:
        id=c.post('/api/sessions').json()['id']
        r=c.post('/api/sessions/'+id+'/messages',json={'text':'继续规划'})
        assert r.status_code==200
        assert 'validation error' not in r.text and 'errors.pydantic.dev' not in r.text
        assert r.json()['messages'][-1]['kind']=='chat' and r.json().get('trip_card') is None


def test_invalid_trip_range_asks_for_correction():
    from backend.app.intake import collect
    from backend.app.contracts import RouteDecision
    s={}
    result=RouteDecision.model_validate({'intent':'trip_planning','requirements':{'origin':'保定','destination':'青岛','departure':'2026-11-20','returning':'2026-11-19','people':2,'rooms':1,'budget_cents':300000}})
    req,reply=collect(s,result,'m1','2026-11-14')
    assert req is None and '返程需晚于出发' in reply
    req,reply=collect(s,RouteDecision.model_validate({'intent':'trip_change','clear_fields':['returning']}),'m2','2026-11-14')
    assert req is None and s['requirements_draft'].get('returning') is None

@pytest.mark.asyncio
async def test_planner_uses_server_requirement_version():
    from backend.app.supervisor import Supervisor
    class Model:
        async def json(self,*args,**kwargs):return {'tasks':[{'task_id':'weather','capability':'weather','requirement_version':1,'dag_revision':99}]}
    req=Requirements(**REQ,version=3)
    tasks=await Supervisor(Model()).dag(req)
    assert tasks[0].requirement_version==3 and tasks[0].dag_revision==1


def test_partial_trip_has_choice_card(monkeypatch):
    from backend.app import main
    async def route(*args):return {'intent':'trip_planning','planning_action':'start','planning_evidence':'我想去青岛','requirements':{'destination':'青岛'},'reply':'想去青岛'}
    monkeypatch.setattr(main.model,'json',route)
    with TestClient(app) as c:
        id=c.post('/api/sessions').json()['id']
        s=c.post('/api/sessions/'+id+'/messages',json={'text':'我想去青岛'}).json()
        assert s['messages'][-1]['kind']=='trip_options' and s['requirements'] is None
        assert s['requirements_draft']=={'destination':'青岛'}


def test_choice_card_save_preserves_known_values_and_survives_refresh():
    with TestClient(app) as c:
        s=c.post('/api/sessions').json(); id=s['id']
        s['requirements_draft']={'origin':'保定','destination':'青岛','people':2,'rooms':1,'budget_cents':350000,'preferences':['不吃海鲜']}
        store.put('sessions',s)
        m=store.message(id,'assistant','请选择日期',kind='trip_options')
        response=c.post('/api/sessions/'+id+'/requirements',json={'values':{'departure':REQ['departure'],'returning':REQ['returning']},'expected_message_id':m['id']})
        assert response.status_code==200,response.text
        s=response.json();assert s['messages'][-1]['kind']=='confirm'
        r=s['requirements'];assert r['budget_cents']==350000 and r['rooms']==1 and r['people']==2 and r['preferences']==['不吃海鲜']
        reloaded=c.get('/api/sessions/'+id).json()
        assert reloaded['requirements']==r and reloaded['run_id'] is None
        assert reloaded['requirement_sources']['departure']==reloaded['messages'][-2]['id']


def test_outdated_choice_card_cannot_overwrite_new_message():
    with TestClient(app) as c:
        id=c.post('/api/sessions').json()['id']
        old=store.message(id,'assistant','请选择条件',kind='trip_options')
        store.message(id,'user','预算改为5000')
        r=c.post('/api/sessions/'+id+'/requirements',json={'values':{'budget_cents':200000},'expected_message_id':old['id']})
        assert r.status_code==409
        assert c.get('/api/sessions/'+id).json()['requirements'] is None


def test_card_selection_can_start_real_run_without_model_reparsing():
    with TestClient(app) as c:
        s=c.post('/api/sessions').json();id=s['id']
        r=c.post('/api/sessions/'+id+'/requirements',json={'values':REQ,'expected_message_id':None})
        assert r.status_code==200,r.text
        s=r.json()
        started=c.post('/api/sessions/'+id+'/runs',json={'requirements':s['requirements'],'request_id':'selected-card'})
        assert started.status_code==200,started.text
        assert wait(c,started.json()['id'])['status']=='completed'


def test_domain_permissions_and_tool_argument_validation():
    from backend.app.adapters import tool_catalog, validate_calls
    from backend.app.errors import ExecutionError
    config={'id':'amap-official','allowed_tools':['maps_weather','maps_text_search'],'discovered':[{'name':'maps_weather','inputSchema':{'type':'object'}},{'name':'maps_text_search','inputSchema':{'type':'object','properties':{'keywords':{'type':'string'}},'required':['keywords']}}]}
    catalog=tool_catalog('hotel',[config])
    assert [t['name'] for t in catalog]==['maps_text_search']
    with pytest.raises(ExecutionError):validate_calls({'calls':[{'service':'amap-official','name':'maps_weather','arguments':{}}]},catalog)
    with pytest.raises(ExecutionError):validate_calls({'calls':[{'service':'amap-official','name':'maps_text_search','arguments':{}}]},catalog)
    with pytest.raises(ExecutionError):validate_calls({'calls':[]},catalog)

@pytest.mark.asyncio
async def test_invalid_tool_plan_is_corrected_before_call(monkeypatch):
    from backend.app import adapters
    from contextlib import asynccontextmanager
    from mcp.types import CallToolResult, TextContent
    class Model:
        calls=0
        async def json(self,*args,**kwargs):
            self.calls+=1
            return {'calls':[{'service':'wrong-id' if self.calls==1 else 'amap-official','name':'maps_text_search','arguments':{'keywords':'青岛酒店'}}]}
    actual=[]
    class Session:
        async def call_tool(self,name,arguments):
            actual.append((name,arguments));return CallToolResult(content=[TextContent(type='text',text='{"pois":[]}')])
    @asynccontextmanager
    async def connect(config):yield Session()
    monkeypatch.setattr(adapters,'connect',connect)
    config={'id':'amap-official','allowed_tools':['maps_text_search'],'discovered':[{'name':'maps_text_search','inputSchema':{'type':'object','properties':{'keywords':{'type':'string'}},'required':['keywords']}}]}
    assignment={'task_id':'hotel','capability':'hotel','inputs':{},'tools':[config]}
    events=[];m=Model();e=await adapters.ToolGateway(m).execute(assignment,Requirements(**REQ),lambda *a,**k:events.append(a))
    assert m.calls==2 and len(actual)==1 and e.source_type=='real'
    assert any(e[0]=='task.plan_correcting' for e in events)

@pytest.mark.asyncio
async def test_synthesis_version_and_constraints_are_authoritative():
    from backend.app.supervisor import Supervisor
    req=Requirements(**REQ,version=3)
    result=fixture_plan(req,1,'normal').model_dump(mode='json')
    result['version']=99;result['requirement_version']=99;result['requirements']['rooms']=8
    class Model:
        async def json(self,*args,**kwargs):return result
    p=await Supervisor(Model()).plan(req,[],2)
    assert p.version==2 and p.requirement_version==3 and p.requirements.rooms==req.rooms

@pytest.mark.asyncio
async def test_plan_schema_failure_has_bounded_repair():
    from backend.app.supervisor import Supervisor
    req=Requirements(**REQ)
    class Model:
        calls=0
        async def json(self,*args,**kwargs):
            self.calls+=1;r=fixture_plan(req,1,'normal').model_dump(mode='json')
            if self.calls==1:r['activities'][0]['start']=''
            return r
    m=Model();assert (await Supervisor(m).plan(req,[],1)).version==1 and m.calls==2


def test_failure_keeps_specific_code_and_friendly_message(monkeypatch):
    from backend.app import main
    from backend.app.errors import ExecutionError
    async def dag(req):return [Task(task_id='hotel',capability='hotel',requirement_version=req.version)]
    async def broken(*args):raise ExecutionError('TOOL_PLAN_INVALID','hotel','hotel')
    monkeypatch.setattr(main.coordinator.supervisor,'dag',dag)
    monkeypatch.setattr(main.coordinator.scheduler.engine.gateway,'execute',broken)
    with TestClient(app) as c:
        s=c.post('/api/sessions').json();id=s['id']
        r=c.post('/api/sessions/'+id+'/runs',json={'requirements':REQ,'request_id':'specific-failure'}).json()
        r=wait(c,r['id']);assert r['status']=='failed' and r['failure']['code']=='TOOL_PLAN_INVALID' and r['failure']['node']=='hotel'
        assert r['events'][-1]['error_code']=='TOOL_PLAN_INVALID'
        text=c.get('/api/sessions/'+id).json()['messages'][-1]['text']
        assert '住宿查询未完成' in text and '工具计划' in text and 'RuntimeError' not in text

@pytest.mark.asyncio
async def test_partial_tool_failure_preserves_real_evidence(monkeypatch):
    from backend.app import adapters
    from contextlib import asynccontextmanager
    from mcp.types import CallToolResult,TextContent
    class Model:
        async def json(self,*args,**kwargs):return {'calls':[{'service':'test','name':'search','arguments':{'query':'ok'}},{'service':'test','name':'search','arguments':{'query':'bad'}}]}
    class Session:
        async def call_tool(self,name,arguments):
            return CallToolResult(isError=arguments['query']=='bad',content=[TextContent(type='text',text='temporary tool failure' if arguments['query']=='bad' else '{"pois":[{"name":"真实返回候选"}]}')])
    @asynccontextmanager
    async def connect(config):yield Session()
    monkeypatch.setattr(adapters,'connect',connect)
    config={'id':'test','allowed_tools':['search'],'discovered':[{'name':'search','inputSchema':{'type':'object','properties':{'query':{'type':'string'}},'required':['query']}}]}
    events=[]
    e=await adapters.ToolGateway(Model()).execute({'task_id':'spots','capability':'spots','inputs':{},'tools':[config]},Requirements(**REQ),lambda *a,**k:events.append(a))
    assert e.source_type=='real' and len(e.values['responses'])==1 and len(e.values['errors'])==1
    assert any('失败' in m for m in e.missing) and any(a[0]=='tool.failed' for a in events)

@pytest.mark.asyncio
async def test_all_tool_failures_cannot_be_success(monkeypatch):
    from backend.app import adapters
    from backend.app.errors import ExecutionError
    from contextlib import asynccontextmanager
    from mcp.types import CallToolResult,TextContent
    class Model:
        async def json(self,*args,**kwargs):return {'calls':[{'service':'test','name':'search','arguments':{}}]}
    class Session:
        async def call_tool(self,*args,**kwargs):return CallToolResult(isError=True,content=[TextContent(type='text',text='QPS_HAS_EXCEEDED_THE_LIMIT')])
    @asynccontextmanager
    async def connect(config):yield Session()
    monkeypatch.setattr(adapters,'connect',connect)
    config={'id':'test','allowed_tools':['search'],'discovered':[{'name':'search','inputSchema':{'type':'object'}}]}
    with pytest.raises(ExecutionError) as error:
        await adapters.ToolGateway(Model()).execute({'task_id':'food','capability':'food','inputs':{},'tools':[config]},Requirements(**REQ),lambda *a,**k:None)
    assert error.value.code=='TOOL_RATE_LIMIT'

@pytest.mark.asyncio
async def test_transient_tool_error_only_retries_once():
    from backend.app.errors import ExecutionError
    class Engine:
        calls=0
        async def execute(self,*args):
            self.calls+=1
            if self.calls==1:raise ExecutionError('TOOL_RATE_LIMIT')
            return {'id':'done','values':{}}
    e=Engine();registry=Registry();gate=asyncio.Event();gate.set();events=[]
    result=await Scheduler(e,registry).run([Task(task_id='weather',capability='weather')],Requirements(**REQ),CONFIG,lambda *a,**k:events.append(a),'rate-test',gate,lambda:False,lambda *a:None)
    assert len(result)==1 and e.calls==2 and not registry.slots['weather'].locked()
    assert any(a[0]=='task.retry_scheduled' for a in events)


def test_store_serializes_concurrent_transactions(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from backend.app.store import Store
    db=Store(tmp_path/'concurrent.sqlite3')
    db.put('runs',dict(id='run',session_id='session',status='running',requirements={'version':1}))
    def work(worker):
        for index in range(25):
            db.put('sessions',dict(id=f'{worker}-{index}',messages=[]))
            db.emit('run','test','node','success','ok',worker=worker,index=index)
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(work,range(8)))
    events=db.events('run')
    assert len(events)==200 and [event['sequence'] for event in events]==list(range(1,201))
    assert len(db.list('sessions'))==200
    db.db.close()


def test_delete_session_cascades_and_preserves_other_sessions():
    with TestClient(app) as c:
        s=c.post('/api/sessions').json();other=c.post('/api/sessions').json();id=s['id']
        run=c.post('/api/sessions/'+id+'/runs',json={'requirements':REQ,'request_id':'delete-me'}).json()
        run=wait(c,run['id']);pid=run['plans'][0]['id']
        assert c.delete('/api/sessions/'+id).status_code==200
        assert c.get('/api/sessions/'+id).status_code==404 and c.get('/api/runs/'+run['id']).status_code==404
        assert c.get('/api/plans/'+pid).status_code==404
        assert not store.events(run['id'])
        assert c.get('/api/sessions/'+other['id']).status_code==200
        assert not any(a['id'].startswith(run['id']+':') for a in store.list('task_attempts'))


def test_delete_active_session_cancels_job_and_cleans_data():
    from backend.app import main
    with TestClient(app) as c:
        id=c.post('/api/sessions').json()['id']
        run=c.post('/api/sessions/'+id+'/runs',json={'requirements':REQ,'request_id':'active-delete'}).json()
        assert c.delete('/api/sessions/'+id).status_code==200
        assert run['id'] not in main.coordinator.jobs
        assert c.get('/api/runs/'+run['id']).status_code==404


def test_detailed_report_tables_and_no_internal_state():
    from backend.app.report import render
    req=Requirements(**REQ);p=fixture_plan(req,1,'normal');md=render(p,validate(p,req,[]),[])
    assert '| 时间 | 安排与地点 | 路线与预计耗时 | 提醒 |' in md
    assert '\n| --- |' in md and '## Day 1' in md and '## Day 3' in md
    assert 'estimated_draft' not in md and 'RESOURCE_UNKNOWN' not in md and 'TRANSFER_BUFFER_SHORT' not in md
    assert '房间 × 晚数' in md and '共 4 间夜' in md
    assert '预订时间线' in md and '出发前清单' in md

@pytest.mark.asyncio
async def test_voice_rejects_invalid_audio_and_sanitizes_errors(monkeypatch):
    import io,wave,httpx
    from fastapi import HTTPException
    from backend.app.voice import transcribe_audio
    with pytest.raises(HTTPException) as error:await transcribe_audio(b'bad audio')
    assert error.value.status_code==422
    buffer=io.BytesIO()
    with wave.open(buffer,'wb') as w:w.setnchannels(1);w.setsampwidth(2);w.setframerate(16000);w.writeframes(b'\0\0'*160)
    real=httpx.AsyncClient
    def handler(request):return httpx.Response(200,json={'text':'我想去青岛'})
    monkeypatch.setattr(httpx,'AsyncClient',lambda **kwargs:real(transport=httpx.MockTransport(handler),**kwargs))
    assert (await transcribe_audio(buffer.getvalue()))['text']=='我想去青岛'
