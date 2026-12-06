import json
from datetime import timedelta
from types import SimpleNamespace
import pytest
from backend.app.contracts import Requirements, Evidence
from backend.app.railway import normalize, stations, safe_journey, query_round_trip,payload
from backend.app.validator import validate
from backend.app.report import render
from backend.tests.fixtures import fixture_plan

DAY='2026-11-15'
STAMP='2026-11-14T05:00:00+00:00'
REQ=dict(origin='保定',destination='青岛',departure=DAY,returning='2026-11-17',people=2,rooms=2,budget_cents=800000)

def train(code='G123',start='08:00',end='10:00',origin='保定东',dest='青岛北',day=DAY,stock='有'):
    return dict(start_train_code=code,from_station=origin,to_station=dest,start_date=day,arrive_date=day,start_time=start,arrive_time=end,lishi='02:00',prices=[{'seat_name':'二等座','price':123.5,'num':stock}])

def result(rows):
    return SimpleNamespace(content=[SimpleNamespace(type='text',text=json.dumps(rows,ensure_ascii=False))],structuredContent=None,model_dump=lambda **kw:{'content':[{'type':'text','text':json.dumps(rows,ensure_ascii=False)}]})


@pytest.mark.asyncio
async def test_two_options_are_retained_after_comparing_all_returned_fares():
    async def call(query):
        args=query['arguments']
        rows=[]
        for code,price in [('G901',800),('G902',400),('G903',100)]:
            row=train(code,origin=args['fromStation'],dest=args['toStation'],day=args['date'])
            row['prices'][0]['price']=price
            rows.append(row)
        return result(rows)
    evidence=await query_round_trip(Requirements(**REQ),[{'service':'railway-12306','name':'get-tickets'}],call)
    journeys=evidence.values['railway']['journeys']
    for direction in ('outbound','return'):
        options=[j for j in journeys if j['direction']==direction]
        assert len(options)==2
        assert options[0]['recommended'] and options[0]['segments'][0]['train_code']=='G903'
        assert options[1]['segments'][0]['train_code']=='G902'
    assert all(len(json.loads(row['result']['content'][0]['text']))==3 for row in evidence.values['responses'])


def test_legacy_reports_and_model_context_keep_recommendation_and_complete_transfer():
    from backend.app.report import rail_sections,refresh_rail_sections
    from backend.app.planning_context import rail_context
    plan=fixture_plan(Requirements(**REQ),1,'normal')
    for direction,day in [('outbound',DAY),('return','2026-11-17')]:
        transfer=normalize([{'ticketList':[train('G801',dest='石家庄',day=day),
            train('G802','11:00','13:00',origin='石家庄',day=day)]}],direction,day,'legacy',STAMP,0)[0]
        third=normalize([train('G899',day=day)],direction,day,'legacy',STAMP,1)[0]
        recommended=normalize([train('G900',day=day)],direction,day,'legacy',STAMP,2)[0]
        recommended.recommended=True
        plan.rail_journeys.extend([transfer,third,recommended])
    text='\n\n'.join(rail_sections(plan))
    assert '备选 3' not in text and 'G899' not in text
    assert text.count('建议班次 · 第1段')==2
    assert text.count('备选 2 · 第1段')==2 and text.count('备选 2 · 第2段')==2
    context=rail_context({'journeys':[j.model_dump(mode='json') for j in plan.rail_journeys]})
    assert len(context['journeys'])==4 and context['omitted_alternatives']==2
    assert all('G899' not in str(j) for j in context['journeys'])
    prefix='# 原有行程与费用\n\n住宿价格待核实。\n\n'
    suffix='### 订票与接驳核对\n\n保留接驳提醒。\n\n## 五、餐饮\n\n原有餐饮。'
    old=prefix+'### 去程具体车次\n\n旧备选 3\n\n### 返程具体车次\n\n旧备选 3\n\n'+suffix
    updated=refresh_rail_sections(old,plan)
    assert updated.startswith(prefix) and updated.endswith(suffix) and '备选 3' not in updated
    assert '备选 2 · 第2段' in updated

