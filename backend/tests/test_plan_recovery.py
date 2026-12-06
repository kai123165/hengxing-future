from types import SimpleNamespace
import json
import pytest
from fastapi.testclient import TestClient
from backend.app import main,local_routes
from backend.app.contracts import Requirements
from backend.app.errors import ExecutionError
from backend.app.supervisor import Supervisor
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ,wait


@pytest.mark.parametrize('recover',[True,False])
def test_invalid_local_patch_falls_back_to_replan_and_keeps_real_diagnostic(monkeypatch,recover):
    calls=[]
    async def plan(req,evidence,version,previous=None,diagnostic=None):
        calls.append((version,previous is not None,diagnostic))
        if version>=2:
            if previous or not recover:
                raise ExecutionError('PLAN_FORMAT_INVALID','planner',diagnostic={'format_errors':[{'field':'activity_additions.0.start','type':'datetime_parsing'}]})
            assert diagnostic['format_failures'][0]['format_errors'][0]['type']=='datetime_parsing'
        result=fixture_plan(req,version,'normal')
        if version<2:
            result.activities[1].transfer_minutes=1500
            result.activities[1].optional=False
        if version==2:result.activities[2].title='第二轮调整用餐，仍需修复前面的重叠'
        return result
    monkeypatch.setattr(main.coordinator.supervisor,'plan',plan)
    with TestClient(main.app) as c:
        sid=c.post('/api/sessions').json()['id']
        run=c.post(f'/api/sessions/{sid}/runs',json={'requirements':REQ,'request_id':'recover-format'}).json()
        run=wait(c,run['id'])
        assert run['status']==('completed' if recover else 'failed')
        assert any(v==2 and not previous for v,previous,_ in calls)
        assert any(e['event_type']=='plan.format_rejected' for e in run['events'])
        if recover:
            assert any(e['event_type']=='report.ready' for e in run['events'])
        else:
            assert not run.get('question')
            assert run['failure']['code']=='PLAN_VALIDATION_FAILED'
            assert not any(p.get('markdown') for p in run['plans'])
            assert any(e['event_type']=='plan.repair_exhausted' for e in run['events'])
        assert run['requirements']['budget_cents']==REQ['budget_cents']


def test_external_model_auth_failure_is_not_retried_as_plan_format(monkeypatch):
    calls=[]
    async def plan(req,evidence,version,previous=None,diagnostic=None):
        calls.append(version)
        if version>1:raise RuntimeError('MODEL_HTTP_401')
        result=fixture_plan(req,version,'normal');result.activities[1].transfer_minutes=1500;result.activities[1].optional=False
        return result
    monkeypatch.setattr(main.coordinator.supervisor,'plan',plan)
    with TestClient(main.app) as c:
        sid=c.post('/api/sessions').json()['id']
        run=c.post(f'/api/sessions/{sid}/runs',json={'requirements':REQ,'request_id':'auth-not-format'}).json()
        run=wait(c,run['id'])
        assert run['status']=='failed' and run['failure']['code']=='MODEL_HTTP_401' and calls==[1,2]


@pytest.mark.asyncio
async def test_malformed_patch_is_corrected_with_schema_and_field_errors():
    req=Requirements(**REQ);old=fixture_plan(req,1,'normal').model_dump(mode='json')
    class Model:
        calls=0
        async def json(self,prompt,data,**kwargs):
            self.calls+=1
            assert 'Activity' in data['repair_schema']['$defs']
            if self.calls==1:return {'activity_updates':[{'title':'缺少编号'}]}
            assert data['format_errors'][0]['field']=='activity_updates.0.id'
            return {'activity_updates':[{'id':old['activities'][0]['id'],'title':'编号正确的活动'}], 'activity_additions':None,'sections':None}
    model=Model();plan=await Supervisor(model).plan(req,[],2,old,{'issues':[]})
    assert model.calls==2 and plan.activities[0].title=='编号正确的活动'


