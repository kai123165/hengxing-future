import copy
import pytest
from fastapi.testclient import TestClient
from backend.app import main
from backend.app.conversation import context,history
from backend.app.short_term_memory import window

def messages(turns):
    out=[]
    for i in range(turns):out.extend([{'id':f'u{i}','role':'user','text':f'用户第{i}轮'},{'id':f'a{i}','role':'assistant','text':f'助手第{i}轮'}])
    return out

def test_recent_twenty_turns_keep_order_and_original_logs():
    s={'messages':messages(35),'requirements_draft':{'budget_cents':345600,'people':2}}
    original=copy.deepcopy(s)
    selected,info=window(s)
    assert info['included_turns']==20 and info['included_messages']==40 and info['omitted_turns']==15
    assert selected[0]['content']=='用户第15轮' and selected[-1]['content']=='助手第34轮'
    assert s==original
    assert context(s)['trip_details']=={'budget_cents':345600,'people':2}
    assert context(s)['short_term_memory']['history_trimmed']

def test_char_budget_preserves_current_user_and_handles_huge_replies(monkeypatch):
    monkeypatch.setenv('CHAT_MEMORY_MAX_CHARS','12000')
    s={'messages':messages(8)}
    for m in s['messages']:
        if m['role']=='assistant':m['text']='答'*20000+'末尾的重要信息'
    latest='这是当前用户完整问题'+ '问'*9900
    s['messages'].append({'id':'current','role':'user','text':latest})
    selected,info=window(s)
    assert selected[-1]=={'role':'user','content':latest}
    assert sum(len(m['content']) for m in selected)==info['used_chars']<=12000
    assert info['omitted_turns']>0
    assert any(m['content'].endswith('末尾的重要信息') for m in selected)
    assert info['clipped_replies']>0

def test_latest_multiple_assistant_replies_fit_budget(monkeypatch):
    monkeypatch.setenv('CHAT_MEMORY_MAX_CHARS','12000')
    s={'messages':[{'id':'user','role':'user','text':'刚才的问题'},*({'id':f'a{i}','role':'assistant','text':'答'*6000+str(i)} for i in range(4)),{'id':'current','role':'user','text':'继续解释'}]}
    selected,info=window(s)
    assert selected[-1]['content']=='继续解释'
    assert selected[0]['content']=='刚才的问题'
    assert len(selected)==3 and info['clipped_replies']>0 and info['used_chars']<=12000

def test_reset_boundary_and_bad_configuration(monkeypatch):
    monkeypatch.setenv('CHAT_MEMORY_TURNS','not-a-number');monkeypatch.setenv('CHAT_MEMORY_MAX_CHARS','1')
    s={'messages':messages(4),'memory_reset_after':'a2'}
    selected,info=window(s)
    assert info['max_turns']==20 and info['max_chars']==12000 and info['reset']
    assert selected[0]['content']=='用户第3轮'
    assert window({'messages':messages(4),'memory_reset_after':'missing'})[0]==[]

def test_clear_memory_preserves_records_conditions_and_other_sessions(monkeypatch):
    from backend.tests.test_core import REQ
    async def route(*args):return {'intent':'chat'}
    received=[]
    async def chat(messages,context):received.append((messages,context));return '我们从这里继续聊。'
    monkeypatch.setattr(main.model,'json',route);monkeypatch.setattr(main.model,'chat',chat)
    with TestClient(main.app) as c:
        first=c.post('/api/sessions').json();other=c.post('/api/sessions').json()
        first.update(messages=messages(30),requirements_draft=REQ.copy());main.store.put('sessions',first)
        other['messages']=messages(3);main.store.put('sessions',other)
        id=first['id'];before=c.get('/api/sessions/'+id).json()
        view=c.get('/api/sessions/'+id+'/memory').json()
        assert view['included_turns']==20 and view['trip_details']['budget_cents']==REQ['budget_cents']
        cleared=c.delete('/api/sessions/'+id+'/memory').json()
        assert cleared['included_messages']==0 and cleared['trip_details']==before['requirements_draft']
        assert c.get('/api/sessions/'+id).json()['messages']==before['messages']
        assert c.get('/api/sessions/'+other['id']+'/memory').json()['included_turns']==3
        r=c.post('/api/sessions/'+id+'/messages',json={'text':'开始新话题'});assert r.status_code==200
        sent,ctx=received[0]
        assert sent==[{'role':'user','content':'开始新话题'}]
        assert ctx['trip_details']['budget_cents']==REQ['budget_cents']
        assert c.get('/api/sessions/'+id+'/memory').json()['included_turns']==1

@pytest.mark.asyncio
async def test_router_receives_same_bounded_history_as_normal_chat():
    from backend.app.intake import interpret
    s={'messages':messages(30),'requirements_draft':{'budget_cents':345600}}
    s['messages'].append({'id':'now','role':'user','text':'我刚才说的预算是多少'})
    class Model:
        async def json(self,prompt,data):
            assert data['messages']==history(s)
            assert data['memory']['short_term_memory']['included_turns']==20
            assert data['memory']['trip_details']['budget_cents']==345600
            assert not any(m['content']=='用户第0轮' for m in data['messages'])
            return {'intent':'trip_question','recall_fields':['budget_cents']}
    assert (await interpret(Model(),s,'我刚才说的预算是多少','2026-11-14')).intent=='trip_question'

def test_backend_test_database_is_isolated():
    assert main.data.name.startswith('xiaoxu-tests-')
