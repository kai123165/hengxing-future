import asyncio, json, os, tempfile
# Configure isolation before any test module imports the application.
os.environ['TRAVEL_BOOTSTRAP']='0'
os.environ['TRAVEL_DATA_DIR']=tempfile.mkdtemp(prefix='xiaoxu-tests-')
import pytest
from backend.app.contracts import Task, Evidence, DOMAINS
from backend.app.store import now, uid
from backend.tests.fixtures import fixture_plan

CONFIG=[dict(id='test-readonly',name='Test-only tools',url='https://example.invalid/mcp',credential_env='',enabled=True,status='connected',capabilities=list(DOMAINS),allowed_tools=['maps_weather'],discovered=[dict(name='maps_weather',description='test',inputSchema={'type':'object','properties':{'city':{'type':'string'}}})])]

@pytest.fixture(autouse=True)
def isolate_external_services(monkeypatch,request):
    from backend.app import main
    scenario=getattr(getattr(request.node,'callspec',None),'params',{}).get('scenario','normal')
    if 'reject_negotiation' in request.node.name or 'pause_resume' in request.node.name: scenario='conflict'
    main.store.put('tools',CONFIG[0])
    monkeypatch.setenv('MODEL_API_KEY','test-only-key');monkeypatch.setenv('MODEL_NAME','test-model');monkeypatch.setenv('MODEL_BASE_URL','https://example.invalid/v1')
    for key in ('QWEATHER_API_HOST','QWEATHER_API_KEY','QWEATHER_JWT'):monkeypatch.setenv(key,'')
    async def route(instruction,data):
        text=data.get('latest_message','')
        if '天气' in text:
            city='北京' if '北京' in text else '青岛'
            return dict(intent='simple_query',query={'city':city},reply='正在查询')
        return dict(intent='needs_clarification',reply='请补充需求')
    monkeypatch.setattr(main.model,'json',route)
    async def chat(messages,context):return '这是正常的云端对话回复，请说说你想了解的内容。'
    monkeypatch.setattr(main.model,'chat',chat)
    async def dag(req):return [Task(task_id=d,capability=d,requirement_version=req.version) for d in DOMAINS]
    async def plan(req,evidence,version,previous=None,diagnostic=None):return fixture_plan(req,version,scenario)
    monkeypatch.setattr(main.coordinator.supervisor,'dag',dag)
    monkeypatch.setattr(main.coordinator.supervisor,'plan',plan)
    async def write_roadbook(plan,evidence,validation):return plan
    monkeypatch.setattr(main.coordinator.supervisor,'write_roadbook',write_roadbook)
    async def execute(assignment,req,emit):
        await asyncio.sleep(.03)
        if scenario=='repair' and assignment['capability']=='traffic' and assignment['attempt']==1: raise TimeoutError('test failure')
        values={}
        if assignment['inputs'].get('kind')=='weather_query':
            values={'responses':[{'tool':'maps_weather','result':{'content':[{'type':'text','text':json.dumps({'city':req.city,'forecasts':[{'date':'2026-11-14','dayweather':'晴','nightweather':'多云','daytemp':'10','nighttemp':'3','daywind':'北','daypower':'3'}]},ensure_ascii=False)}]}}]}
        return Evidence(id=uid(),source_type='simulated',provider='test-only fixture',queried_at=now(),values=values)
    monkeypatch.setattr(main.coordinator.scheduler.engine.gateway,'execute',execute)
