from types import SimpleNamespace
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
        if version>=3:
            if previous or not recover:
                raise ExecutionError('PLAN_FORMAT_INVALID','planner',diagnostic={'format_errors':[{'field':'activity_additions.0.start','type':'datetime_parsing'}]})
            assert diagnostic['format_failures'][0]['format_errors'][0]['type']=='datetime_parsing'
        result=fixture_plan(req,version,'normal')
        if version<3:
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
        assert any(v==3 and not previous for v,previous,_ in calls)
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
