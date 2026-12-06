import asyncio
from copy import deepcopy
import json
from datetime import timedelta
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from fastapi.testclient import TestClient

from backend.app import main
from backend.app.contracts import Requirements
from backend.app.planning_runtime import PlanningRuntime,ordered_parallel,current_runtime
from backend.app.planning_context import factor_context,expand_context,planning_schema
from backend.app.roadbook_narrative import apply_narrative,NARRATIVE_FIELDS
from backend.app.supervisor import Supervisor
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ,wait


def prose(plan):
    data=plan.model_dump(mode='json')
    result={name:deepcopy(data[name]) for name in NARRATIVE_FIELDS}
    result['summary']='依照已确认的行程提供详细游览建议，未核实项目保持待确认。'
    result['weather_strategy']='未取得完整预报时不作确定判断，出发前复查，按实际天气缩短户外活动。'*5
    result['daily_guides']=[{'date':str(plan.requirements.departure+timedelta(days=n)),
        'theme':'区域游览','overview':'按已选活动游览，具体时段见计算表。','cutbacks':[],'rain_plan':['天气不佳时缩短户外停留。'],'practical_tips':['提前核实开放情况。']}
        for n in range((plan.requirements.returning-plan.requirements.departure).days+1)]
    for name in ('stay_guide','dining_guide'):
        result[name]=[dict(title=f'区域对比{n}',recommendation='使用本次已查询候选，具体资源待核实。',tradeoffs='兼顾交通与预算。',price_note='价格待核实。') for n in range(2)]
    for name,count in (('budget_advice',3),('packing_list',6),('checklist',6),('trip_tips',3)):
        result[name]=[f'执行提醒{n}：按本次资源与天气复查。' for n in range(count)]
    result['booking_timeline']=[dict(when='出发前',action=f'核实事项{n}',reason='避免依赖未经确认的信息。') for n in range(4)]
    result['weather_options']=[dict(signal=s,impact='户外舒适度可能下降。',adjustment='按实际情况缩短停留。',cost_impact='额外消费待核实。') for s in ('雨','风','疲劳')]
    result['activity_notes']=[dict(id=a.id,reason='围绕当天已选地点集中游览，兼顾文化看点、交通接驳与合理休息；具体开放和资源状态仍以实际核实为准。',alternative='疲劳时缩短停留。',practical_tips=['提前核实营业情况。','按现场天气调整着装。']) for a in plan.activities]
    return result


@pytest.mark.asyncio
async def test_shared_tool_response_is_run_and_configuration_scoped_and_does_not_cache_failure():
    runtime=PlanningRuntime(lambda *a,**k:None);calls=0
    async def request():
        nonlocal calls
        calls+=1;await asyncio.sleep(0)
        return {'result':{'price':None,'locations':[1,2]}}
    call={'name':'maps_search_detail','arguments':{'id':'p'}}
    results=await asyncio.gather(*(runtime.tool({'url':'one'},call,request,'spots') for _ in range(4)))
    assert calls==1 and runtime.counts['tool_reuses']==3
    results[0]['result']['locations'].append(9)
    assert (await runtime.tool({'url':'one'},call,request,'hotel'))['result']['locations']==[1,2]
    await runtime.tool({'url':'two'},call,request,'spots')
    await PlanningRuntime(lambda *a,**k:None).tool({'url':'one'},call,request,'spots')
    for _ in range(2):await runtime.tool({},dict(name='maps_weather',arguments={'city':'北京'}),request,'weather')
    assert calls==5
    async def fail():raise ConnectionError()
    fresh=dict(name='maps_geo',arguments={'address':'新地点'})
    with pytest.raises(ConnectionError):await runtime.tool({},fresh,fail,'spots')
    await runtime.tool({},fresh,request,'spots')
    assert calls==6


@pytest.mark.asyncio
async def test_slots_refill_before_slow_batch_member_finishes_and_results_keep_order():
    slow=asyncio.Event();fourth=asyncio.Event()
    async def operation(n):
        if n==0:await slow.wait()
        if n==3:fourth.set()
        return n
    pending=asyncio.create_task(ordered_parallel(range(5),operation))
    await asyncio.wait_for(fourth.wait(),1)
    assert not pending.done()
    slow.set()
    assert await pending==list(range(5))


@pytest.mark.asyncio
async def test_parallel_failure_cancels_owned_siblings():
    started=asyncio.Event();closed=asyncio.Event()
    async def operation(n):
        if n==0:
            await started.wait();raise ValueError('bad query')
        started.set()
        try:await asyncio.Event().wait()
        finally:closed.set()
    with pytest.raises(ExceptionGroup):await ordered_parallel([0,1],operation)
    assert closed.is_set()


