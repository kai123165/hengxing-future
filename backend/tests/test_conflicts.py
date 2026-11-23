import copy
import pytest
from fastapi.testclient import TestClient
from backend.app import main
from backend.app.conflicts import build_question,public_question
from backend.app.contracts import Requirements
from backend.app.validator import validate
from backend.app.store import uid,now
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ,wait

def problem(kind='schedule'):
    req=Requirements(**REQ);plan=fixture_plan(req,4,'conflict' if kind=='budget' else 'normal')
    if kind=='schedule':
        plan.activities[1].start=plan.activities[0].start
    if kind=='calculation':plan.costs[1].quantity=1
    if kind=='mixed':
        plan=fixture_plan(req,4,'conflict');plan.activities[1].start=plan.activities[0].start
    report=validate(plan,req,[])
    return req,plan,report

def seed(client,kind='schedule',resolved=False):
    req,plan,report=problem(kind);sid=client.post('/api/sessions').json()['id'];rid=uid();qid=uid()
    question={'id':qid,'requirement_version':req.version,'minimum_cents':report['total_cents'],'text':'三轮修复后仍存在硬冲突。原条件已保留。','diagnostic':report,'resolved':resolved}
    run={'id':rid,'session_id':sid,'request_id':uid(),'status':'completed' if resolved else 'waiting_user','mode':'live','requirements':req.model_dump(mode='json'),'question':question,'created_at':now(),'simple':False,'tool_snapshot':[]}
    main.store.put('runs',run)
    main.store.put('plans',{'id':uid(),'run_id':rid,'plan':plan.model_dump(mode='json'),'validation':report,'status':'rejected','session_id':sid})
    s=main.store.get('sessions',sid);s.update(run_id=rid,requirements=req.model_dump(mode='json'),requirement_version=req.version);main.store.put('sessions',s)
    main.store.message(sid,'assistant',question['text'],kind='negotiation',run_id=rid,question=question)
    return sid,run

def test_time_conflict_has_actual_activities_and_no_budget_action():
    req,plan,report=problem();q=build_question(report,plan,req)
    assert q['kind']=='schedule' and not q['can_adjust_budget']
    assert '海岸公共区域散步' in q['text'] and '重叠' in q['text'] and '09:00' in q['text']
    assert 'd0-1' not in q['text'] and '预算不足' not in q['text']
    assert not any(a['id']=='adjust_budget' for a in q['actions'])

def test_transfer_gap_names_both_activities_and_exact_missing_minutes():
    req,plan,_=problem();plan.activities[1].start=plan.activities[0].end
    plan.activities[1].fixed_time=True
    report=validate(plan,req,[]);q=build_question(report,plan,req)
    assert '缺少 50 分钟' in q['text'] and '接驳约需 30 分钟' in q['text'] and '缓冲 20 分钟' in q['text']

def test_cost_quantity_error_is_a_calculation_error_not_a_budget_request():
    req,plan,report=problem('calculation');q=build_question(report,plan,req)
    assert q['kind']=='calculation' and not q['can_adjust_budget']
    assert '独立客房' in q['text'] and '重新核算' in q['text']

def test_budget_is_identified_only_by_actual_excess_and_mixed_errors_remain_visible():
    req,plan,report=problem('mixed');q=build_question(report,plan,req)
    assert q['kind']=='mixed' and q['can_adjust_budget']
    assert {g['category'] for g in q['groups']}=={'budget','schedule'}
    assert '超出 ¥480.00' in q['text'] and '重叠' in q['text']
    assert '最低' not in q['text']

def test_unknown_prices_are_not_promoted_to_hard_budget_conflicts():
    req=Requirements(**REQ);plan=fixture_plan(req,1,'normal');plan.costs[1].unit_cents=None
    q=build_question(validate(plan,req,[]),plan,req)
    assert not q['can_adjust_budget'] and not q['conflicts']