@pytest.mark.asyncio
async def test_format_failure_keeps_safe_diagnostics_for_recovery():
    req=Requirements(**REQ)
    class Model:
        async def json(self,*args,**kwargs):return {'activity_additions':[{'id':'incomplete'}]}
    with pytest.raises(ExecutionError) as error:
        await Supervisor(Model()).plan(req,[],2,fixture_plan(req,1,'normal').model_dump(mode='json'))
    assert error.value.code=='PLAN_FORMAT_INVALID'
    assert any(e['field']=='activity_additions.0.start' for e in error.value.diagnostic['format_errors'])
    assert all(set(e)=={'field','type'} for e in error.value.diagnostic['format_errors'])


def test_route_geocoding_requires_specific_matching_city_location():
    point={'city':'邯郸市','level':'兴趣点','location':'114.522902,36.610055'}
    road={**point,'level':'道路','location':'114.609752,36.691503'}
    assert local_routes.geocode_point({'results':[point,road]},'邯郸')==point['location']
    assert local_routes.geocode_point({'results':[road]},'邯郸') is None
    assert local_routes.geocode_point({'results':[{**point,'city':'保定市'}]},'邯郸') is None
    assert local_routes.geocode_point({'results':[point,{**point,'location':'114.52,36.62'}]},'邯郸') is None


@pytest.mark.asyncio
async def test_duplicate_landmark_names_prefer_the_venue_poi_over_road_and_metro():
    from mcp.types import CallToolResult,TextContent
    class Gateway:
        calls=[]
        async def call(self,configs,call,emit,domain):
            self.calls.append((call['name'],call['arguments']))
            if call['name']=='maps_geo':
                payload={'results':[{'province':'河南省','city':'郑州市','district':'二七区',
                    'adcode':'410103','level':'道路','location':'113.665845,34.753020'}]}
            elif call['name']=='maps_text_search':
                payload={'pois':[{'id':'road','name':'二七广场','typecode':'190700'},
                    {'id':'square','name':'二七广场','typecode':'110105'},
                    {'id':'metro','name':'二七广场(地铁站)','typecode':'150500'}]}
            else:
                payload={'id':'square','name':'二七广场','cityname':'郑州市','location':'113.665800,34.753000'}
            return CallToolResult(content=[TextContent(type='text',text=json.dumps(payload))])
    names=['maps_geo','maps_text_search','maps_search_detail']
    configs=[{'id':'amap-official','allowed_tools':names,'discovered':[
        {'name':name,'inputSchema':{'type':'object'}} for name in names]}]
    gateway=Gateway()
    client=local_routes.RouteQueries(fixture_plan(Requirements(**REQ),1,'normal'),configs,gateway,lambda *a,**k:None,{})
    assert await client.point('郑州','二七广场')=='113.665800,34.753000'
    assert [args for name,args in gateway.calls if name=='maps_search_detail']==[{'id':'square'}]


@pytest.mark.asyncio
async def test_same_named_venues_with_different_details_stay_unresolved():
    from mcp.types import CallToolResult,TextContent
    class Gateway:
        async def call(self,configs,call,emit,domain):
            if call['name']=='maps_geo':payload={'results':[]}
            elif call['name']=='maps_text_search':
                payload={'pois':[{'id':'a','name':'二七广场','typecode':'110105'},
                    {'id':'b','name':'二七广场','typecode':'110200'}]}
            elif call['arguments']['id']=='a':
                payload={'id':'a','name':'二七广场','cityname':'郑州市','location':'113.1,34.1'}
            else:
                payload={'id':'b','name':'二七广场','cityname':'郑州市','location':'113.2,34.2'}
            return CallToolResult(content=[TextContent(type='text',text=json.dumps(payload))])
    names=['maps_geo','maps_text_search','maps_search_detail']
    configs=[{'id':'amap-official','allowed_tools':names,'discovered':[
        {'name':name,'inputSchema':{'type':'object'}} for name in names]}]
    client=local_routes.RouteQueries(fixture_plan(Requirements(**REQ),1,'normal'),configs,Gateway(),lambda *a,**k:None,{})
    assert await client.point('郑州','二七广场') is None