@pytest.mark.asyncio
async def test_prose_edits_reuse_solution_but_route_price_and_constraints_invalidate(monkeypatch):
    req=Requirements(**REQ);plan=fixture_plan(req,1,'normal');calls=[]
    def solve(p,r,routes=(),**options):
        calls.append(p);out=p.model_copy(deep=True);out.computation={'status':'OPTIMAL'}
        out.activities[0].practical_tips.append('程序计算后的提醒')
        return out
    monkeypatch.setattr('backend.app.journey_time.solve_with_fallback',solve)
    runtime=PlanningRuntime(lambda *a,**k:None)
    first=await runtime.solve(plan,req)
    revised=plan.model_copy(deep=True);revised.summary='更新正文';revised.activities[0].reason='补充游览说明'
    second=await runtime.solve(revised,req)
    assert len(calls)==1 and second.summary=='更新正文' and second.activities[0].reason=='补充游览说明'
    assert '程序计算后的提醒' in second.activities[0].practical_tips
    second.activities.clear()
    assert (await runtime.solve(plan,req)).activities==first.activities
    for field,value in (('location','新地点'),('buffer_minutes',31),('reservation','已预约10点')):
        changed=plan.model_copy(deep=True);setattr(changed.activities[0],field,value)
        await runtime.solve(changed,req)
    changed=plan.model_copy(deep=True);changed.costs[0].unit_cents+=100
    await runtime.solve(changed,req)
    assert len(calls)==5


def test_route_stage_keeps_updated_prose_and_invalidates_on_physical_changes():
    req=Requirements(**REQ);plan=fixture_plan(req,1,'normal');runtime=PlanningRuntime(lambda *a,**k:None)
    key=runtime.route_key(plan);enriched=plan.model_copy(deep=True);enriched.activities[0].transfer_minutes=88
    runtime.remember_routes(key,enriched,[])
    changed=plan.model_copy(deep=True);changed.activities[0].reason='保留这段新说明'
    assert runtime.reuse_routes(changed)==[]
    assert changed.activities[0].transfer_minutes==88 and changed.activities[0].reason=='保留这段新说明'
    changed=plan.model_copy(deep=True);changed.activities[0].location='新地点'
    assert runtime.reuse_routes(changed) is None


def test_fact_table_round_trips_every_candidate_and_source_reference():
    fact={'id':'poi','name':'真实地点','opening_hours':'09:00-17:00','description':'可靠描述'*100,'price':None}
    original={'requirements':{'rooms':2},'evidence':[{'id':str(n),'values':deepcopy(fact)} for n in range(20)],'selected':deepcopy(fact)}
    encoded=factor_context(original)
    assert expand_context(encoded)==original
    assert encoded==original and 'context_facts' not in encoded
    assert len(encoded['evidence'])==20
    assert set(planning_schema(structural=True)['properties'])=={'base','activities','costs','weather_strategy','weather_options','unknowns'}
    assert 'practical_tips' not in planning_schema(structural=True)['$defs']['Activity']['properties']


def test_narrative_preserves_all_physical_facts_and_requires_full_content():
    plan=fixture_plan(Requirements(**REQ),1,'normal');raw=prose(plan);out=apply_narrative(plan,raw)
    assert out.costs==plan.costs and out.requirements==plan.requirements
    for before,after in zip(plan.activities,out.activities):
        assert before.start==after.start and before.end==after.end and before.location==after.location
    assert len(out.packing_list)==6 and len(out.stay_guide)==2
    bad=deepcopy(raw);bad['activities']=[]
    with pytest.raises(ValidationError):apply_narrative(plan,bad)
    bad=deepcopy(raw);bad['activity_notes'].pop()
    with pytest.raises(ValueError):apply_narrative(plan,bad)
    bad=deepcopy(raw);bad['daily_guides'].pop()
    with pytest.raises(ValueError):apply_narrative(plan,bad)
    bad=deepcopy(raw);bad['packing_list']=[]
    with pytest.raises(ValidationError):apply_narrative(plan,bad)


def test_coordinator_writes_after_solving_and_revalidates_before_publication(monkeypatch):
    async def writer(plan,evidence,validation):
        assert plan.computation['status'] in ('OPTIMAL','FEASIBLE')
        assert validation['status']!='fail'
        return apply_narrative(plan,prose(plan))
    monkeypatch.setattr(main.coordinator.supervisor,'write_roadbook',writer)
    with TestClient(main.app) as client:
        sid=client.post('/api/sessions').json()['id']
        created=client.post(f'/api/sessions/{sid}/runs',json={'requirements':REQ,'request_id':'two-stages'}).json()
        run=wait(client,created['id'])
        assert run['status']=='completed',run.get('failure')
        types=[e['event_type'] for e in run['events']]
        assert types.index('schedule.solved')<types.index('narrative.started')<types.index('narrative.completed')<types.index('semantic_review.started')<types.index('report.ready')
        assert len(run['plans'][-1]['plan']['packing_list'])==6
        assert run['quality_metrics']['performance']['solve_calls']>=1


