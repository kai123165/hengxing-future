import asyncio
import copy
import json
import httpx
import pytest
from fastapi.testclient import TestClient
from backend.app import main
from backend.app.contracts import RouteDecision
from backend.app.conversation import planning_requested
from backend.tests.test_core import REQ,wait

KNOWN={'origin':'保定','destination':'青岛','people':2,'rooms':1,'budget_cents':345600}

def route(monkeypatch,**decision):
    async def output(*args,**kwargs):return decision
    monkeypatch.setattr(main.model,'json',output)

def seed(client,**extra):
    s=client.post('/api/sessions').json()
    s.update(requirements_draft=copy.deepcopy(KNOWN),collecting_requirements=True,trip_focus=True,**extra)
    main.store.put('sessions',s)
    return s['id']

@pytest.mark.parametrize('decision',[
    {'intent':'needs_clarification','requirements':KNOWN},
    {'intent':'trip_planning','requirements':KNOWN},
    {'intent':'trip_change','planning_action':'update','planning_evidence':'预算是多少','requirements':KNOWN},
    {'intent':'trip_planning','planning_action':'start','planning_evidence':'用户想去旅行','requirements':KNOWN},
])
def test_old_draft_or_unrecognized_message_never_authorizes_card(monkeypatch,decision):
    route(monkeypatch,**decision)
    with TestClient(main.app) as c:
        id=seed(c)
        r=c.post('/api/sessions/'+id+'/messages',json={'text':'刚才的预算是多少'});assert r.status_code==200,r.text
        s=r.json();assert s['requirements_draft']==KNOWN and s.get('trip_card') is None
        assert s['messages'][-1]['kind']=='chat' and s.get('requirements') is None

def test_intake_merge_keeps_messages_written_while_waiting_for_destination(monkeypatch):
    route(monkeypatch,intent='trip_planning',planning_action='start',planning_evidence='我想去青岛旅行',requirements=KNOWN)
    async def collect_later(session,result,message_id,today):
        main.store.message(session['id'],'assistant','并发写入的助手消息',kind='chat')
        session['requirements_draft']={**KNOWN}
        session['collecting_requirements']=True
        return None,'还需要确认返程日期。'
    monkeypatch.setattr(main,'collect_trip',collect_later)
    with TestClient(main.app) as c:
        id=seed(c)
        s=c.post('/api/sessions/'+id+'/messages',json={'text':'我想去青岛旅行'}).json()
        texts=[m['text'] for m in s['messages']]
        assert '并发写入的助手消息' in texts
        assert s['messages'][-1]['kind']=='trip_options'
        assert s['requirements_draft']==KNOWN


def test_recall_budget_answers_exact_saved_value_without_mutation(monkeypatch):
    route(monkeypatch,intent='trip_question',recall_fields=['budget_cents','people','rooms'])
    async def unexpected(*args):raise AssertionError('Exact recall must not ask the model to re-infer amounts')
    monkeypatch.setattr(main.model,'chat',unexpected)
    with TestClient(main.app) as c:
        id=seed(c);s=c.post('/api/sessions/'+id+'/messages',json={'text':'我刚才说的预算和人数房间是多少'}).json()
        assert '3456 元' in s['messages'][-1]['text'] and '出行人数是 2' in s['messages'][-1]['text']
        assert s['messages'][-1]['kind']=='memory' and s['requirements_draft']==KNOWN and s.get('trip_card') is None
        assert s.get('requirement_version') is None

def test_normal_chat_has_original_role_history_and_isolated_memory(monkeypatch):
    route(monkeypatch,intent='chat')
    received=[]
    async def chat(messages,context):received.append((messages,context));return '你叫阿川。37×24=888。'
    monkeypatch.setattr(main.model,'chat',chat)
    with TestClient(main.app) as c:
        id=seed(c);other=c.post('/api/sessions').json()['id']
        main.store.message(other,'user','其他会话的秘密内容')
        main.store.message(id,'user','我叫阿川');main.store.message(id,'assistant','记住了，阿川。')
        r=c.post('/api/sessions/'+id+'/messages',json={'text':'我叫什么？顺便算37×24'}).json()
        messages,memory=received[0]
        assert [m['role'] for m in messages]==['user','assistant','user']
        assert messages[0]['content']=='我叫阿川' and messages[-1]['content']=='我叫什么？顺便算37×24'
        assert '其他会话' not in json.dumps(messages,ensure_ascii=False)
        assert memory['trip_details']['budget_cents']==345600 and r.get('trip_card') is None
        assert c.get('/api/sessions/'+id).json()['messages'][-1]['text']=='你叫阿川。37×24=888。'