@pytest.mark.asyncio
async def test_travel_matrix_drops_unresolved_endpoints_before_spending_the_pair_budget(monkeypatch):
    from datetime import datetime
    from mcp.types import CallToolResult,TextContent
    from backend.app.contracts import Activity
    req=Requirements(**REQ);plan=fixture_plan(req,1,'normal')
    day=str(req.departure)
    def visit(index,name,hour):
        return Activity(id=f'V{index}',title=f'{name}游览',reason='就近游览',location=name,city='邯郸',
            start=datetime.fromisoformat(f'{day}T{hour:02d}:00:00+08:00'),
            end=datetime.fromisoformat(f'{day}T{hour+1:02d}:00:00+08:00'))
    plan.activities=[visit(1,'丛台公园',9),visit(2,'博物馆',11),visit(3,'二七广场',13),visit(4,'滏阳公园',15)]
    plan.time_skeleton={}
    class Gateway:
        calls=[]
        async def call(self,configs,call,emit,domain):
            self.calls.append((call['name'],call['arguments']))
            name=call['name']
            if name=='maps_geo':
                if call['arguments']['address']=='二七广场':
                    payload={'results':[{'city':'邯郸市','level':'道路','location':'114.49,36.60'}]}
                else:
                    payload={'results':[{'city':'邯郸市','level':'兴趣点','location':'114.50,36.60'}]}
            elif name=='maps_text_search':
                payload={'pois':[{'id':'road','name':'二七广场','typecode':'190700'},
                                 {'id':'metro','name':'二七广场(地铁站)','typecode':'150500'}]}
            elif name=='maps_search_detail':
                payload={'id':call['arguments']['id'],'name':'二七广场','cityname':'邯郸市'}
            else:
                payload={'route':{'paths':[{'duration':'600'}]}}
            return CallToolResult(content=[TextContent(type='text',text=json.dumps(payload))])
    names=['maps_geo','maps_text_search','maps_search_detail','maps_direction_driving','maps_direction_transit_integrated','maps_direction_walking']
    configs=[{'id':'amap-official','allowed_tools':names,'discovered':[
        {'name':name,'inputSchema':{'type':'object'}} for name in names]}]
    gateway=Gateway();events=[]
    arcs,_=await local_routes.travel_matrix(plan,configs,gateway,lambda *a,**k:events.append((a,k)),{})
    touched={arc.from_id for arc in arcs}|{arc.to_id for arc in arcs}
    assert 'V3' not in touched and {'V1','V2','V4'}<=touched
    assert all('二七广场' not in (arc.origin,arc.destination) for arc in arcs)
    completed=next(kw for a,kw in events if a[0]=='schedule.matrix_completed')
    assert completed.get('skipped_unresolved',0)>0 and completed['verified_pairs']>0


