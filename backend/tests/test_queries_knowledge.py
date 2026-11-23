import asyncio
import copy
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app import main
from backend.app.adapters import ToolGateway
from backend.app.contracts import Evidence, ServiceQuery
from backend.app.errors import ExecutionError
from backend.app.knowledge import DEFAULT_SOURCE, city_introduction, records_from_text, retrieve
from backend.app.queries import query_reply
from backend.app.store import now, uid
from backend.tests.conftest import CONFIG
from backend.tests.test_core import REQ, wait


COMBINED={'intent':'simple_query','query':{'requests':[
    {'capability':'traffic','question':'查询2026-11-17保定到青岛的单程车次'},
    {'capability':'weather','question':'查询青岛2026-11-17的天气'}]}}


def install_router(monkeypatch,decision):
    async def output(instruction,data,**kwargs):
        if 'latest_message' in data: return copy.deepcopy(decision)
        if 'evidence' in data: return {'answer':'## 查询结果\n\n已汇总本轮工具返回的车次与天气。'}
        raise AssertionError('Unexpected model call')
    monkeypatch.setattr(main.model,'json',output)


def test_combined_query_dispatches_only_requested_domains_and_no_trip_card(monkeypatch):
    install_router(monkeypatch,COMBINED)
    received=[]
    async def execute(assignment,req,emit):
        received.append(assignment)
        return Evidence(id=uid(),source_type='real',provider='test',queried_at=now(),values={'responses':[]})
    monkeypatch.setattr(main.coordinator.scheduler.engine.gateway,'execute',execute)
    with TestClient(main.app) as client:
        session=client.post('/api/sessions').json()
        response=client.post(f'/api/sessions/{session["id"]}/messages',json={'text':'明天保定去青岛的车次和天气'})
        assert response.status_code==200
        run=wait(client,response.json()['run_id'])
        assert run['status']=='completed' and run['requirements'] is None
        assert {a['capability'] for a in received}=={'traffic','weather'}
        assert all(a['inputs']['kind']=='service_query' for a in received)
        result=client.get(f'/api/sessions/{session["id"]}').json()
        assert result['trip_card'] is None
        assert not any(m.get('kind') in ('report','confirm','trip_options') for m in result['messages'])
        assert result['messages'][-1]['text'].startswith('## 查询结果')
        assert any(e['node']=='planner' for e in run['events'])


def test_missing_query_fields_only_ask_question_without_a_run(monkeypatch):
    install_router(monkeypatch,{'intent':'simple_query','query':None,'query_clarification':'请告诉我出发地、目的地和乘车日期。'})
    with TestClient(main.app) as client:
        sid=client.post('/api/sessions').json()['id']
        result=client.post(f'/api/sessions/{sid}/messages',json={'text':'帮我查车次'}).json()
        assert result['run_id'] is None and result['trip_card'] is None
        assert result['messages'][-1]['text']=='请告诉我出发地、目的地和乘车日期。'


def test_unavailable_domain_preserves_other_results(monkeypatch):
    install_router(monkeypatch,COMBINED)
    async def execute(assignment,req,emit):
        if assignment['capability']=='traffic': raise ExecutionError('TOOL_AUTH_FAILED','traffic')
        return Evidence(id=uid(),source_type='real',provider='test',queried_at=now(),values={'responses':[]})
    monkeypatch.setattr(main.coordinator.scheduler.engine.gateway,'execute',execute)
    with TestClient(main.app) as client:
        sid=client.post('/api/sessions').json()['id']
        s=client.post(f'/api/sessions/{sid}/messages',json={'text':'查车次和天气'}).json()
        assert wait(client,s['run_id'])['status']=='completed'
        text=client.get(f'/api/sessions/{sid}').json()['messages'][-1]['text']
        assert '查询结果' in text and '交通查询未完成' in text


def test_all_unavailable_queries_are_failed_without_report(monkeypatch):
    install_router(monkeypatch,COMBINED)
    async def execute(*args): raise ExecutionError('TOOL_AUTH_FAILED')
    monkeypatch.setattr(main.coordinator.scheduler.engine.gateway,'execute',execute)
    with TestClient(main.app) as client:
        sid=client.post('/api/sessions').json()['id']
        s=client.post(f'/api/sessions/{sid}/messages',json={'text':'查车次和天气'}).json()
        assert wait(client,s['run_id'])['status']=='failed'
        assert '查询未完成' in client.get(f'/api/sessions/{sid}').json()['messages'][-1]['text']