def test_start_update_resume_only_after_explicit_current_turn_intent(monkeypatch):
    with TestClient(main.app) as c:
        id=c.post('/api/sessions').json()['id']
        route(monkeypatch,intent='trip_planning',planning_action='start',planning_evidence='想去青岛玩',requirements={'destination':'青岛','budget_cents':345600})
        s=c.post('/api/sessions/'+id+'/messages',json={'text':'我想去青岛玩，预算3456元'}).json()
        assert s['messages'][-1]['kind']=='trip_options' and s['trip_card']['message_id']==s['messages'][-1]['id']
        route(monkeypatch,intent='chat')
        s=c.post('/api/sessions/'+id+'/messages',json={'text':'先解释一下预算的意思'}).json()
        assert s['trip_card'] is None and not s['trip_focus'] and s['requirements_draft']['budget_cents']==345600
        route(monkeypatch,intent='trip_change',planning_action='update',planning_evidence='预算改成4000',requirements={'budget_cents':400000})
        s=c.post('/api/sessions/'+id+'/messages',json={'text':'预算改成4000元'}).json()
        assert s['requirements_draft']=={'destination':'青岛','budget_cents':400000} and s['trip_card']
        saved=copy.deepcopy(s['requirements_draft'])
        s=c.delete('/api/sessions/'+id+'/trip-card').json()
        assert s['trip_card'] is None and s['requirements_draft']==saved
        assert c.get('/api/sessions/'+id).json()['trip_card'] is None
        route(monkeypatch,intent='trip_resume',planning_action='resume',planning_evidence='继续刚才的旅行规划')
        s=c.post('/api/sessions/'+id+'/messages',json={'text':'继续刚才的旅行规划'}).json()
        assert s['trip_card'] and s['requirements_draft']==saved

def test_unknown_router_format_falls_back_to_conversation_without_card(monkeypatch):
    route(monkeypatch,intent='invalid')
    with TestClient(main.app) as c:
        id=seed(c);s=c.post('/api/sessions/'+id+'/messages',json={'text':'asdf123'}).json()
        assert s['messages'][-1]['kind']=='chat' and s['trip_card'] is None and s['requirements_draft']==KNOWN

def test_regular_chat_does_not_cancel_running_planning(monkeypatch):
    route(monkeypatch,intent='chat')
    with TestClient(main.app) as c:
        id=c.post('/api/sessions').json()['id']
        run=c.post('/api/sessions/'+id+'/runs',json={'requirements':REQ,'request_id':'chat-while-running'}).json()
        c.post('/api/runs/'+run['id']+'/commands/pause')
        s=c.post('/api/sessions/'+id+'/messages',json={'text':'顺便解释一下什么是质数'}).json()
        assert c.get('/api/runs/'+run['id']).json()['status']=='paused'
        assert not any(e['event_type']=='run.cancelled' for e in c.get('/api/runs/'+run['id']).json()['events'])
        assert s['trip_card'] is None
        route(monkeypatch,intent='cancel_planning')
        s=c.post('/api/sessions/'+id+'/messages',json={'text':'不规划了，聊点别的'}).json()
        assert c.get('/api/runs/'+run['id']).json()['status']=='cancelled' and s['trip_card'] is None

def test_background_report_is_not_overwritten_by_slow_router(monkeypatch):
    async def output(*args):await asyncio.sleep(.25);return {'intent':'chat'}
    monkeypatch.setattr(main.model,'json',output)
    with TestClient(main.app) as c:
        id=c.post('/api/sessions').json()['id']
        run=c.post('/api/sessions/'+id+'/runs',json={'requirements':REQ,'request_id':'finish-during-chat'}).json()
        c.post('/api/sessions/'+id+'/messages',json={'text':'谢谢你，随便聊聊'})
        assert wait(c,run['id'])['status']=='completed'
        assert any(m.get('kind')=='report' for m in c.get('/api/sessions/'+id).json()['messages'])

@pytest.mark.asyncio
async def test_chat_adapter_uses_normal_messages_without_json_mode(monkeypatch):
    from backend.app.adapters import CloudModel
    received={};real=httpx.AsyncClient
    def handler(request):received.update(json.loads(request.content));return httpx.Response(200,json={'choices':[{'message':{'content':'普通回答\n\n```python\nprint(888)\n```'}}]})
    monkeypatch.setattr(httpx,'AsyncClient',lambda **kw:real(transport=httpx.MockTransport(handler),**kw))
    answer=await CloudModel().chat([{'role':'user','content':'我叫阿川'},{'role':'assistant','content':'你好'},{'role':'user','content':'我叫什么'}],{'trip_details':KNOWN})
    assert '普通回答' in answer and 'response_format' not in received
    assert [m['role'] for m in received['messages']]==['system','user','assistant','user']
    assert received['messages'][1]['content']=='我叫阿川'
