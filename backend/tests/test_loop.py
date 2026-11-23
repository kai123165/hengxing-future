from datetime import datetime,timedelta,timezone
import pytest
from fastapi.testclient import TestClient
from backend.app import main
from backend.app.contracts import Requirements,Task,Evidence
from backend.app.loop import guard_repair,fingerprint,strategy,reuse_queries,continue_plan,loop_record
from backend.app.validator import validate
from backend.app.store import Store,now
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ,wait


@pytest.mark.parametrize('change,code',[
    ('remove','REPAIR_COST_REMOVED'),('unknown','REPAIR_PRICE_UNKNOWN'),('lower','REPAIR_PRICE_UNSUPPORTED'),
    ('appointment','REPAIR_FIXED_CHANGED'),('required','REPAIR_REQUIRED_REMOVED'),('partial_unknown','REPAIR_PRICE_UNKNOWN'),('partial_remove','REPAIR_COST_REMOVED')])
def test_repair_cannot_fake_success(change,code):
    req=Requirements(**REQ);p=fixture_plan(req,1,'normal');p.activities[0].fixed_time=True;p.activities[1].optional=False
    if change.startswith('partial_'):p.costs.append(p.costs[0].model_copy(update={'id':'another-leg','label':'另一铁路车段'}))
    old=p.model_dump(mode='json');q=p.model_copy(deep=True)
    if change=='remove':q.costs=q.costs[1:]
    if change=='unknown':q.costs[0].unit_cents=None
    if change=='lower':q.costs[0].unit_cents=1
    if change=='appointment':q.activities[0].start+=timedelta(minutes=5)
    if change=='required':q.activities=q.activities[:1]+q.activities[2:]
    if change=='partial_unknown':q.costs[0].unit_cents=None
    if change=='partial_remove':q.costs=q.costs[1:]
    report=guard_repair(q,old,validate(q,req,[]))
    assert any(i['code']==code for i in report['issues']) and report['status']=='fail'
    if change=='unknown':
        cycle=loop_record(q,report,{'issues':[{'code':'BUDGET_EXCEEDED','status':'fail','detail':'超预算'}]},old,'重新核算')
        assert cycle['resolved']==0 and not cycle['budget_verified']


def test_alternative_item_is_allowed_but_filler_does_not_change_fingerprint():
    req=Requirements(**REQ);p=fixture_plan(req,1,'normal');old=p.model_dump(mode='json');q=p.model_copy(deep=True)
    q.summary='修改说明';q.activities[0].reason='只修改说明'
    assert fingerprint(p)==fingerprint(q)
    q.costs[1].label='另一住宿候选';q.costs[1].unit_cents-=1000;q.costs[1].evidence_ids=['alternative']
    ev=Evidence(id='alternative',source_type='real',provider='fixture',queried_at=now(),applicable_dates=[str(req.departure),str(req.returning)],values={'quoted_price_cents':q.costs[1].unit_cents})
    assert guard_repair(q,old,validate(q,req,[ev]))['status']!='fail'
    r={'issues':[{'code':'BUDGET_EXCEEDED','status':'fail','detail':'超预算'}]}
    assert strategy(r,[])[1]!=strategy(r,[{'strategy_family':'budget'}])[1]


def test_cache_freshness_permissions_ownership_and_provenance(tmp_path):
    db=Store(tmp_path/'reuse.db');req=Requirements(**REQ);p=fixture_plan(req,1,'normal')
    old={'id':'old','session_id':'s','requirements':req.model_dump(mode='json'),'tool_snapshot':[],'platform_snapshot':{}}
    run={**old,'id':'new','retry_context':{'source_run_id':'old','source_plan_id':'p'}}
    db.put('runs',old);db.put('plans',{'id':'p','run_id':'old','session_id':'s','plan':p.model_dump(mode='json')})
    evidence={'id':'e','run_id':'old','source_type':'real','queried_at':now(),'applicable_dates':[str(req.departure),str(req.returning)],'values':{'observations':'查询记录'},'provider':'fixture'}
    db.put('evidence',evidence);db.put('task_attempts',{'id':'old:weather:1','status':'succeeded','assignment':{'capability':'weather'},'result':{'id':'e'}})
    tasks=[Task(task_id='weather',capability='weather')]
    remaining,cached=reuse_queries(db,run,tasks,lambda *a,**k:None)
    assert not remaining and cached[0]['id']!='e' and cached[0]['reused_from']['evidence_id']=='e'
    assert db.get('evidence','e')['run_id']=='old'
    rebased=continue_plan(db.get('plans','p'),req,cached);assert rebased['requirements']==req.model_dump(mode='json')
    for bad in [dict(evidence,queried_at=(datetime.now(timezone.utc)-timedelta(minutes=11)).isoformat()),dict(evidence,values={'errors':['失败']}),dict(evidence,source_type='unknown'),dict(evidence,run_id='another'),dict(evidence,applicable_dates=[])]:
        db.put('evidence',bad);assert reuse_queries(db,run,tasks,lambda *a,**k:None)[0]==tasks
    db.put('evidence',evidence)
    assert reuse_queries(db,{**run,'tool_snapshot':[{'changed':True}]},tasks,lambda *a,**k:None)[0]==tasks
    assert reuse_queries(db,{**run,'session_id':'other'},tasks,lambda *a,**k:None)[0]==tasks
    db.db.close()