@pytest.mark.asyncio
async def test_travel_matrix_keeps_the_planned_chain_within_a_small_pair_budget(monkeypatch):
    from datetime import datetime
    from mcp.types import CallToolResult,TextContent
    from backend.app.contracts import Activity
    req=Requirements(**REQ);plan=fixture_plan(req,1,'normal');day=str(req.departure)
    stops=[('丛台公园',9),('博物馆',10),('滏阳公园',11),('广府古城',12),('回车巷',13),('学步桥',14)]
    plan.activities=[Activity(id=f'B{i}',title=f'{name}游览',reason='就近游览',location=name,city='邯郸',
        start=datetime.fromisoformat(f'{day}T{hour:02d}:00:00+08:00'),
        end=datetime.fromisoformat(f'{day}T{hour+1:02d}:00:00+08:00')) for i,(name,hour) in enumerate(stops)]
    plan.time_skeleton={}
    class Gateway:
        calls=[]
        async def call(self,configs,call,emit,domain):
            self.calls.append(call['name'])
            if call['name']=='maps_geo':
                name=call['arguments']['address'];point=f'114.5{stops.index(next(s for s in stops if s[0]==name))+1},36.6'
                payload={'results':[{'city':'邯郸市','level':'兴趣点','location':point}]}
            else:
                payload={'route':{'paths':[{'duration':'600'}]}}
            return CallToolResult(content=[TextContent(type='text',text=json.dumps(payload))])
    names=['maps_geo','maps_direction_driving','maps_direction_transit_integrated','maps_direction_walking']
    configs=[{'id':'amap-official','allowed_tools':names,'discovered':[
        {'name':name,'inputSchema':{'type':'object'}} for name in names]}]
    arcs,_=await local_routes.travel_matrix(plan,configs,Gateway(),lambda *a,**k:None,{},max_pairs=5)
    keys={(arc.from_id,arc.to_id) for arc in arcs}
    assert ('B0','B1') in keys and ('B1','B2') in keys and ('B2','B3') in keys
    assert all(len(key)==2 for key in keys)


@pytest.mark.asyncio
async def test_route_query_retries_transient_rate_limit(monkeypatch):
    from mcp.types import CallToolResult,TextContent
    async def no_sleep(*args,**kwargs):pass
    monkeypatch.setattr(local_routes.asyncio,'sleep',no_sleep)
    class Gateway:
        attempts=0
        async def call(self,configs,call,emit,domain):
            self.attempts+=1
            if self.attempts==1:raise ExecutionError('TOOL_RATE_LIMIT')
            return CallToolResult(content=[TextContent(type='text',text=json.dumps({'route':{'paths':[{'duration':'600'}]}}))])
    names=['maps_direction_driving']
    configs=[{'id':'amap-official','allowed_tools':names,'discovered':[{'name':name,'inputSchema':{'type':'object'}} for name in names]}]
    gateway=Gateway()
    client=local_routes.RouteQueries(fixture_plan(Requirements(**REQ),1,'normal'),configs,gateway,lambda *a,**k:None,{})
    value,evidence=await client.query('maps_direction_driving',{'origin':'114.50,36.60','destination':'114.51,36.61'})
    assert gateway.attempts==2 and evidence is not None and local_routes.route_minutes(value)==10


@pytest.mark.asyncio
async def test_ambiguous_road_does_not_preserve_previous_wrong_real_transfer(monkeypatch):
    req=Requirements(**REQ);plan=fixture_plan(req,1,'normal');plan.activities=plan.activities[:2]
    plan.activities[0].location='博物馆';plan.activities[1].location='人民路周边餐饮'
    plan.activities[1].transfer_minutes=197;plan.activities[1].transfer_reliability='real'
    monkeypatch.setattr(local_routes,'tool_catalog',lambda *args:[{'name':name,'service':'amap-official'} for name in ('maps_geo','maps_direction_driving')])
    monkeypatch.setattr(local_routes,'validate_calls',lambda *args:None)
    calls=[]
    class Gateway:
        async def call(self,configs,call,emit,node):
            calls.append(call)
            assert call['name']=='maps_geo'
            data={'results':[{'city':req.destination+'市','level':'兴趣点' if call['arguments']['address']=='博物馆' else '道路','location':'114.522902,36.610055'}]}
            return SimpleNamespace(structuredContent=data,model_dump=lambda **kwargs:{'structuredContent':data})
    await local_routes.enrich(plan,[],Gateway(),lambda *args,**kwargs:None,{})
    assert len(calls)==2 and plan.activities[1].transfer_minutes is None
    assert plan.activities[1].transfer_reliability=='unknown' and '地点匹配不明确' in plan.activities[1].transportation
    assert any('人民路周边餐饮' in note for note in plan.unknowns)
