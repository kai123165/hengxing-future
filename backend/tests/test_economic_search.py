import json
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient
from mcp.types import CallToolResult, TextContent

from backend.app import main
from backend.app.adapters import ToolGateway
from backend.app.budget import prepare_budget, budget_rank
from backend.app.contracts import Evidence, Requirements
from backend.app.hotel_data import price_references
from backend.app.places import lodging_alternative
from backend.app.railway import query_round_trip, recommended_rail_cost, evidence_rail, normalize
from backend.app.store import now, uid
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ, wait
from backend.tests.test_railway import train, result


CATALOG=[{'service':'railway-12306','name':name} for name in
         ('get-stations-code-in-city','get-tickets','get-interline-tickets')]


@pytest.mark.asyncio
async def test_economy_search_changes_expensive_onward_train_instead_of_repeating_feeder():
    req=Requirements(**REQ)
    calls=[]
    async def call(selection):
        calls.append(selection)
        name,args=selection['name'],selection['arguments']
        if name=='get-stations-code-in-city':return result([])
        day=args['date'];out=day==str(req.departure)
        origin,dest=(req.origin,req.destination) if out else (req.destination,req.origin)
        def row(code,start,end,a,b,amount,stock='有'):
            value=train(code,start,end,a,b,day,stock)
            value['prices'][0]['price']=amount
            return value
        first=row('G1','08:00','10:00',origin,'石家庄',65 if out else 248)
        second=row('G2','11:00','13:00','石家庄',dest,810 if out else 70)
        if out:
            second['prices']=[{'seat_name':'商务座','price':810,'num':'5'},
                              {'seat_name':'二等座','price':270,'num':'无'}]
        if name=='get-interline-tickets':return result([{'ticketList':[first,second]}])
        if (args['fromStation'],args['toStation'])==(origin,'石家庄'):return result([first])
        if (args['fromStation'],args['toStation'])==('石家庄',dest):
            if not out:return result([second])
            return result([second,
                row('D3','12:00','14:00','石家庄',dest,180),
                row('D4','10:10','12:10','石家庄',dest,1),  # unsafe transfer
                row('D5','13:00','15:00','石家庄',dest,2,'1')])  # insufficient stock
        return result([])
    evidence=await query_round_trip(req,CATALOG,call,economy=True,rail_budget_cents=120000)
    journeys,_=evidence_rail([evidence])
    selected=[j for j in journeys if j.recommended]
    assert [[s.train_code for s in j.segments] for j in selected]==[['G1','D3'],['G1','G2']]
    assert recommended_rail_cost(journeys,req.people).unit_cents==112600
    assert any(c['arguments'].get('limitedNum')==0 and c['arguments'].get('fromStation')=='石家庄'
               and 'earliestStartTime' not in c['arguments'] for c in calls)
    assert evidence.values['railway']['budget_search']['selected_cents']==112600


def test_preflight_leaves_money_for_daily_life_without_inventing_quotes():
    req=Requirements(**REQ);preflight=prepare_budget(req,[])
    allocation=preflight['allocation']
    assert allocation['rail_budget_cents']==120000
    assert sum(item['target_cents'] for item in allocation['items'])==80000
    assert all(cost['unit_cents'] is None for cost in preflight['necessary_costs'])
    assert allocation['kind']=='spending_targets_not_quotes'


@pytest.mark.parametrize('price_start,expected_calls,expected_priced',[(0,3,3),(3,6,3),(99,10,0)])
@pytest.mark.asyncio
async def test_hotel_comparison_limits_detail_queries_and_preserves_unknown_prices(
        monkeypatch,price_start,expected_calls,expected_priced):
    import backend.app.adapters as adapters
    calls=[]
    class Model:
        async def json(self,*args,**kwargs):
            return {'calls':[{'service':'amap-official','name':'maps_text_search',
                              'arguments':{'keywords':'经济酒店','city':'青岛'}}]}
    class Session:
        async def call_tool(self,name,arguments):
            calls.append((name,arguments))
            if name=='maps_text_search':
                payload={'pois':[{'id':f'p{i}','name':f'经济宾馆{i}','typecode':'100100'} for i in range(14)]}
            else:
                i=int(arguments['id'][1:])
                payload={'id':f'p{i}','name':f'经济宾馆{i}','type':'住宿服务;宾馆酒店','city':'青岛',
                         'location':f'120.{i+1},36.0','cost':'',
                         'lowest_price':str(100+i) if i>=price_start else ''}
            return CallToolResult(content=[TextContent(type='text',text=json.dumps(payload,ensure_ascii=False))])
    @asynccontextmanager
    async def connect(config):yield Session()
    monkeypatch.setattr(adapters,'connect',connect)
    tools={'id':'amap-official','allowed_tools':['maps_text_search','maps_search_detail'],'discovered':[
        {'name':name,'inputSchema':{'type':'object'}} for name in ('maps_text_search','maps_search_detail')]}
    evidence=await ToolGateway(Model()).execute({'capability':'hotel','tools':[tools],
        'task_id':'hotel','inputs':{}},Requirements(**REQ),lambda *a,**k:None)
    assert sum(name=='maps_search_detail' for name,args in calls)==expected_calls
    references=price_references([evidence])
    assert sum(row['lowest_price_cents'] is not None for row in references)==expected_priced
    # A POI starting price must not become a dated, available room quote.
    assert not prepare_budget(Requirements(**REQ),[evidence])['quotes']


