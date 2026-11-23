import asyncio,json
import httpx,pytest
from fastapi.testclient import TestClient
from backend.app import main
from backend.app.store import Store,uid
from backend.app.platform import AgentSpec,WorkflowSpec,RuntimeSettings,seed,publish,snapshot,compile_workflow,validate_workflows,agent_scope
from backend.app.contracts import Requirements,Task
from backend.app.scheduler import Scheduler,Registry
from backend.app.errors import ExecutionError
from backend.tests.conftest import CONFIG
from backend.tests.test_core import REQ,wait

@pytest.fixture
def database(tmp_path):
    db=Store(tmp_path/'platform.sqlite3');seed(db);yield db;db.db.close()

@pytest.fixture
def local_app(monkeypatch,database):
    monkeypatch.setattr(main,'store',database);monkeypatch.setattr(main.coordinator,'store',database);monkeypatch.setattr(main.registry,'store',database);monkeypatch.setattr(main,'locks',{})
    database.put('tools',CONFIG[0]);return database

def test_revision_history_conflict_and_snapshot_are_immutable(database):
    body=AgentSpec(id='backup',name='备选',capabilities=['weather'],prompt='版本一').model_dump()
    a=publish(database,'agent',body,None);old=snapshot(database)
    b=publish(database,'agent',{**body,'prompt':'版本二'},a['version'])
    assert b['version']==2 and next(a for a in old['agents'] if a['id']=='backup')['prompt']=='版本一'
    assert database.get('platform_agent_versions','backup:1')['prompt']=='版本一'
    with pytest.raises(ValueError):publish(database,'agent',body,1)

def flow(id,root):return WorkflowSpec(id=id,name=id,root=root).model_dump()

def test_workflow_sequence_parallel_condition_repeat_subflow_and_final_results():
    req=Requirements(**REQ)
    child=flow('child',{'id':'both','kind':'parallel','children':[{'id':'weather','capability':'weather'},{'id':'hotel','capability':'hotel'}]})
    root=flow('root',{'id':'seq','kind':'sequence','children':[{'id':'traffic','capability':'traffic'},{'id':'sub','kind':'subflow','workflow_id':'child'}, {'id':'if','kind':'condition','predicate':'budget_below','value':'300000','children':[{'id':'food','capability':'food'}],'otherwise':[{'id':'spots','capability':'spots'}]}, {'id':'loop','kind':'repeat','times':2,'children':[{'id':'again','capability':'spots'}]}]})
    validate_workflows(root,[root,child]);tasks=compile_workflow(root,[root,child],req)
    assert [t.capability for t in tasks]==['traffic','weather','hotel','food','spots','spots']
    assert tasks[1].dependencies==tasks[2].dependencies==[tasks[0].task_id]
    assert set(tasks[3].dependencies)=={tasks[1].task_id,tasks[2].task_id}
    assert tasks[-2].publish_result is False and tasks[-1].publish_result is True
    assert tasks[-1].dependencies==[tasks[-2].task_id]
    high=req.model_copy(update={'budget_cents':400000})
    assert compile_workflow(root,[root,child],high)[3].capability=='spots'

def test_hidden_condition_cycle_and_oversized_branch_are_rejected():
    root=flow('root',{'id':'if','kind':'condition','predicate':'always','children':[{'id':'ok','capability':'weather'}],'otherwise':[{'id':'bad','kind':'subflow','workflow_id':'root'}]})
    with pytest.raises(ValueError,match='循环'):validate_workflows(root,[root])
    loop={'id':'outer','kind':'repeat','times':3,'children':[{'id':'inner','kind':'repeat','times':3,'children':[{'id':f't{i}','capability':'weather'} for i in range(12)]}]}
    root=flow('huge',{'id':'if','kind':'condition','predicate':'always','children':[{'id':'ok','capability':'weather'}],'otherwise':[loop]})
    with pytest.raises(ValueError,match='100'):validate_workflows(root,[root])

def test_ignored_control_fields_are_rejected_instead_of_silently_saved():
    for root in [
        {'id':'seq','kind':'sequence','priority':10,'children':[{'id':'w','capability':'weather'}]},
        {'id':'w','capability':'weather','times':2},
        {'id':'w','capability':'weather','otherwise':[{'id':'h','capability':'hotel'}]},
        {'id':'w','capability':'weather','workflow_id':'unused'},
    ]:
        definition=flow('invalid',root)
        with pytest.raises(ValueError):validate_workflows(definition,[definition])

def custom_snapshot(agents,limit=2):return {'agents':[dict(version=1,**AgentSpec(**a).model_dump()) for a in agents],'settings':RuntimeSettings(global_concurrency=limit).model_dump()}