@pytest.mark.asyncio
async def test_tool_loop_observes_station_result_before_next_call():
    calls=[]; rounds=[]
    class Model:
        async def json(self,instruction,data):
            rounds.append(data)
            if len(rounds)==1: return {'calls':[{'service':'rail','name':'stations','arguments':{'city':'保定'}}]}
            if len(rounds)==2:
                assert 'BJP' in ''.join(data['observations'])
                return {'calls':[{'service':'rail','name':'tickets','arguments':{'station':'BJP'}}]}
            return {'done':True,'calls':[]}
    gateway=ToolGateway(Model())
    async def call(configs,call,emit,domain):
        calls.append(call)
        data={'station':'BJP'} if call['name']=='stations' else {'trains':['G123']}
        return SimpleNamespace(model_dump=lambda **kwargs:{'content':[{'type':'text','text':json.dumps(data)}]})
    gateway.call=call
    tools=[{'id':'rail','allowed_tools':['stations','tickets'],'discovered':[
        {'name':name,'inputSchema':{'type':'object','properties':{key:{'type':'string'}},'required':[key]}}
        for name,key in [('stations','city'),('tickets','station')]]}]
    result=await gateway.execute({'capability':'traffic','tools':tools,'task_id':'q1','inputs':{'kind':'service_query','question':'查明天保定到青岛单程车次'}},None,lambda *args,**kw:None)
    assert [c['name'] for c in calls]==['stations','tickets']
    assert len(result.values['responses'])==2 and len(rounds)==3


@pytest.mark.asyncio
async def test_query_loop_cannot_execute_unauthorized_tool():
    class Model:
        async def json(self,*args): return {'calls':[{'service':'test-readonly','name':'purchase','arguments':{}}]}
    gateway=ToolGateway(Model())
    async def unexpected(*args): raise AssertionError('Unauthorized tool reached execution')
    gateway.call=unexpected
    with pytest.raises(ExecutionError,match='TOOL_PERMISSION_DENIED'):
        await gateway.execute({'capability':'weather','tools':CONFIG,'task_id':'q','inputs':{'kind':'service_query','question':'天气'}},None,lambda *args,**kw:None)


@pytest.mark.asyncio
async def test_query_loop_stops_at_four_rounds():
    count=0
    class Model:
        async def json(self,*args):
            nonlocal count
            count+=1
            return {'calls':[{'service':'test-readonly','name':'maps_weather','arguments':{'city':str(count)}}]}
    gateway=ToolGateway(Model())
    async def call(*args): return SimpleNamespace(model_dump=lambda **kwargs:{'content':[]})
    gateway.call=call
    await gateway.execute({'capability':'weather','tools':CONFIG,'task_id':'q','inputs':{'kind':'service_query','question':'天气'}},None,lambda *args,**kw:None)
    assert count==4


def test_city_identity_aliases_unknowns_and_offline_index_refresh(tmp_path):
    source=tmp_path/'cities.md';index=tmp_path/'index.sqlite3'
    source.write_text('## 山东省\n青岛|红瓦街巷与海风。\n## 广东省\n广州|骑楼与早茶。\n',encoding='utf-8')
    assert retrieve('青岛市',source,index)[0]['intro']=='红瓦街巷与海风。'
    assert not retrieve('不知道的城市',source,index)
    assert not retrieve('山东省',source,index)
    assert {r['city'] for r in retrieve('青岛和广州',source,index)}=={'青岛','广州'}
    before=retrieve('青岛',source,index)[0]['source_revision']
    source.write_text(source.read_text(encoding='utf-8').replace('红瓦街巷与海风','老城与帆船'),encoding='utf-8')
    after=retrieve('青岛',source,index)[0]
    assert after['intro']=='老城与帆船。' and after['source_revision']!=before


def test_nationwide_seed_and_ambiguous_hainan(tmp_path):
    records=records_from_text(DEFAULT_SOURCE.read_text(encoding='utf-8'))
    assert len(records)>=390 and len({r['province'] for r in records})==34
    assert not retrieve('海南省',index=tmp_path/'index.sqlite3')
    assert retrieve('青海省海南州',index=tmp_path/'index.sqlite3')[0]['city']=='海南藏族自治州'
    assert retrieve('鼓浪屿',index=tmp_path/'index.sqlite3')[0]['city']=='厦门'
    assert retrieve('北京市',index=tmp_path/'index.sqlite3')[0]['city']=='北京'
    assert retrieve('香港特别行政区',index=tmp_path/'index.sqlite3')[0]['city']=='香港'


def test_report_completion_message_contains_retrieved_city_and_report_link():
    with TestClient(main.app) as client:
        sid=client.post('/api/sessions').json()['id']
        r=client.post(f'/api/sessions/{sid}/runs',json={'requirements':REQ,'request_id':'city-introduction'}).json()
        assert wait(client,r['id'])['status']=='completed'
        m=client.get(f'/api/sessions/{sid}').json()['messages'][-1]
        assert m['kind']=='report' and m['plan_id']
        assert '城市小记 · 青岛' in m['text'] and '啤酒' in m['text']
        assert m['city_knowledge'][0]['city']=='青岛'


def test_unavailable_knowledge_does_not_break_report(monkeypatch,tmp_path):
    monkeypatch.setenv('CITY_KNOWLEDGE_FILE',str(tmp_path/'missing.md'))
    assert city_introduction('青岛')=={'text':'','records':[]}
    with TestClient(main.app) as client:
        sid=client.post('/api/sessions').json()['id']
        r=client.post(f'/api/sessions/{sid}/runs',json={'requirements':REQ,'request_id':'missing-city-file'}).json()
        assert wait(client,r['id'])['status']=='completed'
        assert client.get(f'/api/sessions/{sid}').json()['messages'][-1]['plan_id']