def test_exact_timetable_price_and_inventory_are_preserved():
    j=normalize([train()], 'outbound', DAY, 'ev', STAMP)[0]
    s=j.segments[0]
    assert s.train_code=='G123' and s.departure.hour==8 and s.arrival.hour==10
    assert s.seats[0].price_cents==12350 and s.seats[0].availability=='有'
    assert safe_journey(j,2)
    assert not safe_journey(normalize([train(stock='1')],'outbound',DAY,'e',STAMP)[0],2)
    assert not safe_journey(normalize([train(stock='候补')],'outbound',DAY,'e',STAMP)[0],2)

def test_reject_wrong_date_and_inconsistent_duration():
    assert not normalize([train(day='2026-11-16')],'outbound',DAY,'e',STAMP)
    row=train();row['arrive_time']='09:00'
    assert not normalize([row],'outbound',DAY,'e',STAMP)

def test_each_transfer_segment_and_margin_are_checked():
    a=train(dest='石家庄');b=train('G456','10:20','12:20',origin='石家庄')
    j=normalize([{'ticketList':[a,b]}],'outbound',DAY,'e',STAMP)[0]
    assert len(j.segments)==2 and '20 分钟' in j.transfer_note and not safe_journey(j,2)
    b['start_time']='11:00';b['arrive_time']='13:00'
    assert safe_journey(normalize([{'ticketList':[a,b]}],'outbound',DAY,'e',STAMP)[0],2)
    b['from_station']='正定机场'
    assert not safe_journey(normalize([{'ticketList':[a,b]}],'outbound',DAY,'e',STAMP)[0],2)


@pytest.mark.asyncio
async def test_round_trip_compares_total_fares_before_selecting_trains():
    calls = []
    async def call(query):
        name, args = query['name'], query['arguments']
        if name == 'get-stations-code-in-city':
            return result([])
        calls.append(name)
        day, origin, destination = args['date'], args['fromStation'], args['toStation']

        def fare(code, start, end, price, *, start_station=origin, end_station=destination, stock='有'):
            row = train(code, start, end, start_station, end_station, day, stock=stock)
            row['prices'][0]['price'] = price
            return row

        if name == 'get-tickets':
            return result([fare('G71', '08:00', '10:00', 1206), fare('G72', '09:00', '11:00', 600),
                           fare('G73', '07:00', '09:00', 12, stock='1')])
        return result([
            {'ticketList': [fare('D01', '08:00', '10:00', 15, end_station='石家庄'),
                            fare('D02', '10:10', '12:10', 15, start_station='石家庄')]},
            {'ticketList': [fare('D03', '08:00', '10:00', 100, end_station='石家庄'),
                            fare('D04', '11:00', '13:00', 150, start_station='石家庄')]},
        ])

    catalog = [{'service': 'railway-12306', 'name': name} for name in ('get-tickets', 'get-interline-tickets')]
    req = Requirements(**{**REQ, 'budget_cents': 300000})
    evidence = await query_round_trip(req, catalog, call)
    preferred = [j for j in evidence.values['railway']['journeys'] if j['recommended']]
    assert [[leg['train_code'] for leg in j['segments']] for j in preferred] == [['G72'], ['G72']]
    assert 'get-interline-tickets' not in calls

    constrained = await query_round_trip(req.model_copy(update={'budget_cents': 200000}), catalog, call)
    preferred = [j for j in constrained.values['railway']['journeys'] if j['recommended']]
    assert [[leg['train_code'] for leg in j['segments']] for j in preferred] == [['D03', 'D04'], ['D03', 'D04']]
    assert sum(s['seats'][0]['price_cents'] * req.people for j in preferred for s in j['segments']) == 100000
    assert any('最低价直达' in note for note in constrained.values['railway']['notes'])

def test_city_inventory_does_not_send_people_to_distant_county():
    rows=[{'station_name':s} for s in ('保定东','保定','雄安','涿州东')]
    assert stations(rows,'保定')==['保定东','保定']


def test_provider_no_transfer_result_is_empty_but_other_error_text_is_not():
    def message(text):return SimpleNamespace(structuredContent=None,content=[SimpleNamespace(type='text',text=text)])
    assert payload(message('很抱歉，未查到相关的列车余票。(没有查询到中转方案)'))==[]
    assert payload(message('很抱歉，未查到相关的列车余票。(请求被拒绝)')) is None


