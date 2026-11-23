import json
from datetime import timedelta
from types import SimpleNamespace
import pytest
from backend.app.contracts import Requirements, Evidence
from backend.app.railway import normalize, stations, safe_journey, query_round_trip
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