@pytest.mark.asyncio
async def test_pool_load_balance_global_capacity_and_release():
    active=0;peak=0;executors=[]
    class Engine:
        async def execute(self,a,*args):
            nonlocal active,peak
            active+=1;peak=max(peak,active);executors.append(a['executor'])
            try:await asyncio.sleep(.02);return {'id':uid()}
            finally:active-=1
    snap=custom_snapshot([{'id':id,'name':id,'capabilities':['weather']} for id in ['a','b']])
    registry=Registry();scheduler=Scheduler(Engine(),registry,3);gate=asyncio.Event();gate.set();req=Requirements(**REQ)
    async def run(prefix):return await scheduler.run([Task(task_id=prefix+str(i),capability='weather',platform_snapshot=snap) for i in range(3)],req,CONFIG,lambda *a,**k:None,prefix,gate,lambda:False,lambda *a:None)
    result=await asyncio.gather(run('one'),run('two'))
    assert peak==2 and set(executors)=={'a','b'} and len(result[0])==3
    assert registry.pool.total==0 and registry.pool.status()['waiting']==0

@pytest.mark.asyncio
async def test_failure_switches_executor_but_auth_failure_does_not_retry():
    seen=[];events=[]
    snap=custom_snapshot([{'id':'a','name':'a','capabilities':['weather'],'priority':5},{'id':'b','name':'b','capabilities':['weather']}])
    class Engine:
        async def execute(self,a,*args):
            seen.append(a['executor'])
            if a['executor']=='a':raise ExecutionError('MODEL_INVALID_JSON')
            return {'id':'success'}
    reg=Registry();gate=asyncio.Event();gate.set();task=Task(task_id='w',capability='weather',platform_snapshot=snap)
    result=await Scheduler(Engine(),reg).run([task],Requirements(**REQ),CONFIG,lambda *a,**kw:events.append((a,kw)),'test',gate,lambda:False,lambda *a:None)
    assert seen==['a','b'] and result[0]['execution']['agent_id']=='b'
    assert any(a[0]=='agent.switched' for a,k in events)
    seen.clear()
    class Auth:
        async def execute(self,a,*args):seen.append(a['executor']);raise RuntimeError('MODEL_HTTP_401')
    with pytest.raises(ExecutionError):await Scheduler(Auth(),reg).run([task],Requirements(**REQ),CONFIG,lambda *a,**k:None,'auth',gate,lambda:False,lambda *a:None)
    assert seen==['a'] and reg.pool.total==0

@pytest.mark.asyncio
async def test_cancelled_queue_releases_ticket_and_priority_is_honoured():
    reg=Registry();snap=custom_snapshot([{'id':'a','name':'a','capabilities':['weather']}],1);order=[]
    def task(id,priority=0):return Task(task_id=id,capability='weather',priority=priority,platform_snapshot=snap)
    async with reg.reserve(task('hold'),CONFIG,[],lambda *a,**k:None):
        async def reserve(t):
            async with reg.reserve(t,CONFIG,[],lambda *a,**k:None):order.append(t.task_id)
        low=asyncio.create_task(reserve(task('low')));high=asyncio.create_task(reserve(task('high',10)));cancel=asyncio.create_task(reserve(task('cancel')))
        await asyncio.sleep(.01);cancel.cancel()
        with pytest.raises(asyncio.CancelledError):await cancel
        assert reg.pool.status()['waiting']==2
    await asyncio.gather(low,high);assert order==['high','low'] and reg.pool.total==0

@pytest.mark.asyncio
async def test_paused_queued_work_does_not_block_another_run_and_resumes():
    reg=Registry();snap=custom_snapshot([{'id':'a','name':'a','capabilities':['weather']}],1)
    gate=asyncio.Event();gate.set();order=[]
    def task(id,priority=0):return Task(task_id=id,capability='weather',priority=priority,platform_snapshot=snap)
    async def reserve(t,event=None):
        async with reg.reserve(t,CONFIG,[],lambda *a,**k:None,event):order.append(t.task_id)
    async with reg.reserve(task('hold'),CONFIG,[],lambda *a,**k:None):
        paused=asyncio.create_task(reserve(task('paused',10),gate))
        await asyncio.sleep(.01);gate.clear()
        other=asyncio.create_task(reserve(task('other')))
        await asyncio.sleep(.01)
    await asyncio.wait_for(other,1)
    assert order==['other'] and not paused.done() and reg.pool.total==0
    gate.set();await reg.pool.wake();await asyncio.wait_for(paused,1)
    assert order==['other','paused'] and reg.pool.status()['waiting']==0 and reg.pool.total==0

@pytest.mark.asyncio
async def test_retry_releases_capacity_even_when_run_is_paused():
    reg=Registry();snap=custom_snapshot([{'id':'a','name':'a','capabilities':['weather']}],1)
    gate=asyncio.Event();gate.set();failed=asyncio.Event()
    class Broken:
        async def execute(self,*args):raise ExecutionError('MODEL_INVALID_JSON')
    def emit(kind,*args,**kwargs):
        if kind=='task.retry_scheduled':gate.clear();failed.set()
    running=asyncio.create_task(Scheduler(Broken(),reg).run([Task(task_id='retry',capability='weather',platform_snapshot=snap)],Requirements(**REQ),CONFIG,emit,'paused',gate,lambda:False,lambda *a:None))
    try:
        await asyncio.wait_for(failed.wait(),1);await asyncio.sleep(.01)
        assert reg.pool.total==0
        async with reg.reserve(Task(task_id='other',capability='weather',platform_snapshot=snap),CONFIG,[],lambda *a,**k:None):
            assert reg.pool.total==1
    finally:
        running.cancel();await asyncio.gather(running,return_exceptions=True)
    assert reg.pool.total==0