@pytest.mark.asyncio
@pytest.mark.parametrize('explicit_middle_result',[True,False])
async def test_reverse_connection_discovers_missing_outbound_and_joins_on_actual_arrival_day(explicit_middle_result):
    calls=[]
    req=Requirements(**REQ)
    next_day=(req.departure+timedelta(days=1)).isoformat()
    feeder=train('D15','17:00','14:18',origin=req.origin,dest='石家庄',day=str(req.departure))
    feeder.update(arrive_date=next_day,lishi='21:18')
    onward=train('C5796','15:45','17:42',origin='石家庄',dest=req.destination,day=next_day)
    onward['lishi']='01:57'
    back=[train('G801',origin=req.destination,dest='石家庄',day=str(req.returning)),
          train('G802','11:00','13:00',origin='石家庄',dest=req.origin,day=str(req.returning))]
    async def call(query):
        calls.append(query);args=query['arguments']
        if query['name']=='get-interline-tickets':
            if args['date']==str(req.returning):return result([{'ticketList':back}])
            if args.get('middleStation')=='石家庄' and explicit_middle_result:return result([{'ticketList':[feeder,onward]}])
            return result([])
        if args['fromStation']==req.origin and args['toStation']=='石家庄' and args['date']==str(req.departure):return result([feeder])
        if args['fromStation']=='石家庄' and args['toStation']==req.destination and args['date']==next_day:return result([onward])
        return result([])
    catalog=[{'service':'railway-12306','name':name} for name in ('get-tickets','get-interline-tickets')]
    evidence=await query_round_trip(req,catalog,call,economy=True)
    chosen={j['direction']:j for j in evidence.values['railway']['journeys'] if j['recommended']}
    assert set(chosen)=={'outbound','return'}
    assert [s['train_code'] for s in chosen['outbound']['segments']]==['D15','C5796']
    assert chosen['outbound']['segments'][0]['departure'].startswith(str(req.departure))
    assert chosen['outbound']['segments'][1]['departure'].startswith(next_day)
    assert any(c['arguments'].get('middleStation')=='石家庄' for c in calls)
    assert any(c['name']=='get-tickets' and c['arguments']['date']==next_day for c in calls)
    assert not evidence.values['errors']
    assert all(sum(j['direction']==direction for j in evidence.values['railway']['journeys'])<=2 for direction in chosen)


@pytest.mark.asyncio
async def test_transfer_search_reaches_stations_after_the_old_pair_limit_without_repeating_empty_pairs():
    calls=[]
    async def call(query):
        name,args=query['name'],query['arguments']
        if name=='get-stations-code-in-city':
            names=['保定北','保定东','保定','保定南','保定西'] if args['city']=='保定' else ['青岛北']
            return result([{'station_name':name} for name in names])
        if name=='get-tickets':return result([])
        calls.append((args['date'],args['fromStation'],args['toStation']))
        going=args['date']==REQ['departure']
        if (args['fromStation'] if going else args['toStation'])!='保定西':
            return SimpleNamespace(structuredContent=None,content=[SimpleNamespace(type='text',text='很抱歉，未查到相关的列车余票。(没有查询到中转方案)')],
                model_dump=lambda **kw:{'content':[{'type':'text','text':'很抱歉，未查到相关的列车余票。(没有查询到中转方案)'}]})
        first=train('G801',origin=args['fromStation'],dest='石家庄',day=args['date'])
        second=train('G802','11:00','13:00',origin='石家庄',dest=args['toStation'],day=args['date'])
        return result([{'ticketList':[first,second]}])
    names=['get-stations-code-in-city','get-tickets','get-interline-tickets']
    evidence=await query_round_trip(Requirements(**REQ),[{'service':'railway-12306','name':name} for name in names],call,economy=True)
    selected=[j for j in evidence.values['railway']['journeys'] if j['recommended']]
    assert {j['direction'] for j in selected}=={'outbound','return'}
    assert all('保定西' in (j['segments'][0]['from_station'],j['segments'][-1]['to_station']) for j in selected)
    assert not evidence.values['errors']
    assert all(calls.count(key)==1 for key in calls if '保定西' not in key)


