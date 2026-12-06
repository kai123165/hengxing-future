import copy
import json
import pytest
from fastapi.testclient import TestClient
from backend.app import main
from backend.app.adapters import parse_model_json
from backend.app.queries import query_reply
from backend.app.contracts import ServiceQuery
from backend.tests.test_core import REQ,wait

def setup_card(monkeypatch,client,**values):
    async def output(instruction,data,**kwargs):
        if 'latest_message' in data:return {'intent':'simple_query','query_form':{'destination':'青岛',**values}}
        return {'answer':'测试查询结果'}
    monkeypatch.setattr(main.model,'json',output)
    sid=client.post('/api/sessions').json()['id']
    response=client.post(f'/api/sessions/{sid}/messages',json={'text':'查青岛的车次'})
    assert response.status_code==200,response.text
    return response.json()

def selection(session,**changes):
    return {'origin':'保定','destination':'青岛','date':REQ['departure'],'people':2,'include_weather':True,'request_id':'card-query','expected_message_id':session['query_card']['message_id'],**changes}

def test_ticket_card_keeps_unknown_origin_without_starting_a_run(monkeypatch):
    with TestClient(main.app) as client:
        session=setup_card(monkeypatch,client)
        assert session['run_id'] is None and session.get('trip_card') is None
        assert session['query_card']['values']['origin'] is None
        assert session['query_card']['values']['destination']=='青岛'
        assert session['messages'][-1]['kind']=='query_options'

def test_query_selection_dispatches_selected_values_and_is_idempotent(monkeypatch):
    with TestClient(main.app) as client:
        session=setup_card(monkeypatch,client);sid=session['id'];body=selection(session)
        response=client.post(f'/api/sessions/{sid}/queries',json=body)
        assert response.status_code==200,response.text
        run=response.json();assert run['simple'] and run['requirements'] is None
        assert len(run['query']['requests'])==2
        assert '保定' in run['query']['requests'][0]['question'] and '2人' in run['query']['requests'][0]['question']
        assert str(REQ['departure']) in run['query']['requests'][0]['question']
        assert client.post(f'/api/sessions/{sid}/queries',json=body).json()['id']==run['id']
        wait(client,run['id'])
        updated=client.get(f'/api/sessions/{sid}').json()
        assert updated['query_card'] is None and updated.get('requirements') is None

@pytest.mark.parametrize('changes',[{'origin':' '},{'origin':'青岛'},{'date':'2020-01-01'},{'people':0},{'people':11}])
def test_invalid_query_values_do_not_consume_card(monkeypatch,changes):
    with TestClient(main.app) as client:
        session=setup_card(monkeypatch,client);sid=session['id']
        response=client.post(f'/api/sessions/{sid}/queries',json=selection(session,**changes))
        assert response.status_code==422,response.text
        updated=client.get(f'/api/sessions/{sid}').json()
        assert updated['query_card'] and updated['run_id'] is None

def test_stale_and_dismissed_cards_cannot_launch_queries(monkeypatch):
    with TestClient(main.app) as client:
        session=setup_card(monkeypatch,client);sid=session['id']
        assert client.post(f'/api/sessions/{sid}/queries',json=selection(session,expected_message_id='old')).status_code==409
        assert client.delete(f'/api/sessions/{sid}/query-card').status_code==200
        assert client.post(f'/api/sessions/{sid}/queries',json=selection(session)).status_code==409

def test_chatting_invalidates_previous_query_card(monkeypatch):
    with TestClient(main.app) as client:
        session=setup_card(monkeypatch,client);sid=session['id']
        async def output(*args,**kwargs):return {'intent':'chat'}
        monkeypatch.setattr(main.model,'json',output)
        response=client.post(f'/api/sessions/{sid}/messages',json={'text':'先解释一下火车为什么有不同席别'})
        assert response.json()['query_card'] is None
        assert client.post(f'/api/sessions/{sid}/queries',json=selection(session)).status_code==409

def test_compact_api_omits_all_report_bodies_and_tool_snapshots():
    with TestClient(main.app) as client:
        sid=client.post('/api/sessions').json()['id']
        response=client.post(f'/api/sessions/{sid}/runs',json={'requirements':REQ,'request_id':'compact-check'}).json()
        run=wait(client,response['id'])
        full=client.get('/api/runs/'+run['id']).json();compact=client.get('/api/runs/'+run['id']+'?compact=true').json()
        assert full['plans'] and 'tool_snapshot' in full
        assert 'plans' not in compact and 'tool_snapshot' not in compact
        assert all('payload' not in e and 'run_status' in e for e in compact['events'])
        summary=next(s for s in client.get('/api/sessions?summary=true').json() if s['id']==sid)
        assert summary['message_count'] and all(m.get('kind')=='report' and 'city_knowledge' not in m for m in summary['messages'])
        assert 'requirements_draft' not in summary
        assert summary['messages'] and 'roadbook' not in summary['messages'][-1]
        archive=next(s for s in client.get('/api/sessions?summary=true&roadbooks=true').json() if s['id']==sid)
        card=archive['messages'][-1]['roadbook']
        assert card['id']==run['selected_plan_id']
        assert (card['origin'],card['destination'],card['departure'],card['return_date'])==(REQ['origin'],REQ['destination'],REQ['departure'],REQ['returning'])
        assert set(card)=={'id','origin','destination','city','departure','return_date','transport_mode','status'}

@pytest.mark.parametrize('content',['```json\n{"answer":"ok"}\n```',json.dumps(json.dumps({'answer':'ok'})),[{'type':'text','text':'{"answer":"ok"}'}]])
def test_supported_json_wrappers_are_parsed_without_repairing_facts(content):
    assert parse_model_json(content)=={'answer':'ok'}

@pytest.mark.parametrize('content',['{"answer":','```json\n{}','[]','some text {"answer":"ok"}'])
def test_incomplete_or_ambiguous_json_is_rejected(content):
    with pytest.raises(ValueError):parse_model_json(content)

@pytest.mark.asyncio
async def test_malformed_summary_retries_then_preserves_real_weather_and_trains():
    calls=[]
    class Model:
        async def json(self,*args,**kwargs):calls.append(1);return {}
    date=REQ['departure']
    result=lambda data:{'content':[{'type':'text','text':json.dumps(data,ensure_ascii=False)}]}
    evidence=[{'source_type':'real','provider':'railway-12306','queried_at':'2026-11-16T12:00:00Z','values':{'capability':'traffic','responses':[{'tool':'get-tickets','result':result([{'start_train_code':'G123','start_date':date,'from_station':'保定东','to_station':'青岛北','start_time':'08:00','arrive_time':'12:00','prices':[{'seat_name':'二等座','price':123.5,'num':'有'}]}])}]}},
        {'source_type':'real','provider':'amap-official','queried_at':'2026-11-16T12:00:00Z','values':{'capability':'weather','question':'查询青岛'+date+'天气','responses':[{'tool':'maps_weather','arguments':{'city':'青岛'},'result':result({'city':'青岛','forecasts':[{'date':date,'dayweather':'晴','nightweather':'多云','daytemp':'10','nighttemp':'3'}]})}]}}]
    query=ServiceQuery(requests=[{'capability':'traffic','question':'查车次'},{'capability':'weather','question':'查天气'}])
    answer=await query_reply(Model(),query,evidence)
    assert len(calls)==2 and 'G123' in answer and '123.5' in answer and '青岛天气' in answer and '10' in answer
    assert '路书' not in answer and '结构化' not in answer