def test_inflated_total_from_wrong_quantities_requires_recalculation_not_more_budget():
    req,plan,_=problem('calculation');plan.costs[1].quantity=100
    q=build_question(validate(plan,req,[]),plan,req)
    assert not q['can_adjust_budget']
    assert not any(a['id']=='adjust_budget' for a in q['actions'])
    assert '先重新核算' in q['text'] and '预算待核算' in q['text']

@pytest.mark.parametrize('kind',['schedule','calculation'])
def test_nonbudget_conflicts_reject_budget_acceptance_without_resolving(kind):
    with TestClient(main.app) as c:
        sid,run=seed(c,kind)
        result=c.post('/api/runs/'+run['id']+'/responses',json={'question_id':run['question']['id'],'requirement_version':1,'accept':True,'budget_cents':500000})
        assert result.status_code==409
        assert main.store.get('runs',run['id'])['status']=='waiting_user'
        assert main.store.get('sessions',sid)['requirements']['budget_cents']==REQ['budget_cents']

def test_lower_budget_cannot_be_accepted_as_a_fix_for_overspending():
    with TestClient(main.app) as c:
        sid,run=seed(c,'budget')
        result=c.post('/api/runs/'+run['id']+'/responses',json={'question_id':run['question']['id'],'requirement_version':1,'action':'adjust_budget','budget_cents':100000})
        assert result.status_code==422 and main.store.get('runs',run['id'])['status']=='waiting_user'
        assert main.store.get('sessions',sid)['requirements']['budget_cents']==REQ['budget_cents']

def test_retry_preserves_all_user_conditions_and_passes_previous_diagnostic(monkeypatch):
    seen=[]
    async def plan(req,evidence,version,previous=None,diagnostic=None):
        seen.append(diagnostic);return fixture_plan(req,version,'normal')
    monkeypatch.setattr(main.coordinator.supervisor,'plan',plan)
    with TestClient(main.app) as c:
        sid,old=seed(c)
        result=c.post('/api/runs/'+old['id']+'/responses',json={'question_id':old['question']['id'],'requirement_version':1,'action':'retry'})
        assert result.status_code==200,result.text
        new=wait(c,result.json()['id']);assert new['status']=='completed'
        for field in ('origin','destination','departure','returning','people','rooms','budget_cents','version'):assert new['requirements'][field]==old['requirements'][field]
        assert not seen  # Existing candidates can now be repaired without a model call.
        assert any(e['event_type']=='schedule.solved' for e in new['events'])

@pytest.mark.parametrize('resolved',[False,True])
def test_followup_explains_even_old_resolved_conflict_without_budget_recall(monkeypatch,resolved):
    async def wrong_router(*args,**kwargs):raise AssertionError('Direct conflict followup should not recall budget through the model')
    monkeypatch.setattr(main.model,'json',wrong_router)
    with TestClient(main.app) as c:
        sid,run=seed(c,resolved=resolved)
        original=copy.deepcopy(main.store.get('sessions',sid)['requirements'])
        response=c.post(f'/api/sessions/{sid}/messages',json={'text':'哪里冲突了'})
        assert response.status_code==200,response.text
        s=response.json();assert s['messages'][-1]['kind']=='conflict'
        assert '重叠' in s['messages'][-1]['text'] and '海岸公共区域散步' in s['messages'][-1]['text']
        assert '你在这段对话中记录的' not in s['messages'][-1]['text']
        assert s['requirements']==original
        assert '重叠' in c.get(f'/api/sessions/{sid}').json()['messages'][0]['text']
        assert c.get('/api/runs/'+run['id']+'?compact=true').json()['question']['kind']=='schedule'

def test_semantic_conflict_question_also_uses_diagnostic(monkeypatch):
    async def route(*args,**kwargs):return {'intent':'conflict_question'}
    monkeypatch.setattr(main.model,'json',route)
    with TestClient(main.app) as c:
        sid,_=seed(c)
        s=c.post(f'/api/sessions/{sid}/messages',json={'text':'帮我解释一下这份安排没过的地方'}).json()
        assert '重叠' in s['messages'][-1]['text'] and s['messages'][-1]['kind']=='conflict'