@pytest.mark.asyncio
@pytest.mark.parametrize('missing',['outbound','return','both'])
@pytest.mark.parametrize('economy',[False,True])
async def test_incomplete_round_trip_keeps_query_results_without_reusing_another_directions_recommendation(missing,economy):
    async def call(query):
        args=query['arguments']
        direction='outbound' if args['date']==REQ['departure'] else 'return'
        if missing in (direction,'both'):return result([])
        row=train(day=args['date'],origin=args['fromStation'],dest=args['toStation'])
        row['prices'][0]['price']=9999
        return result([row])
    evidence=await query_round_trip(Requirements(**REQ),[{'service':'railway-12306','name':'get-tickets'}],call,economy=economy)
    railway=evidence.values['railway']
    assert len(railway['queries'])==2 and evidence.values['responses']
    assert not any(j['recommended'] for j in railway['journeys'])
    assert {j['direction'] for j in railway['journeys']}==({'return' if missing=='outbound' else 'outbound'} if missing!='both' else set())
    assert not any('所选中转比' in note for note in railway['notes'])

@pytest.mark.asyncio
async def test_unknown_rail_station_is_reported_as_a_location_error():
    from mcp.types import CallToolResult, TextContent
    from backend.app.adapters import check_tool_result
    from backend.app.errors import ExecutionError, describe

    async def call(query):
        check_tool_result(CallToolResult(content=[TextContent(
            type='text',text='Error: Station not found. FromStationResult: BDP, ToStationResult: null.')]))

    catalog=[{'service':'railway-12306','name':'get-tickets'}]
    with pytest.raises(ExecutionError) as exc:
        await query_round_trip(Requirements(**{**REQ,'destination':'未知站'}),catalog,call)
    failure=describe(exc.value)
    assert failure['code']=='RAIL_STATION_NOT_FOUND'
    assert failure['tool']=='get-tickets'
    assert '具体城市或车站' in failure['message']


@pytest.mark.asyncio
async def test_both_directions_station_expansion_and_interline_fallback():
    calls=[]
    async def call(c):
        calls.append(c);args=c['arguments']
        if c['name']=='get-stations-code-in-city':
            return result([{'station_name':args['city']},{'station_name':args['city']+('东' if args['city']=='保定' else '北')}])
        if c['name']=='get-tickets':return result([])
        day=args['date'];a=train(dest='石家庄',day=day);b=train('G456','11:00','13:00',origin='石家庄',day=day)
        if day=='2026-11-17':a['from_station']='青岛北';b['to_station']='保定东'
        return result([{'ticketList':[a,b]}])
    catalog=[{'service':'railway-12306','name':n} for n in ('get-stations-code-in-city','get-tickets','get-interline-tickets')]
    e=await query_round_trip(Requirements(**REQ),catalog,call)
    rail=e.values['railway']
    assert {q['date'] for q in rail['queries']}=={DAY,'2026-11-17'}
    assert any(c['arguments'].get('fromStation')=='保定东' for c in calls)
    assert len([j for j in rail['journeys'] if j['recommended']])==2
    assert all(len(j['segments'])==2 for j in rail['journeys'])
    assert e.applicable_dates==[DAY,'2026-11-17']

@pytest.mark.asyncio
async def test_empty_results_remain_unknown_not_fake_timetable():
    async def call(c):return result([])
    catalog=[{'service':'railway-12306','name':n} for n in ('get-tickets','get-interline-tickets')]
    e=await query_round_trip(Requirements(**REQ),catalog,call)
    assert not e.values['railway']['journeys']
    assert any('空结果不等于当天无车' in n for n in e.values['railway']['notes'])