@pytest.mark.asyncio
async def test_hotel_search_with_three_price_references_needs_no_detail_queries(monkeypatch):
    gateway=ToolGateway(None)
    async def unnecessary_call(*args):
        pytest.fail('Three priced hotel candidates already satisfy the comparison')
    monkeypatch.setattr(gateway,'call',unnecessary_call)
    responses=[{'service':'amap-official','tool':'maps_text_search','result':{'structuredContent':{
        'pois':[{'id':str(i),'name':'经济宾馆'+str(i),'lowest_price':'100'} for i in range(4)]}}}]
    catalog=[{'service':'amap-official','name':'maps_search_detail','inputSchema':{'type':'object'}}]
    await gateway.hotel_details(responses,[],catalog,[],lambda *a,**k:None)
    assert len(responses)==1


def test_unpriced_selected_hotel_is_replaced_by_poi_with_price_reference():
    req=Requirements(**REQ);plan=fixture_plan(req,1,'normal')
    plan.activities[1].title='入住空价宾馆';plan.activities[1].location='空价宾馆';plan.activities[1].city=req.destination
    payload={'structuredContent':[
        {'name':'空价宾馆','location':'120.1,36.0','city':req.destination,'typecode':'100100'},
        {'name':'有价宾馆','location':'120.11,36.0','city':req.destination,'typecode':'100100','lowest_price':'99'}]}
    ev=Evidence(id='hotels',source_type='real',provider='amap-official',queried_at=now(),
        values={'responses':[{'service':'amap-official','result':payload}]})
    plan.budget_preflight=prepare_budget(req,[ev])
    alternative=lodging_alternative(plan,[ev],plan.budget_preflight)
    assert alternative and alternative.base=='有价宾馆'
    report={'issues':[],'remaining_cents':100000,'total_cents':100000}
    assert budget_rank(alternative,report)<budget_rank(plan,report)


def test_verified_rail_over_budget_queries_alternatives_before_asking_and_skips_useless_model(monkeypatch):
    rail_calls=[]
    async def execute(assignment,req,emit):
        if assignment['capability']!='traffic':
            return Evidence(id=uid(),source_type='simulated',provider='fixture',queried_at=now(),values={})
        rail_calls.append(assignment['inputs'])
        evid=uid();journeys=[]
        for direction,day in [('outbound',str(req.departure)),('return',str(req.returning))]:
            row=train(day=day)
            row['prices']=[{'seat_name':'商务座','price':600,'num':'有'}]
            j=normalize([row],direction,day,evid,now())[0]
            j.recommended=True;j.segments[0].suggested_seat='商务座';journeys.append(j.model_dump(mode='json'))
        return Evidence(id=evid,source_type='real',provider='railway-12306',queried_at=now(),
            values={'railway':{'journeys':journeys,'notes':[],'budget_search':{'economy':bool(assignment['inputs'].get('budget_search'))}}})
    async def plan(*args,**kwargs):raise AssertionError('Do not regenerate scenery when real rail alone exceeds budget')
    monkeypatch.setattr(main.coordinator.scheduler.engine.gateway,'execute',execute)
    monkeypatch.setattr(main.coordinator.supervisor,'plan',plan)
    with TestClient(main.app) as client:
        sid=client.post('/api/sessions').json()['id']
        created=client.post(f'/api/sessions/{sid}/runs',json={'requirements':REQ,'request_id':'rail-blocked'}).json()
        run=wait(client,created['id'])
        assert run['status']=='waiting_user',run.get('failure')
        assert len(rail_calls)==2 and rail_calls[1]['budget_search']
        assert len(run['plans'])==1 and run['plans'][0]['status']=='budget_blocked'
        assert '单是车票' in run['question']['text'] and '商务座' in run['question']['text']
        assert '全程总价' in run['question']['text'] and run['question']['can_adjust_budget']


