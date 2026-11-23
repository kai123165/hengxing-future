import pytest
from backend.app.contracts import Requirements
from backend.app.loop import loop_record,repair_summary
from backend.app.observations import counters,collect,snapshot
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ


def report(issues,total=100000):return {'issues':issues,'total_cents':total,'status':'fail' if any(i['status']=='fail' for i in issues) else 'unknown' if issues else 'pass'}
def issue(code,detail,status='fail'):return {'code':code,'detail':detail,'status':status}


def test_same_rule_moves_to_another_activity_is_both_resolution_and_regression():
    p=fixture_plan(Requirements(**REQ),2,'normal');old=p.model_dump(mode='json')
    cycle=loop_record(p,report([issue('TIME_OVERLAP',p.activities[1].id)]),report([issue('TIME_OVERLAP',p.activities[0].id)]),old,'调整时间')
    assert cycle['resolved']==1 and cycle['introduced']==1 and cycle['outcome']=='mixed'
    assert cycle['resolved_issues'][0]['detail']==p.activities[0].id


def test_same_subject_with_changed_amount_is_not_fixed_and_unknown_is_not_success():
    p=fixture_plan(Requirements(**REQ),2,'normal');old=p.model_dump(mode='json')
    prior=report([issue('BUDGET_EXCEEDED','已知费用 4000 元超出预算')])
    cycle=loop_record(p,report([issue('BUDGET_EXCEEDED','已知费用 3600 元超出预算')]),prior,old,'核算')
    assert cycle['resolved']==cycle['introduced']==0 and len(cycle['persisting_issues'])==1
    cycle=loop_record(p,report([issue('PRICE_UNKNOWN','房费缺失','unknown')]),prior,old,'未知金额')
    assert cycle['resolved']==0 and len(cycle['downgraded_issues'])==1


def test_unknown_transition_and_summary_compare_first_to_latest_without_double_counting():
    p=fixture_plan(Requirements(**REQ),1,'normal');old=p.model_dump(mode='json');a=issue('TIME_OVERLAP',p.activities[0].id)
    b=issue('TIME_OVERLAP',p.activities[1].id)
    first=loop_record(p,report([a]),None,None,'首版')
    second=loop_record(p,report([b]),report([a]),old,'调整')
    last=loop_record(p,report([a]),report([b]),old,'再调整')
    summary=repair_summary([first,second,last]);assert summary['resolved']==summary['introduced']==0 and summary['initial_failures']==summary['final_failures']==1
    unknown=loop_record(p,report([{**a,'status':'unknown'}]),report([a]),old,'降为未知')
    assert unknown['resolved']==0 and unknown['outcome']=='unverified'


def test_usage_only_reports_actual_provider_tokens_and_partial_failures():
    c=counters();collect(c,'model.started',{});collect(c,'model.started',{});collect(c,'tool.started',{})
    collect(c,'model.finished',{'usage':{'prompt_tokens':10,'completion_tokens':20,'total_tokens':30}})
    data=snapshot(c,1.235)
    assert data['model_calls']==2 and data['tool_calls']==1 and data['token_usage']['total_tokens']==30 and not data['token_usage_complete'] and data['cost_amount'] is None
    assert snapshot(counters(),0)['token_usage'] is None


def test_repeated_titles_do_not_hide_a_conflict_moving_to_another_day():
    p=fixture_plan(Requirements(**REQ),2,'normal');old=p.model_dump(mode='json')
    a,b=p.activities[1],p.activities[4];assert a.title==b.title
    cycle=loop_record(p,report([issue('WEATHER_ACTIVITY_CONFLICT',b.id+'（'+b.title+'）：暴雨')]),report([issue('WEATHER_ACTIVITY_CONFLICT',a.id+'（'+a.title+'）：暴雨')]),old,'换日期')
    assert cycle['resolved']==cycle['introduced']==1


def test_user_budget_change_is_not_reported_as_automatic_repair():
    req=Requirements(**REQ);p=fixture_plan(req,2,'normal');prior=report([issue('BUDGET_EXCEEDED','超预算')])
    prior['previous_requirements']={**req.model_dump(mode='json'),'budget_cents':100}
    cycle=loop_record(p,report([]),prior,p.model_dump(mode='json'),'按新预算复核')
    assert cycle['comparison_scope']=='requirements_changed' and cycle['resolved']==0


@pytest.mark.asyncio
async def test_actual_model_request_observer_counts_usage_and_failed_attempts(monkeypatch):
    import httpx
    from backend.app.adapters import CloudModel
    from backend.app.observations import model_observer
    events=[];original=httpx.AsyncClient
    async def handler(request):
        return httpx.Response(200,json={'choices':[{'message':{'content':'{"ok":true}'}}],'usage':{'prompt_tokens':8,'completion_tokens':2,'total_tokens':10}})
    monkeypatch.setattr(httpx,'AsyncClient',lambda **kw:original(transport=httpx.MockTransport(handler),**kw))
    token=model_observer.set(lambda kind,*a,**kw:events.append((kind,kw)))
    try:assert await CloudModel().json('test',{})=={'ok':True}
    finally:model_observer.reset(token)
    assert [kind for kind,payload in events]==['model.started','model.finished']
    assert events[-1][1]['usage']['total_tokens']==10