@pytest.mark.asyncio
async def test_widen_tight_transfer_with_queried_earlier_feeder():
    async def call(c):
        args=c['arguments'];day=args.get('date',DAY)
        if c['name']=='get-stations-code-in-city':return result([])
        if c['name']=='get-interline-tickets':
            return result([{'ticketList':[train(dest='石家庄',day=day),train('G456','10:20','12:20',origin='石家庄',day=day)]}])
        if 'latestStartTime' in args:
            return result([train('G111','07:00','09:00',dest='石家庄',day=day)])
        if 'earliestStartTime' in args:
            return result([train('G999','11:00','13:00',origin='石家庄',day=day)])
        return result([])
    catalog=[{'service':'railway-12306','name':n} for n in ('get-stations-code-in-city','get-tickets','get-interline-tickets')]
    e=await query_round_trip(Requirements(**REQ),catalog,call)
    selected=[j for j in e.values['railway']['journeys'] if j['recommended']]
    assert len(selected)==2
    assert selected[0]['segments'][0]['train_code']=='G111'
    assert selected[0]['segments'][0]['suggested_seat']=='二等座'
    assert selected[1]['segments'][1]['train_code']=='G999'

@pytest.mark.asyncio
async def test_required_traffic_task_and_authoritative_rail_cost():
    from backend.app.supervisor import Supervisor
    req=Requirements(**REQ);base=fixture_plan(req,1,'normal').model_dump(mode='json')
    journeys=[]
    for direction,day in [('outbound',DAY),('return','2026-11-17')]:
        j=normalize([train(day=day)],direction,day,'e',STAMP)[0];j.recommended=True;j.segments[0].suggested_seat='二等座';journeys.append(j)
    evidence=Evidence(id='e',provider='railway-12306',source_type='real',queried_at=STAMP,values={'railway':{'journeys':[j.model_dump(mode='json') for j in journeys],'notes':[]}}).model_dump(mode='json')
    class Model:
        async def json(self,prompt,data,**kw):return {'tasks':[{'task_id':'weather','capability':'weather'}]} if 'tasks:[Task]' in prompt else base
    s=Supervisor(Model())
    assert any(t.capability=='traffic' for t in await s.dag(req))
    p=await s.plan(req,[evidence],1)
    rail=[c for c in p.costs if c.category=='rail']
    assert len(rail)==1 and rail[0].unit_cents==12350*2*2
    assert rail[0].basis=='total' and rail[0].quantity==1 and rail[0].reliability=='real'
    assert not any(c.basis=='person_direction' for c in p.costs)
    assert len(p.rail_journeys)==2

def test_validator_requires_real_train_in_daily_schedule_and_render_details():
    req=Requirements(**REQ);p=fixture_plan(req,1,'normal')
    j=normalize([train()],'outbound',DAY,'e',STAMP)[0];j.recommended=True
    e=Evidence(id='e',provider='railway-12306',source_type='real',queried_at=STAMP,values={'railway':{'journeys':[j.model_dump(mode='json')],'notes':[]}})
    p.rail_journeys=[j]
    check=validate(p,req,[e]);assert any(i['code']=='RAIL_ACTIVITY_MISSING' for i in check['issues'])
    p.activities[0].rail_segment_id=j.segments[0].id
    assert any(i['code']=='RAIL_TIME_MISMATCH' for i in validate(p,req,[e])['issues'])
    md=render(p,check,[e]);assert 'G123' in md and '08:00' in md and '10:00' in md and '¥123.50' in md and '余票 有' in md
    assert '**乘车重点**' in md and '预算明细' in md
    assert '**费用提醒**' not in md and '请复核后出行' not in md


def test_validator_does_not_allow_display_only_rail_candidate_in_itinerary():
    req=Requirements(**REQ)
    plan=fixture_plan(req,1,'normal')
    journey=normalize([train()],'outbound',DAY,'e',STAMP)[0]
    segment=journey.segments[0]
    plan.rail_journeys=[journey]
    plan.activities[0].rail_segment_id=segment.id
    plan.activities[0].start=segment.departure
    plan.activities[0].end=segment.arrival
    evidence=Evidence(id='e',provider='railway-12306',source_type='real',queried_at=STAMP,
                      values={'railway':{'journeys':[journey.model_dump(mode='json')]}})
    assert any(issue['code']=='RAIL_SEGMENT_NOT_RECOMMENDED' for issue in validate(plan,req,[evidence])['issues'])