def test_mixed_failures_still_query_economic_candidates_before_second_plan(monkeypatch):
    from backend.app.validator import validate as real_validate
    calls=[]
    async def plan(req,evidence,version,previous=None,diagnostic=None):
        calls.append((version,len(evidence)))
        return fixture_plan(req,version,'normal')
    def validate(plan,*args,**kwargs):
        report=real_validate(plan,*args,**kwargs)
        report['status']='fail'
        report['issues'].append({'code':'SCHEDULE_DATA_MISSING','status':'fail','detail':'待核实接驳'})
        return report
    monkeypatch.setattr(main.coordinator.supervisor,'plan',plan)
    monkeypatch.setattr('backend.app.coordinator.validate',validate)
    with TestClient(main.app) as client:
        sid=client.post('/api/sessions').json()['id']
        created=client.post(f'/api/sessions/{sid}/runs',json={
            'requirements':{**REQ,'budget_cents':150000},'request_id':'mixed-budget'}).json()
        run=wait(client,created['id'])
        assert any(e['event_type']=='budget.alternatives_queried' for e in run['events'])
        assert calls[1][0]==2 and calls[1][1]>calls[0][1]
        comparisons=[e for e in run['events'] if e['event_type']=='budget.repair_compared']
        assert comparisons and comparisons[0]['payload']['necessary_costs_unchanged']


def test_budget_retry_refreshes_traffic_even_when_budget_is_unchanged(tmp_path):
    from backend.app.store import Store
    from backend.app.loop import reuse_queries,continue_plan
    from backend.app.contracts import Task
    store=Store(tmp_path/'budget-retry.sqlite3');req=Requirements(**REQ)
    plan=fixture_plan(req,1,'normal')
    old={'id':'old','session_id':'session','requirements':req.model_dump(mode='json'),
         'tool_snapshot':[],'platform_snapshot':{}}
    record={'id':'plan','run_id':'old','session_id':'session','plan':plan.model_dump(mode='json')}
    store.put('runs',old);store.put('plans',record)
    evidence={'id':'rail','run_id':'old','source_type':'real','provider':'railway-12306',
              'queried_at':now(),'applicable_dates':[str(req.departure),str(req.returning)],'values':{'prices':'snapshot'}}
    store.put('evidence',evidence)
    store.put('task_attempts',{'id':'old:traffic:1','status':'succeeded','assignment':{'capability':'traffic'},'result':{'id':'rail'}})
    run={**old,'id':'new','retry_context':{'source_run_id':'old','source_plan_id':'plan',
         'issues':[{'code':'BUDGET_EXCEEDED','status':'fail','detail':'超过预算'}]}}
    tasks=[Task(task_id='traffic',capability='traffic')]
    pending,cached=reuse_queries(store,run,tasks,lambda *a,**k:None)
    assert pending==tasks and not cached
    assert continue_plan({**record,'status':'budget_blocked'},req,[]) is None
    store.db.close()


@pytest.mark.asyncio
async def test_hotel_details_retry_rate_limit_once_then_continue_candidates(monkeypatch):
    from backend.app.errors import ExecutionError
    gateway=ToolGateway(None);calls=[];events=[]
    async def call(configs,selection,emit,domain):
        calls.append(selection['arguments']['id'])
        if len(calls)==1:raise ExecutionError('TOOL_RATE_LIMIT','hotel')
        return CallToolResult(content=[TextContent(type='text',text=json.dumps({
            'id':calls[-1],'name':'经济宾馆'+calls[-1],'type':'住宿服务','lowest_price':'100'}))])
    monkeypatch.setattr(gateway,'call',call)
    responses=[{'service':'amap-official','tool':'maps_text_search','result':{'structuredContent':{
        'pois':[{'id':str(i),'name':'经济宾馆'+str(i)} for i in range(4)]}}}]
    catalog=[{'service':'amap-official','name':'maps_search_detail','inputSchema':{'type':'object'}}]
    await gateway.hotel_details(responses,[],catalog,[],lambda *a,**k:events.append(a[0]))
    assert sorted(calls)==['0','0','1','2']
    assert 'hotel.query_backoff' in events
    assert len(responses)==4