@pytest.mark.asyncio
async def test_real_writer_method_uses_solved_facts_without_replanning():
    plan=fixture_plan(Requirements(**REQ),1,'normal');raw=prose(plan)
    class Model:
        calls=0
        async def json(self,instruction,data,**kwargs):
            self.calls+=1
            context=expand_context(data)
            assert context['plan']['activities'][0]['start']==plan.activities[0].start.isoformat()
            assert '不得新增或修改' in instruction
            return raw
    model=Model()
    result=await Supervisor(model).write_roadbook(plan,[],{'status':'pass','issues':[]})
    assert model.calls==1 and result.activities[0].start==plan.activities[0].start
    assert result.summary==raw['summary']


def test_writer_failure_publishes_validated_schedule_without_prose(monkeypatch):
    from backend.app.errors import ExecutionError
    async def writer(*args):raise ExecutionError('NARRATIVE_FORMAT_INVALID','planner')
    monkeypatch.setattr(main.coordinator.supervisor,'write_roadbook',writer)
    with TestClient(main.app) as client:
        sid=client.post('/api/sessions').json()['id']
        created=client.post(f'/api/sessions/{sid}/runs',json={'requirements':REQ,'request_id':'writer-checkpoint'}).json()
        run=wait(client,created['id'])
        assert run['status']=='completed'
        assert run['plans'][-1]['status']=='estimated_draft'
        assert run['plans'][-1]['plan']['computation']['status'] in ('OPTIMAL','FEASIBLE')
        assert any(e['event_type']=='narrative.failed' for e in run['events'])
        assert any(e['event_type']=='report.ready' for e in run['events'])


@pytest.mark.asyncio
async def test_specialist_queries_use_the_shared_gateway_and_keep_all_responses(monkeypatch):
    from backend.app import adapters
    calls=[]
    @asynccontextmanager
    async def connect(config):
        class Session:
            async def call_tool(self,name,arguments):
                calls.append((name,arguments))
                return SimpleNamespace(isError=False,content=[],model_dump=lambda **k:{'content':[]})
        yield Session()
    monkeypatch.setattr(adapters,'connect',connect)
    selection={'service':'amap-official','name':'maps_geo','arguments':{'address':'地点','city':'北京'}}
    class Model:
        async def json(self,*args,**kwargs):return {'calls':[deepcopy(selection) for _ in range(4)]}
    config={'id':'amap-official','allowed_tools':['maps_geo'],'discovered':[{'name':'maps_geo','inputSchema':{'type':'object'}}]}
    runtime=PlanningRuntime(lambda *a,**k:None);token=current_runtime.set(runtime)
    try:
        evidence=await adapters.ToolGateway(Model())._execute({'capability':'spots','task_id':'spots','inputs':{},'tools':[config]},Requirements(**REQ),lambda *a,**k:None)
    finally:current_runtime.reset(token)
    assert len(calls)==1 and len(evidence.values['responses'])==4
    assert runtime.counts['tool_reuses']==3


@pytest.mark.asyncio
async def test_initial_generation_accepts_structure_without_premature_long_prose():
    from backend.app.planning_context import STRUCTURE_FIELDS
    req=Requirements(**REQ);full=fixture_plan(req,1,'normal').model_dump(mode='json')
    class Model:
        async def json(self,instruction,data,**kwargs):
            assert '当前仅执行结构规划阶段' in instruction
            return {key:full[key] for key in STRUCTURE_FIELDS}
    plan=await Supervisor(Model()).plan(req,[],1)
    assert plan.activities and plan.costs
    assert plan.daily_guides==[] and plan.packing_list==[]


def test_writer_context_retains_food_stay_weather_and_only_selected_transport():
    from backend.app.roadbook_narrative import narrative_sources
    from backend.tests.test_itinerary_policy import trip
    _,plan=trip();chosen=plan.rail_journeys[0].model_dump(mode='json');other=deepcopy(chosen);other['id']='other-train'
    sources=[{'id':'rail','values':{'railway':{'journeys':[chosen,other]}}},
             {'id':'hotels','values':{'responses':[{'tool':'maps_text_search','result':{'places':[{'name':'hotel1'},{'name':'hotel2'}]}}]}},
             {'id':'weather','values':{'responses':[{'tool':'maps_weather','result':{'forecasts':[]}}]}},
             {'id':'unused-route','values':{'tool':'maps_direction_walking','result':{}}}]
    before=deepcopy(sources);scoped=narrative_sources(plan,sources)
    assert scoped[0]['values']['railway']['journeys']==[chosen]
    assert scoped[1:]==sources[1:3]
    assert sources==before