def test_budget_continuation_revalidates_original_without_another_model_call(monkeypatch):
    calls=[]
    async def plan(req,evidence,version,previous=None,diagnostic=None):
        calls.append(version);p=fixture_plan(req,version,'normal');p.summary='保留原动线';return p
    monkeypatch.setattr(main.coordinator.supervisor,'plan',plan)
    with TestClient(main.app) as c:
        sid=c.post('/api/sessions').json()['id'];run=c.post(f'/api/sessions/{sid}/runs',json={'requirements':{**REQ,'budget_cents':180000},'request_id':'continue-original'}).json();run=wait(c,run['id'])
        before=len(calls);assert run['status']=='completed' and run['selected_plan_id']
        session=c.get('/api/sessions/'+sid).json()
        selected=c.post('/api/sessions/'+sid+'/requirements',json={'values':{**REQ,'budget_cents':340000},'expected_message_id':session['messages'][-1]['id']}).json()
        response=c.post('/api/sessions/'+sid+'/runs',json={'requirements':selected['requirements'],'request_id':'card-continuation'})
        result=wait(c,response.json()['id']);assert result['status']=='completed' and len(calls)==before
        assert result['requirements']['budget_cents']==340000
        cycles=[e for e in result['events'] if e['event_type']=='repair.cycle_checked']
        assert cycles and cycles[0]['repair_record']['changes']==[]
        compact=c.get('/api/runs/'+result['id']+'?compact=true').json()
        assert any('repair_record' in e for e in compact['events'])
        assert result['plans'][0]['plan']['computation']['status'] in ('FEASIBLE','OPTIMAL')
        old=next(p for p in run['plans'] if p['id']==run['selected_plan_id'])
        assert [a['id'] for a in result['plans'][0]['plan']['activities']]==[a['id'] for a in old['plan']['activities']]


def test_cost_rollback_keeps_valid_edits_and_publishes_after_recalculation(monkeypatch):
    calls=[]
    async def plan(req,evidence,version,previous=None,diagnostic=None):
        calls.append(version)
        p=fixture_plan(req,version,'normal')
        if version>1:
            p.costs[1].label='已找到不同的住宿选择，房价待核实'
            p.costs[1].unit_cents-=1000
            p.costs[1].evidence_ids=[evidence[0]['id']]
            p.costs[1].quantity=1
            p.costs[-1].unit_cents=1
        return p

    monkeypatch.setattr(main.coordinator.supervisor,'plan',plan)
    with TestClient(main.app) as c:
        sid=c.post('/api/sessions').json()['id']
        created=c.post(f'/api/sessions/{sid}/runs',json={'requirements':{**REQ,'budget_cents':197000},'request_id':'recalculate-then-publish'}).json()
        run=wait(c,created['id'])
        assert run['status']=='completed' and calls==[1,2] and not run.get('question'),run.get('failure')
        assert any(e['event_type']=='repair.cost_recalculated' for e in run['events'])
        selected=run['plans'][0]
        assert selected['validation']['total_cents']==196000 and 'markdown' in selected
        assert selected['plan']['costs'][1]['quantity']==4 and selected['plan']['costs'][-1]['unit_cents']==12000


def test_worse_replan_does_not_hide_closest_valid_route_with_budget_warning(monkeypatch):
    async def plan(req,evidence,version,previous=None,diagnostic=None):
        p=fixture_plan(req,version,'normal')
        p.activities[1].optional=False
        if version>1:
            p.costs[1].unit_cents+=5000
            p.activities.pop(1)
        return p
    monkeypatch.setattr(main.coordinator.supervisor,'plan',plan)
    with TestClient(main.app) as c:
        sid=c.post('/api/sessions').json()['id']
        created=c.post(f'/api/sessions/{sid}/runs',json={'requirements':{**REQ,'budget_cents':190000},'request_id':'revert-worse-replan'}).json()
        run=wait(c,created['id'])
        assert run['status']=='completed' and not run.get('question')
        assert any(e['event_type']=='repair.rolled_back' for e in run['events'])
        selected=c.get('/api/plans/'+run['selected_plan_id']).json()
        assert selected['plan']['version']==1 and '预计超出 **¥100.00**' in selected['markdown']
        assert any(a['id']=='d0-1' for a in selected['plan']['activities'])
        chat=c.get(f'/api/sessions/{sid}').json()['messages'][-1]
        assert chat['kind']=='report' and '高 ¥100.00' in chat['text']