@pytest.mark.asyncio
async def test_disabled_or_unauthorized_agents_do_not_fall_back_to_unscoped_tools():
    reg=Registry();snap=custom_snapshot([{'id':'disabled','name':'disabled','capabilities':['weather'],'enabled':False},{'id':'wrong-tool','name':'wrong','capabilities':['weather'],'tool_ids':['not-authorized']}])
    with pytest.raises(ExecutionError,match='AGENT_UNAVAILABLE'):
        async with reg.reserve(Task(task_id='x',capability='weather',platform_snapshot=snap),CONFIG,[],lambda *a,**k:None):raise AssertionError()

def test_api_publish_restore_preview_and_executed_configuration(local_app,monkeypatch):
    assignments=[]
    async def execute(a,req,emit):
        from backend.app.contracts import Evidence
        assignments.append(a);return Evidence(id=uid(),provider='fixture',source_type='simulated',queried_at='2030-01-01T00:00:00+00:00')
    monkeypatch.setattr(main.coordinator.scheduler.engine.gateway,'execute',execute)
    with TestClient(main.app) as c:
        initial=c.get('/api/platform').json();assert len(initial['agents'])==6
        body=AgentSpec(id='backup',name='新天气官',capabilities=['weather'],priority=50,prompt='使用新的查询策略',memory_scope='agent_session').model_dump()
        assert c.post('/api/platform/agents',json=body).status_code==200
        discovered=c.get('/api/agents?capability=weather&enabled_only=true').json()
        assert any(a['id']=='backup' and a['available'] and a['tools'] for a in discovered)
        assert not any(a['id']=='backup' for a in c.get('/api/agents?capability=traffic').json())
        assert c.put('/api/platform/agents/backup?expected_version=1',json={**body,'prompt':'第二版'}).json()['version']==2
        assert c.put('/api/platform/agents/backup?expected_version=1',json=body).status_code==409
        restored=c.post('/api/platform/restore/agent/backup',json={'version':1,'expected_version':2});assert restored.json()['version']==3
        custom=flow('weather-first',{'id':'seq','kind':'sequence','children':[{'id':'w','capability':'weather'},{'id':'h','capability':'hotel'}]})
        assert c.post('/api/platform/workflows',json=custom).status_code==200
        cfg=RuntimeSettings(workflow_id='weather-first',global_concurrency=1).model_dump();assert c.put('/api/platform/settings?expected_version=1',json=cfg).status_code==200
        preview=c.post('/api/platform/workflows/weather-first/preview',json=REQ).json();assert len(preview['tasks'])==2
        sid=c.post('/api/sessions').json()['id'];run=c.post(f'/api/sessions/{sid}/runs',json={'requirements':REQ,'request_id':'configured'}).json();run=wait(c,run['id'])
        assert run['status']=='completed' and [a['capability'] for a in assignments]==['weather','hotel']
        assert assignments[0]['executor']=='backup' and assignments[0]['agent_config']['version']==3
        assert assignments[0]['agent_config']['prompt']=='使用新的查询策略'
        assert run['platform_snapshot']['settings']['workflow_id']=='weather-first'
        assert c.put('/api/platform/agents/backup?expected_version=3',json={**body,'enabled':False}).status_code==200
        assert not any(a['id']=='backup' for a in c.get('/api/agents?capability=weather&enabled_only=true').json())
        assert next(a for a in c.get('/api/runs/'+run['id']).json()['platform_snapshot']['agents'] if a['id']=='backup')['enabled']
        assert local_app.list('agent_memory')
        other=c.post('/api/sessions').json()['id'];other_run={'id':'different','session_id':other};local_app.put('runs',other_run)
        assert main.registry.memory(assignments[0]['agent_config'],'different')==[]
        assert c.delete(f'/api/sessions/{sid}/memory').status_code==200 and not local_app.list('agent_memory')

@pytest.mark.asyncio
async def test_cloud_agent_prompt_and_model_are_isolated_between_parallel_calls(monkeypatch):
    from backend.app.adapters import CloudModel
    payloads=[];original=httpx.AsyncClient
    async def handler(request):payloads.append(json.loads(request.content));return httpx.Response(200,json={'choices':[{'message':{'content':'{"ok":true}'}}]})
    monkeypatch.setattr(httpx,'AsyncClient',lambda **kw:original(transport=httpx.MockTransport(handler),**kw))
    async def call(id):
        with agent_scope({'model_name':'model-'+id,'prompt':'role-'+id}):await CloudModel().json('base',{})
    await asyncio.gather(call('a'),call('b'))
    assert {p['model'] for p in payloads}=={'model-a','model-b'}
    assert all('role-'+p['model'][-1] in p['messages'][0]['content'] for p in payloads)
