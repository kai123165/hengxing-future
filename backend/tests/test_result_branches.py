import asyncio,copy,json
from datetime import timedelta
import pytest
from fastapi.testclient import TestClient
from backend.app import main
from backend.app.platform import WorkflowSpec,compile_workflow,validate_workflows
from backend.app.scheduler import Scheduler,Registry
from backend.app.contracts import Requirements
from backend.app.branching import evaluate
from backend.tests.conftest import CONFIG
from backend.tests.test_core import REQ,wait
from backend.tests.test_platform import database,local_app


def definition():
    task=lambda id:{'id':id,'kind':'task','capability':'spots','inputs':{'instruction':id}}
    return WorkflowSpec(id='result-test',name='执行结果条件',root={'id':'root','kind':'sequence','children':[
        {'id':'weather','capability':'weather'},
        {'id':'choice','kind':'condition','predicate':'result','source_task':'weather','result_path':'values.rain','operator':'eq','expected':True,
         'children':[task('indoor')],'otherwise':[task('outdoor')],'on_unknown':[task('uncertain')]},
        {'id':'finish','capability':'food'}]}).model_dump()


@pytest.mark.asyncio
@pytest.mark.parametrize('value,branch,chosen',[(True,'true','indoor'),(False,'false','outdoor'),(None,'unknown','uncertain'),('true','unknown','uncertain'),('failure','unknown','uncertain')])
async def test_runtime_branches_skip_tools_join_and_persist(value,branch,chosen):
    req=Requirements(**REQ);flow=definition();validate_workflows(flow,[flow]);tasks=compile_workflow(flow,[flow],req)
    calls=[];events=[];saved=[]
    class Engine:
        async def execute(self,a,*args):
            calls.append(a)
            if a['capability']=='weather' and value=='failure':raise ConnectionError('offline')
            return {'id':a['task_id'],'source_type':'real','values':{'rain':value},'provider':'test','queried_at':'2030-01-01T00:00:00Z'}
    gate=asyncio.Event();gate.set()
    result=await Scheduler(Engine(),Registry()).run(tasks,req,CONFIG,lambda *a,**k:events.append((a[0],k)),'run',gate,lambda:False,lambda *a:saved.append(a))
    assert len(calls)==(4 if value=='failure' else 3)
    assert calls[-2]['inputs']['instruction']==chosen
    assert all(v is not None for v in calls[-1]['dependency_results'].values())
    assert len(result)==3 and len([e for e in events if e[0]=='task.skipped'])==2
    decision=[e[1] for e in events if e[0]=='workflow.branch_decided'];assert len(decision)==1 and decision[0]['branch']==branch
    assert any(kind=='branch_decisions' and record['branch']==branch for kind,record in saved)


def test_result_reference_must_dominate_and_hidden_unknown_branch_is_validated():
    f=definition();f['root']['children'][1]['source_task']='finish'
    with pytest.raises(ValueError,match='前置任务'):validate_workflows(f,[f])
    f=definition();f['root']['children'][1]['on_unknown']=[]
    with pytest.raises(ValueError,match='三个分支'):validate_workflows(f,[f])
    f=definition();f['root']['children'][1]['on_unknown']=[{'id':'cycle','kind':'subflow','workflow_id':f['id']}]
    with pytest.raises(ValueError,match='循环'):validate_workflows(f,[f])
    f=definition();f['root']['children'][1]['result_path']='values.__class__[0]'
    with pytest.raises(ValueError,match='字段路径'):validate_workflows(f,[f])


def test_result_condition_inside_repeat_uses_its_own_iteration():
    f=definition();f['root']={'id':'repeat','kind':'repeat','times':2,'children':[f['root']]}
    validate_workflows(f,[f]);tasks=compile_workflow(f,[f],Requirements(**REQ))
    guards=[t.guards[0] for t in tasks if t.guards]
    assert len({g['condition_id'] for g in guards})==2
    assert all(g['condition_id'].split('__')[1]==g['source_task_id'].split('__')[1] for g in guards)


@pytest.mark.parametrize('op,expected,value,branch',[
    ('gt',2,3,'true'),('lte',2,3,'false'),('contains','a',['a'],'true'),('eq',True,1,'unknown'),('exists',None,None,'false')])
def test_typed_comparisons(op,expected,value,branch):
    result={'id':'e','source_type':'real','values':{'x':value}}
    assert evaluate({'path':'values.x','operator':op,'expected':expected},result,Requirements(**REQ))['branch']==branch


def test_weather_signal_is_unknown_for_missing_days_fields_or_wrong_city():
    req=Requirements(**REQ);guard={'path':'weather.high_risk','operator':'eq','expected':True}
    def result(weather='晴',complete=True,city=None,fields=True):
        rows=[{'date':str(req.departure+timedelta(days=i)),**({'dayweather':weather,'nightweather':'晴'} if fields else {})} for i in range((req.returning-req.departure).days+1 if complete else 1)]
        return {'id':'e','source_type':'real','values':{'responses':[{'tool':'maps_weather','result':{'structuredContent':{'city':city or req.destination,'forecasts':rows}}}]}}
    assert evaluate(guard,result(),req)['branch']=='false'
    assert evaluate(guard,result('暴雨',False),req)['branch']=='true'
    for value in [result(complete=False),result(fields=False),result(city='其他城市'),{'source_type':'unknown','values':{}}]:assert evaluate(guard,value,req)['branch']=='unknown'


def test_api_publishes_previews_and_runs_result_condition(monkeypatch,local_app):
    from backend.app.contracts import Evidence
    from backend.app.store import now,uid
    async def execute(a,req,emit):
        return Evidence(id=uid(),source_type='simulated',provider='test',queried_at=now(),values={'rain':True})
    monkeypatch.setattr(main.coordinator.scheduler.engine.gateway,'execute',execute)
    with TestClient(main.app) as c:
        state=c.get('/api/platform').json();settings=state['settings']
        flow=definition();flow['id']='result-api'
        assert c.post('/api/platform/workflows',json=flow).status_code==200
        preview=c.post('/api/platform/workflows/result-api/preview',json=REQ).json()
        assert preview['runtime_conditions'] and sum(bool(t['guards']) for t in preview['tasks'])==3
        body={k:v for k,v in settings.items() if k not in ('id','version')};body['workflow_id']=flow['id']
        assert c.put('/api/platform/settings',params={'expected_version':settings['version']},json=body).status_code==200
        try:
            sid=c.post('/api/sessions').json()['id'];run=c.post(f'/api/sessions/{sid}/runs',json={'requirements':REQ,'request_id':'result-api'}).json()
            run=wait(c,run['id']);assert run['status']=='completed'
            assert any(e['event_type']=='workflow.branch_decided' for e in run['events'])
            record=run['plans'][0];quality=c.get('/api/plans/'+record['id']+'/quality').json()['quality']
            assert quality['branches'][0]['branch']=='true' and quality['repair']['summary']['rounds']==0
        finally:
            latest=c.get('/api/platform').json()['settings'];body['workflow_id']=settings['workflow_id']
            c.put('/api/platform/settings',params={'expected_version':latest['version']},json=body)
